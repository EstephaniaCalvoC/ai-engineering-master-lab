"""One turn of a session estimate (S5-005-B).

It reuses the pieces of the stateless pipeline in `estimation.py` (adapters, fallback,
re-prompts, guardrails, narrative) and adds the session: the history goes to the LLM, and
after a valid reply the turn is saved and the project metadata is updated.

Decisions: prompt v2 (D6) and one lock per session (D9). The caches (exact and semantic) are
used on the first turn only, when there is no history or metadata, so the answer depends on
the description alone, which is what the key holds. Later turns always call the LLM.
"""

from structlog.contextvars import bound_contextvars

from app.config.logger import get_logger
from app.guardrails.input import check_input
from app.prompts.loader import render_estimation_prompt
from app.schemas.estimation import DetailLevel, EstimationRequest
from app.schemas.llm_call import LLMCallRecord
from app.services import estimation
from app.services.estimate_cache import CachedEstimate
from app.services.metadata_extractor import extract_metadata
from app.services.sessions import SavedTurn, Session, now

logger = get_logger(__name__)

# The estimation prompt of sessions. The stateless endpoint stays on ACTIVE_PROMPT_VERSION.
SESSION_PROMPT_VERSION = "v2"


async def generate_session_estimate(
    session: Session,
    request: EstimationRequest,
    user_text: str,
    attachment_count: int = 0,
    transcript: str | None = None,
    attachment_names: list[str] | None = None,
) -> dict:
    """Run one turn and return the usual estimate result plus `project_metadata`,
    `turn_number` and `metadata_updated`.

    `request` carries the validated fields of the turn. `user_text` is what the model
    reads as the project description: the transcript followed by the attachment blocks,
    which can be longer than the description limit, so it is passed apart.
    `attachment_count` is only for the log. `transcript` (what the user typed, without the
    attachment blocks) and `attachment_names` are kept with the saved turn so the client can
    show the conversation again; `transcript` defaults to `user_text`.

    Nothing is saved to the session unless the reply is valid and in scope: an error
    raised by the pipeline leaves the history, the metadata and the turn number as they were.
    """
    # The lock is held for the whole turn, so two requests of one session never interleave
    async with session.lock:
        with bound_contextvars(
            operation="session_estimate", prompt_version=SESSION_PROMPT_VERSION
        ):
            result = await _run_turn(
                session, request, user_text, transcript, attachment_names or []
            )
            log_turn(session, result, attachment_count)
            return result


def log_turn(session: Session, result: dict, attachment_count: int) -> None:
    """One event for each served turn (S5-006-B). The request ID and the prompt version come
    from the logging context. Only ids and counts: no transcript, attachment text or
    reply, and only the first characters of the session id."""
    calls = result["llm_calls"]
    costs = [call.cost_usd for call in calls]
    logger.info(
        "session_turn_served",
        session_id=session.session_id[:8],
        status=result["status"],
        turn_number=result["turn_number"],
        # Messages kept after the sliding window trimmed the oldest turns
        history_messages=len(session.history.messages),
        attachment_count=attachment_count,
        metadata_updated=result["metadata_updated"],
        fallback_used=result["fallback_used"],
        llm_calls=len(calls),
        # None when any call's cost is unknown, so an unknown cost is never shown as zero
        cost_usd=None if None in costs else round(sum(costs), 10),
    )


async def _run_turn(
    session: Session,
    request: EstimationRequest,
    user_text: str,
    transcript: str | None,
    attachment_names: list[str],
) -> dict:
    # Before any LLM call, on the attachments too (D8)
    check_input(user_text)

    # model_copy skips validation on purpose: user_text may exceed the description limit
    turn_request = request.model_copy(update={"description": user_text})
    # Always detailed (D11), as in the stateless endpoint
    system_prompt, user_message = render_estimation_prompt(
        turn_request,
        SESSION_PROMPT_VERSION,
        DetailLevel.DETAILED,
        project_metadata=session.metadata,
    )
    history = session.history.messages

    # The answer of a later turn depends on the history and the metadata, which are not in
    # the key, so only the first turn of a session can be served from the caches
    first_turn = not history and session.turn_number == 0
    cached = None
    semantic = estimation.MISS
    if first_turn:
        cached = estimation.read_cache(turn_request, SESSION_PROMPT_VERSION)
        if cached is None:
            semantic = await estimation.read_semantic(
                turn_request, SESSION_PROMPT_VERSION
            )
            if semantic.is_hit:
                cached = semantic.nearest

    fallback_used = False
    calls: list[LLMCallRecord | None] = []
    if cached is not None:
        # A hit makes no estimation call. The metadata call below still runs.
        response = estimation.build_result(
            turn_request,
            cached.estimation_output_data,
            source="semantic_cache" if semantic.is_hit else "cache",
            model=cached.model,
            provider=cached.provider,
            fallback_used=False,
            calls=calls,
            prompt_version=SESSION_PROMPT_VERSION,
        )
    else:
        try:
            result = await estimation.generate_with_feedback(
                estimation.llm, system_prompt, user_message, calls, history
            )
        except estimation.FALLBACK_ERRORS as exc:
            if estimation.fallback_llm is None:
                raise
            estimation.log_fallback(exc)
            calls.append(exc.call)
            result = await estimation.generate_with_feedback(
                estimation.fallback_llm, system_prompt, user_message, calls, history
            )
            fallback_used = True
        calls.append(result.call)

        if first_turn:
            stored = CachedEstimate(
                estimation_output_data=result.data,
                model=result.model,
                provider=result.provider,
            )
            estimation.write_cache(turn_request, stored, SESSION_PROMPT_VERSION)
            await estimation.write_semantic(
                turn_request, stored, semantic, SESSION_PROMPT_VERSION
            )

        response = estimation.build_result(
            turn_request,
            result.data,
            source="llm",
            model=result.model,
            provider=result.provider,
            fallback_used=fallback_used,
            calls=calls,
            prompt_version=SESSION_PROMPT_VERSION,
        )

    metadata_updated = False
    # An out of scope reply is not a project fact: it is shown, but not remembered
    if response["status"] == "estimated":
        before = session.metadata
        # Fails open: on an error the old metadata comes back and the turn is still saved
        after = await extract_metadata(estimation.llm, before, user_text, calls)
        response["llm_calls"] = [call for call in calls if call is not None]
        # Saved together, after the last await: a cancelled turn leaves no half state
        # The assistant side is the narrative, not the JSON, to keep the tokens low (D7)
        session.history.add_turn(user_message, response["estimation"])
        session.metadata = after
        session.turn_number += 1
        metadata_updated = after != before

    response["project_metadata"] = session.metadata
    response["turn_number"] = session.turn_number
    response["metadata_updated"] = metadata_updated
    if response["status"] == "estimated":
        # Still no await since the history was saved, so the turn is saved all or nothing
        session.turns.append(
            SavedTurn(
                text=user_text if transcript is None else transcript,
                attachments=attachment_names,
                options={
                    "project_type": request.project_type,
                    "detail_level": request.detail_level,
                    "output_format": request.output_format,
                },
                response=response,
            )
        )
        session.updated_at = now()
    return response
