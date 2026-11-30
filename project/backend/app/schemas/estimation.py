# schemas/estimation.py
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from app.config import get_service_settings
from app.schemas.llm_call import LLMCallRecord


class EstimationRequest(BaseModel):
    transcription: str = Field(description="Client's meeting transcription")

    @field_validator("transcription", mode="after")
    @classmethod
    def check_length(cls, value: str) -> str:
        # Bounds come from settings so they can be tuned per deployment
        settings = get_service_settings()
        if not (
            settings.MIN_TRANSCRIPTION_LENGTH
            <= len(value)
            <= settings.MAX_TRANSCRIPTION_LENGTH
        ):
            raise ValueError(
                f"must be between {settings.MIN_TRANSCRIPTION_LENGTH} and "
                f"{settings.MAX_TRANSCRIPTION_LENGTH} characters"
            )
        return value


# The roles a task or a team member can have. A fixed list, so one role cannot come under
# several names, each needing its own price. The frontend keeps a copy
# (frontend/estimate.py), and the active estimation prompt names every role.
Role = Literal[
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
]


class Task(BaseModel):
    name: str = Field(min_length=1, description="Short name of the work item")
    role: Role = Field(description="The role that does this task")
    hours: float = Field(gt=0, description="Estimated effort for this task, in hours")


class Phase(BaseModel):
    name: str = Field(min_length=1, description="Phase name, such as 'Backend'")
    tasks: list[Task] = Field(min_length=1, description="Tasks of this phase")

    @computed_field
    @property
    def hours(self) -> float:
        return sum(task.hours for task in self.tasks)


class TeamMember(BaseModel):
    role: Role = Field(description="Role of these people")
    count: int = Field(
        ge=1, description="Number of people in this role who can work in parallel"
    )
    part_time: bool = Field(description="True if this role works part-time")


class DurationRange(BaseModel):
    min_weeks: int = Field(ge=1, description="Shortest expected duration, in weeks")
    max_weeks: int = Field(ge=1, description="Longest expected duration, in weeks")

    @model_validator(mode="after")
    def check_order(self):
        if self.min_weeks > self.max_weeks:
            raise ValueError("min_weeks must not be greater than max_weeks")
        return self


class Contingency(BaseModel):
    percent: float = Field(
        ge=0, le=100, description="Buffer on top of the task hours, as a percentage"
    )
    reason: str = Field(min_length=1, description="Main risks and unknowns it covers")


# No prices on purpose: the model is not asked for any. This stays a comment because the
# docstring is part of the schema sent to the model.
class EstimationOutputData(BaseModel):
    """Structured estimate. The LLM fills the fields; the totals are computed from the tasks."""

    phases: list[Phase] = Field(
        min_length=1, description="Work breakdown, grouped by phase"
    )
    team: list[TeamMember] = Field(
        min_length=1, description="One entry for each role used in the tasks"
    )
    duration: DurationRange = Field(description="Expected calendar duration")
    contingency: Contingency = Field(description="Buffer for risks and unknowns")

    # The JSON schema sent to the model cannot express this rule, so the prompt states it
    @model_validator(mode="after")
    def check_team_matches_tasks(self):
        team = [member.role for member in self.team]
        if len(team) != len(set(team)):
            raise ValueError("each role must appear only once in the team")
        used = {task.role for phase in self.phases for task in phase.tasks}
        if missing := used - set(team):
            raise ValueError(
                f"task roles missing from the team: {', '.join(sorted(missing))}"
            )
        if idle := set(team) - used:
            raise ValueError(f"team roles without tasks: {', '.join(sorted(idle))}")
        return self

    # Computed in code rather than by the model, so the totals are always consistent
    @computed_field
    @property
    def task_hours(self) -> float:
        return sum(phase.hours for phase in self.phases)

    @computed_field
    @property
    def contingency_hours(self) -> float:
        return round(self.task_hours * self.contingency.percent / 100, 2)

    @computed_field
    @property
    def total_hours(self) -> float:
        """Task hours plus contingency."""
        return round(self.task_hours + self.contingency_hours, 2)


class EstimationResponse(BaseModel):
    # Plain-text estimate, kept for compatibility with existing clients
    estimation: str
    # The same estimate as structured data
    estimation_output_data: EstimationOutputData
    model: str
    provider: str
    # Version of the system prompt that produced this estimate (app/context/estimation/estimation_system_prompt.py)
    system_prompt_version: str
    # True when the main provider failed and the fallback provider produced this estimate
    fallback_used: bool = False
    # One entry for each LLM call made for this estimate, in order
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
