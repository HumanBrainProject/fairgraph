from datetime import date, datetime, time

import pytest

from openminds import IRI
from openminds.base import LinkedNodeEmbedding
from openminds.properties import Property

import fairgraph.openminds.core as omcore
import fairgraph.openminds.ephys as omephys
from fairgraph.utility import normalize_data
from fairgraph.utility.conversion import convert_property_value

from test.utils import mock_client  # noqa: F401 (fixture)


@pytest.mark.parametrize(
    "value", ["https://example.org/data.nwb", "not an IRI", "file:///home/ada/data.nwb", "https://example.org/a b"]
)
def test_string_for_iri_property_is_converted(value):
    file_ = omcore.File(iri=value, name="data.nwb")
    assert file_.iri == IRI(value)


def test_iri_given_directly_is_unchanged():
    iri = IRI("https://example.org/data.nwb")
    file_ = omcore.File(iri=iri, name="data.nwb")
    assert file_.iri is iri


def test_items_in_a_list_are_converted():
    prop = Property("links", types=(IRI,), path="https://openminds.om-i.org/props/links", multiple=True)
    iri = IRI("https://example.org/b")
    assert convert_property_value(prop, ["https://example.org/a", iri]) == [IRI("https://example.org/a"), iri]
    assert convert_property_value(prop, ("https://example.org/a",)) == (IRI("https://example.org/a"),)


def test_strings_for_text_properties_are_unchanged():
    file_ = omcore.File(iri="https://example.org/data.nwb", name="2024-01-01")
    assert file_.name == "2024-01-01"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2024-01-01", date(2024, 1, 1)),
        # not in the form a date is serialized as, so converting it would change what is stored
        ("2024-1-1", "2024-1-1"),
        ("20240101", "20240101"),
        ("2024-01-01T00:00:00", "2024-01-01T00:00:00"),
        ("not a date", "not a date"),
    ],
)
def test_string_for_date_property(value, expected):
    dsv = omcore.DatasetVersion(release_date=value)
    assert dsv.release_date == expected
    assert type(dsv.release_date) is type(expected)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2024-01-01T12:30:00", datetime(2024, 1, 1, 12, 30)),
        ("2024-01-01T12:30:00+01:00", datetime.fromisoformat("2024-01-01T12:30:00+01:00")),
        ("12:30:00", time(12, 30)),
        # not in the form the value is serialized as
        ("2024-01-01T12:30:00Z", "2024-01-01T12:30:00Z"),
        ("2024-01-01T12:30", "2024-01-01T12:30"),
        ("12:30", "12:30"),
        ("2024-01-01", "2024-01-01"),
    ],
)
def test_string_for_datetime_or_time_property(value, expected):
    activity = omephys.RecordingActivity(lookup_label="example", end_time=value)
    assert activity.end_time == expected
    assert type(activity.end_time) is type(expected)


def test_assignment_after_creation_is_converted():
    dsv = omcore.DatasetVersion()
    dsv.release_date = "2024-01-01"
    dsv.homepage = "https://example.org"
    assert dsv.release_date == date(2024, 1, 1)
    assert dsv.homepage == IRI("https://example.org")


def test_conversion_does_not_change_jsonld():
    from_strings = omcore.DatasetVersion(release_date="2024-01-01", homepage="https://example.org")
    typed = omcore.DatasetVersion(release_date=date(2024, 1, 1), homepage=IRI("https://example.org"))
    assert from_strings.to_jsonld() == typed.to_jsonld()
    assert from_strings.to_jsonld()["releaseDate"] == "2024-01-01"
    assert from_strings.to_jsonld()["homepage"] == "https://example.org"


def test_string_equal_to_stored_value_is_not_a_modification():
    dsv = omcore.DatasetVersion(
        id="https://kg.ebrains.eu/api/instances/12345678-90ab-cdef-0123-4567890abcde",
        release_date=date(2024, 1, 1),
        homepage=IRI("https://example.org"),
    )
    dsv.remote_data = normalize_data(
        dsv.to_jsonld(include_empty_properties=True, embed_linked_nodes=LinkedNodeEmbedding.NEVER), dsv.context
    )
    dsv.release_date = "2024-01-01"
    dsv.homepage = "https://example.org"
    assert dsv.modified_data() == {}


WEB_RESOURCE_ID = "https://kg.ebrains.eu/api/instances/3e0e8a5c-3f7e-4b55-9a57-0c3b7f7a1e01"


def test_exists_normalized_with_string_iri(mock_client):  # noqa: F811
    mock_client.instances[WEB_RESOURCE_ID] = {
        "@id": WEB_RESOURCE_ID,
        "@type": ["https://openminds.om-i.org/types/WebResource"],
        "https://core.kg.ebrains.eu/vocab/meta/space": "common",
        "https://openminds.om-i.org/props/IRI": "https://example.org/Data",
    }
    resource = omcore.WebResource(iri="https://example.org/data")
    assert resource.exists(mock_client, existence_match="normalized")
    assert resource.id == WEB_RESOURCE_ID
    # the stored value replaces the local one, which differs only in case
    assert resource.iri == IRI("https://example.org/Data")
