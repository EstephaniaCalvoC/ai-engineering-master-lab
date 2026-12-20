import asyncio
import sys

from pydantic import ValidationError
from redis.exceptions import RedisError
from structlog.contextvars import bound_contextvars

from app.config import get_cache_settings, get_service_settings
from app.config.logger import get_logger
from app.config.pricing import PriceCatalog
from app.guardrails.input import check_input
from app.guardrails.output import is_out_of_scope, out_of_scope_message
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
    build_estimate_cache,
    short_cache_key,
)
from app.services.llm import (
    LLMAdapter,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMResult,
    LLMSchemaMismatch,
    LLMUnavailable,
    Message,
    build_adapter,
)
from app.services.llm.logged_adapter import LoggedAdapter
from app.services.narrative import render_estimation
from app.services.semantic_cache import (
    MISS,
    SemanticLookup,
    build_semantic_cache,
)

logger = get_logger(__name__)

# Failures that move on to the fallback: provider errors, and invalid replies that asking
# again cannot fix. A reply that breaks the schema is asked again first (see
# generate_with_feedback), and only reaches the fallback once those re-prompts are used up.
FALLBACK_ERRORS = (LLMRateLimited, LLMUnavailable, LLMInvalidResponse)

# Times a schema-breaking reply is sent back to the same provider with its errors
MAX_RE_PROMPTS = 2

# Built on first use, not at import, so importing this module needs no environment: the
# settings are read, the price file is loaded and the adapters and caches are built the
# first time one of these names is read (module __getattr__, PEP 562). Code in this
# module reads them through `this`, because a bare name never reaches __getattr__.
# A reload starts clean, so the names are dropped before anything is rebuilt.
LAZY_NAMES = (
    "settings",
    "prices",
    "llm",
    "fallback_llm",
    "MAIN_MODEL",
    "FALLBACK_MODEL",
    "cache",
    "semantic_cache",
)
for _name in LAZY_NAMES:
    globals().pop(_name, None)

this = sys.modules[__name__]


def build_services() -> None:
    settings = get_service_settings()
    # The app doesn't start with a missing or invalid price file: main.py reads `llm` at
    # startup, which builds all of this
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
    # The configured models are part of the key, so changing either one starts a clean cache
    main_model = llm.model
    fallback_model = fallback_llm.model if fallback_llm else None
    built = {
        "settings": settings,
        "prices": prices,
        "llm": llm,
        "fallback_llm": fallback_llm,
        "MAIN_MODEL": main_model,
        "FALLBACK_MODEL": fallback_model,
        "cache": build_estimate_cache(
            get_cache_settings(), main_model=main_model, fallback_model=fallback_model
        ),
        # Semantic cache (S4-O1-B), checked after an exact-match miss. None when it is off.
        "semantic_cache": build_semantic_cache(
            get_cache_settings(), main_model=main_model, fallback_model=fallback_model
        ),
    }
    # Names a test already replaced are kept
    for name, value in built.items():
        globals().setdefault(name, value)


def __getattr__(name: str):
    if name not in LAZY_NAMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    build_services()
    return globals()[name]


# Loaded once at import, so a missing or invalid prompt template fails at startup
check_prompt_version(ACTIVE_PROMPT_VERSION)


def log_fallback(exc: Exception) -> None:
    logger.warning(
        "llm_fallback_triggered",
        from_provider=this.llm.provider,
        from_model=this.llm.model,
        to_provider=this.fallback_llm.provider,
        to_model=this.fallback_llm.model,
        error_type=type(exc).__name__,
    )


def log_reprompt(adapter: LLMAdapter, exc: LLMSchemaMismatch, number: int) -> None:
    # Only the error type: the message can quote the reply
    logger.info(
        "llm_reprompt",
        provider=adapter.provider,
        model=adapter.model,
        reprompt=number,
        error_type=type(exc).__name__,
    )


def with_feedback(user_message: str, feedback: str) -> str:
    return (
        f"{user_message}\n\n"
        "Your previous reply was rejected for these reasons:\n"
        f"{feedback}\n"
        "Return the whole estimate again, with these problems fixed."
    )


async def generate_with_feedback(
    adapter: LLMAdapter,
    system_prompt: str,
    user_message: str,
    calls: list[LLMCallRecord | None],
    history: list[Message] | None = None,
) -> LLMResult[EstimationOutputData]:
    """Ask for an estimate. A reply that breaks the schema or one of its rules is sent
    back with the errors, up to MAX_RE_PROMPTS times. Each failed attempt that is asked
    again is added to `calls`. The last failure is raised, and the caller records it."""
    reprompts = 0
    message = user_message
    while True:
        try:
            # history is only sent in a session, so a plain call keeps its signature
            extra = {"history": history} if history else {}
            return await adapter.generate(
                system_prompt, message, EstimationOutputData, **extra
            )
        except LLMSchemaMismatch as exc:
            if reprompts == MAX_RE_PROMPTS:
                raise
            reprompts += 1
            calls.append(exc.call)
            log_reprompt(adapter, exc, reprompts)
            message = with_feedback(user_message, exc.feedback)


def log_cache_failure(operation: str, exc: Exception) -> None:
    # Only the error type: a Redis error message can carry the connection details
    logger.warning(
        "estimate_cache_failed", operation=operation, error_type=type(exc).__name__
    )


def read_cache(
    request: EstimationRequest, prompt_version: str = ACTIVE_PROMPT_VERSION
) -> CachedEstimate | None:
    """Return the cached estimate, or None on a miss. A failing cache counts as a miss, so
    the request goes on to the LLM (S4-011)."""
    if this.cache is None:
        return None
    try:
        return this.cache.get(request, prompt_version)
    except (RedisError, ValidationError) as exc:
        # An invalid entry is a miss too: the next stored answer overwrites it
        log_cache_failure("get", exc)
        return None


def write_cache(
    request: EstimationRequest,
    estimate: CachedEstimate,
    prompt_version: str = ACTIVE_PROMPT_VERSION,
) -> None:
    if this.cache is None:
        return
    try:
        this.cache.set(request, prompt_version, estimate)
    except RedisError as exc:
        # The answer is already computed, so the caller still gets it
        log_cache_failure("set", exc)


async def read_semantic(
    request: EstimationRequest, prompt_version: str = ACTIVE_PROMPT_VERSION
) -> SemanticLookup:
    """Look for a similar description. A failing semantic cache counts as a miss."""
    semantic_cache = this.semantic_cache
    if semantic_cache is None:
        return MISS
    lookup = await semantic_cache.lookup(request, prompt_version)
    if lookup.distance is not None:
        # Only numbers: this is the data for tuning SEMANTIC_CACHE_MAX_DISTANCE
        logger.info(
            "semantic_cache_lookup",
            mode=semantic_cache.mode,
            distance=round(lookup.distance, 4),
            max_distance=semantic_cache.max_distance,
            would_hit_if_on=lookup.would_hit,
            hit=lookup.is_hit,
        )
    return lookup


async def write_semantic(
    request: EstimationRequest,
    estimate: CachedEstimate,
    lookup: SemanticLookup,
    prompt_version: str = ACTIVE_PROMPT_VERSION,
) -> None:
    if this.semantic_cache is not None:
        await this.semantic_cache.store(
            request, prompt_version, estimate, lookup.vector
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
                    "estimation_output_data": (
                        result["estimation_output_data"].model_dump(mode="json")
                        if result["estimation_output_data"]
                        else None
                    ),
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
        cache_key=short_cache_key(
            request,
            ACTIVE_PROMPT_VERSION,
            main_model=this.MAIN_MODEL,
            fallback_model=this.FALLBACK_MODEL,
        ),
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
    prompt_version: str = ACTIVE_PROMPT_VERSION,
) -> dict:
    """The response for one request. The narrative and the view are built here, for each
    request, so they are never read from the cache (D6, D11)."""
    if is_out_of_scope(estimate):
        # No numbers are shown for an estimate the model does not trust
        return {
            "status": "out_of_scope",
            "estimation": out_of_scope_message(estimate),
            "estimation_output_data": None,
            "output_format": request.output_format,
            "detail_level": request.applied_detail_level,
            "source": source,
            "model": model,
            "provider": provider,
            "system_prompt_version": prompt_version,
            "fallback_used": fallback_used,
            "llm_calls": [call for call in calls if call is not None],
        }
    return {
        "status": "estimated",
        "estimation": render_estimation(estimate, request.applied_detail_level),
        "estimation_output_data": estimate,
        "output_format": request.output_format,
        "detail_level": request.applied_detail_level,
        "source": source,
        "model": model,
        "provider": provider,
        "system_prompt_version": prompt_version,
        "fallback_used": fallback_used,
        "llm_calls": [call for call in calls if call is not None],
    }


async def _generate_estimation(request: EstimationRequest) -> dict:
    # Before the cache: a blocked description is never looked up, answered or stored
    check_input(request.description)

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

    semantic = await read_semantic(request)
    if semantic.is_hit and semantic.nearest is not None:
        return build_result(
            request,
            semantic.nearest.estimation_output_data,
            source="semantic_cache",
            model=semantic.nearest.model,
            provider=semantic.nearest.provider,
            fallback_used=False,
            calls=[],
        )

    # Always detailed (D11): the user's level only shapes the narrative built below
    system_prompt, user_message = render_estimation_prompt(
        request, ACTIVE_PROMPT_VERSION, DetailLevel.DETAILED
    )

    fallback_used = False
    # One record per attempt, in order, re-prompts included. None comes from an adapter
    # that is not logged.
    calls: list[LLMCallRecord | None] = []
    try:
        result = await generate_with_feedback(
            this.llm, system_prompt, user_message, calls
        )
    except FALLBACK_ERRORS as exc:
        if this.fallback_llm is None:
            raise
        log_fallback(exc)
        calls.append(exc.call)
        result = await generate_with_feedback(
            this.fallback_llm, system_prompt, user_message, calls
        )
        fallback_used = True
    calls.append(result.call)

    # Only a reply that passed validation gets here. Errors and invalid replies raise
    # before this point, so they are never stored. A fallback answer is stored too (D8).
    stored = CachedEstimate(
        estimation_output_data=result.data,
        model=result.model,
        provider=result.provider,
    )
    write_cache(request, stored)
    await write_semantic(request, stored, semantic)

    return build_result(
        request,
        result.data,
        source="llm",
        model=result.model,
        provider=result.provider,
        fallback_used=fallback_used,
        calls=calls,
    )
