import asyncio

from structlog.contextvars import bound_contextvars

from app.config import get_service_settings
from app.config.logger import get_logger
from app.config.pricing import PriceCatalog
from app.observability.spans import AppSpan
from app.prompts.loader import (
    ACTIVE_PROMPT_VERSION,
    check_prompt_version,
    render_estimation_prompt,
)
from app.schemas.estimation import (
    DetailLevel,
    EstimationOutputData,
    EstimationRequest,
)
from app.schemas.llm_call import LLMCallRecord
from app.services.llm import (
    LLMRateLimited,
    LLMUnavailable,
    build_adapter,
)
from app.services.llm.logged_adapter import LoggedAdapter
from app.services.narrative import render_estimation

logger = get_logger(__name__)
settings = get_service_settings()

# Provider failures that trigger the fallback. Invalid replies do not, so a bad reply
# from the main provider is reported instead of being retried on another provider.
FALLBACK_ERRORS = (LLMRateLimited, LLMUnavailable)

# Loaded at import too: the app doesn't start with a missing or invalid price file
prices = PriceCatalog(settings.MODEL_PRICES_FILE)

llm = LoggedAdapter(
    build_adapter(
        provider=settings.MAIN_LLM_PROVIDER,
        model=settings.MAIN_LLM_MODEL,
        api_key=settings.main_api_key.get_secret_value(),
        max_output_tokens=settings.MAX_OUTPUT_TOKENS,
        max_retries=settings.LLM_MAX_RETRIES,
    ),
    prices=prices,
    fallback_used=False,
)

fallback_llm = (
    LoggedAdapter(
        build_adapter(
            provider=settings.FALLBACK_LLM_PROVIDER,
            model=settings.FALLBACK_LLM_MODEL,
            api_key=settings.fallback_api_key.get_secret_value(),
            max_output_tokens=settings.MAX_OUTPUT_TOKENS,
            max_retries=settings.LLM_MAX_RETRIES,
        ),
        prices=prices,
        fallback_used=True,
    )
    if settings.FALLBACK_LLM_PROVIDER
    and settings.FALLBACK_LLM_MODEL
    and settings.fallback_api_key
    else None
)

# Loaded once at import, so a missing or invalid prompt template fails at startup
check_prompt_version(ACTIVE_PROMPT_VERSION)


def log_fallback(exc: Exception) -> None:
    logger.warning(
        "llm_fallback_triggered",
        from_provider=llm.provider,
        from_model=llm.model,
        to_provider=fallback_llm.provider,
        to_model=fallback_llm.model,
        error_type=type(exc).__name__,
    )


async def generate_estimation(request: EstimationRequest) -> dict:
    # Added to every log of this call
    with bound_contextvars(operation="estimate", prompt_version=ACTIVE_PROMPT_VERSION):
        span = AppSpan("estimate")
        span.set_input(request.description)
        try:
            with span.activate():
                result = await _generate_estimation(request)
        except asyncio.CancelledError:
            span.cancelled()
            raise
        except Exception as exc:
            span.failed(exc)
            raise
        else:
            span.set(fallback_used=result["fallback_used"])
            # Without llm_calls: each call already has its own llm_call span
            output = {key: value for key, value in result.items() if key != "llm_calls"}
            span.set_output(
                {
                    **output,
                    "estimation_output_data": result[
                        "estimation_output_data"
                    ].model_dump(mode="json"),
                }
            )
            span.completed()
            return result
        finally:
            span.end()


async def _generate_estimation(request: EstimationRequest) -> dict:
    # Always detailed (D11): the user's level only shapes the narrative built below
    system_prompt, user_message = render_estimation_prompt(
        request, ACTIVE_PROMPT_VERSION, DetailLevel.DETAILED
    )

    fallback_used = False
    # One record per attempt, in order. None comes from an adapter that is not logged.
    calls: list[LLMCallRecord | None] = []
    try:
        result = await llm.generate(system_prompt, user_message, EstimationOutputData)
    except FALLBACK_ERRORS as exc:
        if fallback_llm is None:
            raise
        log_fallback(exc)
        calls.append(exc.call)
        result = await fallback_llm.generate(
            system_prompt, user_message, EstimationOutputData
        )
        fallback_used = True
    calls.append(result.call)

    estimate = result.data
    return {
        "estimation": render_estimation(estimate, request.applied_detail_level),
        "estimation_output_data": estimate,
        "output_format": request.output_format,
        "detail_level": request.applied_detail_level,
        # Always the LLM until the exact-match cache is added
        "source": "llm",
        "model": result.model,
        "provider": result.provider,
        "system_prompt_version": ACTIVE_PROMPT_VERSION,
        "fallback_used": fallback_used,
        "llm_calls": [call for call in calls if call is not None],
    }
