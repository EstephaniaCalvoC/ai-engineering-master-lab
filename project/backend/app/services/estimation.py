import asyncio

from pydantic import ValidationError
from redis.exceptions import RedisError
from structlog.contextvars import bound_contextvars

from app.config import get_cache_settings, get_service_settings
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
from app.services.estimate_cache import (
    CachedEstimate,
    EstimateCache,
    build_estimate_cache,
    short_cache_key,
)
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

# Exact-match cache (D6, D7). None when REDIS_URL is empty, which turns the cache off
cache: EstimateCache | None = build_estimate_cache(get_cache_settings())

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


def log_cache_failure(operation: str, exc: Exception) -> None:
    # Only the error type: a Redis error message can carry the connection details
    logger.warning(
        "estimate_cache_failed", operation=operation, error_type=type(exc).__name__
    )


def read_cache(request: EstimationRequest) -> CachedEstimate | None:
    """Return the cached estimate, or None on a miss. A failing cache counts as a miss, so
    the request goes on to the LLM (S4-011)."""
    if cache is None:
        return None
    try:
        return cache.get(request, ACTIVE_PROMPT_VERSION)
    except (RedisError, ValidationError) as exc:
        # An invalid entry is a miss too: the next stored answer overwrites it
        log_cache_failure("get", exc)
        return None


def write_cache(request: EstimationRequest, estimate: CachedEstimate) -> None:
    if cache is None:
        return
    try:
        cache.set(request, ACTIVE_PROMPT_VERSION, estimate)
    except RedisError as exc:
        # The answer is already computed, so the caller still gets it
        log_cache_failure("set", exc)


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
            log_served(request, result)
            return result
        finally:
            span.end()


def log_served(request: EstimationRequest, result: dict) -> None:
    """One event for each estimate served, with its source and cost (S4-012).

    The request ID and the prompt version come from the logging context. No description
    or reply is logged: the cache key is a short hash of the description.
    """
    calls = result["llm_calls"]
    costs = [call.cost_usd for call in calls]
    logger.info(
        "estimate_served",
        source=result["source"],
        cache_key=short_cache_key(request, ACTIVE_PROMPT_VERSION),
        llm_calls=len(calls),
        # None when any call's cost is unknown, so an unknown cost is never shown as zero
        cost_usd=None if None in costs else round(sum(costs), 10),
        fallback_used=result["fallback_used"],
    )


def build_result(
    request: EstimationRequest,
    estimate: EstimationOutputData,
    *,
    source: str,
    model: str,
    provider: str,
    fallback_used: bool,
    calls: list[LLMCallRecord | None],
) -> dict:
    """The response for one request. The narrative and the view are built here, for each
    request, so they are never read from the cache (D6, D11)."""
    return {
        "estimation": render_estimation(estimate, request.applied_detail_level),
        "estimation_output_data": estimate,
        "output_format": request.output_format,
        "detail_level": request.applied_detail_level,
        "source": source,
        "model": model,
        "provider": provider,
        "system_prompt_version": ACTIVE_PROMPT_VERSION,
        "fallback_used": fallback_used,
        "llm_calls": [call for call in calls if call is not None],
    }


async def _generate_estimation(request: EstimationRequest) -> dict:
    cached = read_cache(request)
    if cached is not None:
        # A hit makes no LLM call, and this request did not use the fallback either
        return build_result(
            request,
            cached.estimation_output_data,
            source="cache",
            model=cached.model,
            provider=cached.provider,
            fallback_used=False,
            calls=[],
        )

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

    # Only a reply that passed validation gets here. Errors and invalid replies raise
    # before this point, so they are never stored. A fallback answer is stored too (D8).
    write_cache(
        request,
        CachedEstimate(
            estimation_output_data=result.data,
            model=result.model,
            provider=result.provider,
        ),
    )

    return build_result(
        request,
        result.data,
        source="llm",
        model=result.model,
        provider=result.provider,
        fallback_used=fallback_used,
        calls=calls,
    )
