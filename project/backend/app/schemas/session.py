from datetime import datetime

from pydantic import BaseModel

from app.schemas.estimation import (
    DetailLevel,
    EstimationResponse,
    OutputFormat,
    ProjectType,
)
from app.services.sessions import ProjectMetadata


class SessionCreated(BaseModel):
    session_id: str


class SessionEstimationResponse(EstimationResponse):
    """The response of a session turn: the usual estimate plus the session state.

    A subclass, so `EstimationResponse` and the stateless endpoint keep their contract.
    """

    # What the session remembers about the project after this turn
    project_metadata: ProjectMetadata
    # Turns saved in the session so far, this one included. 0 when nothing was saved
    # (an out of scope reply is shown but not remembered)
    turn_number: int


# Characters of the first message that name a session with no project name yet
SUMMARY_TITLE_MAX = 80


class SessionSummary(BaseModel):
    """A row of the list of sessions."""

    session_id: str
    # The project name the session inferred, if any
    project_name: str | None
    # The start of the first message, to tell sessions apart before a name is known
    first_message: str
    turn_number: int
    created_at: datetime
    updated_at: datetime


class SessionList(BaseModel):
    sessions: list[SessionSummary]


class SessionMessage(BaseModel):
    """What the user sent in one saved turn."""

    text: str
    attachments: list[str]


class SessionOptions(BaseModel):
    """The choices of the latest turn, which a follow-up keeps."""

    project_type: ProjectType
    detail_level: DetailLevel
    output_format: OutputFormat


class SessionDetail(BaseModel):
    """Everything a client needs to show a session again."""

    session_id: str
    project_metadata: ProjectMetadata
    turn_number: int
    created_at: datetime
    updated_at: datetime
    # One entry for each saved turn, oldest first
    conversation: list[SessionMessage]
    options: SessionOptions
    # The reply of each saved turn, oldest first. The last one is the current estimate.
    estimates: list[SessionEstimationResponse]
