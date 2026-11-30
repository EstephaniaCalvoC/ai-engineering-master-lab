import math

import pytest

from estimate import (
    build_estimate,
    empty_phase,
    format_hours,
    phase_sections,
    team_rows,
    to_markdown,
)

DATA = {
    "phases": [
        {
            "name": "Backend",
            "tasks": [{"name": "API", "hours": 16}, {"name": "Auth", "hours": 8.5}],
        },
        {"name": "Frontend", "tasks": [{"name": "Layout", "hours": 10}]},
    ],
    "team": [{"role": "developer", "count": 2, "part_time": False}],
    "duration": {"min_weeks": 2, "max_weeks": 4},
}
TASK = {"task": "API", "hours": 16.0}
PHASE = {"name": "Backend", "rows": [TASK]}
MEMBER = {"role": "developer", "count": 1, "part_time": False}


def build(phases=(PHASE,), team=(MEMBER,), min_weeks=2, max_weeks=4):
    return build_estimate(list(phases), list(team), min_weeks, max_weeks)


def test_unedited_sections_rebuild_the_estimate_with_totals():
    estimate, errors = build_estimate(phase_sections(DATA), team_rows(DATA), 2, 4)

    assert errors == []
    assert [(p["name"], p["hours"]) for p in estimate["phases"]] == [
        ("Backend", 24.5),
        ("Frontend", 10.0),
    ]
    assert estimate["total_hours"] == 34.5
    assert estimate["team"] == DATA["team"]


def test_untouched_new_phase_and_blank_rows_are_ignored():
    blank = {"task": " ", "hours": math.nan}

    estimate, errors = build(
        phases=[{"name": "Backend", "rows": [TASK, blank]}, empty_phase()],
        team=[MEMBER, {"role": None, "count": None, "part_time": False}],
    )

    assert errors == []
    assert [p["name"] for p in estimate["phases"]] == ["Backend"]
    assert estimate["total_hours"] == 16
    assert len(estimate["team"]) == 1


def test_completed_new_phase_is_added():
    new = {**empty_phase(), "name": " Quality ", "rows": [TASK]}

    estimate, errors = build(phases=[PHASE, new])

    assert errors == []
    assert [p["name"] for p in estimate["phases"]] == ["Backend", "Quality"]
    assert estimate["total_hours"] == 32


def test_new_phases_do_not_share_rows():
    assert empty_phase()["rows"] is not empty_phase()["rows"]


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ({"name": "", "rows": [TASK]}, "Phase 2: the name is empty."),
        (
            {"name": "Quality", "rows": []},
            "Phase 2 (Quality): add a task, or delete the phase.",
        ),
    ],
)
def test_incomplete_phase_is_reported(section, message):
    _, errors = build(phases=[PHASE, section])

    assert errors == [message]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"task": None}, "task is empty"),
        ({"hours": None}, "hours must be more than 0"),
        ({"hours": 0}, "hours must be more than 0"),
        ({"hours": -1}, "hours must be more than 0"),
        ({"hours": math.inf}, "hours must be more than 0"),
    ],
)
def test_invalid_task_is_reported_once(change, message):
    _, errors = build(phases=[{"name": "Backend", "rows": [{**TASK, **change}]}])

    assert len(errors) == 1
    assert errors[0].startswith("Phase 1 (Backend), task row 1:")
    assert message in errors[0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"role": " "}, "role is empty"),
        ({"count": None}, "count must be"),
        ({"count": 0}, "count must be"),
        ({"count": 1.5}, "count must be"),
    ],
)
def test_invalid_team_member_is_reported(change, message):
    _, errors = build(team=[{**MEMBER, **change}])

    assert len(errors) == 1
    assert message in errors[0]


@pytest.mark.parametrize(("min_weeks", "max_weeks"), [(5, 4), (0, 4), (None, 4)])
def test_invalid_duration_is_reported(min_weeks, max_weeks):
    _, errors = build(min_weeks=min_weeks, max_weeks=max_weeks)

    assert len(errors) == 1
    assert errors[0].startswith("Duration:")


def test_empty_estimate_is_reported():
    _, errors = build(phases=[empty_phase()], team=[])

    assert errors == [
        "Add at least one phase with a task.",
        "Add at least one team member.",
    ]


def test_markdown_holds_the_edited_values():
    estimate, _ = build(
        phases=[{"name": "Back\nend", "rows": [{"task": "A | B", "hours": 17.5}]}],
        team=[{"role": "QA", "count": 2, "part_time": True}],
    )

    assert to_markdown(estimate) == (
        "# Proposed Estimation\n\n## Phases and Tasks\n\n"
        "### Back end\n\n| Task | Hours |\n|---|---:|\n| A \\| B | 17.5 |\n\n"
        "## Team\n\n| Role | Count | Part-time |\n|---|---:|---|\n| QA | 2 | Yes |\n\n"
        "## Time\n\n- Total hours: 17.5\n- Total weeks: 2–4\n"
    )


def test_markdown_single_duration():
    estimate, _ = build(min_weeks=3, max_weeks=3)

    assert to_markdown(estimate).endswith("- Total weeks: 3\n")


@pytest.mark.parametrize(
    ("hours", "text"), [(40.0, "40"), (0.1 + 0.2, "0.3"), (2_000_000, "2000000")]
)
def test_format_hours(hours, text):
    assert format_hours(hours) == text
