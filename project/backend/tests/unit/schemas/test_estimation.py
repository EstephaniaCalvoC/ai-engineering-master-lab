import json
import re
from typing import get_args

import pytest
from pydantic import ValidationError

from app.prompts.loader import (
    ACTIVE_PROMPT_VERSION,
    PROMPTS_DIR,
    render_estimation_prompt,
)
from app.schemas.estimation import (
    Contingency,
    DetailLevel,
    DurationRange,
    EstimationOutputData,
    EstimationRequest,
    EstimationResponse,
    OutputFormat,
    Phase,
    ProjectType,
    Role,
    Task,
    TeamMember,
)
from tests.helpers.llm import estimate_body, sample_estimate


def test_totals_add_contingency_to_task_hours():
    estimate = sample_estimate()

    assert estimate.task_hours == 120
    assert estimate.contingency_hours == 12
    assert estimate.total_hours == 132


def test_totals_are_in_serialized_output_but_not_in_llm_schema():
    dumped = sample_estimate().model_dump()
    schema = EstimationOutputData.model_json_schema()["properties"]

    for total in ("task_hours", "contingency_hours", "total_hours"):
        assert total in dumped
        # The model sees the schema, so it is not asked to compute the totals
        assert total not in schema


def test_llm_schema_asks_for_no_prices():
    schema = str(EstimationOutputData.model_json_schema()).lower()

    for word in ("price", "cost", "rate'", "currency"):
        assert word not in schema


@pytest.mark.parametrize("hours", [0, -5])
def test_task_hours_must_be_positive(hours):
    with pytest.raises(ValidationError):
        Task(name="API", role="Backend developer", hours=hours)


def test_phase_hours_is_sum_of_its_tasks():
    assert sample_estimate().phases[1].hours == 80


def test_phase_needs_at_least_one_task():
    with pytest.raises(ValidationError):
        Phase(name="Empty", tasks=[])


def test_estimate_needs_at_least_one_phase():
    with pytest.raises(ValidationError):
        EstimationOutputData(
            phases=[],
            team=sample_estimate().team,
            duration=DurationRange(min_weeks=1, max_weeks=2),
            contingency=Contingency(percent=10, reason="Risks"),
            confidence_pct=80,
            confidence_reason="Clear",
        )


def test_duration_min_must_not_exceed_max():
    with pytest.raises(ValidationError, match="min_weeks must not be greater"):
        DurationRange(min_weeks=8, max_weeks=6)


@pytest.mark.parametrize("model", [Task, TeamMember])
def test_role_must_be_in_the_list(model):
    data = {"name": "API", "hours": 1, "count": 1, "part_time": False}

    with pytest.raises(ValidationError, match="role"):
        model.model_validate({**data, "role": "Backend engineer"})


@pytest.mark.parametrize("percent", [-1, 101])
def test_contingency_percent_must_be_between_0_and_100(percent):
    with pytest.raises(ValidationError):
        Contingency(percent=percent, reason="Risks")


def team_of(*roles):
    return [{"role": role, "count": 1, "part_time": False} for role in roles]


@pytest.mark.parametrize(
    ("team", "message"),
    [
        (
            team_of("Backend developer", "Backend developer", "Product designer"),
            "only once",
        ),
        (
            team_of("Backend developer"),
            "missing from the team: Product designer",
        ),
        (
            team_of("Backend developer", "Product designer", "QA engineer"),
            "without tasks: QA engineer",
        ),
    ],
)
def test_team_must_match_the_task_roles(team, message):
    data = {**sample_estimate().model_dump(), "team": team}

    with pytest.raises(ValidationError, match=message):
        EstimationOutputData.model_validate(data)


def test_active_prompt_names_every_role():
    request = EstimationRequest(**estimate_body())
    system, _ = render_estimation_prompt(request, ACTIVE_PROMPT_VERSION)

    assert ", ".join(get_args(Role)) in system


def test_active_prompt_examples_follow_the_output_contract():
    # The examples are JSON blocks inside the template file, so read them from there
    text = (PROMPTS_DIR / ACTIVE_PROMPT_VERSION / "examples.j2").read_text(
        encoding="utf-8"
    )
    blocks = re.findall(r"```json\n(.*?)\n```", text, re.DOTALL)
    assert len(blocks) == 3

    for block in blocks:
        estimate = EstimationOutputData.model_validate(json.loads(block))

        assert not any("contingency" in p.name.lower() for p in estimate.phases)
        # The example must obey the capacity rule the prompt gives the model
        for member in estimate.team:
            hours = sum(
                task.hours
                for phase in estimate.phases
                for task in phase.tasks
                if task.role == member.role
            )
            weekly = member.count * (20 if member.part_time else 40)
            needed = hours * (1 + estimate.contingency.percent / 100) / weekly
            assert needed <= estimate.duration.max_weeks, member.role


def test_request_and_response_enum_values_are_the_contract():
    # The frontend and the Postman collection send and read these exact strings
    assert [e.value for e in ProjectType] == [
        "mobile_app",
        "web_saas",
        "internal_tool",
        "data_pipeline",
    ]
    assert [e.value for e in DetailLevel] == ["summary", "medium", "detailed"]
    assert [e.value for e in OutputFormat] == [
        "phases_table",
        "line_items",
        "narrative",
    ]


@pytest.mark.parametrize("length", [20, 2000])
def test_description_accepts_the_length_limits(length):
    request = EstimationRequest(**estimate_body("A" * length))

    assert len(request.description) == length


@pytest.mark.parametrize("length", [0, 19, 2001])
def test_description_rejects_lengths_outside_the_limits(length):
    with pytest.raises(ValidationError):
        EstimationRequest(**estimate_body("A" * length))


def test_request_has_no_transcription_field():
    # The old contract is gone: the description replaces it (D4)
    assert set(EstimationRequest.model_fields) == {
        "description",
        "project_type",
        "detail_level",
        "output_format",
    }


def test_response_source_is_llm_or_cache():
    fields = {
        "estimation": "## Estimate\n",
        "estimation_output_data": sample_estimate(),
        "output_format": "narrative",
        "detail_level": "detailed",
        "model": "m",
        "provider": "p",
        "system_prompt_version": ACTIVE_PROMPT_VERSION,
    }

    assert EstimationResponse(source="cache", **fields).source == "cache"
    with pytest.raises(ValidationError, match="source"):
        EstimationResponse(source="fallback", **fields)


def test_phase_assumptions_default_to_an_empty_list():
    phase = Phase(
        name="Design", tasks=[Task(name="UI", role="Product designer", hours=8)]
    )

    assert phase.assumptions == []
