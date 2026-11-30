"""Editable estimate: table rows, validation and Markdown export. No Streamlit code.

The rules mirror the backend's EstimationOutputData schema, which the frontend cannot
import.
"""

import math


def phase_sections(data: dict) -> list[dict]:
    """One section per phase, with its task rows, from estimation_output_data."""
    return [
        {
            "name": phase["name"],
            "rows": [
                {"task": task["name"], "hours": float(task["hours"])}
                for task in phase["tasks"]
            ],
        }
        for phase in data["phases"]
    ]


def empty_phase() -> dict:
    """A new section: no name yet, and one empty task row."""
    return {"name": "", "rows": [{"task": None, "hours": None}]}


def team_rows(data: dict) -> list[dict]:
    return [
        {
            "role": member["role"],
            "count": member["count"],
            "part_time": member["part_time"],
        }
        for member in data["team"]
    ]


def build_estimate(
    sections: list[dict],
    team: list[dict],
    min_weeks: int | None,
    max_weeks: int | None,
) -> tuple[dict, list[str]]:
    """Turn the edited values back into an estimate, with the problems found in them.

    `sections` holds each phase's name and task rows. Empty rows are ignored, and so is a
    phase with no name and no tasks. Invalid rows are left out of the estimate and its
    totals, so use the estimate only when the error list is empty.
    """
    errors: list[str] = []
    phases = _build_phases(sections, errors)
    members = _build_team(team, errors)

    if not _is_count(min_weeks) or not _is_count(max_weeks):
        errors.append("Duration: both week values must be whole numbers, 1 or more.")
    elif min_weeks > max_weeks:
        errors.append("Duration: minimum weeks cannot be more than maximum weeks.")

    estimate = {
        "phases": phases,
        "team": members,
        "duration": {"min_weeks": min_weeks, "max_weeks": max_weeks},
        "total_hours": sum(phase["hours"] for phase in phases),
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
        if not task and _is_empty(hours):
            continue
        has_rows = True
        problems = []
        if not task:
            problems.append("the task is empty")
        if _is_empty(hours) or not math.isfinite(hours) or hours <= 0:
            problems.append("hours must be more than 0")
        if problems:
            errors.append(f"{label}, task row {number}: {', '.join(problems)}.")
        else:
            tasks.append({"name": task, "hours": float(hours)})
    return tasks, has_rows


def _build_team(rows: list[dict], errors: list[str]) -> list[dict]:
    members = []
    filled = False
    for number, row in enumerate(rows, 1):
        role, count = _text(row.get("role")), row.get("count")
        part_time = row.get("part_time") is True
        if not role and _is_empty(count) and not part_time:
            continue
        filled = True
        problems = []
        if not role:
            problems.append("the role is empty")
        if not _is_count(count):
            problems.append("count must be a whole number, 1 or more")
        if problems:
            errors.append(f"Team row {number}: {', '.join(problems)}.")
        else:
            members.append({"role": role, "count": int(count), "part_time": part_time})
    if not filled:
        errors.append("Add at least one team member.")
    return members


def to_markdown(estimate: dict) -> str:
    """Render a valid estimate as the Markdown document the user downloads."""
    lines = ["# Proposed Estimation", "", "## Phases and Tasks"]
    for phase in estimate["phases"]:
        lines += ["", f"### {phase['name']}", "", "| Task | Hours |", "|---|---:|"]
        lines += [
            f"| {_cell(task['name'])} | {format_hours(task['hours'])} |"
            for task in phase["tasks"]
        ]
    lines += ["", "## Team", "", "| Role | Count | Part-time |", "|---|---:|---|"]
    lines += [
        f"| {_cell(member['role'])} | {member['count']} "
        f"| {'Yes' if member['part_time'] else 'No'} |"
        for member in estimate["team"]
    ]
    lines += [
        "",
        "## Time",
        "",
        f"- Total hours: {format_hours(estimate['total_hours'])}",
        f"- Total weeks: {format_weeks(estimate['duration'])}",
    ]
    return "\n".join(lines) + "\n"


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
