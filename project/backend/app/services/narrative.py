"""The plain-text `estimation` field: the structured estimate told as a narrative.

Written in code from the structured data, so its figures always match it and one LLM
reply serves every detail level.
"""

from app.schemas.estimation import DetailLevel, EstimationOutputData, Phase, TeamMember


def format_hours(hours: float) -> str:
    # 40.0 -> "40", 17.5 -> "17.5"
    return f"{hours:g}"


def _hours(hours: float) -> str:
    return f"{format_hours(hours)} {'hour' if hours == 1 else 'hours'}"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _join(items: list[str]) -> str:
    # ["a"] -> "a", ["a", "b", "c"] -> "a, b and c"
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _member(member: TeamMember) -> str:
    part_time = ", part-time" if member.part_time else ""
    return f"{member.role} ({member.count}{part_time})"


def _phase(phase: Phase, detail_level: DetailLevel) -> str:
    text = f"**{phase.name}** takes {_hours(phase.hours)}."
    if detail_level == DetailLevel.SUMMARY:
        return text
    if detail_level == DetailLevel.MEDIUM:
        return f"{text} It covers {_join([task.name for task in phase.tasks])}."
    tasks = [f"{task.name} ({task.role}, {_hours(task.hours)})" for task in phase.tasks]
    text = f"{text} It covers {_join(tasks)}."
    if phase.assumptions:
        assumptions = "\n".join(f"- {assumption}" for assumption in phase.assumptions)
        text = f"{text}\n\nAssumptions:\n\n{assumptions}"
    return text


def render_estimation(estimate: EstimationOutputData, detail_level: DetailLevel) -> str:
    """Narrative of the estimate, as Markdown paragraphs.

    summary: totals, hours per phase, team and duration. medium: adds task names and the
    contingency reason. detailed: adds each task's role and hours, and the assumptions.
    """
    duration = estimate.duration
    weeks = (
        _count(duration.min_weeks, "week")
        if duration.min_weeks == duration.max_weeks
        else f"{duration.min_weeks} to {duration.max_weeks} weeks"
    )
    overview = (
        f"The project is estimated at **{_hours(estimate.total_hours)}**: "
        f"{_hours(estimate.task_hours)} of work in "
        f"{_count(len(estimate.phases), 'phase')}, plus "
        f"{_hours(estimate.contingency_hours)} of contingency "
        f"({estimate.contingency.percent:g}%)."
    )
    team = (
        f"The recommended team is {_join([_member(m) for m in estimate.team])}, "
        f"with an estimated duration of {weeks}."
    )
    paragraphs = ["## Estimate", overview]
    paragraphs += [_phase(phase, detail_level) for phase in estimate.phases]
    if detail_level != DetailLevel.SUMMARY:
        paragraphs.append(f"The contingency covers: {estimate.contingency.reason}")
    paragraphs.append(team)
    return "\n\n".join(paragraphs) + "\n"
