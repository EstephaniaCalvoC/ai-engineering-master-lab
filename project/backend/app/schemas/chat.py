from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.estimation import EstimationRequest


class ChatRequest(EstimationRequest):
    """Refinement chat request. Uses the same transcription rules as the estimate."""


class ChatDelta(BaseModel):
    """One piece of the reply text, sent as the `delta` event."""

    text: str


class ChatFinal(BaseModel):
    """End of a chat round, sent as the `final` event."""

    status: Literal["questions", "context"] = Field(
        description="questions: the model needs more information; context: the refined context is ready"
    )
    project_context: str | None = Field(
        description="Refined project context in markdown; null when status is questions"
    )
    model: str
    provider: str
    fallback_used: bool = False


ChatEvent = ChatDelta | ChatFinal


class ChatError(BaseModel):
    """A failure, sent as the `error` event. Once the stream has started, the HTTP status is already 200."""

    code: Literal["rate_limited", "unavailable", "invalid", "internal"]
    message: str
