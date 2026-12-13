"""Tests of the v1 estimation prompt templates (S4-018-B). They render the templates only, with no LLM."""

import pytest

from app.prompts.loader import ACTIVE_PROMPT_VERSION, render_estimation_prompt
from app.schemas.estimation import DetailLevel, EstimationRequest, OutputFormat
from tests.helpers.llm import estimate_body

DESCRIPTION = "A booking portal for six clinics, with reminders by email and SMS."

# Each level's block in system.j2 starts with its own line, so only one can be present
LEVEL_LINES = {
    DetailLevel.SUMMARY: "Level of detail: summary.",
    DetailLevel.MEDIUM: "Level of detail: medium.",
    DetailLevel.DETAILED: "Level of detail: detailed.",
}
# Only the detailed block asks for assumptions; the other two leave the list empty
ASKS_FOR_ASSUMPTIONS = 'list in "assumptions" the facts its hours depend on'
NO_ASSUMPTIONS = 'Leave "assumptions" as an empty list in every phase.'


def make_request(**fields) -> EstimationRequest:
    return EstimationRequest(**estimate_body(DESCRIPTION, **fields))


def render(request: EstimationRequest, detail_level: DetailLevel) -> tuple[str, str]:
    return render_estimation_prompt(request, ACTIVE_PROMPT_VERSION, detail_level)


def test_description_is_inside_project_description_tags():
    _, user = render(make_request(), DetailLevel.DETAILED)

    assert f"<project_description>\n{DESCRIPTION}\n</project_description>" in user


def test_description_is_not_in_the_system_prompt():
    # The system prompt is fixed text, so user input cannot change it through the description
    system, _ = render(make_request(), DetailLevel.DETAILED)

    assert DESCRIPTION not in system


def test_user_message_names_the_project_type():
    _, user = render(make_request(project_type="mobile_app"), DetailLevel.DETAILED)

    assert "Project type: mobile_app" in user


@pytest.mark.parametrize("output_format", list(OutputFormat))
def test_rendered_prompt_is_the_same_for_every_output_format(output_format):
    # One LLM call serves all formats (D1), so the prompt must not change with the format
    expected = render(make_request(output_format="narrative"), DetailLevel.DETAILED)

    actual = render(
        make_request(output_format=output_format.value), DetailLevel.DETAILED
    )

    assert actual == expected


@pytest.mark.parametrize("word", ["output_format", "phases_table", "line_items"])
def test_system_prompt_does_not_mention_output_formats(word):
    system, _ = render(make_request(), DetailLevel.DETAILED)

    assert word not in system


def test_detailed_level_asks_for_assumptions():
    system, _ = render(make_request(), DetailLevel.DETAILED)

    assert ASKS_FOR_ASSUMPTIONS in system
    assert NO_ASSUMPTIONS not in system


@pytest.mark.parametrize("level", [DetailLevel.SUMMARY, DetailLevel.MEDIUM])
def test_lower_levels_leave_assumptions_empty(level):
    system, _ = render(make_request(), level)

    assert NO_ASSUMPTIONS in system
    assert ASKS_FOR_ASSUMPTIONS not in system


@pytest.mark.parametrize("level", list(DetailLevel))
def test_each_level_renders_only_its_own_block(level):
    system, _ = render(make_request(), level)

    assert LEVEL_LINES[level] in system
    for other, line in LEVEL_LINES.items():
        if other != level:
            assert line not in system


def test_the_three_levels_give_three_different_prompts():
    systems = {render(make_request(), level)[0] for level in DetailLevel}

    assert len(systems) == len(DetailLevel)


@pytest.mark.parametrize("output_format", list(OutputFormat))
@pytest.mark.parametrize("detail_level", list(DetailLevel))
def test_the_users_detail_level_does_not_shape_the_prompt(output_format, detail_level):
    # D11: the backend always asks for the detailed output. The user's level only shapes
    # the narrative, which is built in code from that output.
    request = make_request(
        output_format=output_format.value, detail_level=detail_level.value
    )

    assert render_estimation_prompt(request, ACTIVE_PROMPT_VERSION) == render(
        make_request(), DetailLevel.DETAILED
    )


def test_examples_are_included_in_the_system_prompt():
    system, _ = render(make_request(), DetailLevel.DETAILED)

    assert system.count("Example #") == 3


def test_no_template_syntax_is_left_in_the_rendered_prompts():
    system, user = render(make_request(), DetailLevel.DETAILED)

    for text in (system, user):
        assert "{{" not in text
        assert "{%" not in text
