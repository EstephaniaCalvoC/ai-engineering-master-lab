# schemas/estimation.py
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

from app.schemas.llm_call import LLMCallRecord


class ProjectType(str, Enum):
    MOBILE_APP = "mobile_app"
    WEB_SAAS = "web_saas"
    INTERNAL_TOOL = "internal_tool"
    DATA_PIPELINE = "data_pipeline"


class DetailLevel(str, Enum):
    SUMMARY = "summary"
    MEDIUM = "medium"
    DETAILED = "detailed"


class OutputFormat(str, Enum):
    PHASES_TABLE = "phases_table"
    LINE_ITEMS = "line_items"
    NARRATIVE = "narrative"


# Length limits of the description. The session endpoint applies them to its transcript.
DESCRIPTION_MIN_LENGTH = 20
DESCRIPTION_MAX_LENGTH = 2000


class EstimationRequest(BaseModel):
    description: str = Field(
        min_length=DESCRIPTION_MIN_LENGTH,
        max_length=DESCRIPTION_MAX_LENGTH,
        description="What the project must do",
    )
    project_type: ProjectType
    detail_level: DetailLevel
    output_format: OutputFormat

    @property
    def applied_detail_level(self) -> DetailLevel:
        """Only the narrative has levels: the other formats always show everything."""
        if self.output_format == OutputFormat.NARRATIVE:
            return self.detail_level
        return DetailLevel.DETAILED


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
    assumptions: list[str] = Field(
        default_factory=list,
        description="Assumptions the hours of this phase depend on",
    )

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
    confidence_pct: int = Field(
        ge=0,
        le=100,
        description="How confident you are that the description is enough for a "
        "reliable estimate, from 0 to 100",
    )
    confidence_reason: str = Field(
        min_length=1,
        description="One short sentence: what limits the confidence, such as the "
        "missing information. Below the out-of-scope limit, what the user must add",
    )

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
    # "out_of_scope": the description is too vague to estimate, so `estimation` holds a
    # message and there is no structured data (app/guardrails/output.py)
    status: Literal["estimated", "out_of_scope"] = "estimated"
    # The estimate as a narrative, at the applied detail level (app/services/narrative.py)
    estimation: str
    # The same estimate as structured data. None when the status is "out_of_scope"
    estimation_output_data: EstimationOutputData | None
    # Set by the backend from the request, to tell the client which view to show
    output_format: OutputFormat
    # The level of `estimation`: always detailed for formats other than narrative
    detail_level: DetailLevel
    # Where the structured estimate came from
    source: Literal["llm", "cache", "semantic_cache"]
    model: str
    provider: str
    # Version of the prompt folder that produced this estimate (app/prompts/loader.py)
    system_prompt_version: str
    # True when the main provider failed and the fallback provider produced this estimate
    fallback_used: bool = False
    # One entry for each LLM call made for this estimate, in order
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
