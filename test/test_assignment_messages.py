"""Messages reporting validation failures when values are assigned (issue #174)."""

from contextlib import contextmanager
import logging

import pytest

import fairgraph.openminds.core as omcore
import fairgraph.openminds.ephys as omephys

FILE_ID = "https://kg.ebrains.eu/api/instances/00000000-0000-4000-8000-000000000002"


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


def _messages(caplog):
    return [record.getMessage() for record in caplog.records if record.name == "fairgraph"]


def test_message_gives_class_and_property(caplog):
    with caplog.at_level(logging.WARNING, "fairgraph"):
        omephys.Pipette(name="p1")
    assert _messages(caplog) == ["Pipette.device_type is required, but was not provided"]


def test_failures_of_linked_node_are_not_repeated(caplog):
    pipette = omephys.Pipette(name="p1")
    caplog.clear()
    with caplog.at_level(logging.WARNING, "fairgraph"):
        omephys.PipetteUsage(lookup_label="pu-1", device=pipette)
    assert _messages(caplog) == ["PipetteUsage.pipette_solution is required, but was not provided"]


def test_message_gives_path_to_failure_in_embedded_node(caplog):
    affiliation = omcore.Affiliation(member_of="some organization")
    caplog.clear()
    with caplog.at_level(logging.WARNING, "fairgraph"):
        omcore.Person(given_name="Ada", family_name="Lovelace", affiliations=[affiliation])
    assert _messages(caplog) == [
        "Person.affiliations.member_of: Expected Consortium, Organization, value contains str 'some organization'"
    ]


def test_message_gives_id_if_there_is_one(caplog):
    with caplog.at_level(logging.WARNING, "fairgraph"):
        omcore.File(id=FILE_ID, iri="https://example.org/my data.nwb", name="my data.nwb")
    assert f"File.iri: Invalid IRI - replace spaces with '%20' (id: {FILE_ID})" in _messages(caplog)


def test_several_failures_of_one_property_are_reported_in_one_message():
    with error_handling_set_to("error", omcore.Person):
        with pytest.raises(ValueError) as excinfo:
            omcore.Person(given_name="Ada", family_name="Lovelace", affiliations=["a", 1])
    assert str(excinfo.value) == (
        "Person.affiliations: Expected Affiliation, value contains str 'a'; "
        "Person.affiliations: Expected Affiliation, value contains int 1"
    )
