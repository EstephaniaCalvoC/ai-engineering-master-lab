import asyncio
import importlib
from types import SimpleNamespace

import pytest

from app.context.refinement.refinement_prompt import (
    ACTIVE_REFINEMENT_PROMPT_VERSION,
    load_refinement_prompt,
)
from app.schemas.chat import ChatDelta, ChatFinal
from app.services.llm import LLMInvalidResponse, LLMUnavailable
from tests.helpers.llm import FakeAdapter, drain


@pytest.fixture
def chat(estimation_service, monkeypatch):
    # Imported after estimation_service, which builds the adapters from the test settings
    refinement = importlib.import_module("app.services.refinement")

    def run(main, fallback=None, received=None):
        monkeypatch.setattr(estimation_service, "llm", main)
        monkeypatch.setattr(estimation_service, "fallback_llm", fallback)
        events = [] if received is None else received
        asyncio.run(drain(refinement.stream_refinement_chat("A" * 120), events))
        return events

    return SimpleNamespace(run=run, refinement=refinement)


def final(
    status,
    project_context=None,
    model="fake-model",
    provider="fake",
    fallback_used=False,
):
    return ChatFinal(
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

    system_prompt, user_message = main.stream_calls[0]
    assert (
        system_prompt
        == load_refinement_prompt(ACTIVE_REFINEMENT_PROMPT_VERSION).template
    )
    assert user_message == "A" * 120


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
