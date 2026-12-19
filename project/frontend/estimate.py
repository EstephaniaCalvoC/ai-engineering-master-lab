"""Editable estimate: table rows, validation and Markdown export. No Streamlit code.

The rules mirror the backend's EstimationOutputData schema, which the frontend cannot
import.
"""

import math
import re

from pricing import (
    format_usd,
    min_weeks_by_capacity,
    price_estimate,
    to_decimal,
    to_money,
)

# A copy of Role in backend/app/schemas/estimation.py. A test fails if they differ.
ROLES = (
    "Tech lead",
    "Full-stack developer",
    "Backend developer",
    "Frontend developer",
    "Mobile developer",
    "Data engineer",
    "AI engineer",
    "DevOps engineer",
    "Product designer",
    "QA engineer",
    "Project manager",
)

# The choices of the form, with their labels. The keys are the backend's enum values, and
# a test checks them against the backend schema.
PROJECT_TYPES = {
    "mobile_app": "Mobile app",
    "web_saas": "Web SaaS",
    "internal_tool": "Internal tool",
    "data_pipeline": "Data pipeline",
}
DETAIL_LEVELS = {"summary": "Summary", "medium": "Medium", "detailed": "Detailed"}
OUTPUT_FORMATS = {
    "phases_table": "Phases table",
    "line_items": "Line items",
    "narrative": "Narrative",
}


def request_tags(request: dict) -> list[str]:
    """The labels of the form's choices, as shown on the estimate page. The detail level
    is listed only for the narrative, the one format that uses it."""
    tags = [
        f"Project type: {PROJECT_TYPES[request['project_type']]}",
        f"Output format: {OUTPUT_FORMATS[request['output_format']]}",
    ]
    if request["output_format"] == "narrative":
        tags.append(f"Detail level: {DETAIL_LEVELS[request['detail_level']]}")
    return tags


def escape_markdown(text: str) -> str:
    """Every ASCII punctuation character escaped, so the text shows as typed and cannot
    add formatting, links or HTML."""
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", text)


def quote_markdown(text: str) -> str:
    """The text as a Markdown block quote, shown as typed (see escape_markdown)."""
    escaped = escape_markdown(text)
    return "\n".join(f"> {line}" if line else ">" for line in escaped.splitlines())


def project_metadata_tags(metadata: dict | None) -> list[str]:
    """The labels for what the backend inferred about the project (`project_metadata`):
    the name, the team size and one tag for each technology. Fields that are not known are
    left out, and an empty or invalid value gives no tags. The agreed scope is a sentence,
    so it has its own function."""
    if not isinstance(metadata, dict):
        return []
    tags = []
    if name := metadata.get("project_name"):
        tags.append(f"Project: {name}")
    if size := metadata.get("assumed_team_size"):
        tags.append(f"Team: {size} {'person' if size == 1 else 'people'}")
    technologies = metadata.get("mentioned_technologies")
    if isinstance(technologies, list):
        tags.extend(str(tech) for tech in technologies if tech)
    return tags


def agreed_scope(metadata: dict | None) -> str:
    """The agreed scope sentence, or an empty string when there is none."""
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("agreed_scope") or "")


def phase_sections(data: dict) -> list[dict]:
    """One section per phase, with its task rows and assumptions, from
    estimation_output_data. The assumptions are read-only in the editor."""
    return [
        {
            "name": phase["name"],
            "assumptions": list(phase.get("assumptions", [])),
            "rows": [
                {
                    "task": task["name"],
                    "role": task["role"],
                    "hours": float(task["hours"]),
                }
                for task in phase["tasks"]
            ],
        }
        for phase in data["phases"]
    ]


def phases_table_rows(data: dict) -> list[dict]:
    """One row per phase, for the phases-table view (D1)."""
    return [
        {
            "Phase": phase["name"],
            "Tasks": len(phase["tasks"]),
            "Hours": format_hours(sum(task["hours"] for task in phase["tasks"])),
        }
        for phase in data["phases"]
    ]


def line_item_rows(data: dict) -> list[dict]:
    """One row per task, for the line-items view (D1)."""
    return [
        {
            "Phase": phase["name"],
            "Task": task["name"],
            "Role": task["role"],
            "Hours": format_hours(task["hours"]),
        }
        for phase in data["phases"]
        for task in phase["tasks"]
    ]


def empty_phase() -> dict:
    """A new section: no name yet, and one empty task row."""
    return {"name": "", "rows": [{"task": None, "role": None, "hours": None}]}


def default_member() -> dict:
    """A role the model's team did not have: one full-time person, with no rate."""
    return {"rate": None, "count": 1, "part_time": False}


def team_settings(data: dict) -> dict[str, dict]:
    """The model's team by role, with the rates still to be set by the user."""
    return {
        member["role"]: {
            "rate": None,
            "count": member["count"],
            "part_time": member["part_time"],
        }
        for member in data["team"]
    }


def assigned_roles(sections: list[dict]) -> list[str]:
    """The roles of the task rows, complete or not, in the order of ROLES."""
    used = {row.get("role") for section in sections for row in section["rows"]}
    return [role for role in ROLES if role in used]


def build_estimate(
    sections: list[dict],
    settings: dict[str, dict],
    min_weeks: int | None,
    max_weeks: int | None,
    contingency: dict,
    cost_rows: list[dict],
) -> tuple[dict, list[str]]:
    """Turn the edited values back into an estimate, with the problems found in them.

    `sections` holds each phase's name and task rows, `settings` the rate, people and
    part-time of each role, and `contingency` its percent and reason. Empty rows are
    ignored, and so is a phase with no name and no tasks. A missing rate is not an
    error: the price is then incomplete. Invalid rows are left out of the estimate and
    its totals, so use the estimate only when the error list is empty.
    """
    errors: list[str] = []
    phases = _build_phases(sections, errors)
    team = _build_team(phases, assigned_roles(sections), settings, errors)
    other_costs = _build_costs(cost_rows, errors)

    percent = contingency.get("percent")
    if _is_empty(percent) or not 0 <= percent <= 100:
        errors.append("Contingency: the percentage must be between 0 and 100.")
        percent = 0.0

    if not _is_count(min_weeks) or not _is_count(max_weeks):
        errors.append("Duration: both week values must be whole numbers, 1 or more.")
    elif min_weeks > max_weeks:
        errors.append("Duration: minimum weeks cannot be more than maximum weeks.")

    task_hours = sum(phase["hours"] for phase in phases)
    # Rounded as the backend does
    contingency_hours = round(task_hours * percent / 100, 2)
    estimate = {
        "phases": phases,
        "team": team,
        "duration": {"min_weeks": min_weeks, "max_weeks": max_weeks},
        "contingency": {
            "percent": percent,
            "reason": _text(contingency.get("reason")),
        },
        "other_costs": other_costs,
        "task_hours": task_hours,
        "contingency_hours": contingency_hours,
        "total_hours": round(task_hours + contingency_hours, 2),
        "price": price_estimate(team, percent, other_costs),
        "capacity": min_weeks_by_capacity(team, percent),
    }
    return estimate, errors


def _build_phases(sections: list[dict], errors: list[str]) -> list[dict]:
    phases = []
    filled = False
    # Phases and rows are numbered as the screen shows them, empty ones included
    for position, section in enumerate(sections, 1):
        name = _text(section.get("name"))
        label = f"Phase {position} ({name})" if name else f"Phase {position}"
        tasks, has_rows = _build_tasks(section["rows"], label, errors)
        if not name and not has_rows:
            continue
        filled = True
        if not name:
            errors.append(f"{label}: the name is empty.")
        if not has_rows:
            errors.append(f"{label}: add a task, or delete the phase.")
        if name and tasks:
            phases.append(
                {
                    "name": name,
                    "tasks": tasks,
                    "hours": sum(task["hours"] for task in tasks),
                }
            )
    if not filled:
        errors.append("Add at least one phase with a task.")
    return phases


def _build_tasks(
    rows: list[dict], label: str, errors: list[str]
) -> tuple[list[dict], bool]:
    """The valid tasks of a phase, and whether any row has something in it."""
    tasks = []
    has_rows = False
    for number, row in enumerate(rows, 1):
        task, hours = _text(row.get("task")), row.get("hours")
        role = row.get("role")
        if not task and not role and _is_empty(hours):
            continue
        has_rows = True
        problems = []
        if not task:
            problems.append("the task is empty")
        if role not in ROLES:
            problems.append("choose a role")
        if _is_empty(hours) or not math.isfinite(hours) or hours <= 0:
            problems.append("hours must be more than 0")
        if problems:
            errors.append(f"{label}, task row {number}: {', '.join(problems)}.")
        else:
            tasks.append({"name": task, "role": role, "hours": float(hours)})
    return tasks, has_rows


def _build_team(
    phases: list[dict],
    roles: list[str],
    settings: dict[str, dict],
    errors: list[str],
) -> list[dict]:
    """One member for each assigned role, with the hours of its valid tasks."""
    team = []
    for role in roles:
        member = settings.get(role) or default_member()
        rate, count = member["rate"], member["count"]
        if rate is not None and not (math.isfinite(rate) and rate >= 0):
            errors.append(f"Team, {role}: the hourly rate cannot be negative.")
            rate = None
        if not _is_count(count):
            errors.append(f"Team, {role}: people must be a whole number, 1 or more.")
            count = 1
        hours = sum(
            task["hours"]
            for phase in phases
            for task in phase["tasks"]
            if task["role"] == role
        )
        team.append(
            {
                "role": role,
                # Avoids sums such as 0.30000000000000004, which would add a week
                "hours": round(hours, 6),
                "rate": rate,
                "count": int(count),
                "part_time": member["part_time"],
            }
        )
    return team


def _build_costs(rows: list[dict], errors: list[str]) -> list[dict]:
    costs = []
    for number, row in enumerate(rows, 1):
        description, amount = _text(row.get("description")), row.get("amount")
        if not description and _is_empty(amount):
            continue
        problems = []
        if not description:
            problems.append("the description is empty")
        if _is_empty(amount) or not math.isfinite(amount) or amount < 0:
            problems.append("the amount must be 0 or more")
        if problems:
            errors.append(f"Other costs row {number}: {', '.join(problems)}.")
        else:
            costs.append({"description": description, "amount": float(amount)})
    return costs


def to_markdown(estimate: dict) -> str:
    """Render a valid estimate as the Markdown document the user downloads."""
    price = estimate["price"]
    lines = ["# Proposed Estimation", "", "## Phases and Tasks"]
    for phase in estimate["phases"]:
        lines += [
            "",
            f"### {phase['name']}",
            "",
            "| Task | Role | Hours |",
            "|---|---|---:|",
        ]
        lines += [
            f"| {_cell(task['name'])} | {task['role']} "
            f"| {format_hours(task['hours'])} |"
            for task in phase["tasks"]
        ]

    lines += [
        "",
        "## Team",
        "",
        "| Role | Hours | Rate per hour | Cost | People | Time |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for member in estimate["team"]:
        rate = (
            "—"
            if member["rate"] is None
            else format_usd(to_money(to_decimal(member["rate"])))
        )
        lines.append(
            f"| {member['role']} | {format_hours(member['hours'])} | {rate} "
            f"| {_amount(price['role_costs'][member['role']])} | {member['count']} "
            f"| {'Part-time' if member['part_time'] else 'Full-time'} |"
        )

    contingency = estimate["contingency"]
    lines += [
        "",
        "## Contingency",
        "",
        (
            f"{contingency['percent']:g}% of the task hours: "
            f"{format_hours(estimate['contingency_hours'])} hours"
        ),
    ]
    if contingency["reason"]:
        lines += ["", contingency["reason"]]

    lines += ["", "## Other Costs", ""]
    if estimate["other_costs"]:
        lines += ["| Description | Amount |", "|---|---:|"]
        lines += [
            f"| {_cell(cost['description'])} "
            f"| {format_usd(to_money(to_decimal(cost['amount'])))} |"
            for cost in estimate["other_costs"]
        ]
    else:
        lines.append("None.")

    lines += [
        "",
        "## Time",
        "",
        f"- Task hours: {format_hours(estimate['task_hours'])}",
        f"- Total hours, with contingency: {format_hours(estimate['total_hours'])}",
        f"- Total weeks: {format_weeks(estimate['duration'])}",
        "",
        "## Price",
        "",
    ]
    if price["missing_rates"]:
        lines += [
            (
                "**Price incomplete:** no hourly rate for "
                f"{', '.join(price['missing_rates'])}."
            ),
            "",
        ]
    lines += [
        f"- Labor: {_amount(price['labor'], 'incomplete')}",
        f"- Contingency: {_amount(price['contingency'], 'incomplete')}",
        f"- Other costs: {format_usd(price['other'])}",
        f"- **Total: {_amount(price['total'], 'incomplete')}**",
    ]
    return "\n".join(lines) + "\n"


def _amount(value, missing: str = "—") -> str:
    return missing if value is None else format_usd(value)


def format_weeks(duration: dict) -> str:
    # The estimate gives a range: "7–8", or "7" when both ends match
    shortest, longest = duration["min_weeks"], duration["max_weeks"]
    return str(shortest) if shortest == longest else f"{shortest}–{longest}"


def format_hours(hours: float) -> str:
    # 40.0 -> "40", 17.5 -> "17.5", and no scientific notation for large values
    return f"{hours:.2f}".rstrip("0").rstrip(".")


def _text(value: object) -> str:
    # Also joins line breaks, which would break the Markdown headings and lists
    return " ".join(value.split()) if isinstance(value, str) else ""


def _cell(text: str) -> str:
    # A pipe would start a new table column
    return text.replace("|", "\\|")


def _is_empty(value: object) -> bool:
    # A new table row has None in its cells, or NaN in a number column
    return value is None or (isinstance(value, float) and math.isnan(value))


def _is_count(value: object) -> bool:
    return (
        not _is_empty(value)
        and math.isfinite(value)
        and value >= 1
        and value == int(value)
    )
