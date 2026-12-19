import ast
import math
from decimal import Decimal
from pathlib import Path

import pytest

from estimate import (
    DETAIL_LEVELS,
    OUTPUT_FORMATS,
    PROJECT_TYPES,
    ROLES,
    assigned_roles,
    build_estimate,
    empty_phase,
    format_hours,
    line_item_rows,
    phase_sections,
    phases_table_rows,
    project_metadata_tags,
    quote_markdown,
    request_tags,
    team_settings,
    to_markdown,
)

DEV = "Backend developer"
QA = "QA engineer"
DATA = {
    "phases": [
        {
            "name": "Backend",
            "tasks": [
                {"name": "API", "role": DEV, "hours": 16},
                {"name": "Auth", "role": DEV, "hours": 8.5},
            ],
        },
        {"name": "Quality", "tasks": [{"name": "Tests", "role": QA, "hours": 10}]},
    ],
    "team": [
        {"role": DEV, "count": 2, "part_time": False},
        {"role": QA, "count": 1, "part_time": True},
    ],
    "duration": {"min_weeks": 2, "max_weeks": 4},
    "contingency": {"percent": 10, "reason": "Unknown integrations"},
}
TASK = {"task": "API", "role": DEV, "hours": 16.0}
PHASE = {"name": "Backend", "rows": [TASK]}
CONTINGENCY = {"percent": 10, "reason": "Risks"}


def member(rate=50.0, count=1, part_time=False):
    return {"rate": rate, "count": count, "part_time": part_time}


def build(
    phases=(PHASE,),
    settings=None,
    min_weeks=2,
    max_weeks=4,
    contingency=CONTINGENCY,
    costs=(),
):
    return build_estimate(
        list(phases),
        {DEV: member()} if settings is None else settings,
        min_weeks,
        max_weeks,
        contingency,
        list(costs),
    )


def test_roles_match_the_backend_list():
    schema = Path(__file__).parents[2] / "backend/app/schemas/estimation.py"
    if not schema.exists():
        pytest.skip("the backend is not next to the frontend")
    # Read, not imported: the frontend does not depend on the backend's packages
    for node in ast.parse(schema.read_text()).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "Role":
            assert tuple(item.value for item in node.value.slice.elts) == ROLES
            return
    pytest.fail("Role was not found in the backend schema")


def test_unedited_values_rebuild_the_estimate_with_totals():
    estimate, errors = build_estimate(
        phase_sections(DATA),
        team_settings(DATA),
        2,
        4,
        DATA["contingency"],
        [],
    )

    assert errors == []
    assert [(p["name"], p["hours"]) for p in estimate["phases"]] == [
        ("Backend", 24.5),
        ("Quality", 10.0),
    ]
    assert estimate["task_hours"] == 34.5
    assert estimate["contingency_hours"] == 3.45
    assert estimate["total_hours"] == 37.95
    assert [(m["role"], m["hours"], m["count"]) for m in estimate["team"]] == [
        (DEV, 24.5, 2),
        (QA, 10, 1),
    ]


def test_model_team_has_no_rates():
    assert [m["rate"] for m in team_settings(DATA).values()] == [None, None]


def test_new_role_is_added_as_one_full_time_person_without_rate():
    rows = [TASK, {"task": "Screens", "role": "Product designer", "hours": 5}]

    estimate, errors = build(phases=[{"name": "Backend", "rows": rows}])

    assert errors == []
    added = next(m for m in estimate["team"] if m["role"] == "Product designer")
    assert (added["count"], added["part_time"], added["rate"]) == (1, False, None)
    assert estimate["price"]["missing_rates"] == ["Product designer"]
    assert estimate["price"]["total"] is None


def test_role_without_tasks_does_not_count():
    settings = {DEV: member(rate=10), QA: member(rate=None)}

    estimate, _ = build(settings=settings)

    assert [m["role"] for m in estimate["team"]] == [DEV]
    assert estimate["price"]["total"] == Decimal("176.00")


def test_assigned_roles_include_incomplete_rows_in_a_stable_order():
    rows = [{"task": None, "role": QA, "hours": None}, TASK]

    assert assigned_roles([{"name": "", "rows": rows}]) == [DEV, QA]


def test_price_adds_other_costs():
    estimate, errors = build(costs=[{"description": "Hosting", "amount": 600.0}])

    assert errors == []
    assert estimate["price"]["total"] == Decimal("1480.00")


def test_untouched_new_phase_and_blank_rows_are_ignored():
    blank = {"task": " ", "role": None, "hours": math.nan}

    estimate, errors = build(
        phases=[{"name": "Backend", "rows": [TASK, blank]}, empty_phase()],
        costs=[{"description": None, "amount": math.nan}],
    )

    assert errors == []
    assert [p["name"] for p in estimate["phases"]] == ["Backend"]
    assert estimate["other_costs"] == []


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
        ({"role": None}, "choose a role"),
        ({"role": "Wizard"}, "choose a role"),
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
    ("settings", "message"),
    [
        (member(rate=-1), "rate cannot be negative"),
        (member(rate=math.nan), "rate cannot be negative"),
        (member(count=None), "people must be"),
        (member(count=0), "people must be"),
    ],
)
def test_invalid_team_value_is_reported(settings, message):
    _, errors = build(settings={DEV: settings})

    assert len(errors) == 1
    assert message in errors[0]


@pytest.mark.parametrize("percent", [None, -1, 101, math.nan])
def test_invalid_contingency_is_reported(percent):
    _, errors = build(contingency={"percent": percent, "reason": ""})

    assert errors == ["Contingency: the percentage must be between 0 and 100."]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({"description": "", "amount": 5}, "description is empty"),
        ({"description": "Hosting", "amount": None}, "amount must be"),
        ({"description": "Hosting", "amount": -5}, "amount must be"),
    ],
)
def test_invalid_other_cost_is_reported(row, message):
    _, errors = build(costs=[row])

    assert len(errors) == 1
    assert errors[0].startswith("Other costs row 1:")
    assert message in errors[0]


@pytest.mark.parametrize(("min_weeks", "max_weeks"), [(5, 4), (0, 4), (None, 4)])
def test_invalid_duration_is_reported(min_weeks, max_weeks):
    _, errors = build(min_weeks=min_weeks, max_weeks=max_weeks)

    assert len(errors) == 1
    assert errors[0].startswith("Duration:")


def test_empty_estimate_is_reported():
    _, errors = build(phases=[empty_phase()])

    assert errors == ["Add at least one phase with a task."]


def test_markdown_holds_the_edited_values_and_prices():
    estimate, _ = build(
        phases=[
            {
                "name": "Back\nend",
                "rows": [{"task": "A | B", "role": DEV, "hours": 17.5}],
            }
        ],
        settings={DEV: member(rate=40, count=2, part_time=True)},
        costs=[{"description": "Licences", "amount": 1200}],
    )

    assert to_markdown(estimate) == (
        "# Proposed Estimation\n\n## Phases and Tasks\n\n### Back end\n\n"
        "| Task | Role | Hours |\n|---|---|---:|\n"
        "| A \\| B | Backend developer | 17.5 |\n\n"
        "## Team\n\n| Role | Hours | Rate per hour | Cost | People | Time |\n"
        "|---|---:|---:|---:|---:|---|\n"
        "| Backend developer | 17.5 | USD 40.00 | USD 700.00 | 2 | Part-time |\n\n"
        "## Contingency\n\n10% of the task hours: 1.75 hours\n\nRisks\n\n"
        "## Other Costs\n\n| Description | Amount |\n|---|---:|\n"
        "| Licences | USD 1,200.00 |\n\n"
        "## Time\n\n- Task hours: 17.5\n- Total hours, with contingency: 19.25\n"
        "- Total weeks: 2–4\n\n"
        "## Price\n\n- Labor: USD 700.00\n- Contingency: USD 70.00\n"
        "- Other costs: USD 1,200.00\n- **Total: USD 1,970.00**\n"
    )


def test_markdown_marks_an_incomplete_price():
    estimate, errors = build(
        settings={DEV: member(rate=None)}, min_weeks=3, max_weeks=3
    )

    text = to_markdown(estimate)

    assert errors == []
    assert "**Price incomplete:** no hourly rate for Backend developer." in text
    assert "| Backend developer | 16 | — | — | 1 | Full-time |" in text
    assert "- **Total: incomplete**" in text
    assert "## Other Costs\n\nNone." in text
    assert "- Total weeks: 3\n" in text
    assert "USD 0.00\n- **Total" in text


@pytest.mark.parametrize(
    ("hours", "text"), [(40.0, "40"), (0.1 + 0.2, "0.3"), (2_000_000, "2000000")]
)
def test_format_hours(hours, text):
    assert format_hours(hours) == text


def test_form_choices_match_the_backend_enums():
    schema = Path(__file__).parents[2] / "backend/app/schemas/estimation.py"
    if not schema.exists():
        pytest.skip("the backend is not next to the frontend")
    # Read, not imported, as for ROLES. The enums give the values the form sends.
    wanted = {
        "ProjectType": PROJECT_TYPES,
        "DetailLevel": DETAIL_LEVELS,
        "OutputFormat": OUTPUT_FORMATS,
    }
    found = {}
    for node in ast.parse(schema.read_text()).body:
        if isinstance(node, ast.ClassDef) and node.name in wanted:
            found[node.name] = tuple(
                stmt.value.value for stmt in node.body if isinstance(stmt, ast.Assign)
            )
    assert set(found) == set(wanted)
    for name, choices in wanted.items():
        assert found[name] == tuple(choices), name


def test_phase_sections_keep_assumptions_and_default_to_none():
    data = {
        **DATA,
        "phases": [
            {**DATA["phases"][0], "assumptions": ["The API is documented"]},
            DATA["phases"][1],
        ],
    }

    sections = phase_sections(data)

    assert sections[0]["assumptions"] == ["The API is documented"]
    assert sections[1]["assumptions"] == []


def test_phases_table_has_one_row_per_phase():
    assert phases_table_rows(DATA) == [
        {"Phase": "Backend", "Tasks": 2, "Hours": "24.5"},
        {"Phase": "Quality", "Tasks": 1, "Hours": "10"},
    ]


def test_line_items_have_one_row_per_task():
    assert line_item_rows(DATA) == [
        {"Phase": "Backend", "Task": "API", "Role": DEV, "Hours": "16"},
        {"Phase": "Backend", "Task": "Auth", "Role": DEV, "Hours": "8.5"},
        {"Phase": "Quality", "Task": "Tests", "Role": QA, "Hours": "10"},
    ]


def test_request_tags_list_the_detail_level_only_for_the_narrative():
    narrative = {
        "project_type": "web_saas",
        "output_format": "narrative",
        "detail_level": "medium",
    }
    table = {**narrative, "output_format": "phases_table"}

    assert request_tags(narrative) == [
        "Project type: Web SaaS",
        "Output format: Narrative",
        "Detail level: Medium",
    ]
    assert request_tags(table) == [
        "Project type: Web SaaS",
        "Output format: Phases table",
    ]


def test_quote_markdown_quotes_every_line_and_escapes_punctuation():
    text = "# Scope\n\nA *portal* for [clinics]: 6 sites.\n<b>x</b> $5"

    assert quote_markdown(text) == (
        "> \\# Scope\n>\n"
        "> A \\*portal\\* for \\[clinics\\]\\: 6 sites\\.\n"
        "> \\<b\\>x\\<\\/b\\> \\$5"
    )


def test_quote_markdown_keeps_letters_and_spaces_as_typed():
    assert quote_markdown("Hello world 2026") == "> Hello world 2026"


def test_project_metadata_tags_list_name_team_and_technologies():
    metadata = {
        "project_name": "Clinic portal",
        "assumed_team_size": 4,
        "mentioned_technologies": ["React", "Node.js"],
        "agreed_scope": "Booking only",
    }

    assert project_metadata_tags(metadata) == [
        "Project: Clinic portal",
        "Team: 4 people",
        "React",
        "Node.js",
    ]


def test_project_metadata_tags_leave_out_what_is_unknown():
    assert project_metadata_tags({"assumed_team_size": 1}) == ["Team: 1 person"]
    assert (
        project_metadata_tags({"project_name": None, "mentioned_technologies": []})
        == []
    )


@pytest.mark.parametrize("value", [None, {}, [], "text", 3])
def test_project_metadata_tags_ignore_an_empty_or_invalid_value(value):
    assert project_metadata_tags(value) == []


def test_agreed_scope_is_the_sentence_or_empty():
    from estimate import agreed_scope

    assert agreed_scope({"agreed_scope": "Booking only"}) == "Booking only"
    assert agreed_scope({"agreed_scope": None}) == ""
    assert agreed_scope(None) == ""


def test_escape_markdown_neutralizes_formatting():
    from estimate import escape_markdown

    assert escape_markdown("a [link](x) *b*") == r"a \[link\]\(x\) \*b\*"
