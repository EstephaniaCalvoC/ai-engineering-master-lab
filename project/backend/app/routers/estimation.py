from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.config.logger import get_logger
from app.routers.auth import require_api_key
from app.schemas.chat import ChatDelta, ChatError, ChatRequest
from app.schemas.estimation import EstimationRequest, EstimationResponse
from app.services.estimation import generate_estimation
from app.services.llm import (
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)
from app.services.refinement import (
    ChatRejected,
    ChatTurn,
    open_turn,
    stream_refinement_chat,
)

logger = get_logger(__name__)

# Authentication is set on the router, so every route added to it is protected. It runs
# before the route's own dependencies, such as chat_turn.
router = APIRouter(
    prefix="/api/v1", tags=["estimation"], dependencies=[Depends(require_api_key)]
)


# A dependency runs before the stream starts, so it can still answer with an HTTP status.
# It is async to run on the event loop, where reserving a session cannot race.
async def chat_turn(request: ChatRequest) -> AsyncIterator[ChatTurn]:
    try:
        turn = open_turn(request)
    except ChatRejected as exc:
        # Same shape as a validation error, so clients read one format
        raise HTTPException(
            status_code=exc.status_code,
            detail=[{"type": exc.code, "msg": exc.message}],
        ) from exc
    try:
        yield turn
    finally:
        # Covers a stream that never started
        turn.release()


@router.post("/estimate/chat", response_class=EventSourceResponse)
async def chat(
    turn: Annotated[ChatTurn, Depends(chat_turn)],
) -> AsyncIterable[ServerSentEvent]:
    # The HTTP status is 200 as soon as the stream starts, so every failure after that
    # point is sent as an `error` event instead of an HTTP status code.
    try:
        async for event in stream_refinement_chat(turn):
            name = "delta" if isinstance(event, ChatDelta) else "final"
            yield ServerSentEvent(event=name, data=event.model_dump())
    except LLMError as exc:
        error = _chat_error(exc)
        yield ServerSentEvent(event="error", data=error.model_dump())
    except Exception:
        logger.exception("chat_unexpected_error")
        error = ChatError(
            code="internal", message="Unexpected error. Please try again."
        )
        yield ServerSentEvent(event="error", data=error.model_dump())


def _log_llm_error(log, operation: str, exc: LLMError) -> None:
    # error_detail is removed unless content may be logged: it can quote the reply
    log(
        "llm_request_failed",
        operation=operation,
        error_type=type(exc).__name__,
        error_detail=str(exc),
    )


def _chat_error(exc: LLMError) -> ChatError:
    if isinstance(exc, LLMRateLimited):
        _log_llm_error(logger.warning, "chat", exc)
        return ChatError(
            code="rate_limited",
            message="LLM provider rate limit exceeded. Please try again later.",
        )
    if isinstance(exc, LLMInvalidResponse):
        _log_llm_error(logger.error, "chat", exc)
        return ChatError(
            code="invalid", message="LLM provider returned an invalid response."
        )
    _log_llm_error(logger.error, "chat", exc)
    return ChatError(
        code="unavailable",
        message="LLM provider is currently unavailable. Please try again later.",
    )


@router.post("/estimate", response_model=EstimationResponse)
async def estimate(request: EstimationRequest):
    try:
        result = await generate_estimation(request.transcription)
    except LLMRateLimited as exc:
        _log_llm_error(logger.warning, "estimate", exc)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="LLM provider rate limit exceeded. Please try again later.",
        ) from exc
    except LLMUnavailable as exc:
        _log_llm_error(logger.error, "estimate", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM provider is currently unavailable. Please try again later.",
        ) from exc
    except LLMInvalidResponse as exc:
        _log_llm_error(logger.error, "estimate", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LLM provider returned an invalid response.",
        ) from exc
    return result
