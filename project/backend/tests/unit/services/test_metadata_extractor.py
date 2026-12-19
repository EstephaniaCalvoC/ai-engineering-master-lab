"""Tests of the metadata extractor and the merge rule (S5-009-B). No network."""

import asyncio

import pytest

from app.prompts.loader import render_metadata_prompt
from app.services.llm import LLMInvalidResponse, LLMUnavailable
from app.services.metadata_extractor import extract_metadata
from app.services.sessions import ProjectMetadata
from tests.helpers.llm import FakeAdapter

KNOWN = ProjectMetadata(
    project_name="Clinic portal",
    assumed_team_size=3,
    mentioned_technologies=["React"],
    agreed_scope="Booking only",
)


def test_merge_overwrites_with_new_values_and_keeps_old_ones():
    new = ProjectMetadata(assumed_team_size=5, agreed_scope="Booking and payments")

    merged = KNOWN.merge(new)

    assert merged.assumed_team_size == 5
    assert merged.agreed_scope == "Booking and payments"
    assert merged.project_name == "Clinic portal"


def test_merge_with_empty_values_changes_nothing():
    assert KNOWN.merge(ProjectMetadata(project_name="  ")) == KNOWN


def test_merge_unites_technologies_without_duplicates_ignoring_case():
    new = ProjectMetadata(mentioned_technologies=["react", "Node.js", " "])

    merged = KNOWN.merge(new)

    assert merged.mentioned_technologies == ["React", "Node.js"]


def test_extract_returns_the_merged_metadata_and_records_the_call():
    adapter = FakeAdapter(ProjectMetadata(mentioned_technologies=["Node.js"]))
    calls: list = []

    result = asyncio.run(extract_metadata(adapter, KNOWN, "We will use Node.js", calls))

    assert result.mentioned_technologies == ["React", "Node.js"]
    assert result.project_name == "Clinic portal"
    assert len(calls) == 1
    assert adapter.calls[0][2] is ProjectMetadata


def test_extract_prompt_carries_known_metadata_and_the_message():
    adapter = FakeAdapter(ProjectMetadata())

    asyncio.run(extract_metadata(adapter, KNOWN, "We will use Node.js", []))

    system, user, _ = adapter.calls[0]
    assert "project_name: Clinic portal" in user
    assert "<user_message>\nWe will use Node.js\n</user_message>" in user
    assert "We will use Node.js" not in system


@pytest.mark.parametrize("error", [LLMUnavailable("down"), LLMInvalidResponse("bad")])
def test_extract_fails_open_keeping_the_old_metadata(error):
    adapter = FakeAdapter(error=error)
    calls: list = []

    result = asyncio.run(extract_metadata(adapter, KNOWN, "anything", calls))

    assert result == KNOWN
    assert len(calls) == 1


def test_prompt_with_empty_known_metadata_has_an_empty_block():
    _, user = render_metadata_prompt(ProjectMetadata(), "Hello")

    assert user.startswith("<known_metadata>\n</known_metadata>")
