from contextlib import contextmanager
from datetime import date
import logging

import pytest

import fairgraph.openminds.core as omcore
import fairgraph.openminds.ephys as omephys
from fairgraph.collection import Collection
from fairgraph.errors import ValidationError
from fairgraph.kgproxy import KGProxy
from fairgraph.node import REPORTED_CHECKS

from test.utils import mock_client  # noqa: F401 (fixture)

PERSON_ID = "https://kg.ebrains.eu/api/instances/00000000-0000-4000-8000-000000000001"
PERSON_UUID = PERSON_ID.split("/")[-1]


@contextmanager
def error_handling_set_to(value, *classes):
    """Set the error handling for the given classes, restoring it afterwards."""
    originals = [cls.error_handling for cls in classes]
    for cls in classes:
        cls.set_error_handling(value)
    try:
        yield
    finally:
        for cls, original in zip(classes, originals):
            cls.set_error_handling(original)


@pytest.fixture
def error_handling(request):
    """Set the error handling for RecordingActivity, restoring it afterwards."""
    with error_handling_set_to(request.param, omephys.RecordingActivity):
        yield request.param


def _activity_with_uuid_string():
    # the case in issue #190: the person's id given instead of the person
    return omephys.RecordingActivity(lookup_label="example", performed_by=PERSON_UUID)


@pytest.mark.parametrize("error_handling", ["log", "none"], indirect=True)
def test_validate_type_refuses_string_in_link_property(mock_client, error_handling):  # noqa: F811
    activity = _activity_with_uuid_string()
    with pytest.raises(
        ValidationError,
        match=r"performed_by: Expected SoftwareAgent, Person, value contains str '00000000-.*not its id",
    ):
        activity.save(mock_client, space="myspace", validate=("type",))
    assert len(mock_client.instances) == 0


PLANNED_DEFAULT_MESSAGE = r"performed_by: Expected .* validate=\('type', 'value'\)"


def test_default_logs_failures_of_planned_checks_and_saves(mock_client, caplog):  # noqa: F811
    activity = _activity_with_uuid_string()
    with error_handling_set_to("log", omephys.RecordingActivity), caplog.at_level(logging.WARNING, "fairgraph"):
        activity.save(mock_client, space="myspace")
    assert any("future release" in record.message for record in caplog.records)
    assert len(mock_client.instances) == 1


def test_default_warns_of_failures_of_planned_checks(mock_client):  # noqa: F811
    activity = _activity_with_uuid_string()
    with error_handling_set_to("warning", omephys.RecordingActivity):
        with pytest.warns(UserWarning, match=PLANNED_DEFAULT_MESSAGE):
            activity.save(mock_client, space="myspace")
    assert len(mock_client.instances) == 1


def test_default_raises_for_failures_of_planned_checks_if_error_handling_is_error(mock_client):  # noqa: F811
    activity = _activity_with_uuid_string()  # created before the error handling is set
    with error_handling_set_to("error", omephys.RecordingActivity):
        with pytest.raises(ValueError, match=PLANNED_DEFAULT_MESSAGE):
            activity.save(mock_client, space="myspace")
    assert len(mock_client.instances) == 0


def test_default_reports_nothing_if_error_handling_is_none(mock_client, caplog):  # noqa: F811
    activity = _activity_with_uuid_string()
    with error_handling_set_to("none", omephys.RecordingActivity), caplog.at_level(logging.WARNING, "fairgraph"):
        activity.save(mock_client, space="myspace")
    assert not any("future release" in record.message for record in caplog.records)
    assert len(mock_client.instances) == 1


def test_default_reports_invalid_iri(mock_client):  # noqa: F811
    file_ = omcore.File(iri="https://example.org/my data.nwb", name="my data.nwb")
    with error_handling_set_to("warning", omcore.File):
        with pytest.warns(UserWarning, match=r"iri: Invalid IRI - replace spaces with '%20'"):
            file_.save(mock_client, space="myspace")
    assert len(mock_client.instances) == 1


def test_planned_checks_not_given_in_validate_are_still_reported(mock_client):  # noqa: F811
    file_ = omcore.File(iri="https://example.org/my data.nwb", name="my data.nwb")
    with error_handling_set_to("warning", omcore.File):
        with pytest.warns(UserWarning, match=r"iri: Invalid IRI"):
            file_.save(mock_client, space="myspace", validate=("type",))
    assert len(mock_client.instances) == 1


def test_default_does_not_report_conforming_object(mock_client):  # noqa: F811
    activity = omephys.RecordingActivity(lookup_label="example", performed_by=KGProxy(omcore.Person, PERSON_ID))
    with error_handling_set_to("error", omephys.RecordingActivity):
        activity.save(mock_client, space="myspace", recursive=False)
    (instance,) = mock_client.instances.values()
    assert instance["https://openminds.om-i.org/props/performedBy"] == [{"@id": PERSON_ID}]


def test_failure_in_embedded_node_is_reported_with_its_path():
    person = omcore.Person(
        given_name="Ada", family_name="Lovelace", affiliations=[omcore.Affiliation(member_of="some organization")]
    )
    (failure,) = person._validation_failures(("type",))
    assert (
        failure == "affiliations.member_of: Expected Consortium, Organization, value contains str 'some organization'"
    )


def test_failure_in_linked_object_does_not_block_saving_parent(mock_client):  # noqa: F811
    # the person, which is saved separately, has a link to an affiliation's organization given as a string
    person = omcore.Person(
        given_name="Ada", family_name="Lovelace", affiliations=[omcore.Affiliation(member_of="some organization")]
    )
    activity = omephys.RecordingActivity(lookup_label="example", performed_by=person)
    assert activity._validation_failures(("type",)) == []
    assert person._validation_failures(("type",)) != []


def test_recursive_save_checks_linked_objects_when_they_are_saved(mock_client):  # noqa: F811
    person = omcore.Person(
        given_name="Ada", family_name="Lovelace", affiliations=[omcore.Affiliation(member_of="some organization")]
    )
    activity = omephys.RecordingActivity(lookup_label="example", performed_by=person)
    with pytest.raises(ValidationError, match=r"Cannot save Person\(.*\): affiliations\.member_of"):
        activity.save(mock_client, space="myspace", validate=("type",))
    assert len(mock_client.instances) == 0


def test_validate_required():
    person = omcore.Person(family_name="Lovelace")
    assert person._validation_failures(("required",)) == ["given_name is required, but was not provided"]
    assert person._validation_failures(("type",)) == []


def test_validate_value_of_iri():
    file_ = omcore.File(iri="not an IRI", name="data.nwb")
    assert file_._validation_failures(("value",)) == ["iri: Invalid IRI"]
    assert file_._validation_failures(("type",)) == []


def test_validate_multiplicity():
    dsv = omcore.DatasetVersion(release_date=[date(2024, 1, 1), date(2024, 1, 2)])
    assert dsv._validation_failures(("multiplicity",)) == [
        "release_date does not accept multiple values, but contains 2"
    ]


def test_strings_converted_on_assignment_pass_the_default_checks():
    file_ = omcore.File(iri="https://example.org/data.nwb", name="data.nwb")
    dsv = omcore.DatasetVersion(release_date="2024-01-01", homepage="https://example.org")
    assert file_._validation_failures(REPORTED_CHECKS) == []
    assert dsv._validation_failures(REPORTED_CHECKS) == []


@pytest.mark.parametrize(
    "validate,exception",
    [("type", TypeError), (("typo",), ValueError), (["type", "colour"], ValueError)],
)
def test_invalid_validate_argument(mock_client, validate, exception):  # noqa: F811
    activity = omephys.RecordingActivity(lookup_label="example")
    with pytest.raises(exception):
        activity.save(mock_client, space="myspace", validate=validate)
    assert len(mock_client.instances) == 0


def test_validate_accepts_a_list(mock_client):  # noqa: F811
    activity = _activity_with_uuid_string()
    with pytest.raises(ValidationError):
        activity.save(mock_client, space="myspace", validate=["type"])


def test_collection_upload_checks_every_node_before_saving_any(mock_client, tmp_path):  # noqa: F811
    good = omephys.RecordingActivity(lookup_label="good", performed_by=KGProxy(omcore.Person, PERSON_ID))
    bad = _activity_with_uuid_string()
    collection = Collection(good, bad)
    with pytest.raises(ValidationError, match="performed_by"):
        collection.upload(
            mock_client,
            default_space="myspace",
            upload_log_path=str(tmp_path / "upload_log.txt"),
            validate=("type",),
        )
    assert len(mock_client.instances) == 0


def test_collection_upload_reports_failures_of_planned_checks(mock_client, tmp_path):  # noqa: F811
    collection = Collection(_activity_with_uuid_string())
    with error_handling_set_to("warning", omephys.RecordingActivity):
        with pytest.warns(UserWarning, match=PLANNED_DEFAULT_MESSAGE):
            collection.upload(mock_client, default_space="myspace", upload_log_path=str(tmp_path / "upload_log.txt"))
    assert len(mock_client.instances) == 1
