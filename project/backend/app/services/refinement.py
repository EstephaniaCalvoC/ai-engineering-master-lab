import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

from opentelemetry import trace
from structlog.contextvars import bind_contextvars

from app.config import get_service_settings
from app.config.logger import get_logger
from app.context.refinement.refinement_prompt import (
    ACTIVE_REFINEMENT_PROMPT_VERSION,
    load_refinement_prompt,
)
from app.observability.spans import AppSpan, iterate_in_span
from app.schemas.chat import (
    ChatDelta,
    ChatEvent,
    ChatFinal,
    ChatRequest,
)
from app.services.chat_sessions import ChatSession, session_store
from app.services.estimation import StreamRoute, stream_with_fallback
from app.services.llm import LLMInvalidResponse, Message

logger = get_logger(__name__)

STATUS_PREFIX = "STATUS:"
STATUSES = ("questions", "context")
# A status line longer than this is not a status line. Stop buffering instead of holding the whole reply.
MAX_STATUS_LINE_CHARS = 100
# Added to the system prompt in the last round. It stays out of the conversation, so the
# transcription and the answers cannot pass as it.
FINAL_ROUND_NOTICE = (
    "\n## Final round notice\n\n"
    "This is the final round. Reply with `STATUS: context`.\n"
)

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


def _require_context(status: str) -> None:
    # No round is left to answer more questions. The status is read before any text is
    # sent, so the user sees only the error.
    if status != "context":
        raise LLMInvalidResponse("Refinement reply asks questions in the final round")


class ChatRejected(Exception):
    """A round that cannot start. The message is safe to show to the user."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class ChatTurn:
    """One round about to run: the session it holds and the user's new message."""

    def __init__(self, session: ChatSession, user_text: str):
        self.session = session
        self.user_text = user_text
        self._released = False
        # True once the round succeeded and was saved
        self.finished = False
        session.busy = True

    def release(self) -> None:
        # Only once, so a late call cannot free a session that a newer round holds
        if not self._released:
            self._released = True
            self.session.busy = False


def open_turn(request: ChatRequest) -> ChatTurn:
    """Find or create the session for a round, and reserve it. Raises ChatRejected.

    A new session is stored only when its first round succeeds.
    """
    if request.session_id is None:
        return ChatTurn(ChatSession(), request.transcription)

    session = session_store.get(request.session_id)
    if session is None:
        raise ChatRejected(
            404,
            "session_not_found",
            "This conversation does not exist or has expired. Start a new one.",
        )
    if session.closed:
        raise ChatRejected(
            409,
            "session_closed",
            "This conversation already has its project context. Start a new one.",
        )
    if session.busy:
        raise ChatRejected(
            409, "session_busy", "The previous message is still being answered."
        )
    # The maximum covers all the user's text, to limit prompt size and cost. The model's
    # replies do not count: the round limit and MAX_OUTPUT_TOKENS bound them.
    limit = get_service_settings().MAX_TRANSCRIPTION_LENGTH
    if session.user_text_length + len(request.answer) > limit:
        raise ChatRejected(
            422,
            "too_long",
            f"transcription and answers must not be longer than {limit} characters",
        )
    return ChatTurn(session, request.answer)


async def stream_refinement_chat(turn: ChatTurn) -> AsyncIterator[ChatEvent]:
    """Run one refinement round (D5) and stream it.

    The model receives the whole conversation. It is saved only if the round succeeds, so
    after a failure the client can send the same request again.

    The STATUS line is read before anything is yielded, so the text the user sees never
    includes it. The rest of the reply is yielded as ChatDelta events, and the stream ends
    with one ChatFinal event. Provider and parsing failures raise LLMError subclasses.
    """
    try:
        # Added to every later log of this request. Not unbound: an async generator can be
        # closed from another context, and the next request clears it.
        bind_contextvars(operation="chat", prompt_version=active_prompt.version)
        # The session ID groups the traces of all the rounds of a conversation
        span = AppSpan("chat_round", session_id=turn.session.id)
        span.set_input(turn.user_text)
        reply: list[str] = []
        try:
            async with aclosing(_run_round(turn)) as events:
                async for event in iterate_in_span(span, events):
                    if isinstance(event, ChatDelta):
                        reply.append(event.text)
                    else:
                        # Marked before the last yield, which the caller may not resume
                        span.set(fallback_used=event.fallback_used)
                        span.completed()
                    yield event
        except (asyncio.CancelledError, GeneratorExit):
            if not turn.finished:
                span.cancelled()
            raise
        except Exception as exc:
            # Includes a reply the app rejects, even though its llm_call was cancelled
            span.failed(exc)
            raise
        finally:
            span.set_output("".join(reply) or None)
            span.end()
    finally:
        turn.release()


async def _run_round(turn: ChatTurn) -> AsyncIterator[ChatEvent]:
    session = turn.session
    round_number = session.completed_rounds + 1
    trace.get_current_span().set_attribute("round", round_number)
    final_round = round_number >= get_service_settings().MAX_CLARIFICATION_ROUNDS
    system_prompt = active_prompt.template
    if final_round:
        system_prompt += FINAL_ROUND_NOTICE
    messages: list[Message] = [
        *session.messages,
        {"role": "user", "content": turn.user_text},
    ]

    route = StreamRoute()
    buffered = ""
    status: str | None = None
    body: list[str] = []

    # Closed on exit, so a rejected or abandoned reply is logged right away
    async with aclosing(stream_with_fallback(system_prompt, messages, route)) as reply:
        async for piece in reply:
            if status is None:
                buffered += piece
                parsed = parse_status_line(buffered, end_of_reply=False)
                if parsed is None:
                    continue
                # The text after the status line may already be in the buffer
                status, piece = parsed
                if final_round:
                    _require_context(status)
            if not body:
                # Blank lines between the status line and the text are not shown
                piece = piece.lstrip()
            if piece:
                body.append(piece)
                yield ChatDelta(text=piece)

    if status is None:
        # The reply ended before a line break, so the whole buffer is the status line
        status, _ = parse_status_line(buffered, end_of_reply=True)
        if final_round:
            _require_context(status)

    project_context = "".join(body)
    if status == "context" and not project_context.strip():
        raise LLMInvalidResponse(
            "Refinement reply has the context status but no project context"
        )
    # The reply is stored with its status line, as the model wrote it, so earlier turns
    # show the format the prompt asks for
    session.messages = [
        *messages,
        {
            "role": "assistant",
            "content": f"{STATUS_PREFIX} {status}\n{project_context}",
        },
    ]
    session.closed = status == "context"
    session_store.save(session)
    turn.finished = True
    trace.get_current_span().set_attribute("status", status)
    # Released before the final event, so the client can send its answer right away
    turn.release()
    logger.info(
        "refinement_round_finished",
        round=round_number,
        status=status,
        provider=route.provider,
        model=route.model,
        fallback_used=route.fallback_used,
    )
    yield ChatFinal(
        session_id=session.id,
        round=round_number,
        status=status,
        project_context=project_context if status == "context" else None,
        model=route.model,
        provider=route.provider,
        fallback_used=route.fallback_used,
        llm_calls=route.calls,
    )
