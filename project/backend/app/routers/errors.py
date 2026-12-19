"""HTTP answers shared by the routers that call the LLM."""

from fastapi import HTTPException, status

from app.config.logger import get_logger
from app.guardrails.input import InputGuardrailViolation
from app.services.llm import (
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)

logger = get_logger(__name__)


def log_llm_error(log, operation: str, exc: LLMError) -> None:
    # error_detail is removed unless content may be logged: it can quote the reply
    log(
        "llm_request_failed",
        operation=operation,
        error_type=type(exc).__name__,
        error_detail=str(exc),
    )


def input_blocked_error(exc: InputGuardrailViolation) -> HTTPException:
    # Only the reason is logged: the text is never logged or echoed
    logger.warning("input_blocked", reason=exc.reason)
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"reason": exc.reason, "message": exc.message},
    )


def llm_http_error(operation: str, exc: LLMError) -> HTTPException | None:
    """The HTTP error for a failed LLM call, or None for an error type that has none."""
    if isinstance(exc, LLMRateLimited):
        log_llm_error(logger.warning, operation, exc)
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="LLM provider rate limit exceeded. Please try again later.",
        )
    if isinstance(exc, LLMUnavailable):
        log_llm_error(logger.error, operation, exc)
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM provider is currently unavailable. Please try again later.",
        )
    if isinstance(exc, LLMInvalidResponse):
        log_llm_error(logger.error, operation, exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LLM provider returned an invalid response.",
        )
    return None
