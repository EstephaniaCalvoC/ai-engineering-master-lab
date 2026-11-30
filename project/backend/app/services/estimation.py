import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field

from structlog.contextvars import bound_contextvars

from app.config import get_service_settings
from app.config.logger import get_logger
from app.config.pricing import PriceCatalog
from app.context.estimation.estimation_system_prompt import (
    ACTIVE_PROMPT_VERSION,
    build_system_prompt,
    load_system_prompt,
)
from app.observability.spans import AppSpan
from app.schemas.estimation import EstimationOutputData
from app.schemas.llm_call import LLMCallRecord
from app.services.llm import (
    LLMAdapter,
    LLMRateLimited,
    LLMUnavailable,
    Message,
    StreamStats,
    build_adapter,
)
from app.services.llm.logged_adapter import LoggedAdapter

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

# Loaded once at import, so a missing or invalid prompt file fails at startup
active_prompt = load_system_prompt(ACTIVE_PROMPT_VERSION)


def format_hours(hours: float) -> str:
    # 40.0 -> "40", 17.5 -> "17.5"
    return f"{hours:g}"


def render_estimation(estimate: EstimationOutputData) -> str:
    """Render the structured estimate as the plain-text `estimation` field."""
    # Tasks are numbered continuously across phases
    n = 0
    phase_blocks = []
    for phase in estimate.phases:
        # Without the blank line, Markdown joins a list that does not start at 1 to the
        # phase line
        lines = [f"**{phase.name}** ({format_hours(phase.hours)} hours)", ""]
        for task in phase.tasks:
            n += 1
            lines.append(
                f"{n}. {task.name} ({task.role}): {format_hours(task.hours)} hours"
            )
        phase_blocks.append("\n".join(lines))
    tasks = "\n\n".join(phase_blocks)
    team = " + ".join(
        f"{member.count} × {member.role}" + (" (part-time)" if member.part_time else "")
        for member in estimate.team
    )
    duration = estimate.duration
    weeks = (
        f"{duration.min_weeks} weeks"
        if duration.min_weeks == duration.max_weeks
        else f"{duration.min_weeks}–{duration.max_weeks} weeks"
    )
    # A blank line between the totals, so Markdown shows each on its own line
    return (
        "## Estimate\n"
        "### Task breakdown:\n"
        f"{tasks}\n\n"
        f"**Task hours: {format_hours(estimate.task_hours)} hours**\n\n"
        f"**Contingency ({estimate.contingency.percent:g}%): "
        f"{format_hours(estimate.contingency_hours)} hours**\n"
        f"{estimate.contingency.reason}\n\n"
        f"**Total estimate: {format_hours(estimate.total_hours)} hours**\n\n"
        f"**Recommended team: {team}**\n\n"
        f"**Estimated duration: {weeks}**\n"
    )


def log_fallback(exc: Exception) -> None:
    logger.warning(
        "llm_fallback_triggered",
        from_provider=llm.provider,
        from_model=llm.model,
        to_provider=fallback_llm.provider,
        to_model=fallback_llm.model,
        error_type=type(exc).__name__,
    )


async def generate_estimation(transcription: str) -> dict:
    # Added to every log of this call
    with bound_contextvars(operation="estimate", prompt_version=active_prompt.version):
        span = AppSpan("estimate")
        span.set_input(transcription)
        try:
            with span.activate():
                result = await _generate_estimation(transcription)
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


async def _generate_estimation(transcription: str) -> dict:
    system_prompt = build_system_prompt(active_prompt)

    fallback_used = False
    # One record per attempt, in order. None comes from an adapter that is not logged.
    calls: list[LLMCallRecord | None] = []
    try:
        result = await llm.generate(system_prompt, transcription, EstimationOutputData)
    except FALLBACK_ERRORS as exc:
        if fallback_llm is None:
            raise
        log_fallback(exc)
        calls.append(exc.call)
        result = await fallback_llm.generate(
            system_prompt, transcription, EstimationOutputData
        )
        fallback_used = True
    calls.append(result.call)

    estimate = result.data
    return {
        "estimation": render_estimation(estimate),
        "estimation_output_data": estimate,
        "model": result.model,
        "provider": result.provider,
        "system_prompt_version": active_prompt.version,
        "fallback_used": fallback_used,
        "llm_calls": [call for call in calls if call is not None],
    }


@dataclass
class StreamRoute:
    """Which provider produced a stream. Filled in while the stream runs, so the caller
    can report it after the last piece."""

    provider: str = ""
    model: str = ""
    fallback_used: bool = False
    # One record per attempt, in order, added as each attempt ends
    calls: list[LLMCallRecord] = field(default_factory=list)


async def _recorded_stream(
    adapter: LLMAdapter, system_prompt: str, messages: list[Message], route: StreamRoute
) -> AsyncIterator[str]:
    """Stream one attempt, and add its record to `route` however it ends."""
    stats = StreamStats()
    try:
        async with aclosing(adapter.stream(system_prompt, messages, stats)) as reply:
            async for piece in reply:
                yield piece
    finally:
        if stats.record is not None:
            route.calls.append(stats.record)


async def stream_with_fallback(
    system_prompt: str, messages: list[Message], route: StreamRoute
) -> AsyncIterator[str]:
    """Stream the plain-text reply piece by piece, and record the provider in `route`.

    Fallback rule (D6): switch to the fallback provider only if the main stream fails
    before it yields its first piece. Once a piece has reached the caller, a failure is
    raised as is, so two providers' output is never mixed in one reply.
    """
    route.provider, route.model, route.fallback_used = llm.provider, llm.model, False
    piece_sent = False
    try:
        async with aclosing(
            _recorded_stream(llm, system_prompt, messages, route)
        ) as reply:
            async for piece in reply:
                piece_sent = True
                yield piece
    except FALLBACK_ERRORS as exc:
        if piece_sent or fallback_llm is None:
            raise
        log_fallback(exc)
        route.provider = fallback_llm.provider
        route.model = fallback_llm.model
        route.fallback_used = True
        async with aclosing(
            _recorded_stream(fallback_llm, system_prompt, messages, route)
        ) as reply:
            async for piece in reply:
                yield piece


async def stream_estimation_text(transcription: str) -> AsyncIterator[str]:
    """Stream the plain-text estimation reply piece by piece (see stream_with_fallback)."""
    async with aclosing(
        stream_with_fallback(
            build_system_prompt(active_prompt),
            [{"role": "user", "content": transcription}],
            StreamRoute(),
        )
    ) as reply:
        async for piece in reply:
            yield piece
