"""Tests of the v2 estimation prompt: the <project_metadata> block. Templates only, no LLM."""

from app.prompts.loader import render_estimation_prompt
from app.schemas.estimation import DetailLevel, EstimationRequest
from app.services.sessions import ProjectMetadata
from tests.helpers.llm import estimate_body

OPEN, CLOSE = "<project_metadata>", "</project_metadata>"


def render_system(metadata: ProjectMetadata | None = None, version: str = "v2") -> str:
    request = EstimationRequest(**estimate_body("A booking portal for six clinics."))
    system, _ = render_estimation_prompt(
        request, version, DetailLevel.DETAILED, project_metadata=metadata
    )
    return system


def block(system: str) -> str:
    return system.split(OPEN)[1].split(CLOSE)[0].strip()


def test_block_lists_the_known_metadata():
    metadata = ProjectMetadata(
        project_name="Clinic portal",
        assumed_team_size=4,
        mentioned_technologies=["React", "Node.js"],
        agreed_scope="Booking and reminders",
    )

    content = block(render_system(metadata))

    assert "project_name: Clinic portal" in content
    assert "assumed_team_size: 4" in content
    assert "mentioned_technologies: React, Node.js" in content
    assert "agreed_scope: Booking and reminders" in content


def test_block_is_empty_without_metadata():
    assert block(render_system(None)) == ""
    assert block(render_system(ProjectMetadata())) == ""


def test_block_skips_unknown_fields():
    content = block(render_system(ProjectMetadata(project_name="Clinic portal")))

    assert content == "project_name: Clinic portal"


def test_v1_has_no_metadata_block():
    assert OPEN not in render_system(ProjectMetadata(project_name="X"), version="v1")
