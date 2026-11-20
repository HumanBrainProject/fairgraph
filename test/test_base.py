# encoding: utf-8
"""
Tests of fairgraph.base module.
"""

from copy import deepcopy
from datetime import date, datetime
from numbers import Real
from openminds.base import LinkedMetadata, EmbeddedMetadata as OMEmbeddedMetadata, LinkedNodeEmbedding

from openminds.properties import Property
from fairgraph.embedded import KGEmbedded
from fairgraph.kgobject import KGObject
from fairgraph.kgproxy import KGProxy
from fairgraph.caching import generate_cache_key
from fairgraph.errors import CannotBuildExistenceQuery
from fairgraph.base import ErrorHandling
from fairgraph.utility import ActivityLog
from fairgraph.queries import Contains, Equals
from .utils import MockKGResponse, mock_client

import pytest


class MockEmbeddedObject(KGEmbedded, OMEmbeddedMetadata):
    type_ = "https://openminds.ebrains.eu/mock/MockEmbeddedObject"
    schema_version = "latest"
    preferred_import_path = "test.test_base.MockEmbeddedObject"
    context = {
        "schema": "http://schema.org/",
        "kg": "https://kg.ebrains.eu/api/instances/",
        "vocab": "https://openminds.ebrains.eu/vocab/",
        "mock": "https://openminds.ebrains.eu/mock/",
    }
    properties = [
        Property(
            "a_string",
            str,
            "https://openminds.ebrains.eu/vocab/aString",
            multiple=False,
            required=False,
        ),
        Property(
            "a_date",
            date,
            "https://openminds.ebrains.eu/vocab/aDate",
            multiple=False,
            required=False,
        ),
        Property(
            "a_number",
            Real,
            "https://openminds.ebrains.eu/vocab/aNumber",
            multiple=False,
            required=True,
        ),
    ]
    reverse_properties = []
    existence_query_properties = ("a_number",)


class MockKGObject2(KGObject, LinkedMetadata):
    default_space = "mock"
    type_ = "https://openminds.ebrains.eu/mock/MockKGObject2"
    schema_version = "latest"
    preferred_import_path = "test.test_base.MockKGObject2"
    context = {
        "schema": "http://schema.org/",
        "kg": "https://kg.ebrains.eu/api/instances/",
        "vocab": "https://openminds.ebrains.eu/vocab/",
        "mock": "https://openminds.ebrains.eu/mock/",
    }
    properties = [Property("a", int, "https://openminds.ebrains.eu/vocab/A", multiple=False, required=True)]
    reverse_properties = []


class MockKGObject(KGObject, LinkedMetadata):
    default_space = "mock"
    type_ = "https://openminds.ebrains.eu/mock/MockKGObject"
    schema_version = "latest"
    preferred_import_path = "test.test_base.MockKGObject"
    context = {
        "schema": "http://schema.org/",
        "kg": "https://kg.ebrains.eu/api/instances/",
        "vocab": "https://openminds.ebrains.eu/vocab/",
        "mock": "https://openminds.ebrains.eu/mock/",
    }
    properties = [
        Property(
            "a_required_string",
            str,
            "https://openminds.ebrains.eu/vocab/aRequiredString",
            multiple=False,
            required=True,
        ),
        Property(
            "a_required_list_of_strings",
            str,
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings",
            multiple=True,
            required=True,
        ),
        Property(
            "an_optional_string",
            str,
            "https://openminds.ebrains.eu/vocab/anOptionalString",
            multiple=False,
            required=False,
        ),
        Property(
            "an_optional_list_of_strings",
            str,
            "https://openminds.ebrains.eu/vocab/anOptionalListOfStrings",
            multiple=True,
            required=False,
        ),
        Property(
            "a_required_datetime",
            datetime,
            "https://openminds.ebrains.eu/vocab/aRequiredDateTime",
            multiple=False,
            required=True,
        ),
        Property(
            "a_required_list_of_datetimes",
            datetime,
            "https://openminds.ebrains.eu/vocab/aRequiredListOfDateTimes",
            multiple=True,
            required=True,
        ),
        Property(
            "an_optional_datetime",
            datetime,
            "https://openminds.ebrains.eu/vocab/anOptionalDateTime",
            multiple=False,
            required=False,
        ),
        Property(
            "an_optional_list_of_datetimes",
            datetime,
            "https://openminds.ebrains.eu/vocab/anOptionalListOfDateTimes",
            multiple=True,
            required=False,
        ),
        Property(
            "a_required_linked_object",
            ["test.test_base.MockKGObject", MockKGObject2],
            "https://openminds.ebrains.eu/vocab/aRequiredLinkedObject",
            multiple=False,
            required=True,
        ),
        Property(
            "a_required_list_of_linked_objects",
            ["test.test_base.MockKGObject", MockKGObject2],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfLinkedObjects",
            multiple=True,
            required=True,
        ),
        Property(
            "an_optional_linked_object",
            MockKGObject2,
            "https://openminds.ebrains.eu/vocab/anOptionalLinkedObject",
            multiple=False,
            required=False,
        ),
        Property(
            "an_optional_list_of_linked_objects",
            ["test.test_base.MockKGObject", MockKGObject2],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfLinkedObjects",
            multiple=True,
            required=False,
        ),
        Property(
            "a_required_embedded_object",
            MockEmbeddedObject,
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject",
            multiple=False,
            required=True,
        ),
        Property(
            "a_required_list_of_embedded_objects",
            MockEmbeddedObject,
            "https://openminds.ebrains.eu/vocab/aRequiredListOfEmbeddedObjects",
            multiple=True,
            required=True,
        ),
        Property(
            "an_optional_embedded_object",
            MockEmbeddedObject,
            "https://openminds.ebrains.eu/vocab/anOptionalEmbeddedObject",
            multiple=False,
            required=False,
        ),
        Property(
            "an_optional_list_of_embedded_objects",
            MockEmbeddedObject,
            "https://openminds.ebrains.eu/vocab/anOptionalListOfEmbeddedObjects",
            multiple=True,
            required=False,
        ),
    ]
    reverse_properties = []
    existence_query_properties = (
        "a_required_string",
        "a_required_datetime",
        "a_required_linked_object",
        "a_required_embedded_object",
    )


ID_NAMESPACE = "https://kg.ebrains.eu/api/instances/"


class TestKGObject(object):
    object_counter = 0

    def _construct_embedded_object_required_properties(self, n):
        return MockEmbeddedObject(a_number=n)

    def _construct_object_required_properties(self):
        data = {
            "https://openminds.ebrains.eu/vocab/aRequiredDateTime": "1789-07-14T00:00:00",
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": -1.0,
            },
            "https://openminds.ebrains.eu/vocab/aRequiredLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002",
            },
            "https://openminds.ebrains.eu/vocab/aRequiredListOfDateTimes": [
                "1900-01-01T00:00:00",
                "2000-01-01T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 100.0,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 200.0,
                },
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": ["banana", "pear"],
            "https://openminds.ebrains.eu/vocab/aRequiredString": "apple",
        }
        return MockKGObject(
            id=f"{ID_NAMESPACE}00000000-0000-0000-0000-000000000002",
            data=data,
            a_required_string="apple",
            a_required_list_of_strings=["banana", "pear"],
            a_required_datetime=datetime(1789, 7, 14),
            a_required_list_of_datetimes=[datetime(1900, 1, 1), datetime(2000, 1, 1)],
            a_required_linked_object=MockKGObject2(
                a=1234,
                id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234",
            ),
            a_required_list_of_linked_objects=[
                MockKGObject2(
                    a=2345,
                    id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000002345",
                ),
                MockKGObject2(
                    a=3456,
                    id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000003456",
                ),
            ],
            a_required_embedded_object=self._construct_embedded_object_required_properties(41),
            a_required_list_of_embedded_objects=[
                self._construct_embedded_object_required_properties(42),
                self._construct_embedded_object_required_properties(43),
            ],
        )

    def _construct_object_all_properties(self):
        data = {
            "https://openminds.ebrains.eu/vocab/aRequiredDateTime": "1789-07-14T00:00:00",
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": -1.0,
            },
            "https://openminds.ebrains.eu/vocab/aRequiredLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002",
            },
            "https://openminds.ebrains.eu/vocab/aRequiredListOfDateTimes": [
                "1900-01-01T00:00:00",
                "2000-01-01T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 100.0,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 200.0,
                },
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": ["banana", "pear"],
            "https://openminds.ebrains.eu/vocab/aRequiredString": "apple",
            "https://openminds.ebrains.eu/vocab/anOptionalDateTime": "1605-11-05T00:00:00",
            "https://openminds.ebrains.eu/vocab/anOptionalEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": 17.0,
            },
            "https://openminds.ebrains.eu/vocab/anOptionalLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000123"
            },
            "https://openminds.ebrains.eu/vocab/anOptionalListOfDateTimes": [
                "1899-12-31T00:00:00",
                "1999-12-31T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 18.0,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 19.0,
                },
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfStrings": ["plum, peach, apricot"],
            "https://openminds.ebrains.eu/vocab/anOptionalString": "melon",
        }
        return MockKGObject(
            id=f"{ID_NAMESPACE}00000000-0000-0000-0000-000000000001",
            data=data,
            a_required_string="apple",
            a_required_list_of_strings=["banana", "pear"],
            an_optional_string="melon",
            an_optional_list_of_strings=[
                "plum, peach, apricot"
            ],  # note that this is a single string containing commas
            a_required_datetime=datetime(1789, 7, 14),
            a_required_list_of_datetimes=[datetime(1900, 1, 1), datetime(2000, 1, 1)],
            an_optional_datetime=datetime(1605, 11, 5),
            an_optional_list_of_datetimes=[datetime(1899, 12, 31), datetime(1999, 12, 31)],
            a_required_linked_object=self._construct_object_required_properties(),
            a_required_list_of_linked_objects=[
                self._construct_object_required_properties(),
                self._construct_object_required_properties(),
            ],
            an_optional_linked_object=MockKGObject2(
                a=123,
                id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000123",
            ),
            an_optional_list_of_linked_objects=[
                MockKGObject2(
                    a=1234,
                    id="https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234",
                ),
                self._construct_object_required_properties(),
            ],
            a_required_embedded_object=self._construct_embedded_object_required_properties(-1),
            a_required_list_of_embedded_objects=[
                self._construct_embedded_object_required_properties(100),
                self._construct_embedded_object_required_properties(200),
            ],
            an_optional_embedded_object=self._construct_embedded_object_required_properties(17),
            an_optional_list_of_embedded_objects=[
                self._construct_embedded_object_required_properties(18),
                self._construct_embedded_object_required_properties(19),
            ],
        )

    def test_construct_object_all_properties(self):
        obj = self._construct_object_all_properties()
        assert obj.a_required_string == "apple"
        assert obj.an_optional_datetime == datetime(1605, 11, 5)
        assert isinstance(obj.a_required_linked_object, MockKGObject)
        assert obj.a_required_linked_object.a_required_linked_object.a == 1234
        assert obj.an_optional_list_of_embedded_objects[1].a_number == 19.0

    def test_setattr_skips_validation_when_error_handling_is_none(self, monkeypatch):
        obj = self._construct_object_all_properties()
        prop = obj._property_lookup["an_optional_string"]
        calls = []
        monkeypatch.setattr(prop, "validate", lambda value: calls.append(value) or {})
        obj.an_optional_string = "lime"
        assert calls == ["lime"]
        monkeypatch.setattr(MockKGObject, "error_handling", ErrorHandling.none)
        obj.an_optional_string = "coconut"
        assert calls == ["lime"]
        assert obj.an_optional_string == "coconut"

    def test_uuid(self):
        obj = self._construct_object_required_properties()
        # this should probably be a UUID object but it"s not at present
        assert obj.uuid == "00000000-0000-0000-0000-000000000002"

    def test_build_existence_query(self):
        obj = self._construct_object_all_properties()
        expected = {
            "a_required_datetime": "1789-07-14T00:00:00",
            "a_required_embedded_object__a_number": -1.0,
            "a_required_linked_object": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002",
            "a_required_string": "apple",
        }
        assert obj._build_existence_query() == expected

    def test_build_existence_query_with_missing_properties(self):
        obj = self._construct_object_all_properties()
        prop_name = MockKGObject.existence_query_properties[0]
        obj.id = None
        prop = obj._property_lookup[prop_name]
        orig_error_handling = obj.__class__.error_handling
        obj.__class__.error_handling = ErrorHandling.none
        setattr(obj, prop_name, None)  # remove a required property

        with pytest.raises(CannotBuildExistenceQuery) as exc_info:
            obj._build_existence_query()
        assert exc_info.value.args[0] == f"Required value for '{prop_name}' is missing"
        obj.__class__.error_handling = orig_error_handling

    def _construct_new_object_with_proxy_link(self):
        """
        Return a new object (no id) whose linked object in the existence query is an
        unresolved KGProxy, together with the equivalent object holding the resolved node.
        """
        resolved_obj = self._construct_object_all_properties()
        resolved_obj.id = None
        proxy_obj = self._construct_object_all_properties()
        proxy_obj.id = None
        proxy_obj.a_required_linked_object = KGProxy(MockKGObject, resolved_obj.a_required_linked_object.id)
        return proxy_obj, resolved_obj

    def test_build_existence_query__with_proxy(self):
        """A link given as a KGProxy should give the same existence query as the resolved node."""
        proxy_obj, resolved_obj = self._construct_new_object_with_proxy_link()
        query = proxy_obj._build_existence_query()
        assert query["a_required_linked_object"] == (
            "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"
        )
        assert query == resolved_obj._build_existence_query()

    def test_exists__with_proxy_in_existence_query(self, mock_client, mocker):
        proxy_obj, resolved_obj = self._construct_new_object_with_proxy_link()
        query = mocker.patch.object(mock_client, "query", return_value=MockKGResponse([]))

        assert not proxy_obj.exists(mock_client)

        query.assert_called_once()
        expected_query = MockKGObject.generate_minimal_query(
            client=mock_client, filters=resolved_obj._build_existence_query()
        )
        assert query.call_args.kwargs["query"] == expected_query

    def test_save__with_proxy_in_existence_query(self, mock_client, mocker):
        proxy_obj, resolved_obj = self._construct_new_object_with_proxy_link()
        mocker.patch.object(mock_client, "query", return_value=MockKGResponse([]))
        log = ActivityLog()

        proxy_obj.save(mock_client, space="mock", recursive=False, activity_log=log)

        assert [entry.type for entry in log.entries] == ["create"]
        assert len(mock_client.instances) == 1
        # the existence cache is keyed on the id of the linked object, as it is for a resolved node
        cache_key = generate_cache_key(resolved_obj._build_existence_query())
        assert mock_client._existence_cache[MockKGObject] == {cache_key: proxy_obj.id}

    @pytest.fixture()
    def list_existence_query(self, monkeypatch):
        monkeypatch.setattr(
            MockKGObject,
            "existence_query_properties",
            (
                "a_required_list_of_strings",
                "a_required_list_of_datetimes",
                "a_required_list_of_linked_objects",
                "a_required_list_of_embedded_objects",
            ),
        )

    def test_build_existence_query__with_lists(self, list_existence_query):
        obj = self._construct_object_all_properties()
        linked_id = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"
        query = obj._build_existence_query()
        assert query == {
            "a_required_list_of_strings": ["banana", "pear"],
            "a_required_list_of_datetimes": ["1900-01-01T00:00:00", "2000-01-01T00:00:00"],
            "a_required_list_of_linked_objects": [linked_id, linked_id],
            # each embedded object is kept as a separate dict, so that it is matched as a whole
            "a_required_list_of_embedded_objects": [{"a_number": 100.0}, {"a_number": 200.0}],
        }
        assert all(isinstance(item, Equals) for item in query["a_required_list_of_strings"])

    def test_build_existence_query__with_lists__contains(self, list_existence_query):
        obj = self._construct_object_all_properties()
        query = obj._build_existence_query("contains")
        assert query["a_required_list_of_strings"] == ["banana", "pear"]
        assert all(isinstance(item, Contains) for item in query["a_required_list_of_strings"])

    def test_build_existence_query__with_empty_list(self, list_existence_query):
        obj = self._construct_object_all_properties()
        orig_error_handling = obj.__class__.error_handling
        obj.__class__.error_handling = ErrorHandling.none
        obj.a_required_list_of_strings = []
        try:
            with pytest.raises(CannotBuildExistenceQuery) as exc_info:
                obj._build_existence_query()
        finally:
            obj.__class__.error_handling = orig_error_handling
        assert exc_info.value.args[0] == "Required value for 'a_required_list_of_strings' is missing"

    def test_build_existence_query__with_linked_object_without_existence_query(
        self, list_existence_query, monkeypatch
    ):
        monkeypatch.setattr(MockKGObject2, "existence_query_properties", None)
        obj = self._construct_object_all_properties()
        obj.a_required_list_of_linked_objects = [MockKGObject2(a=1)]
        with pytest.raises(CannotBuildExistenceQuery, match="MockKGObject2 has no existence query"):
            obj._build_existence_query()

    def test_exists_and_save__with_lists_in_existence_query(self, list_existence_query, mock_client, mocker):
        obj = self._construct_object_all_properties()
        obj.id = None
        query = mocker.patch.object(mock_client, "query", return_value=MockKGResponse([]))

        assert not obj.exists(mock_client)

        # previously, no query was made, since the existence query could not be built
        query.assert_called_once()
        expected_query = MockKGObject.generate_minimal_query(client=mock_client, filters=obj._build_existence_query())
        assert query.call_args.kwargs["query"] == expected_query

        obj.save(mock_client, space="mock", recursive=False)  # also checks existence
        n_queries = query.call_count
        new_obj = self._construct_object_all_properties()
        new_obj.id = None
        assert new_obj.exists(mock_client)  # found in the save cache, without a further query
        assert new_obj.id == obj.id
        assert query.call_count == n_queries

    def test_build_data_all_properties(self):
        obj = self._construct_object_all_properties()
        expected = {
            "@context": {
                "@vocab": "https://openminds.ebrains.eu/vocab/",
            },
            "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000001",
            "@type": "https://openminds.ebrains.eu/mock/MockKGObject",
            "https://openminds.ebrains.eu/vocab/aRequiredDateTime": "1789-07-14T00:00:00",
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": -1,
            },
            "https://openminds.ebrains.eu/vocab/aRequiredLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002",
            },
            "https://openminds.ebrains.eu/vocab/aRequiredListOfDateTimes": [
                "1900-01-01T00:00:00",
                "2000-01-01T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 100,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 200,
                },
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": ["banana", "pear"],
            "https://openminds.ebrains.eu/vocab/aRequiredString": "apple",
            "https://openminds.ebrains.eu/vocab/anOptionalDateTime": "1605-11-05T00:00:00",
            "https://openminds.ebrains.eu/vocab/anOptionalEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": 17,
            },
            "https://openminds.ebrains.eu/vocab/anOptionalLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000123"
            },
            "https://openminds.ebrains.eu/vocab/anOptionalListOfDateTimes": [
                "1899-12-31T00:00:00",
                "1999-12-31T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 18,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 19,
                },
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002"},
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfStrings": ["plum, peach, apricot"],
            "https://openminds.ebrains.eu/vocab/anOptionalString": "melon",
        }
        assert obj.to_jsonld(include_empty_properties=False, embed_linked_nodes=LinkedNodeEmbedding.NEVER) == expected

    def test_modified_data(self):
        obj = self._construct_object_all_properties()
        expected = {}
        assert obj.modified_data() == expected

        obj.a_required_string = "pomme"
        obj.an_optional_list_of_embedded_objects = [
            self._construct_embedded_object_required_properties(-18),
            self._construct_embedded_object_required_properties(19),
        ]
        obj.an_optional_list_of_linked_objects = None
        expected = {
            "https://openminds.ebrains.eu/vocab/aRequiredString": "pomme",
            "https://openminds.ebrains.eu/vocab/anOptionalListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aDate": None,
                    "https://openminds.ebrains.eu/vocab/aNumber": -18,
                    "https://openminds.ebrains.eu/vocab/aString": None,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aDate": None,
                    "https://openminds.ebrains.eu/vocab/aNumber": 19,
                    "https://openminds.ebrains.eu/vocab/aString": None,
                },
            ],
            "https://openminds.ebrains.eu/vocab/anOptionalListOfLinkedObjects": None,
        }
        assert obj.modified_data() == expected

    def test_update(self):
        obj = self._construct_object_required_properties()
        assert obj.an_optional_datetime == None
        new_data = {
            "@id": obj.id,
            "@type": obj.type_,
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": ["kumquat", "bilberry"],
            "https://openminds.ebrains.eu/vocab/anOptionalDateTime": "1789-07-14T00:00:00",
        }
        obj._update_empty_properties(new_data)
        assert obj.a_required_list_of_strings == [
            "banana",
            "pear",
        ]  # unchanged because already set
        assert obj.an_optional_datetime == datetime(1789, 7, 14)

    def test_exists__it_does_exist(self):
        orig_object = self._construct_object_required_properties()

        class MockClient:
            def instance_from_full_uri(self, id, use_cache=True, release_status="in progress", require_full_data=True):
                data = orig_object.to_jsonld(
                    include_empty_properties=False, embed_linked_nodes=LinkedNodeEmbedding.NEVER
                )
                data["https://core.kg.ebrains.eu/vocab/meta/space"] = "collab-foobar"
                data["@id"] = orig_object.id
                data["@type"] = orig_object.type_
                return data

        MockKGObject.set_error_handling("none")  # stop the constructor from complaining
        new_obj = MockKGObject(
            id=orig_object.id,
            a_required_list_of_strings=["coconut"],
            an_optional_string="lime",
            a_required_embedded_object=MockEmbeddedObject(a_number=41, a_string="forty one"),
        )
        MockKGObject.set_error_handling("error")
        assert new_obj.a_required_list_of_strings == ["coconut"]
        assert new_obj.remote_data == {}
        assert new_obj.a_required_embedded_object.a_string == "forty one"

        assert (
            new_obj.exists(MockClient()) and new_obj.space == "collab-foobar"
        )  # has the side-effect of setting .remote_data

        # check that all the metadata for the existing instance have been retrieved
        expected = {
            "@id": orig_object.id,
            "@type": MockKGObject.type_,
            "https://core.kg.ebrains.eu/vocab/meta/space": "collab-foobar",
            "https://openminds.ebrains.eu/vocab/aRequiredDateTime": "1789-07-14T00:00:00",
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                "https://openminds.ebrains.eu/vocab/aNumber": 41,
            },
            "https://openminds.ebrains.eu/vocab/aRequiredLinkedObject": {
                "@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"
            },
            "https://openminds.ebrains.eu/vocab/aRequiredListOfDateTimes": [
                "1900-01-01T00:00:00",
                "2000-01-01T00:00:00",
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfEmbeddedObjects": [
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 42,
                },
                {
                    "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                    "https://openminds.ebrains.eu/vocab/aNumber": 43,
                },
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfLinkedObjects": [
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000002345"},
                {"@id": "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000003456"},
            ],
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": [
                "banana",
                "pear",
            ],  # still the same value, represents what is thought to be in the KG
            "https://openminds.ebrains.eu/vocab/aRequiredString": "apple",
        }
        assert new_obj.remote_data == expected
        assert new_obj.a_required_list_of_strings == ["coconut"]
        assert new_obj.an_optional_string == "lime"
        assert new_obj.a_required_datetime == datetime(1789, 7, 14)

        expected = {
            "https://openminds.ebrains.eu/vocab/aRequiredListOfStrings": ["coconut"],
            "https://openminds.ebrains.eu/vocab/anOptionalString": "lime",
            "https://openminds.ebrains.eu/vocab/aRequiredEmbeddedObject": {
                "@type": "https://openminds.ebrains.eu/mock/MockEmbeddedObject",
                # modified embedded metadata needs to include _all_ properties,
                # not just those that have changed
                "https://openminds.ebrains.eu/vocab/aNumber": 41,
                "https://openminds.ebrains.eu/vocab/aString": "forty one",
                "https://openminds.ebrains.eu/vocab/aDate": None,
            },
        }
        assert new_obj.modified_data() == expected

    def _kg_record(self, obj):
        """
        The JSON-LD document the KG would return for `obj`, including a property
        that is set in the KG but that user code never provides.
        """
        record = deepcopy(obj.remote_data)
        record["@id"] = obj.id
        record["@type"] = [MockKGObject.type_]  # the KG returns a list of types
        record["https://openminds.ebrains.eu/vocab/anOptionalString"] = "lime"
        return record

    def _construct_object_as_found_in_kg(self):
        """An object in the state it would be in after exists() found it in the KG."""
        obj = self._construct_object_required_properties()
        obj._update_empty_properties(self._kg_record(obj))
        assert obj.an_optional_string == "lime"
        return obj

    def _construct_object_not_yet_in_kg(self):
        """
        A freshly built object, as user code would construct it, knowing nothing
        about what the KG already holds.
        """
        obj = self._construct_object_required_properties()
        obj.id = None
        obj._raw_remote_data = None
        obj.remote_data = {}
        return obj

    def _register_in_save_cache(self, client, obj):
        """Mimic the caching that exists() and save() perform for an object in the KG."""
        client._existence_cache[MockKGObject][generate_cache_key(obj._build_existence_query())] = obj.id
        client.instances[obj.id] = self._kg_record(obj)

    def test_exists__found_via_save_cache(self, mock_client):
        """
        An object found through the save cache - i.e. an equivalent object was
        already looked up or saved earlier in the same run - must have its empty
        properties filled in from the cached object, just as when it is found by
        querying the KG. Otherwise a property that exists in the KG but was not
        provided locally looks like a deliberate deletion to modified_data().
        """
        orig_object = self._construct_object_as_found_in_kg()
        self._register_in_save_cache(mock_client, orig_object)

        new_obj = self._construct_object_not_yet_in_kg()
        assert new_obj.an_optional_string is None

        assert new_obj.exists(mock_client)
        assert new_obj.id == orig_object.id
        assert new_obj.an_optional_string == "lime"  # filled in from the instance in the KG
        assert new_obj.modified_data() == {}  # so nothing would be nulled by a save
        # both objects hold the same record of what the KG contains, in separate
        # top-level dicts, so neither can rewrite the other's record. Nested values
        # are shared by reference, which is safe because remote_data is only ever
        # written a key at a time or replaced wholesale, never mutated in place.
        assert new_obj.remote_data == orig_object.remote_data
        assert new_obj.remote_data is not orig_object.remote_data

    def test_exists__found_via_save_cache_keeps_local_values(self, mock_client):
        """
        Being recognized through the save cache tells an object which KG instance
        it is, not what its properties should be. Values provided locally are the
        changes the caller wants to make, so they must survive, and must still be
        seen as modified relative to what the KG holds.
        """
        orig_object = self._construct_object_as_found_in_kg()
        self._register_in_save_cache(mock_client, orig_object)

        new_obj = self._construct_object_not_yet_in_kg()
        new_obj.an_optional_string = "kiwi"  # differs from the value in the KG

        assert new_obj.exists(mock_client)
        assert new_obj.id == orig_object.id
        assert new_obj.an_optional_string == "kiwi"  # not overwritten with "lime"
        assert new_obj.modified_data() == {"https://openminds.ebrains.eu/vocab/anOptionalString": "kiwi"}
        assert orig_object.an_optional_string == "lime"  # and the original object is untouched

    def test_save__found_via_save_cache_does_not_null_properties(self, mock_client):
        """
        Saving a freshly-built object that is found through the save cache must
        not set the properties it doesn't know about to null in the KG.
        """
        orig_object = self._construct_object_as_found_in_kg()
        self._register_in_save_cache(mock_client, orig_object)

        new_obj = self._construct_object_not_yet_in_kg()
        log = ActivityLog()
        new_obj.save(mock_client, space="mock", recursive=False, activity_log=log)

        assert mock_client.updates == []
        assert [entry.type for entry in log.entries] == ["no-op"]
        assert new_obj.an_optional_string == "lime"

        # ...but a genuine local change must still be sent
        new_obj.an_optional_string = "kiwi"
        log = ActivityLog()
        new_obj.save(mock_client, space="mock", recursive=False, activity_log=log)

        assert [entry.type for entry in log.entries] == ["update"]
        assert len(mock_client.updates) == 1
        instance_id, payload = mock_client.updates[0]
        assert instance_id == new_obj.uuid
        assert payload == {"https://openminds.ebrains.eu/vocab/anOptionalString": "kiwi"}

    def test_save__no_cache_entry_without_existence_query(self, mock_client):
        """
        Objects for which no existence query can be built are allowed to be duplicated,
        so creating one must not add an entry to the save cache.
        """
        ids = []
        for i in range(2):
            obj = MockKGObject2(a=1)
            log = ActivityLog()
            obj.save(mock_client, space="mock", recursive=False, activity_log=log)
            assert [entry.type for entry in log.entries] == ["create"]
            ids.append(obj.id)

        assert ids[0] != ids[1]
        assert len(mock_client._existence_cache[MockKGObject2]) == 0

    def test_exists_insufficient_query_properties(self):
        """If an object is missing required metadata, exists should return False"""
        for prop_name in MockKGObject.existence_query_properties:
            obj = self._construct_object_required_properties()
            obj.id = None
            prop = obj._property_lookup[prop_name]
            orig_error_handling = obj.__class__.error_handling
            obj.__class__.error_handling = ErrorHandling.none
            setattr(obj, prop_name, None)  # remove a required property
            exists = obj.exists(client=None)
            assert not exists
            obj.__class__.error_handling = orig_error_handling

    def test_exists__it_does_not_exist(self):
        pass

    def test_repr(self):
        orig_object = self._construct_object_required_properties()
        assert repr(orig_object) == (
            "MockKGObject(a_required_string='apple', a_required_list_of_strings=['banana', 'pear'], "
            "a_required_datetime=datetime.datetime(1789, 7, 14, 0, 0), "
            "a_required_list_of_datetimes=[datetime.datetime(1900, 1, 1, 0, 0), "
            "datetime.datetime(2000, 1, 1, 0, 0)], a_required_linked_object=MockKGObject2(a=1234, "
            "space=None, id=https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234), "
            "a_required_list_of_linked_objects=[MockKGObject2(a=2345, space=None, "
            "id=https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000002345), "
            "MockKGObject2(a=3456, space=None, id=https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000003456)], "
            "a_required_embedded_object=MockEmbeddedObject(a_number=41), "
            "a_required_list_of_embedded_objects=[MockEmbeddedObject(a_number=42), "
            "MockEmbeddedObject(a_number=43)], space=None, "
            "id=https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000002)"
        )


def test_generate_cache_key():
    with pytest.raises(TypeError):
        generate_cache_key(None)


def test_generate_cache_key__with_lists():
    # the key depends on which property holds a list, but not on the order of its items
    assert generate_cache_key({"a": ["x", "y"], "b": "z"}) != generate_cache_key({"a": "z", "b": ["x", "y"]})
    assert generate_cache_key({"a": ["x", "y"]}) == generate_cache_key({"a": ["y", "x"]})
    assert generate_cache_key({"a": [{"b": "x"}, {"b": "y"}]}) == generate_cache_key({"a": [{"b": "y"}, {"b": "x"}]})
    assert generate_cache_key({"a": [{"b": "x"}]}) != generate_cache_key({"a": [{"b": "y"}]})


class TestKGProxy:
    def test_initialization_with_class(self):
        uri = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"
        proxy = KGProxy(MockKGObject, uri)
        assert proxy.classes[0] is MockKGObject
        assert proxy.id == uri

    def test_initialization_with_string(self):
        uri = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"
        proxy = KGProxy("test.test_base.MockKGObject", uri)
        assert proxy.classes[0] is MockKGObject
        assert proxy.id == uri

    def test_properties(self):
        uri = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"
        proxy = KGProxy(MockKGObject, uri)
        assert proxy.type == ["https://openminds.ebrains.eu/mock/MockKGObject"]
        assert proxy.classes == [MockKGObject]
        assert proxy.uuid == "00000000-0000-0000-0000-000000001234"

    def test_repr(self):
        uri = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000001234"
        proxy = KGProxy(MockKGObject, uri)
        assert repr(proxy) == 'KGProxy([MockKGObject], id="00000000-0000-0000-0000-000000001234")'


class TestFromId:
    """KGObject.from_id() on the base class, where the type is not known up front."""

    nonexistent = "https://kg.ebrains.eu/api/instances/11111111-2222-3333-4444-555555555555"
    existing = "http://example.org/00000000-0000-0000-0000-000000000000"

    def test_returns_none_for_nonexistent_id(self, mock_client, mocker):
        # Regression test for #115. instance_from_full_uri() returns None for an instance
        # that does not exist or is not accessible. The typed path (from_uri) handles that
        # and returns None, as from_id's docstring promises, but the untyped path indexed
        # into the result regardless and raised
        # "TypeError: 'NoneType' object is not subscriptable".
        mocker.patch.object(mock_client, "instance_from_full_uri", return_value=None)

        assert KGObject.from_id(self.nonexistent, mock_client, release_status="any") is None

    def test_still_resolves_an_existing_id(self, mock_client):
        # Companion to the above: the None guard must not swallow the success path.
        # The mock client returns a Model instance for this URI, so from_id should look
        # the type up in the registry and build the corresponding class.
        obj = KGObject.from_id(self.existing, mock_client, release_status="any")

        assert obj is not None
        assert obj.__class__.__name__ == "Model"


class TestRelease:
    """Releasing a node must also release changes made since it was last released."""

    uri = "https://kg.ebrains.eu/api/instances/00000000-0000-0000-0000-000000000001"

    @pytest.mark.parametrize(
        "status,expect_release", [("UNRELEASED", True), ("HAS_CHANGED", True), ("RELEASED", False)]
    )
    def test_release(self, status, expect_release, mock_client, mocker):
        mocker.patch.object(mock_client, "release_status", return_value=status, create=True)
        release = mocker.patch.object(mock_client, "release", create=True)
        KGProxy(MockKGObject, self.uri).release(mock_client)
        assert release.called == expect_release

    def test_release_with_children(self, mock_client, mocker):
        statuses = {"parent": "RELEASED", "child1": "HAS_CHANGED", "child2": "RELEASED"}
        children = [KGProxy(MockKGObject, f"{self.uri[:-1]}{i}") for i in (2, 3)]
        ids = {self.uri: "parent", children[0].id: "child1", children[1].id: "child2"}
        mocker.patch.object(
            mock_client, "release_status", side_effect=lambda uri: statuses[ids[uri]], create=True
        )
        release = mocker.patch.object(mock_client, "release", create=True)
        parent = KGProxy(MockKGObject, self.uri)
        mocker.patch.object(KGProxy, "children", return_value=children)
        parent.release(mock_client, with_children=True)
        assert [c.args[0] for c in release.call_args_list] == [children[0].id]

    def test_is_released_includes_has_changed(self, mocker):
        from fairgraph.client import KGClient

        client = mocker.Mock(spec=KGClient)
        for status, expected in [("RELEASED", True), ("HAS_CHANGED", True), ("UNRELEASED", False)]:
            client.release_status.return_value = status
            assert KGClient.is_released(client, self.uri) is expected
