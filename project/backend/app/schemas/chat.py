from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from app.config import get_service_settings
from app.schemas.llm_call import LLMCallRecord


class ChatRequest(BaseModel):
    """One round of the refinement chat. The backend keeps the conversation.

    The first round sends `transcription`. Each later round sends `session_id` (from the
    `final` event) and `answer`.
    """

    # An unknown field is an error, so a client cannot think it was used
    model_config = ConfigDict(extra="forbid")

    transcription: str | None = Field(
        default=None, description="Client's meeting transcription (first round only)"
    )
    session_id: str | None = Field(
        default=None, min_length=1, description="Conversation to continue"
    )
    answer: str | None = Field(
        default=None, description="The user's new message (later rounds only)"
    )

    @model_validator(mode="after")
    def check_round(self):
        if self.session_id is None:
            if self.transcription is None or self.answer is not None:
                raise PydanticCustomError(
                    "invalid_round",
                    "the first round takes only transcription; to continue, send session_id and answer",
                )
            self._check_transcription_length()
        elif self.transcription is not None or not (self.answer or "").strip():
            raise PydanticCustomError(
                "invalid_round",
                "a later round takes only session_id and a non-empty answer",
            )
        return self

    def _check_transcription_length(self) -> None:
        # Later rounds are checked against the stored conversation (app/services/refinement.py)
        settings = get_service_settings()
        if len(self.transcription) < settings.MIN_TRANSCRIPTION_LENGTH:
            raise PydanticCustomError(
                "too_short",
                "transcription must be at least {limit} characters",
                {"limit": settings.MIN_TRANSCRIPTION_LENGTH},
            )
        if len(self.transcription) > settings.MAX_TRANSCRIPTION_LENGTH:
            raise PydanticCustomError(
                "too_long",
                "transcription must not be longer than {limit} characters",
                {"limit": settings.MAX_TRANSCRIPTION_LENGTH},
            )


class ChatDelta(BaseModel):
    """One piece of the reply text, sent as the `delta` event."""

    text: str


class ChatFinal(BaseModel):
    """End of a chat round, sent as the `final` event."""

    session_id: str = Field(description="Send it with the answer in the next round")
    round: int = Field(description="Number of this round, starting at 1")
    status: Literal["questions", "context"] = Field(
        description="questions: the model needs more information; context: the refined context is ready"
    )
    project_context: str | None = Field(
        description="Refined project context in markdown; null when status is questions"
    )
    model: str
    provider: str
    fallback_used: bool = False
    llm_calls: list[LLMCallRecord] = Field(
        default_factory=list,
        description="One entry for each LLM call of this round, in order",
    )


ChatEvent = ChatDelta | ChatFinal


class ChatError(BaseModel):
    """A failure, sent as the `error` event. Once the stream has started, the HTTP status is already 200."""

    code: Literal["rate_limited", "unavailable", "invalid", "internal"]
    message: str
