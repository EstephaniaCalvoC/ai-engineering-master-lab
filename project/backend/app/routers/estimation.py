from fastapi import APIRouter, Depends, HTTPException, status

from app.config.logger import get_logger
from app.guardrails.input import InputGuardrailViolation
from app.routers.auth import require_api_key
from app.schemas.estimation import EstimationRequest, EstimationResponse
from app.services.estimation import generate_estimation
from app.services.llm import (
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)

logger = get_logger(__name__)

# Authentication is set on the router, so every route added to it is protected
router = APIRouter(
    prefix="/api/v1", tags=["estimation"], dependencies=[Depends(require_api_key)]
)


def _log_llm_error(log, operation: str, exc: LLMError) -> None:
    # error_detail is removed unless content may be logged: it can quote the reply
    log(
        "llm_request_failed",
        operation=operation,
        error_type=type(exc).__name__,
        error_detail=str(exc),
    )


@router.post("/estimate", response_model=EstimationResponse)
async def estimate(request: EstimationRequest):
    try:
        result = await generate_estimation(request)
    except InputGuardrailViolation as exc:
        # Only the reason: the description is never logged or echoed
        logger.warning("input_blocked", reason=exc.reason)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"reason": exc.reason, "message": exc.message},
        ) from exc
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
