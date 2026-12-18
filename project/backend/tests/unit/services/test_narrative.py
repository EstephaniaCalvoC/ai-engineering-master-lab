import pytest

from app.schemas.estimation import (
    Contingency,
    DetailLevel,
    DurationRange,
    EstimationOutputData,
    EstimationRequest,
    OutputFormat,
    Phase,
    Task,
    TeamMember,
)
from app.services.narrative import render_estimation
from tests.helpers.llm import estimate_body, sample_estimate


def narrative(level: DetailLevel) -> str:
    return render_estimation(sample_estimate(), level)


@pytest.mark.parametrize("level", list(DetailLevel))
def test_every_level_has_totals_phase_hours_team_and_duration(level):
    text = narrative(level)

    assert "**132 hours**" in text
    assert "**Design** takes 40 hours." in text
    assert "**Development** takes 80 hours." in text
    assert "Product designer (1, part-time)" in text
    assert "6 to 8 weeks" in text


def test_summary_leaves_out_tasks_reason_and_assumptions():
    text = narrative(DetailLevel.SUMMARY)

    for hidden in ("Backend API", "Unknown integrations", "brand guide"):
        assert hidden not in text


def test_medium_adds_task_names_and_the_contingency_reason():
    text = narrative(DetailLevel.MEDIUM)

    assert "It covers Backend API and Authentication." in text
    assert "The contingency covers: Unknown integrations" in text
    assert "brand guide" not in text
    assert "Backend developer, 60 hours" not in text


def test_detailed_adds_roles_task_hours_and_assumptions():
    text = narrative(DetailLevel.DETAILED)

    assert "Backend API (Backend developer, 60 hours)" in text
    assert "Assumptions:\n\n- The client provides the brand guide" in text


def test_fractions_and_single_values_read_correctly():
    estimate = EstimationOutputData(
        phases=[
            Phase(name="Spike", tasks=[Task(name="Test", role="Tech lead", hours=1)])
        ],
        team=[TeamMember(role="Tech lead", count=1, part_time=False)],
        duration=DurationRange(min_weeks=1, max_weeks=1),
        contingency=Contingency(percent=50, reason="Unknowns"),
        confidence_pct=80,
        confidence_reason="Clear",
    )

    text = render_estimation(estimate, DetailLevel.SUMMARY)

    assert "**1.5 hours**: 1 hour of work in 1 phase," in text
    assert "The recommended team is Tech lead (1), " in text
    assert "duration of 1 week." in text


@pytest.mark.parametrize("output_format", list(OutputFormat))
def test_only_the_narrative_keeps_the_requested_level(output_format):
    request = EstimationRequest(
        **estimate_body(detail_level="summary", output_format=output_format)
    )

    expected = (
        DetailLevel.SUMMARY
        if output_format == OutputFormat.NARRATIVE
        else DetailLevel.DETAILED
    )
    assert request.applied_detail_level == expected
