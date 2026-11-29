import asyncio
import importlib
from types import SimpleNamespace
from unittest.mock import ANY

import pytest

from app.config import get_service_settings
from app.context.refinement.refinement_prompt import (
    ACTIVE_REFINEMENT_PROMPT_VERSION,
    load_refinement_prompt,
)
from app.schemas.chat import ChatDelta, ChatFinal, ChatRequest
from app.services.chat_sessions import ChatSessionStore
from app.services.llm import LLMInvalidResponse, LLMUnavailable
from app.services.llm.mock_adapter import FINAL_ROUND_MARKER, MockAdapter
from tests.helpers.llm import FakeAdapter, drain


@pytest.fixture
def chat(estimation_service, monkeypatch):
    # Imported after estimation_service, which builds the adapters from the test settings
    refinement = importlib.import_module("app.services.refinement")

    def run(main, fallback=None, received=None, **request_fields):
        """Run one round. Without request_fields, it is the first round."""
        monkeypatch.setattr(estimation_service, "llm", main)
        monkeypatch.setattr(estimation_service, "fallback_llm", fallback)
        events = [] if received is None else received
        request = ChatRequest(**(request_fields or {"transcription": "A" * 120}))
        turn = refinement.open_turn(request)
        asyncio.run(drain(refinement.stream_refinement_chat(turn), events))
        return events

    # Each test starts with no sessions
    monkeypatch.setattr(refinement, "session_store", ChatSessionStore())
    return SimpleNamespace(run=run, refinement=refinement)


def final(
    status,
    project_context=None,
    model="fake-model",
    provider="fake",
    fallback_used=False,
):
    # model_construct skips validation, so the random ID can match anything
    return ChatFinal.model_construct(
        session_id=ANY,
        round=1,
        status=status,
        project_context=project_context,
        model=model,
        provider=provider,
        fallback_used=fallback_used,
    )


def test_questions_reply_streams_text_without_the_status_line(chat):
    main = FakeAdapter(
        stream_chunks=("STATUS: questions\n", "1. What is ", "the budget?")
    )

    events = chat.run(main)

    assert events == [
        ChatDelta(text="1. What is "),
        ChatDelta(text="the budget?"),
        final("questions"),
    ]


def test_status_line_split_across_chunks_is_read_before_streaming(chat):
    main = FakeAdapter(stream_chunks=("STA", "TUS: que", "stions\n\n", "Hi"))

    events = chat.run(main)

    # The blank line after the status line is not shown
    assert events == [ChatDelta(text="Hi"), final("questions")]


def test_context_reply_streams_markdown_and_returns_it_as_project_context(chat):
    main = FakeAdapter(stream_chunks=("STATUS: context\n", "## Goal\n", "Build a shop"))

    events = chat.run(main)

    assert events[-1] == final("context", project_context="## Goal\nBuild a shop")
    streamed = "".join(event.text for event in events[:-1])
    assert streamed == "## Goal\nBuild a shop"


def test_status_line_without_a_line_break_at_the_end_is_accepted(chat):
    main = FakeAdapter(stream_chunks=("STATUS: questions",))

    assert chat.run(main) == [final("questions")]


def test_reply_without_a_status_line_is_invalid_and_sends_no_text(chat):
    main = FakeAdapter(stream_chunks=("Here are my questions:", "\n1. What?"))

    received = []
    with pytest.raises(LLMInvalidResponse, match="STATUS"):
        chat.run(main, received=received)

    assert received == []


@pytest.mark.parametrize(
    "chunks",
    [
        ("STATUS: maybe\n", "text"),
        ("STATUS: questions now\n", "text"),
        ("STATUS: " + "x" * 200, "\nmore text"),
        ("STATUS: context\n",),
        ("STATUS: context\n", "   \n"),
    ],
)
def test_invalid_status_or_empty_context_is_invalid(chat, chunks):
    with pytest.raises(LLMInvalidResponse):
        chat.run(FakeAdapter(stream_chunks=chunks))


def test_falls_back_when_main_fails_before_the_first_token(chat):
    main = FakeAdapter(error=LLMUnavailable("main down"))
    fallback = FakeAdapter(
        provider="openai",
        model="gpt-4o-fallback",
        stream_chunks=("STATUS: questions\n", "Q1"),
    )

    events = chat.run(main, fallback=fallback)

    assert events == [
        ChatDelta(text="Q1"),
        final(
            "questions",
            model="gpt-4o-fallback",
            provider="openai",
            fallback_used=True,
        ),
    ]


def test_mid_stream_failure_after_the_status_line_is_raised_without_fallback(chat):
    main = FakeAdapter(
        stream_chunks=("STATUS: questions\n", "Hel"),
        mid_stream_error=LLMUnavailable("cut off"),
    )
    fallback = FakeAdapter(provider="openai", stream_chunks=("STATUS: context\n", "x"))

    received = []
    with pytest.raises(LLMUnavailable, match="cut off"):
        chat.run(main, fallback=fallback, received=received)

    assert received == [ChatDelta(text="Hel")]
    assert fallback.stream_calls == []


@pytest.mark.parametrize(
    ("text", "end_of_reply", "expected"),
    [
        ("", False, None),
        ("STA", False, None),
        ("STATUS: questions", False, None),
        ("STATUS: questions\nhi", False, ("questions", "hi")),
        ("  STATUS: context\r\nbody", False, ("context", "body")),
        ("STATUS: questions", True, ("questions", "")),
    ],
)
def test_parse_status_line(chat, text, end_of_reply, expected):
    result = chat.refinement.parse_status_line(text, end_of_reply=end_of_reply)

    assert result == expected


@pytest.mark.parametrize("text", ["", "STA", "Status: questions\n", "STATUS: no\n"])
def test_parse_status_line_rejects_missing_or_invalid_lines(chat, text):
    with pytest.raises(LLMInvalidResponse):
        chat.refinement.parse_status_line(text, end_of_reply=True)


def test_round_sends_the_active_prompt_template_as_system_prompt(chat):
    main = FakeAdapter(stream_chunks=("STATUS: questions\n", "Q1"))

    chat.run(main)

    system_prompt, messages = main.stream_calls[0]
    assert (
        system_prompt
        == load_refinement_prompt(ACTIVE_REFINEMENT_PROMPT_VERSION).template
    )
    assert messages == [{"role": "user", "content": "A" * 120}]


def test_finished_round_logs_prompt_version_and_route_without_the_transcription(
    chat, caplog
):
    main = FakeAdapter(stream_chunks=("STATUS: questions\n", "Q1"))

    with caplog.at_level("INFO", logger="app.services.refinement"):
        chat.run(main)

    messages = [
        r.getMessage() for r in caplog.records if r.name == "app.services.refinement"
    ]
    assert len(messages) == 1
    assert f"prompt_version={ACTIVE_REFINEMENT_PROMPT_VERSION}" in messages[0]
    assert "status=questions" in messages[0]
    assert "A" * 120 not in messages[0]


def questions(text="Q1"):
    return FakeAdapter(stream_chunks=("STATUS: questions\n", text))


def context():
    return FakeAdapter(stream_chunks=("STATUS: context\n", "## Goal"))


def test_later_rounds_send_the_model_the_whole_conversation(chat):
    session_id = chat.run(questions("Budget?"))[-1].session_id
    chat.run(questions("Deadline?"), session_id=session_id, answer="40k")
    main = context()

    events = chat.run(main, session_id=session_id, answer="May")

    assert events[-1].session_id == session_id
    assert events[-1].round == 3
    assert main.stream_calls[0][1] == [
        {"role": "user", "content": "A" * 120},
        {"role": "assistant", "content": "STATUS: questions\nBudget?"},
        {"role": "user", "content": "40k"},
        {"role": "assistant", "content": "STATUS: questions\nDeadline?"},
        {"role": "user", "content": "May"},
    ]


def test_only_the_last_round_adds_the_final_round_notice(chat):
    notice = chat.refinement.FINAL_ROUND_NOTICE
    first, second, third = questions(), questions(), context()

    session_id = chat.run(first)[-1].session_id
    chat.run(second, session_id=session_id, answer="a")
    chat.run(third, session_id=session_id, answer="b")

    assert notice not in first.stream_calls[0][0]
    assert notice not in second.stream_calls[0][0]
    assert third.stream_calls[0][0].endswith(notice)


@pytest.mark.parametrize(
    "chunks", [("STATUS: questions\n", "Q1"), ("STATUS: questions",)]
)
def test_questions_in_the_last_round_are_invalid_and_send_no_text(
    chat, monkeypatch, chunks
):
    monkeypatch.setenv("MAX_CLARIFICATION_ROUNDS", "1")
    get_service_settings.cache_clear()
    received = []

    with pytest.raises(LLMInvalidResponse, match="final round"):
        chat.run(FakeAdapter(stream_chunks=chunks), received=received)

    assert received == []


def test_failed_round_is_not_saved_and_can_be_retried(chat):
    session_id = chat.run(questions("Budget?"))[-1].session_id
    with pytest.raises(LLMUnavailable):
        chat.run(
            FakeAdapter(error=LLMUnavailable("down")),
            session_id=session_id,
            answer="40k",
        )
    main = questions()

    events = chat.run(main, session_id=session_id, answer="40k")

    assert events[-1].round == 2
    assert [message["content"] for message in main.stream_calls[0][1]] == [
        "A" * 120,
        "STATUS: questions\nBudget?",
        "40k",
    ]


def test_failed_first_round_stores_no_session(chat):
    with pytest.raises(LLMUnavailable):
        chat.run(FakeAdapter(error=LLMUnavailable("down")))

    assert chat.refinement.session_store._sessions == {}


def rejection(chat, **fields):
    with pytest.raises(chat.refinement.ChatRejected) as caught:
        chat.refinement.open_turn(ChatRequest(**fields))
    return caught.value.status_code, caught.value.code


def test_unknown_session_is_rejected(chat):
    assert rejection(chat, session_id="nope", answer="a") == (404, "session_not_found")


def test_session_with_its_context_is_closed(chat):
    session_id = chat.run(context())[-1].session_id

    assert rejection(chat, session_id=session_id, answer="a") == (409, "session_closed")


def test_session_is_busy_until_its_round_is_released(chat):
    session_id = chat.run(questions())[-1].session_id
    request = ChatRequest(session_id=session_id, answer="a")
    turn = chat.refinement.open_turn(request)

    assert rejection(chat, session_id=session_id, answer="a") == (409, "session_busy")
    turn.release()
    newer = chat.refinement.open_turn(request)
    # A late second release must not free the newer round
    turn.release()
    assert newer.session.busy


def test_length_limit_covers_all_user_text_but_not_model_replies(chat, monkeypatch):
    monkeypatch.setenv("MAX_TRANSCRIPTION_LENGTH", "130")
    get_service_settings.cache_clear()
    session_id = chat.run(questions("Q" * 500))[-1].session_id

    assert rejection(chat, session_id=session_id, answer="a" * 11) == (422, "too_long")
    chat.run(questions(), session_id=session_id, answer="a" * 10)


def test_mock_adapter_replies_work_through_a_whole_conversation(chat):
    mock = MockAdapter(model="mock-1", chunk_delay=0, seed=0)

    first = chat.run(mock)[-1]
    second = chat.run(mock, session_id=first.session_id, answer="About 50 users")[-1]

    assert (first.status, first.provider) == ("questions", "mock")
    assert (second.status, second.round) == ("context", 2)
    assert second.project_context.startswith("[MOCK]")


def test_mock_adapter_recognizes_the_final_round_notice(chat):
    assert FINAL_ROUND_MARKER in chat.refinement.FINAL_ROUND_NOTICE
