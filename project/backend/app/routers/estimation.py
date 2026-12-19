from fastapi import APIRouter, Depends

from app.guardrails.input import InputGuardrailViolation
from app.routers.auth import require_api_key
from app.routers.errors import input_blocked_error, llm_http_error
from app.schemas.estimation import EstimationRequest, EstimationResponse
from app.services.estimation import generate_estimation
from app.services.llm import LLMError

# Authentication is set on the router, so every route added to it is protected
router = APIRouter(
    prefix="/api/v1", tags=["estimation"], dependencies=[Depends(require_api_key)]
)


@router.post("/estimate", response_model=EstimationResponse)
async def estimate(request: EstimationRequest):
    try:
        return await generate_estimation(request)
    except InputGuardrailViolation as exc:
        raise input_blocked_error(exc) from exc
    except LLMError as exc:
        error = llm_http_error("estimate", exc)
        if error is None:
            raise
        raise error from exc
