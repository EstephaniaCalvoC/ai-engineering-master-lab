from collections.abc import AsyncIterator

from app.config.logger import get_logger
from app.context.refinement.refinement_prompt import (
    ACTIVE_REFINEMENT_PROMPT_VERSION,
    load_refinement_prompt,
)
from app.schemas.chat import ChatDelta, ChatEvent, ChatFinal
from app.services.estimation import StreamRoute, stream_with_fallback
from app.services.llm import LLMInvalidResponse

logger = get_logger(__name__)

STATUS_PREFIX = "STATUS:"
STATUSES = ("questions", "context")
# A status line longer than this is not a status line. Stop buffering instead of holding the whole reply.
MAX_STATUS_LINE_CHARS = 100

# Loaded once at import, so a missing or invalid prompt file fails at startup
active_prompt = load_refinement_prompt(ACTIVE_REFINEMENT_PROMPT_VERSION)


def parse_status_line(buffered: str, *, end_of_reply: bool) -> tuple[str, str] | None:
    """Read the STATUS line at the start of the reply (D10).

    Returns (status, text after the line) once the line is complete, or None while more
    text is needed. Raises LLMInvalidResponse when the reply does not start with a valid
    status line. Pass end_of_reply=True once the provider has finished, so the buffered
    text is all there is.
    """
    text = buffered.lstrip()
    if not STATUS_PREFIX.startswith(text[: len(STATUS_PREFIX)]):
        raise LLMInvalidResponse("Refinement reply does not start with a STATUS line")

    newline = text.find("\n")
    if newline == -1:
        if end_of_reply:
            line, rest = text, ""
        elif len(text) > MAX_STATUS_LINE_CHARS:
            raise LLMInvalidResponse("Refinement reply has no STATUS line ending")
        else:
            return None
    else:
        line, rest = text[:newline], text[newline + 1 :]

    status = line[len(STATUS_PREFIX) :].strip()
    if status not in STATUSES:
        raise LLMInvalidResponse(
            f"Refinement reply has an invalid STATUS line: {line!r}"
        )
    return status, rest


async def stream_refinement_chat(transcription: str) -> AsyncIterator[ChatEvent]:
    """Run one refinement round (D5) and stream it.

    The STATUS line is read before anything is yielded, so the text the user sees never
    includes it. The rest of the reply is yielded as ChatDelta events, and the stream ends
    with one ChatFinal event. Provider and parsing failures raise LLMError subclasses.
    """
    route = StreamRoute()
    buffered = ""
    status: str | None = None
    body: list[str] = []

    async for piece in stream_with_fallback(
        active_prompt.template, transcription, route
    ):
        if status is None:
            buffered += piece
            parsed = parse_status_line(buffered, end_of_reply=False)
            if parsed is None:
                continue
            # The text after the status line may already be in the buffer
            status, piece = parsed
        if not body:
            # Blank lines between the status line and the text are not shown
            piece = piece.lstrip()
        if piece:
            body.append(piece)
            yield ChatDelta(text=piece)

    if status is None:
        # The reply ended before a line break, so the whole buffer is the status line
        status, _ = parse_status_line(buffered, end_of_reply=True)

    project_context = "".join(body)
    if status == "context" and not project_context.strip():
        raise LLMInvalidResponse(
            "Refinement reply has the context status but no project context"
        )
    # Logs the prompt version and route only, never the transcription or the reply
    logger.info(
        "Refinement round finished: prompt_version=%s status=%s provider=%s model=%s fallback_used=%s",
        active_prompt.version,
        status,
        route.provider,
        route.model,
        route.fallback_used,
    )
    yield ChatFinal(
        status=status,
        project_context=project_context if status == "context" else None,
        model=route.model,
        provider=route.provider,
        fallback_used=route.fallback_used,
    )
