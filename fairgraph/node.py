# Copyright 2018-2026 CNRS and fairgraph authors and/or their employers

# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations
from typing import TYPE_CHECKING, Optional, Dict, Iterable, List, Tuple, Union, Any
from copy import copy
from itertools import chain
import logging
from warnings import warn

from openminds.base import value_to_jsonld, Link, LinkedNodeEmbedding
from openminds.properties import Property

from .registry import NodeMeta
from .base import Resolvable, ErrorHandling, Releasable, is_validation_suppressed
from .kgproxy import KGProxy
from .kgquery import KGQuery
from .queries import (
    Contains,
    Equals,
    QueryProperty,
    Regex,
    get_query_properties,
    get_query_filter_property,
    get_filter_value,
    to_single_value_filters,
)
from .errors import ResolutionFailure, CannotBuildExistenceQuery
from .utility import (
    as_list,  # temporary for backwards compatibility (a lot of code imports it from here)
    expand_uri,
    normalize_data,
    deprecated_aliases,
)
from .utility.name_matching import build_normalized_regex
from .utility.whitespace import normalize_property_value
from .utility.conversion import convert_property_value

if TYPE_CHECKING:
    from .client import KGClient
    from .utility import ActivityLog

logger = logging.getLogger("fairgraph")

JSONdict = Dict[str, Any]  # see https://github.com/python/typing/issues/182 for some possible improvements


EXISTENCE_MATCH_MODES = ("equals", "contains", "normalized")


def check_existence_match(existence_match: str):
    if existence_match not in EXISTENCE_MATCH_MODES:
        raise ValueError(
            f"Invalid value for existence_match: {existence_match!r}. Must be one of {', '.join(EXISTENCE_MATCH_MODES)}"
        )


# The checks that `save(validate=...)` can make, with the names used by openMINDS' `validate()`
VALIDATION_CHECKS = ("required", "type", "multiplicity", "value")
# Checks that `save()` makes even when they are not requested, reporting any failures according to
# the error handling setting. In future, some or all of them may become the default for `validate`.
REPORTED_CHECKS = ("type", "value")


def check_validate_argument(validate: Iterable[str]) -> Tuple[str, ...]:
    """
    Check the value of the `validate` argument of `save()`, returning it as a tuple.
    """
    if isinstance(validate, str):
        raise TypeError(
            f"validate must be a tuple of check names, e.g. ({validate!r},), not a string. "
            f"Possible checks: {', '.join(VALIDATION_CHECKS)}"
        )
    checks = tuple(validate)
    unknown = [check for check in checks if check not in VALIDATION_CHECKS]
    if unknown:
        raise ValueError(
            f"Unknown validation check(s): {', '.join(map(repr, unknown))}. "
            f"Possible checks: {', '.join(VALIDATION_CHECKS)}"
        )
    return checks


class KGNode(Resolvable, metaclass=NodeMeta):  # KGObject and KGEmbedded
    properties: List[Property]
    reverse_properties: List[Property] = []
    context: Dict[str, str]
    type_: str
    release_status: Optional[str]
    space: Union[str, None]
    default_space: Union[str, None]
    remote_data: Optional[JSONdict]
    aliases: Dict[str, str] = {}
    error_handling: ErrorHandling = ErrorHandling.log

    def __init__(self, data: Optional[Dict] = None, **properties):
        properties_copy = copy(properties)
        for prop in self.__class__.all_properties:
            try:
                val = properties[prop.name]
            except KeyError:
                if prop.required:
                    msg = "Property '{}' is required.".format(prop.name)
                    ErrorHandling.handle_violation(self.error_handling, msg)
                val = None
            else:
                properties_copy.pop(prop.name)
            if isinstance(val, (list, tuple)) and len(val) == 0:  # empty list
                val = None
            setattr(self, prop.name, val)
        for name_, alias_ in self.aliases.items():
            # the trailing underscores are because 'name' and 'alias' can be keys in 'properties'
            if name_ in properties_copy:
                val = properties_copy.pop(name_)
                if val is not None:
                    if properties.get(alias_, None):
                        raise ValueError(f"'{name_}' is an alias for '{alias_}', you cannot specify both")
                    setattr(self, alias_, val)
        if len(properties_copy) > 0:
            if len(properties_copy) == 1:
                raise NameError(
                    f'{self.__class__.__name__} does not have a property named "{list(properties_copy)[0]}".'
                )
            else:
                raise NameError(
                    f"""{self.__class__.__name__} does not have properties named "{'", "'.join(properties_copy)}"."""
                )

    def __getattribute__(self, name):
        try:
            return object.__getattribute__(self, name)
        except AttributeError:
            if name in self.aliases:
                return object.__getattribute__(self, self.aliases[name])
            else:
                raise

    def _describe_failures(self, failures: Dict[str, List[str]]) -> str:
        """
        Describe validation failures in a single message, giving the class name, and the id if there is one.
        """
        # openMINDS messages start with the name of the property, or the path to it
        errmsg = "; ".join(
            f"{self.__class__.__name__}.{message}" for messages in failures.values() for message in messages
        )
        id = getattr(self, "id", None)
        if id:
            errmsg += f" (id: {id})"
        return errmsg

    def __setattr__(self, name, value):
        try:
            prop = self._property_lookup[name]
        except KeyError:
            if name in self.aliases:
                setattr(self, self.aliases[name], value)
            else:
                super().__setattr__(name, value)
        else:
            # plain strings given for IRI, date, datetime and time properties are converted,
            # where this leaves the JSON-LD unchanged, so that they are held as they would be
            # in an object fetched from the KG
            value = convert_property_value(prop, value)
            # validation can be costly, so skip it when any failures would be ignored
            if (
                self.error_handling != ErrorHandling.none
                and not is_validation_suppressed()
                and not isinstance(value, KGQuery)
            ):
                # linked nodes are not checked, since any failures were reported when they were created
                failures = prop.validate(value, follow_links=False)
                if failures:
                    ErrorHandling.handle_violation(self.error_handling, self._describe_failures(failures))
            super().__setattr__(name, value)

    def _validation_failures(self, checks: Iterable[str]) -> List[str]:
        """
        Check this node, and the nodes embedded in it, against the given openMINDS constraints
        (some or all of `VALIDATION_CHECKS`), returning a description of each failure.

        Linked nodes are not checked, since they are saved, and checked, separately.
        """
        ignore = [check for check in VALIDATION_CHECKS if check not in checks]
        failures = [
            message
            for check, messages in self.validate(ignore=ignore, follow_links=False).items()
            if check in checks
            for message in messages
        ]
        if failures and "type" in checks and self._has_id_in_place_of_link():
            failures.append(
                "to link to an existing object, give the object itself, or a KGProxy, not its id or a string"
            )
        return failures

    def _has_id_in_place_of_link(self) -> bool:
        """Whether a property that only accepts links to other objects has been given a string."""
        for prop in self.properties:
            if all(isinstance(t, type) and issubclass(t, Releasable) for t in prop.types):
                if any(isinstance(item, str) for item in as_list(getattr(self, prop.name, None))):
                    return True
        return False

    @classmethod
    def get_property(cls, name):
        return cls._property_lookup[name]

    @classmethod
    def from_jsonld(cls, data: JSONdict, release_status: Optional[str] = None) -> KGNode:
        """
        Create an instance of the class from a JSON-LD document.
        """
        raise NotImplementedError("This should be implemented by subclasses")

    def save(
        self,
        client: KGClient,
        space: Optional[str] = None,
        recursive: bool = True,
        activity_log: Optional[ActivityLog] = None,
        replace: bool = False,
        ignore_auth_errors: bool = False,
        ignore_duplicates: bool = False,
        existence_match: str = "equals",
        validate: Iterable[str] = (),
    ):
        raise NotImplementedError("This should be implemented by subclasses")

    @classmethod
    def set_error_handling(cls, value: Union[ErrorHandling, None]):
        """
        Control validation for this class.

        Args:
            value (str): action to follow when there is a validation failure.
                (e.g. if a required property is not provided).
                Possible values: "error", "warning", "log", None
        """
        if value is None:
            value = ErrorHandling.none
        else:
            value = ErrorHandling(value)
        cls.error_handling = value
        # set the same action for all embedded types
        for prop in cls.properties:
            for type_ in prop.types:
                if issubclass(type_, KGNode) and not issubclass(type_, Releasable):
                    # i.e., is KGEmbedded
                    type_.set_error_handling(value)

    @classmethod
    def normalize_filter(cls, filter_dict: Dict[str, Any], check_validity: bool = True) -> Dict[str, Any]:
        """
        Normalize a dict containing filter key:value pairs so that it can be used
        in a call to the KG query API.

        The dict must already be nested (see `expand_filter()`): a filter on a property of a linked
        or embedded node is given as a dict under the name of the linking property.
        Values are converted into the form used in queries, e.g. a node is replaced by its ID.
        A list of values is kept as a list, each item being normalized in the same way.

        Examples:
            >>> import fairgraph.openminds.core as omcore
            >>> person = omcore.Person(id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000001")
            >>> omcore.Dataset.normalize_filter({"custodians": person, "name": "Virtual"})
            {'custodians': 'https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000001',
             'full_name': 'Virtual'}

            Here the linked node is replaced by its ID, and the alias "name" by the property it stands for.

            >>> from datetime import date
            >>> from fairgraph.utility import expand_filter
            >>> filters = expand_filter({"developers__family_name": ["Baggins", "Oakenshield"],
            ...                          "release_date": date(2024, 1, 1)})
            >>> omcore.SoftwareVersion.normalize_filter(filters)
            {'developers': {'family_name': ['Baggins', 'Oakenshield']}, 'release_date': '2024-01-01'}

            Here the filter on the developers' family names is normalized by the Person class
            (one of the possible types of `developers`), and the date is converted to a string.
        """
        normalized = {}
        filter_dict_copy = filter_dict.copy()

        # replace aliases (alternative names for properties, e.g. "name" for "full_name")
        # by the names of the properties they stand for
        for name_, alias_ in cls.aliases.items():
            if name_ in filter_dict_copy:
                filter_dict_copy[alias_] = filter_dict_copy.pop(name_)

        def _check_validity(filters, property_names):
            """
            Raise a ValueError if any of the keys of `filters` is not in `property_names`.
            """
            invalid_filters = set(filters).difference(property_names)
            if invalid_filters:
                if len(invalid_filters) == 1:
                    msg = f"Invalid filter: "
                else:
                    msg = f"Invalid filters: "
                raise ValueError(msg + ", ".join(sorted(invalid_filters)))

        # the check is skipped when this method is called by `_normalize_dict()` for one of several
        # possible child classes, since a filter key need only be valid for one of them
        if check_validity:
            _check_validity(filter_dict_copy, cls.all_property_names + list(cls.aliases.keys()))

        def _normalize_dict(prop, value):
            """
            Normalize `value`, a dict of filters on the properties of the node(s) linked or embedded via `prop`.

            A property may have several possible types (e.g. Person or Organization),
            so each filter key must be a property of at least one of them.
            Each type normalizes the filters on its own properties, and the results are merged.
            """
            _check_validity(
                value,
                set(
                    chain(*(child_cls.all_property_names + list(child_cls.aliases.keys()) for child_cls in prop.types))
                ),
            )
            normalized_value = {}
            for child_cls in prop.types:
                normalized_value.update(child_cls.normalize_filter(value, check_validity=False))
            return normalized_value

        for prop in cls.all_properties:
            if prop.name in filter_dict_copy:
                value = filter_dict_copy[prop.name]
                if isinstance(value, dict):
                    # filters on the properties of a linked or embedded node
                    normalized[prop.name] = _normalize_dict(prop, value)
                elif isinstance(value, list) and any(isinstance(item, dict) for item in value):
                    # a list in which some items are filters on the properties of a linked or embedded node
                    # (as in existence queries for nodes with no ID), and others may be plain values,
                    # so each item is normalized separately
                    normalized[prop.name] = [
                        _normalize_dict(prop, item) if isinstance(item, dict) else get_filter_value(prop, item)
                        for item in value
                    ]
                else:
                    # a plain value, or a list of plain values
                    normalized[prop.name] = get_filter_value(prop, value)

        return normalized

    @classmethod
    def generate_query_properties(
        cls, follow_links: Optional[Dict[str, Any]] = None, with_reverse_properties: Optional[bool] = False
    ):
        """
        Generate a list of QueryProperty instances for this class
        for use in constructing a KG query definition.

        Args:
            follow_links (dict): The links in the graph to follow when constructing the query.
                                 Defaults to None.
            with_reverse_properties (bool): Whether to include all reverse properties in the query.
                Defaults to False.
        """
        if issubclass(cls, Releasable):  # KGObject
            query_properties = [
                QueryProperty("https://core.kg.ebrains.eu/vocab/meta/space", name="query:space"),
                QueryProperty("@type"),
            ]
        else:  # KGEmbedded
            query_properties = [QueryProperty("@type")]
        reverse_aliases = cls._reverse_aliases

        if with_reverse_properties:
            included_properties = cls.all_properties
        else:
            included_properties = cls.properties[:]  # need to make a copy because we may be appending to it
            if follow_links:
                for prop_name in follow_links:
                    try:
                        prop = cls.get_property(prop_name)
                        # where a property can be of multiple types,
                        # not all types may be relevant to follow_links
                    except KeyError:
                        pass
                    else:
                        if prop.reverse:
                            included_properties.append(prop)

        for prop in included_properties:
            if prop.is_link and follow_links:
                if prop.name in follow_links:
                    query_properties.extend(
                        get_query_properties(prop, cls.context, follow_links[prop.name], with_reverse_properties)
                    )
                elif reverse_aliases.get(prop.name, None) in follow_links:
                    query_properties.extend(
                        get_query_properties(
                            prop, cls.context, follow_links[reverse_aliases[prop.name]], with_reverse_properties
                        )
                    )
                else:
                    query_properties.extend(
                        get_query_properties(prop, cls.context, with_reverse_properties=with_reverse_properties)
                    )
            else:
                query_properties.extend(
                    get_query_properties(prop, cls.context, with_reverse_properties=with_reverse_properties)
                )
        return query_properties

    @classmethod
    def generate_query_filter_properties(
        cls,
        filters: Optional[Dict[str, Any]] = None,
    ):
        """

        Args:
            filters (dict, optional): A dict containing search parameters for the query.
        """
        if filters is None:
            filters = {}
        properties = []
        for prop in cls.all_properties:
            if prop.name in filters:
                # the KG accepts one value per filter, so a filter containing a list of values
                # becomes one copy of the property per value, each of which must match
                single_value_filters = to_single_value_filters(filters[prop.name])
                if len(single_value_filters) == 1:
                    properties.append(get_query_filter_property(prop, cls.context, single_value_filters[0]))
                else:
                    for i, single_value_filter in enumerate(single_value_filters, start=1):
                        properties.append(
                            get_query_filter_property(prop, cls.context, single_value_filter, name=f"Q{prop.name}{i}")
                        )
        return properties

    @classmethod
    def _deserialize_data(cls, data: JSONdict, include_id: bool = False):

        def _get_type_from_data(data_item):
            # KG returns a list of types, openMINDS expects only a single string
            if isinstance(data_item, dict) and "@type" in data_item:
                if isinstance(data_item["@type"], (list, tuple)):
                    assert len(data_item["@type"]) == 1
                    return data_item["@type"][0]
                else:
                    return data_item["@type"]
            else:
                return None

        def _normalize_type(data_item):
            # replace @type as list with @type as string
            if isinstance(data_item, (list, tuple)):
                data_item = [_normalize_type(part) for part in data_item]
            else:
                type_from_data_item = _get_type_from_data(data_item)
                if type_from_data_item:
                    data_item = data_item.copy()
                    data_item["@type"] = type_from_data_item
            return data_item

        type_from_data = _get_type_from_data(data)
        # check types match
        if cls.type_ != type_from_data:
            raise TypeError("type mismatch {} - {}".format(cls.type_, type_from_data))

        # normalize data by expanding keys
        D = {"@type": type_from_data}
        if "@context" in data:
            context = data["@context"]
        else:
            context = cls.context
        if include_id and "@id" in data:
            D["@id"] = data["@id"]
        for key, value in data.items():
            if "__" in key:
                key, type_filter = key.split("__")
                normalised_key = expand_uri(key, context)
                value = [item for item in as_list(value) if _get_type_from_data(item).endswith(type_filter)]
                if normalised_key in D:
                    if isinstance(D[normalised_key], list):
                        D[normalised_key].extend(value)
                    else:
                        D[normalised_key] = [D[normalised_key]] + value
                else:
                    D[normalised_key] = value
            elif key.startswith("Q"):  # for 'Q' properties in data from queries
                D[key] = value
            elif key[0] != "@":
                normalised_key = expand_uri(key, context)
                D[normalised_key] = value

        deserialized_data = {}
        for prop in cls.all_properties:
            expanded_path = expand_uri(prop.path, cls.context)
            data_item = _normalize_type(D.get(expanded_path))

            if data_item is not None and prop.reverse:
                # for reverse properties, more than one property can have the same path
                # so we extract only those sub-items whose types match
                try:
                    data_item = [
                        part
                        for part in as_list(data_item)
                        if _get_type_from_data(part) in [t.type_ for t in prop.types]
                    ]
                except AttributeError:
                    # problem when a forward and reverse path both given the same expanded path
                    # e.g. for Configuration
                    data_item = None

            # sometimes queries put single items in a list, this removes the enclosing list
            if (not prop.multiple) and isinstance(data_item, (list, tuple)) and len(data_item) == 1:
                data_item = data_item[0]

            if data_item is None:
                if prop.reverse and "@id" in data:
                    deserialized_data[prop.name] = KGQuery.from_reverse_property(prop, data["@id"])
                else:
                    deserialized_data[prop.name] = None
            else:
                try:
                    value = prop.deserialize(data_item)
                except (TypeError, ValueError, AssertionError) as err:
                    ErrorHandling.handle_violation(cls.error_handling, str(err))
                else:
                    if isinstance(value, Link) and value.allowed_types is not None:
                        value = KGProxy(value.allowed_types, value.identifier)
                    elif isinstance(value, list) and len(value) > 0 and isinstance(value[0], Link):
                        # here we assume that if the first item is a Link, they all are
                        value = [KGProxy(item.allowed_types, item.identifier) for item in value]
                    deserialized_data[prop.name] = value

        return deserialized_data

    def resolve(
        self,
        client: KGClient,
        release_status: Optional[str] = None,
        use_cache: bool = True,
        follow_links: Optional[Dict[str, Any]] = None,
    ):
        """
        Resolve properties that are represented by KGProxy objects.

        Args:
            client: KGClient object that handles the communication with the KG.
            release_status (str): The scope of instances to include in the response.
                   Valid values are 'released', 'in progress', 'any'.
            use_cache (bool): whether to use cached data if they exist. Defaults to True.
            follow_links (dict): The links in the graph to follow. Defaults to None.

        Note: a real (non-proxy) object resolves to itself.
        """
        use_release_status = release_status or self.release_status or "released"
        if follow_links:
            reverse_aliases = self.__class__._reverse_aliases
            for prop in self.__class__.all_properties:
                if prop.is_link:
                    follow_name = None
                    if prop.name in follow_links:
                        follow_name = prop.name
                    elif reverse_aliases.get(prop.name, None) in follow_links:
                        follow_name = reverse_aliases[prop.name]

                    if follow_name:
                        if issubclass(prop.types[0], KGNode):
                            values = getattr(self, prop.name)
                            resolved_values: List[Any] = []
                            for value in as_list(values):
                                if isinstance(value, Resolvable):
                                    if isinstance(value, KGNode) and isinstance(value, Releasable):
                                        # i.e. isinstance(value, KGObject) - already resolved
                                        resolved_values.append(value)
                                    else:
                                        try:
                                            resolved_value = value.resolve(
                                                client,
                                                release_status=use_release_status,
                                                use_cache=use_cache,
                                                follow_links=follow_links[follow_name],
                                            )
                                        except ResolutionFailure as err:
                                            warn(str(err))
                                            resolved_values.append(value)
                                        else:
                                            resolved_values.append(resolved_value)
                            if isinstance(values, Releasable):
                                assert len(resolved_values) == 1
                                setattr(self, prop.name, resolved_values[0])
                            elif values is None:
                                assert len(resolved_values) == 0
                                setattr(self, prop.name, None)
                            else:
                                setattr(self, prop.name, resolved_values)
        return self

    def _normalize_text(self) -> None:
        """
        Normalize, in place, the whitespace in the text values of this node's properties.

        This includes the values of embedded nodes, which are saved along with this node,
        but not those of linked objects, which are normalised when they are themselves saved.
        """
        from .embedded import KGEmbedded  # local import avoids a circular import at load time

        for prop in self.properties:
            value = getattr(self, prop.name)
            normalized = normalize_property_value(prop, value)
            if normalized is not value and normalized != value:
                setattr(self, prop.name, normalized)
                value = normalized
            for item in as_list(value):
                if isinstance(item, KGEmbedded):
                    item._normalize_text()

    def _build_existence_query(self, existence_match: str = "equals") -> Union[None, Dict[str, Any]]:
        """
        Generate a KG query definition (as a JSON-LD document) that can be used to
        check whether a locally-defined object (with no ID) already exists in the KG.

        With `existence_match="equals"`, string values must match exactly (ignoring case);
        with `"contains"`, it is enough for the value in the KG to contain the local value;
        with `"normalized"`, string values are matched with a regular expression which also ignores accents
        and differences in whitespace. That expression is only a pre-filter: the instances it selects
        are checked locally by `KGObject._find_matching_instances()`.

        For a property holding a list, every local item must be present in the KG,
        but the order of the items is ignored, as are any additional items in the KG.
        """
        check_existence_match(existence_match)
        if self.existence_query_properties is None:
            return None

        query_properties = []
        for property_name in self.existence_query_properties:
            for property in self.__class__.all_properties:
                if property.name == property_name:
                    query_properties.append(property)
                    break
        if len(query_properties) < 1:
            raise CannotBuildExistenceQuery("Empty existence query for class {}".format(self.__class__.__name__))
        query = {}
        for property in query_properties:
            query_property_name = property.name
            value = getattr(self, property.name)
            if isinstance(value, (list, tuple)):
                if len(value) == 0:
                    raise CannotBuildExistenceQuery(f"Required value for '{query_property_name}' is missing")
                # sub-queries for nodes in the list are kept as separate dicts, so that each is matched as a whole
                query[query_property_name] = [
                    self._existence_query_value(query_property_name, item, existence_match) for item in value
                ]
            else:
                query_val = self._existence_query_value(query_property_name, value, existence_match)
                if isinstance(query_val, dict):
                    query.update({f"{query_property_name}__{key}": val for key, val in query_val.items()})
                else:
                    query[query_property_name] = query_val
        return query

    @staticmethod
    def _existence_query_value(property_name: str, value: Any, existence_match: str) -> Any:
        """
        Return the value to use in an existence query for a single property value (not a list):
        an ID for a linked node that has one, a sub-query dict for any other node, or else a JSON-LD value.
        """
        if isinstance(value, KGProxy):
            return value.id
        elif isinstance(value, KGNode):
            if hasattr(value, "id") and value.id:
                return value.id
            sub_query = value._build_existence_query(existence_match)
            if sub_query is None:
                raise CannotBuildExistenceQuery(
                    f"Cannot build an existence query for '{property_name}', "
                    f"since {value.__class__.__name__} has no existence query"
                )
            return sub_query
        elif value is None:
            raise CannotBuildExistenceQuery(f"Required value for '{property_name}' is missing")
        else:
            query_val = value_to_jsonld(
                value, include_empty_properties=False, embed_linked_nodes=LinkedNodeEmbedding.NEVER
            )
            if query_val is None:
                raise CannotBuildExistenceQuery(f"Required value for '{property_name}' is missing")
            if isinstance(query_val, str):
                if existence_match == "equals":
                    # match exactly, so that we don't identify this object with one whose value merely contains ours
                    query_val = Equals(query_val)
                elif existence_match == "normalized":
                    query_val = Regex(build_normalized_regex(query_val))
                else:
                    query_val = Contains(query_val)
            return query_val


# Deprecated alias
__getattr__ = deprecated_aliases(__name__, {"ContainsMetadata": KGNode})
