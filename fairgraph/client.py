"""
This module defines the KGClient class, which provides a thin interface
on top of the kg-core-python package, for communicating with the
EBRAINS KG core API.
"""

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
import os
import logging
import re
from collections import defaultdict
from copy import deepcopy
from functools import wraps
from time import sleep
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union, TYPE_CHECKING
from uuid import uuid4, UUID

try:
    from kg_core.kg import kg
    from kg_core.request import Stage, Pagination, ExtendedResponseConfiguration, ReleaseTreeScope
    from kg_core.response import ResultPage, JsonLdDocument, SpaceInformation, Error, User

    have_kg_core = True
except ImportError:
    have_kg_core = False

from openminds.registry import lookup_type

from .errors import AuthenticationError, AuthorizationError, KGConnectionError, KGServerError, ResourceExistsError
from .utility import as_list, handle_scope_keyword
from .base import OPENMINDS_VERSION

if TYPE_CHECKING:
    from .kgobject import KGObject

try:
    import clb_nb_utils.oauth as clb_oauth  # type: ignore
except ImportError:
    clb_oauth = None


logger = logging.getLogger("fairgraph")

OPENMINDS_INSTANCE_NAMESPACE = "https://openminds.om-i.org/instances"

# Recorded in the document cache, in place of a released document, when an instance exists
# in progress but has not been released. It is used only to answer lookups with
# release_status="any", so that a direct lookup of the released document always asks the KG,
# and a release made by someone else is seen.
_NOT_RELEASED = object()


def translate_network_errors(method):
    """Turn a network-level `requests` exception escaping a KGClient method into a
    clear KGConnectionError.
    """

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except KGConnectionError:
            raise
        except Exception as err:
            if have_kg_core and isinstance(err, requests.exceptions.RequestException):
                raise KGConnectionError(f"Request to the KG failed: {err}") from err
            raise

    return wrapper


def retry_on_connection_error(method):
    """Retry a KGClient method a few times if it raises KGConnectionError, or KGServerError
    (the KG can fail a request with a 500 error that succeeds when sent again).

    Only apply this to methods that are read-only or execute a query without persisting
    anything. Retrying a request that modifies the KG risks duplicating or corrupting
    data if the original request actually succeeded but the response was lost. Reads
    `self._max_retries` / `self._retry_backoff`, set in KGClient.__init__.
    """

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        for attempt in range(self._max_retries + 1):
            try:
                return method(self, *args, **kwargs)
            except (KGConnectionError, KGServerError) as err:
                if attempt < self._max_retries:
                    wait = (2**attempt) * self._retry_backoff
                    logger.warning(
                        "Retrying KG request after %s (attempt %d/%d), waiting %.1fs: %s",
                        "connection error" if isinstance(err, KGConnectionError) else "server error",
                        attempt + 1,
                        self._max_retries,
                        wait,
                        err,
                    )
                    sleep(wait)
                else:
                    raise

    return wrapper


if have_kg_core:
    import requests

    STAGE_MAP = {
        "released": Stage.RELEASED,
        "latest": Stage.IN_PROGRESS,
        "in progress": Stage.IN_PROGRESS,
    }
    default_response_configuration = ExtendedResponseConfiguration(return_embedded=True)

    # kg_core sets no timeout on its outbound HTTP requests, and exposes no supported way to
    # configure one (KGConfig carries no timeout field, and neither ClientBuilder.build() nor
    # .build_admin() offer a hook for one). A request that loses its connection mid-flight -
    # e.g. after the machine sleeps and resumes on a different network - then hangs forever
    # instead of failing. This is a temporary workaround, patching a private (and therefore
    # unstable) kg_core module, pending a fix in kg_core itself; remove it once that exists.
    #
    # While we're in there, we also give the two most common network failures a more specific
    # KGConnectionError message than the generic one from translate_network_errors above:
    #  - requests.Timeout: no response within KG_REQUEST_TIMEOUT (our own client-side limit).
    #  - requests.ConnectionError: the connection was lost before a response arrived, e.g. a
    #    "Connection aborted ... RemoteDisconnected" when the KG's own gateway drops a
    #    request that has been running too long (observed around 50s against core.kg-ppd,
    #    though slow-but-successful `File` queries on core.kg have taken much longer than
    #    that, so this is not a fixed value we can rely on). If this patch can't be applied,
    #    translate_network_errors above still turns both into a (less specific) KGConnectionError.
    KG_REQUEST_TIMEOUT = 300  # seconds
    try:
        from kg_core.__communication import RequestsWithTokenHandler

        _kg_core_do_request = RequestsWithTokenHandler._do_request

        def _do_request_with_timeout(self, args, payload):
            args.setdefault("timeout", KG_REQUEST_TIMEOUT)
            request_description = f"{args.get('method')} {args.get('url')}"
            try:
                return _kg_core_do_request(self, args, payload)
            except requests.exceptions.Timeout as err:
                raise KGConnectionError(
                    f"No response from the KG within {KG_REQUEST_TIMEOUT}s ({request_description}). "
                    "The KG may still be processing the request (this is more likely for queries "
                    "against types with very many instances, such as File); consider passing a "
                    "larger request_timeout to KGClient, or retrying."
                ) from err
            except requests.exceptions.ConnectionError as err:
                raise KGConnectionError(
                    f"Lost connection to the KG before a response arrived ({request_description}): "
                    f"{err}. This can happen when the network connection changes (e.g. switching "
                    "wifi networks) or when the KG's own infrastructure drops a long-running "
                    "request; retrying the request may succeed."
                ) from err

        RequestsWithTokenHandler._do_request = _do_request_with_timeout
    except (ImportError, AttributeError) as err:
        logger.warning(
            "Could not patch kg_core to apply a request timeout (%s). "
            "Requests to the KG may hang indefinitely instead of timing out.",
            err,
        )


BARE_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def expand_bare_uuids(data: Any, namespace: str) -> Any:
    """
    Replace every "@id" whose value is a bare UUID with the full URI of the instance, in place.

    Marmotgraph v3 gives links to other KG instances as full URIs
    (e.g. "https://kg.ebrains.eu/api/instances/<uuid>"), but Marmotgraph v4 gives them as bare UUIDs,
    while still giving the "@id" of the instance itself as a full URI. Expanding the bare UUIDs keeps
    ids consistent, so that links can be resolved and compared with the ids of the instances they
    point to. Responses containing only full URIs are unchanged.

    Returns the (modified) data.
    """
    if isinstance(data, dict):
        for key, value in data.items():
            if key == "@id":
                # checking the length first quickly rules out full URIs and other IRIs
                if isinstance(value, str) and len(value) == 36 and BARE_UUID.fullmatch(value):
                    data[key] = f"{namespace}{value}"
            else:
                expand_bare_uuids(value, namespace)
    elif isinstance(data, list):
        for item in data:
            expand_bare_uuids(item, namespace)
    return data


AVAILABLE_PERMISSIONS = [
    "CREATE",
    "READ",
    "DELETE",
    "RELEASE",
    "INVITE_FOR_REVIEW",
    "INVITE_FOR_SUGGESTION",
    "SUGGEST",
    "UNRELEASE",
    "READ_RELEASED",
    "RELEASE_STATUS",
    "WRITE",
]


class KGClient(object):
    """
    A client for accessing the EBRAINS Knowledge Graph (KG) API.

    It can be used to retrieve, add, update, and delete KG nodes.

    Authentication uses the first of the following that is available:

    1. `client_id` and `client_secret` (a service account). New tokens are obtained automatically, with no time limit.
    2. `token`. The token is not renewed, so the client stops working when it expires.
    3. When running in the EBRAINS Lab, the token of the logged-in user. It is not renewed automatically,
       but calling `refresh()` gets a new one.
    4. The environment variable `KG_AUTH_TOKEN`. The token is not renewed, as for `token`.
    5. If `allow_interactive` is true, logging in through a web browser (the "device flow"). The client then
       renews its token automatically until the login session ends. After that, it prints a new log-in link
       and waits, with no timeout, until someone uses it, so this is not suitable for unattended jobs.
       Each new `KGClient` also needs its own login.

    For scripts that run unattended, or that run as several separate processes, get a token once
    (e.g. from the KG Editor) and set it in `KG_AUTH_TOKEN`, so that each process does not need a login,
    but make sure the token lasts long enough for the whole job.

    Attributes:
        cache (dict): A dictionary used for caching JSON-LD documents, keyed by the instance URI and then
            by the stage ("IN_PROGRESS" or "RELEASED") at which the document was retrieved.
        accepted_terms_of_use (bool): A boolean indicating whether the user has accepted the terms of use.

    Args:
        token (str, optional): An EBRAINS authentication token for accessing the KG API.
        host (str, optional): The hostname of the KG API. Use "core.kg-ppd.ebrains.eu" for testing
                              and "core.kg.ebrains.eu" to work with the production KG.
        client_id (str, optional): For use together with client_secret in place of the token if you have a service account.
        client_secret (str, optional): The client secret to use for authentication. Required if client_id is provided.
        allow_interactive (bool, default True): if true, allow authentication via web browser
        openminds_version (str, default "v4"): the openMINDS schema version that responses should be
            deserialized into. Must be one of "v4" or "v5". v4 is the default so existing code is
            unaffected; pass "v5" when connecting to a KG instance that has been migrated to v5.
        request_timeout (int, optional): how many seconds to wait for a response from the KG
            before giving up, since kg_core sets no timeout of its own (see KG_REQUEST_TIMEOUT).
            This is a temporary workaround applied process-wide, not per client: passing it here
            changes the timeout for every KGClient in the process, not just this instance.
            Leave unset to keep whatever timeout is currently in effect.
        max_retries (int, default 2): how many times to retry a request that fails with
            KGConnectionError (a lost connection, or no response within request_timeout),
            or with KGServerError (an internal error in the KG), using exponential backoff.
            Only applied to read-only or query-only methods (e.g. query, list,
            instance_from_full_uri, user_info), never to methods that modify the KG
            (e.g. create_new_instance, update_instance, delete_instance, release),
            since retrying a write risks duplicating or corrupting data if the
            original request actually succeeded but its response was lost.
        retry_backoff (float, default 5.0): base number of seconds to wait before the first
            retry; each subsequent retry doubles the wait (5s, 10s, 20s, ...).

    Raises:
        ImportError: If the kg_core package is not installed.
        AuthenticationError: If none of the authentication methods above is available.
        ValueError: If openminds_version is not "v4" or "v5".
    """

    def __init__(
        self,
        token: Optional[str] = None,
        host: str = "core.kg-ppd.ebrains.eu",
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        allow_interactive: bool = True,
        openminds_version: str = OPENMINDS_VERSION,
        request_timeout: Optional[int] = None,
        max_retries: int = 2,
        retry_backoff: float = 5.0,
    ):
        if openminds_version not in ("v4", "v5"):
            raise ValueError(f"openminds_version must be 'v4' or 'v5', got {openminds_version!r}")
        self.openminds_version = openminds_version
        if not have_kg_core:
            raise ImportError("Please install the ebrains-kg-core package")
        if request_timeout is not None:
            global KG_REQUEST_TIMEOUT
            KG_REQUEST_TIMEOUT = request_timeout
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        if client_id and client_secret:
            self._kg_client_builder = kg(host).with_credentials(client_id, client_secret)
            self._auth_method = "credentials"
        elif token:
            self._kg_client_builder = kg(host).with_token(token)
            self._auth_method = "token"
        elif clb_oauth:
            self._kg_client_builder = kg(host).with_token(clb_oauth.get_token())  # running in EBRAINS Jupyter Lab
            self._auth_method = "clb_oauth"
        else:
            try:
                self._kg_client_builder = kg(host).with_token(os.environ["KG_AUTH_TOKEN"])
                self._auth_method = "env"
            except KeyError:
                if allow_interactive:
                    iam_config_url = "https://iam.ebrains.eu/auth/realms/hbp/.well-known/openid-configuration"
                    self._kg_client_builder = kg(host).with_device_flow(
                        client_id="kg-core-python", open_id_configuration_url=iam_config_url
                    )
                    self._auth_method = "device_flow"
                else:
                    raise AuthenticationError("Need to provide either token or client id/secret.")
        self._kg_client = self._kg_client_builder.build()
        self.__kg_admin_client = None
        self.host = host
        self._user_info = None
        self.cache: Dict[str, Dict[str, JsonLdDocument]] = {}
        # The ids of instances found by, or created after, an existence query, keyed by class and query,
        # since the KG is only eventually consistent, so a new instance may not be found by a query
        # straight away (see KGObject.exists())
        self._existence_cache: Dict[type, Dict[Tuple, str]] = defaultdict(dict)
        # Instances with an openMINDS URI (e.g. controlled terms) are cached under their KG URI,
        # so that a cached document is found, and cleared, whichever URI it was retrieved with
        self._cache_aliases: Dict[str, str] = {}  # openMINDS URI -> KG URI
        self._unknown_openminds_uris: Set[str] = set()  # openMINDS URIs with no instance in the KG
        self._query_cache: Dict[str, str] = {}
        self.accepted_terms_of_use = False
        if allow_interactive:
            self.user_info()

    def refresh(self):
        """Rebuild the client with a fresh authentication token.

        For credentials and device_flow auth, this obtains a new token automatically.
        For clb_oauth (Jupyter Lab), this requests a fresh token from the platform.
        For static tokens (passed directly or via env var), this prompts the user
        to paste a new token interactively.
        """
        if self._auth_method in ("token", "env"):
            new_token = input("Authentication token has expired. Please paste a new token: ").strip()
            if not new_token:
                raise AuthenticationError("No token provided.")
            self._kg_client_builder = kg(self.host).with_token(new_token)
        elif self._auth_method == "clb_oauth":
            self._kg_client_builder = kg(self.host).with_token(clb_oauth.get_token())
        self._kg_client = self._kg_client_builder.build()
        self.__kg_admin_client = None
        self._user_info = None

    @property
    def _kg_admin_client(self):
        if self.__kg_admin_client is None:
            self.__kg_admin_client = self._kg_client_builder.build_admin()
        return self.__kg_admin_client

    @property
    @retry_on_connection_error
    @translate_network_errors
    def token(self) -> Optional[str]:
        return self._kg_client.instances._kg_config.token_handler._fetch_token()

    def _check_response(
        self,
        response: ResultPage[JsonLdDocument],
        ignore_not_found: bool = False,
        error_context: str = "",
        expected_instance_id: Optional[str] = None,
        id_key: str = "@id",
    ) -> ResultPage[JsonLdDocument]:
        if expected_instance_id and not response.error:
            if response.total > 1:
                # if an instance_id is specified, we expect there to be only one result
                # if there are more, it seems to mean that the instance_id does not exist
                response.error = Error(
                    code=404,
                    message=(
                        f"Received multiple results when specifying instance_id {expected_instance_id}"
                        "This indicates the instance does not exist."
                    ),
                )
                response.data = []
                response.size = response.total = 0
            else:
                if response.size == 1:
                    if str(expected_instance_id) not in response.data[0][id_key]:
                        raise Exception("mismatched instance_id")
        if response.error:
            if response.error.code == 403:
                raise AuthorizationError(f"{response} {error_context}")
            elif response.error.code == 401:
                raise AuthenticationError(f"{response} {error_context}")
            elif response.error.code == 404 and ignore_not_found:
                return response
            elif response.error.code == 409:
                raise ResourceExistsError(f"{response} {error_context}")
            elif response.error.code >= 500:
                raise KGServerError(f"Error: {response.error} {error_context}")
            else:
                raise Exception(f"Error: {response.error} {error_context}")
        else:
            expand_bare_uuids(response.data, self._kg_client.instances._kg_config.id_namespace)
            return response

    @retry_on_connection_error
    @translate_network_errors
    def query(
        self,
        query: Dict[str, Any],
        filter: Optional[Dict[str, str]] = None,
        instance_id: Optional[str] = None,
        from_index: int = 0,
        size: int = 100,
        release_status: str = "released",
        scope: Optional[str] = None,
        id_key: str = "@id",
        use_stored_query: bool = False,
        restrict_to_spaces: Optional[List[str]] = None,
    ) -> ResultPage[JsonLdDocument]:
        """
        Execute a Knowledge Graph (KG) query with the given filters and query definition.

        Args:
            query (Dict[str, Any]): A dictionary containing the query definition in JSON-LD.
            filter (Dict[str, str]): A dictionary of filters to apply to the query. Each key represents the prop name to filter on,
                and the value represents the value(s) to filter on.
            instance_id (Optional[URI]): The URI of a specific KG instance to retrieve.
            from_index (int): The index of the first result to return (0-based).
            size (int): The maximum number of results to return.
            release_status (str): The scope of the query. Valid values are "released", "in progress", or "any". Default is "released".
            id_key (str): The key that identifies the ID of a JSON-LD document. Default is "@id".
            use_stored_query (bool): Whether to use a stored query with the given query_id instead of a dynamic query. Default is False.

        Returns:
            A ResultPage object containing a list of JSON-LD instances that satisfy the query,
            along with metadata about the query results such as total number of instances, and pagination information.

        Raises:
            ValueError: if a value in `filter` contains "+" or "%" (see below).
        """
        release_status = handle_scope_keyword(scope, release_status)
        if filter:
            # `filter` values are sent to the KG as request parameters, which the KG decodes twice:
            # once by Spring, and again in DataQueryBuilder.createAqlForFilter() in marmotgraph-core.
            # As a result, a "+" is received as a space, so the query silently returns the wrong results,
            # and a "%" either causes a "400 Bad Request" error or is decoded together with the following
            # characters. Filter values given within the query definition itself are not affected.
            # The second decoding is absent from the v4 branch of marmotgraph-core, which replaces DataQueryBuilder.
            # If test_kg_misreads_plus_and_percent_in_query_parameters in test/test_client.py starts failing,
            # the KG has been fixed and this check can be removed.
            for name, value in filter.items():
                values = value if isinstance(value, (list, tuple)) else [value]
                if any(isinstance(item, str) and ("+" in item or "%" in item) for item in values):
                    raise ValueError(
                        f"Cannot filter on {name}={value!r} using a query parameter, since the KG does not handle "
                        "'+' or '%' in parameter values correctly. Include the filter value in the query definition "
                        "instead."
                    )
        query_id = query.get("@id", None)

        if use_stored_query:

            def _query(release_status, from_index, size):
                response = self._kg_client.queries.execute_query_by_id(
                    query_id=self.uuid_from_uri(query_id),
                    additional_request_params=filter or {},
                    stage=STAGE_MAP[release_status],
                    pagination=Pagination(start=from_index, size=size),
                    instance_id=instance_id,
                    restrict_to_spaces=restrict_to_spaces,
                )
                error_context = f"_query(release_status={release_status} query_id={query_id} filter={filter} instance_id={instance_id} size={size} from_index={from_index})"
                return self._check_response(
                    response,
                    error_context=error_context,
                    expected_instance_id=instance_id,
                    id_key=id_key,
                    ignore_not_found=True,
                )

        else:

            def _query(release_status, from_index, size):
                response = self._kg_client.queries.test_query(
                    query,
                    additional_request_params=filter or {},
                    stage=STAGE_MAP[release_status],
                    pagination=Pagination(start=from_index, size=size),
                    instance_id=instance_id,
                    restrict_to_spaces=restrict_to_spaces,
                )
                error_context = f"_query(release_status={release_status} query_id={query_id} filter={filter} instance_id={instance_id} size={size} from_index={from_index})"
                return self._check_response(
                    response,
                    error_context=error_context,
                    expected_instance_id=instance_id,
                    id_key=id_key,
                    ignore_not_found=True,
                )

        if release_status == "any":
            # the following implementation is simple but very inefficient
            # because we retrieve _all_ instances and then apply the limits
            # from_index and size.
            # todo: make this more efficient, but be sure to clearly
            #       explain the algorithm
            instances = {}
            # first we get the released instances
            response = _query("released", 0, 100000)
            for instance in response.data:
                instances[instance[id_key]] = instance
            # now we get the "in progress" instances, and overwrite
            # any existing released instances which have the same id
            response = _query("in progress", 0, 100000)
            for instance in response.data:
                instances[instance[id_key]] = instance
            response.data = list(instances.values())[from_index : from_index + size]
            response.size = len(response.data)
            response.total = len(instances)
        else:
            response = _query(release_status, from_index, size)
        return response

    @retry_on_connection_error
    @translate_network_errors
    def list(
        self,
        target_type: str,
        space: Optional[str] = None,
        from_index: int = 0,
        size: int = 100,
        release_status: str = "released",
        scope: Optional[str] = None,
    ) -> ResultPage[JsonLdDocument]:
        """
        List KG instances of a given type.

        Args:
            target_type: The URI if the instance type to list.
            space: If specified, restricts the search to the given space.
            from_index: The index of the first result to include in the response.
            size: The maximum number of results to include in the response.
            release_status: The scope of instances to include in the response. Valid values are
                   'released', 'in progress', 'any'. If 'any' is specified, all accessible instances
                   are included in the response, but this may be slow where there are large numbers of instances.

        Returns:
            A ResultPage object containing the list of JSON-LD instances,
            along with metadata about the query results such as total number of instances, and pagination information.
        """
        release_status = handle_scope_keyword(scope, release_status)

        def _list(release_status, from_index, size):
            response = self._kg_client.instances.list(
                stage=STAGE_MAP[release_status],
                target_type=target_type,
                space=space,
                response_configuration=default_response_configuration,
                pagination=Pagination(start=from_index, size=size),
            )
            error_context = f"_list(release_status={release_status} space={space} target_type={target_type} size={size} from_index={from_index})"
            return self._check_response(response, error_context=error_context)

        if release_status == "any":
            # see comments in query() about this implementation
            instances = {}
            # first we get the released instances
            response = _list("released", 0, 100000)
            for instance in response.data:
                instances[instance["@id"]] = instance
            # now we get the "in progress" instances, and overwrite
            # any existing released instances which have the same id
            response = _list("in progress", 0, 100000)
            for instance in response.data:
                instances[instance["@id"]] = instance
            response.data = list(instances.values())[from_index : from_index + size]
            response.size = len(response.data)
            response.total = len(instances)
            return response
        else:
            return _list(release_status, from_index, size)

    @retry_on_connection_error
    @translate_network_errors
    def instance_from_full_uri(
        self,
        uri: str,
        use_cache: bool = True,
        release_status: str = "released",
        scope: Optional[str] = None,
        require_full_data: bool = True,
    ) -> JsonLdDocument:
        """
        Return a specific KG instance identified by its URI.

        Args:
            uri: The global identifier of the instance
            use_cache: whether to use cached data if they exist. Defaults to True.
            release_status: The release_status of instances to include in the response.
                   Valid values are 'released', 'in progress', 'any'.
            require_full_data: Whether to only return instances for which the user has full read access.
        """
        release_status = handle_scope_keyword(scope, release_status)
        logger.debug("Retrieving instance from {}, api='core' use_cache={}".format(uri, use_cache))

        def _full_data_only(data):
            # in some circumstances, the KG returns "minimal" metadata,
            # e.g. with just the id and fullName properties
            # this means the user does not have full access, so we count this as no data
            if require_full_data and data and "http://schema.org/identifier" not in data:
                return None
            return data

        data: JsonLdDocument
        if release_status == "any":
            data_ip = self._instance_at_stage(uri, Stage.IN_PROGRESS, use_cache)
            cache_key = self._cache_aliases.get(uri, uri)
            if (
                data_ip is not None
                and use_cache
                and self.cache.get(cache_key, {}).get(Stage.RELEASED) is _NOT_RELEASED
            ):
                data_rel = None
            else:
                data_rel = self._instance_at_stage(uri, Stage.RELEASED, use_cache)
                kg_namespace = self._kg_client.instances._kg_config.id_namespace
                if data_rel is None and data_ip is not None and uri.startswith(kg_namespace):
                    self.cache.setdefault(uri, {})[Stage.RELEASED] = _NOT_RELEASED
            data_ip = _full_data_only(data_ip)
            data_rel = _full_data_only(data_rel)
            # the documents are copies, so merging them leaves the cache unchanged
            data = data_rel or data_ip
            if data_ip is not None:
                data.update(data_ip)
        else:
            data = _full_data_only(self._instance_at_stage(uri, STAGE_MAP[release_status], use_cache))
        return data

    def _instance_at_stage(self, uri: str, stage: str, use_cache: bool) -> Optional[JsonLdDocument]:
        """
        Return a copy of the document for the instance with the given URI at the given stage
        (Stage.IN_PROGRESS or Stage.RELEASED), or None if it does not exist at that stage.

        Documents are cached whether or not the user has full access to them, since what
        is returned to the user is decided afterwards.
        """
        if use_cache:
            cached = self.cache.get(self._cache_aliases.get(uri, uri), {}).get(stage)
            if cached is not None and cached is not _NOT_RELEASED:
                logger.debug("Retrieving instance {} ({}) from cache".format(uri, stage))
                return deepcopy(cached)

        error_context = f"_instance_at_stage(stage={stage} uri={uri})"
        # Normal KG URIs start with https://kg.ebrains.eu/api/instances/ with a UUID
        # but for openMINDS controlled terms we may have the openMINDS URI
        # of the form https://openminds.om-i.org/instances/ageCategory/juvenile
        # We use different query methods for these different cases.
        kg_namespace = self._kg_client.instances._kg_config.id_namespace
        if uri.startswith(kg_namespace):
            response = self._kg_client.instances.get_by_id(
                stage=stage,
                instance_id=self.uuid_from_uri(uri),
                extended_response_configuration=default_response_configuration,
            )
            response = self._check_response(response, error_context=error_context, ignore_not_found=True)
            if response.error:
                assert response.error.code == 404  # all other errors should have been trapped by the check
                data = None
            else:
                data = response.data
        elif uri.startswith(OPENMINDS_INSTANCE_NAMESPACE):
            payload = [uri]
            response = self._kg_client.instances.get_by_identifiers(
                stage=stage,
                payload=payload,
                extended_response_configuration=default_response_configuration,
            )
            # todo: handle errors
            data = expand_bare_uuids(response.data[payload[0]].data, kg_namespace)
        else:
            raise Exception(f"This client cannot retrieve instances from {uri}")

        if data:
            self._cache_document(data, stage, uri)
        return data

    def _cache_document(self, data: JsonLdDocument, stage: str, uri: str) -> str:
        """
        Cache the document of an instance under its KG URI, recording any openMINDS URIs
        (`uri`, and those in its "http://schema.org/identifier") as aliases. Returns the KG URI.
        """
        kg_uri = data.get("@id", uri)
        for identifier in as_list(data.get("http://schema.org/identifier", [])) + [uri]:
            if isinstance(identifier, str) and identifier.startswith(OPENMINDS_INSTANCE_NAMESPACE):
                self._cache_aliases[identifier] = kg_uri
        self.cache.setdefault(kg_uri, {})[stage] = deepcopy(data)
        return kg_uri

    @retry_on_connection_error
    @translate_network_errors
    def _kg_uris_for_openminds_uris(self, uris: Iterable[str]) -> Dict[str, str]:
        """
        Map openMINDS URIs of library instances (e.g. "https://openminds.om-i.org/instances/unitOfMeasurement/byte")
        to the URIs of the corresponding KG instances (e.g. "https://kg.ebrains.eu/api/instances/<uuid>").

        Any other URIs, and openMINDS URIs with no instance in the KG, are left out of the result.
        URIs already seen by this client are not looked up again; the others are looked up
        together, in a single request for released instances, then (for any not found) in one
        for instances in progress.
        """
        found = {}
        missing = []
        for uri in set(uris):
            if uri in self._cache_aliases:
                found[uri] = self._cache_aliases[uri]
            elif uri.startswith(OPENMINDS_INSTANCE_NAMESPACE) and uri not in self._unknown_openminds_uris:
                missing.append(uri)
        kg_namespace = self._kg_client.instances._kg_config.id_namespace
        for stage in (Stage.RELEASED, Stage.IN_PROGRESS):
            if not missing:
                break
            response = self._kg_client.instances.get_by_identifiers(
                stage=stage, payload=missing, extended_response_configuration=default_response_configuration
            )
            self._check_response(response, error_context=f"_kg_uris_for_openminds_uris(stage={stage})")
            for uri, result in (response.data or {}).items():
                if result.data:
                    data = expand_bare_uuids(result.data, kg_namespace)
                    found[uri] = self._cache_document(data, stage, uri)
            missing = [uri for uri in missing if uri not in found]
        # don't ask again for URIs the KG doesn't know
        self._unknown_openminds_uris.update(missing)
        return found

    @translate_network_errors
    def create_new_instance(
        self, data: JsonLdDocument, space: str, instance_id: Optional[str] = None
    ) -> JsonLdDocument:
        """
        Create a new KG instance using the data provided.

        Args:
            data (dict): a JSON-LD document that should be added to the KG as a new instance.
            space (str): the space in which the instance should be stored.
            instance_id (UUID, optional): a UUID that should be used as the basis for the
                instance's persistent identifier. If not specified, the KG will generate an ID.
        """
        if "'@id': None" in str(data):
            raise ValueError("payload contains undefined ids")
        if instance_id:
            UUID(instance_id)
        if instance_id:
            response = self._kg_client.instances.create_new_with_id(
                space=space,
                payload=data,
                instance_id=instance_id,
                extended_response_configuration=default_response_configuration,
            )
        else:
            response = self._kg_client.instances.create_new(
                space=space,
                payload=data,
                extended_response_configuration=default_response_configuration,
            )
        error_context = f"create_new_instance(data={data}, space={space}, instance_id={instance_id})"
        return self._check_response(response, error_context=error_context).data

    @translate_network_errors
    def update_instance(self, instance_id: str, data: JsonLdDocument) -> JsonLdDocument:
        """
        Update an existing KG instance using the data provided.

        Args:
            instance_id (UUID): the instance's persistent identifier.
            data (dict): a JSON-LD document that modifies some or all of the data of the existing instance.
        """
        UUID(instance_id)
        response = self._kg_client.instances.contribute_to_partial_replacement(
            instance_id=instance_id,
            payload=data,
            extended_response_configuration=default_response_configuration,
        )
        error_context = f"update_instance(data={data}, instance_id={instance_id})"
        response_data = self._check_response(response, error_context=error_context).data
        # The cached document for this URI is now stale. Drop it so the next
        # fetch goes to the KG. We deliberately do not refresh the cache from
        # the response, because depending on the server's `returnPayload`
        # default the response may be a minimal document (e.g. just `@id`)
        # rather than the full updated instance.
        self.cache.pop(self.uri_from_uuid(instance_id), None)
        return response_data

    @translate_network_errors
    def replace_instance(self, instance_id: str, data: JsonLdDocument) -> JsonLdDocument:
        """
        Replace an existing KG instance using the data provided.

        Args:
            instance_id (UUID): the instance's persistent identifier.
            data (dict): a JSON-LD document that will replace the existing instance.
        """
        UUID(instance_id)
        response = self._kg_client.instances.contribute_to_full_replacement(
            instance_id=instance_id,
            payload=data,
            extended_response_configuration=default_response_configuration,
        )
        error_context = f"replace_instance(data={data}, instance_id={instance_id})"
        response_data = self._check_response(response, error_context=error_context).data
        # See update_instance for rationale: invalidate, don't refresh.
        self.cache.pop(self.uri_from_uuid(instance_id), None)
        return response_data

    @translate_network_errors
    def delete_instance(self, instance_id: str, ignore_not_found: bool = True, ignore_errors: bool = True):
        """
        Delete a KG instance.
        """
        if isinstance(instance_id, UUID):
            instance_id = str(instance_id)
        else:
            UUID(instance_id)
        response = self._kg_client.instances.delete(instance_id)
        # response is None if no errors
        if response:  # error
            if not ignore_errors:
                raise Exception(response.message)
        else:
            self._forget_instance(self.uri_from_uuid(instance_id))
        return response

    def _forget_instance(self, uri: str):
        """Remove a deleted instance from the document cache and the existence cache."""
        self.cache.pop(uri, None)
        for cached_ids in self._existence_cache.values():
            for key in [key for key, cached_id in cached_ids.items() if cached_id == uri]:
                del cached_ids[key]

    def uri_from_uuid(self, uuid: str) -> str:
        """Return an instance's URI given its UUID."""
        namespace = self._kg_client.instances._kg_config.id_namespace
        return f"{namespace}{uuid}"

    def uuid_from_uri(self, uri: str) -> UUID:
        """Return an instance's UUID given its URI."""
        namespace = self._kg_client.instances._kg_config.id_namespace
        assert uri.startswith(namespace)
        return UUID(uri[len(namespace) :])

    @translate_network_errors
    def store_query(self, query_label: str, query_definition: Dict[str, Any], space: str):
        """
        Store a query definition in the KG.

        Args:
            query_label (str): a label that can be used to identify and retrieve the query definition.
            query_definition (dict): a JSON-LD document defining a KG query.
            space (str): the space in which the query definition should be stored.
        """
        existing_query = self.retrieve_query(query_label)
        if existing_query:
            query_id = self.uuid_from_uri(existing_query["@id"])
        else:
            query_id = uuid4()

        try:
            response = self._check_response(
                self._kg_client.queries.save_query(
                    query_id=query_id, payload=query_definition, space=space or "myspace"
                )
            )
        except AuthorizationError:
            response = self._check_response(
                self._kg_client.queries.save_query(query_id=query_id, payload=query_definition, space="myspace")
            )

        query_definition["@id"] = self.uri_from_uuid(query_id)
        # the cached definition, if any, is now stale
        self._query_cache.pop(query_label, None)

    @retry_on_connection_error
    @translate_network_errors
    def retrieve_query(self, query_label: str) -> Dict[str, Any]:
        """
        Retrieve a stored query definition from the KG.

        Args:
            query_label (str): the label of the query definition to be retrieved.
        """
        if query_label not in self._query_cache:
            response = self._check_response(self._kg_client.queries.list_per_root_type(search=query_label))
            if response.total == 0:
                return None
            elif response.total > 1:
                # check for exact match to query_label
                found_match = False
                kgvq = "https://core.kg.ebrains.eu/vocab/query"
                for result in response.data:
                    if result[f"{kgvq}/meta"][f"{kgvq}/name"] == query_label:
                        query_definition = result
                        found_match = True
                        break
                if not found_match:
                    return None
            else:
                query_definition = response.data[0]
            self._query_cache[query_label] = query_definition
        return self._query_cache[query_label]

    @retry_on_connection_error
    @translate_network_errors
    def user_info(self) -> User:
        """
        Returns information about the current user.

        This information is that associated with the authorization token used.

        Returns:
            User: a `kg_core.response.User`, with attributes `name`, `given_name`,
            `family_name`, `alternate_name` (the EBRAINS username), `email` and `identifiers`.
            The result is cached for the lifetime of the client.
        """
        if self._user_info is None:
            response = self._kg_client.users.my_info()
            if response.data:
                self._user_info = response.data
            elif response.error.code == 401:
                raise AuthenticationError()
            elif response.error.code == 403:
                raise AuthorizationError()
            elif response.error.code >= 500:
                raise KGServerError(f"Error: {response.error} user_info()")
            else:
                raise Exception(response.error)
        return self._user_info

    @retry_on_connection_error
    @translate_network_errors
    def spaces(
        self, permissions: Optional[Iterable[str] | bool] = None, names_only: bool = False
    ) -> Union[List[str], List[SpaceInformation]]:
        """
        Return a list of the Knowledge Graph spaces the user can access.

        Args:
            permissions (Optional[Iterable[str] | bool]): Return only spaces for which the user has at least one of
                the given permissions: "CREATE", "READ", "DELETE", "RELEASE", "INVITE_FOR_REVIEW",
                "INVITE_FOR_SUGGESTION", "SUGGEST", "UNRELEASE", "READ_RELEASED", "RELEASE_STATUS" or "WRITE"
                (see `AVAILABLE_PERMISSIONS`). If True, return all spaces, with the user's permissions
                for each one in `SpaceInformation.permissions`.
            names_only (bool): Whether to return detailed information about each space (default) or only the space names.

        Returns:
            Union[List[str], List[SpaceInformation]]: either a list of SpaceInformation objects (default) or a list of names.

        Raises:
            ValueError: If an invalid permission string is included in permissions.

        """
        if permissions and isinstance(permissions, Iterable):
            for permission in permissions:
                if permission.upper() not in AVAILABLE_PERMISSIONS:
                    raise ValueError(f"Invalid permission '{permission}'")
        response = self._check_response(
            self._kg_client.spaces.list(permissions=bool(permissions), pagination=Pagination(start=0, size=50))
        )
        accessible_spaces = list(response.items())  # makes additional requests if multiple pages of results
        if permissions and isinstance(permissions, Iterable):
            filtered_spaces = []
            for space in accessible_spaces:
                for permission in permissions:
                    if permission.upper() in space.permissions:
                        if names_only:
                            filtered_spaces.append(space.name)
                        else:
                            filtered_spaces.append(space)
            return filtered_spaces
        else:
            if names_only:
                return [space.name for space in accessible_spaces]
            else:
                return accessible_spaces

    @property
    def _private_space(self) -> str:
        # temporary workaround
        return f"private-{self.user_info().identifiers[0]}"

    @translate_network_errors
    def configure_space(self, space_name: Optional[str] = None, types: Optional[List[KGObject]] = None) -> str:
        """
        Creates and configures a Knowledge Graph (KG) space with the specified name and types.

        Args:
            space_name (str, required (optional only if you run inside a collab)): The name of the KG space to create and configure.
                If not provided, the method will try to obtain the collab ID from the environment
                variables and use it to generate a default space name in the format "collab-collab_id".
                If you are not launching this from inside an EBRAINS collab, you should provide a space name.
            types (list of Type, required): An array containing the Type classes that should be included
                in this space.

        Returns:
            str: The name of the configured KG space.

        Example usage:
            types = [Dataset, DatasetVersion, Software, SoftwareVersion]
            space_name = "collab-MyCollab"
            kg_client = KGClient()
            kg_client.configure_space(space_name, types)
        """
        if space_name is None:
            collab_id = os.environ.get("LAB_COLLAB_ID")
            if collab_id is None:
                raise ValueError(
                    "If you are not launching this from inside an EBRAINS collab, you should provide a space name with the following format: collab-collab_id."
                )
            else:
                space_name = f"collab-{collab_id}"
        result = self._kg_admin_client.create_space_definition(space=space_name)
        if result:  # error
            err_msg = f"Unable to configure KG space for space '{space_name}': {result}"
            if not space_name.startswith("collab-"):
                err_msg += (
                    f". If you are trying to configure a collab space, ensure the space name starts with 'collab-'"
                )
            raise Exception(err_msg)
        for cls in types:
            target_type = cls.type_
            result = self._kg_admin_client.assign_type_to_space(space=space_name, target_type=target_type)
            if result:  # error
                raise Exception(f"Unable to assign {cls.__name__} to space {space_name}: {result}")
        return space_name

    @translate_network_errors
    def move_to_space(self, uri: str, destination_space: str):
        """
        Move a KG instance from one space to another.

        This is not recursive, i.e. child instances much be moved individually.
        """
        # todo: add recursion
        response = self._kg_client.instances.move(instance_id=self.uuid_from_uri(uri), space=destination_space)
        if response.error:
            raise Exception(response.error)
        self.cache.pop(uri, None)  # the cached documents give the old space

    @retry_on_connection_error
    @translate_network_errors
    def space_info(
        self,
        space_name: str,
        release_status: str = "released",
        scope: Optional[str] = None,
    ):
        """
        Return information about the types and number of instances in a space.

        The return format is a dictionary whose keys are classes and the values are the
        number of instances of each class in the given spaces.

        A space may contain types that have no fairgraph class, such as the KG's own
        internal types. These are not an error: they appear in the result keyed by their
        type IRI (a string) rather than by a class.
        """
        release_status = handle_scope_keyword(scope, release_status)
        result = self._kg_client.types.list(space=space_name, stage=STAGE_MAP[release_status])
        if result.error:
            if result.error.code >= 500:
                raise KGServerError(f"Error: {result.error} space_info(space_name={space_name})")
            raise Exception(result.error)
        response = {}
        for item in result.data:
            type_iri = item.identifier
            try:
                cls = lookup_type(type_iri, self.openminds_version)
            except ValueError:
                cls = type_iri
            response[cls] = item.occurrences
        return response

    def clean_space(self, space_name):
        """
        Delete all instances from a given space, after asking for confirmation.

        Released instances are not deleted: the KG refuses to delete them, as a safeguard.
        To delete them, unrelease them first.
        """
        space_info = self.space_info(space_name, release_status="in progress")
        if sum(space_info.values()) > 0:
            print(f"The space '{space_name}' contains the following instances:\n")
            for cls, count in space_info.items():
                if count > 0:
                    label = cls if isinstance(cls, str) else cls.__name__
                    print(label, count)
            n_released = sum(self.space_info(space_name, release_status="released").values())
            if n_released > 0:
                if n_released == 1:
                    print(
                        "\nOne of these instances is released, and will not be deleted. To delete it, unrelease it first."
                    )
                else:
                    print(
                        f"\n{n_released} of these instances are released, and will not be deleted. "
                        "To delete them, unrelease them first."
                    )
            response = input("\nAre you sure you want to delete them? ")
            if response not in ("y", "Y", "yes", "YES"):
                return
            not_deleted = []
            for cls, count in space_info.items():
                if isinstance(cls, str):
                    target_type = cls
                elif hasattr(cls, "list"):  # exclude embedded metadata instances
                    target_type = cls.type_
                else:
                    continue
                if count > 0:
                    label = cls if isinstance(cls, str) else cls.__name__
                    print(f"Deleting {label} instances", end=" ")
                    response = self.list(target_type, release_status="in progress", space=space_name, size=count)
                    assert response.total <= count
                    for instance in response.data:
                        assert instance["https://core.kg.ebrains.eu/vocab/meta/space"] == space_name
                        uuid = self.uuid_from_uri(instance["@id"])
                        error = self.delete_instance(uuid, ignore_not_found=False)
                        if error:
                            print("x", end="")
                            not_deleted.append((label, uuid, error))
                        else:
                            print(".", end="")
                    print()
            if not_deleted:
                print(f"\nNot deleted ({len(not_deleted)}):")
                for label, uuid, error in not_deleted:
                    print(f"  {label} {uuid}: {getattr(error, 'message', None) or error}")
        else:
            print(f"The space '{space_name}' is already clean")

    def move_all_to_space(self, source_space: str, destination_space: str):
        """
        Move all the KG instances in one space to another.
        """
        assert source_space != destination_space
        space_info = self.space_info(source_space, release_status="in progress")
        if sum(space_info.values()) > 0:
            print(f"The space '{source_space}' contains the following instances:\n")
            for cls, count in space_info.items():
                if count > 0:
                    label = cls if isinstance(cls, str) else cls.__name__
                    print(label, count)
            response = input(f"\nAre you sure you want to move them to space '{destination_space}'? ")
            if response not in ("y", "Y", "yes", "YES"):
                return
            for cls, count in space_info.items():
                if count > 0:
                    if isinstance(cls, str):
                        label = cls
                        print(f"Moving {label} instances", end="")
                        response = self.list(cls, release_status="in progress", space=source_space, size=count)
                        for instance in response.data:
                            print(".", end="")
                            self.move_to_space(self.uuid_from_uri(instance["@id"]), destination_space)
                        print()
                    elif hasattr(cls, "list"):  # exclude embedded metadata instances
                        print(f"Moving {cls.__name__} instances", end="")
                        instances = cls.list(self, release_status="in progress", space=source_space)
                        assert len(instances) <= count
                        for instance in instances:
                            assert instance.space == source_space
                            print(".", end="")
                            self.move_to_space(instance.id, destination_space)
                        print()
        else:
            print(f"The space '{source_space}' is empty, nothing to move.")

    @retry_on_connection_error
    @translate_network_errors
    def release_status(self, uri: str, with_children: bool = False) -> str:
        """
        Release status of a KG instance identified by its URI.

        Args:
            uri (URI): persistent identifier of the instance.
            with_children (bool): whether to give the status of the children of the instance
                                  rather than of the instance itself.

        Returns:
            "RELEASED", "UNRELEASED", or "HAS_CHANGED" (released, but modified since).
        """
        if with_children:
            release_tree_scope = ReleaseTreeScope.CHILDREN_ONLY
        else:
            release_tree_scope = ReleaseTreeScope.TOP_INSTANCE_ONLY
        response = self._kg_client.instances.get_release_status(
            instance_id=self.uuid_from_uri(uri), release_tree_scope=release_tree_scope
        )
        if response.data in ("RELEASED", "UNRELEASED", "HAS_CHANGED"):
            return getattr(response.data, "value", response.data)
        elif response.error and response.error.code >= 500:
            raise KGServerError(f"Error: {response.error} release_status(uri={uri})")
        else:
            raise AuthorizationError("You are not able to access the release status")

    def is_released(self, uri: str, with_children: bool = False) -> bool:
        """
        Whether a KG instance identified by its URI has been released.

        Args:
            uri (URI): persistent identifier of the instance.
            with_children (bool): whether to check if all the children of the instance
                                  have also been released.

        Returns:
            True if the instance and (optionally) all its children have been released,
            even if they have been modified since. Otherwise False.
            Use :meth:`release_status` to tell whether there are unreleased changes.
        """
        return self.release_status(uri, with_children=with_children) in ("RELEASED", "HAS_CHANGED")

    @translate_network_errors
    def release(self, uri: str):
        """Release the instance with the given uri"""
        response = self._kg_client.instances.release(self.uuid_from_uri(uri))
        if response:
            raise Exception(f"Can't release instance with id {uri}. Error message: {response}")
        self.cache.pop(uri, None)  # the released document has changed

    @translate_network_errors
    def unrelease(self, uri: str):
        """Unrelease the instance with the given uri"""
        response = self._kg_client.instances.unrelease(self.uuid_from_uri(uri))
        if response:
            raise Exception(f"Can't unrelease instance with id {uri}. Error message: {response}")
        self.cache.pop(uri, None)  # there is no longer a released document
