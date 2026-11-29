import json

import pytest
from fastapi.testclient import TestClient

from app.schemas.chat import ChatDelta, ChatFinal
from app.services.llm import LLMInvalidResponse, LLMRateLimited, LLMUnavailable


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Split a text/event-stream body into (event name, JSON data) pairs."""
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def fake_chat(*items):
    """Stands in for stream_refinement_chat: yields each item, or raises it if it is an error."""

    async def fake(transcription):
        for item in items:
            if isinstance(item, Exception):
                raise item
            yield item

    return fake


def post_chat(monkeypatch, *items):
    import app.routers.estimation as router_module

    monkeypatch.setattr(router_module, "stream_refinement_chat", fake_chat(*items))

    from app.main import app

    client = TestClient(app)
    return client.post("/api/v1/estimate/chat", json={"transcription": "A" * 120})


def test_chat_streams_delta_events_then_final_event(main_llm, monkeypatch):
    response = post_chat(
        monkeypatch,
        ChatDelta(text="1. What "),
        ChatDelta(text="is the budget?"),
        ChatFinal(
            status="questions",
            project_context=None,
            model="m",
            provider="anthropic",
        ),
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert parse_sse(response.text) == [
        ("delta", {"text": "1. What "}),
        ("delta", {"text": "is the budget?"}),
        (
            "final",
            {
                "status": "questions",
                "project_context": None,
                "model": "m",
                "provider": "anthropic",
                "fallback_used": False,
            },
        ),
    ]


def test_chat_final_event_carries_the_project_context(main_llm, monkeypatch):
    response = post_chat(
        monkeypatch,
        ChatDelta(text="## Goal\nBuild a shop"),
        ChatFinal(
            status="context",
            project_context="## Goal\nBuild a shop",
            model="m",
            provider="openai",
            fallback_used=True,
        ),
    )

    events = parse_sse(response.text)
    assert events[-1] == (
        "final",
        {
            "status": "context",
            "project_context": "## Goal\nBuild a shop",
            "model": "m",
            "provider": "openai",
            "fallback_used": True,
        },
    )


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (LLMRateLimited("rate limited"), "rate_limited"),
        (LLMUnavailable("provider down"), "unavailable"),
        (LLMInvalidResponse("no STATUS line"), "invalid"),
    ],
)
def test_chat_sends_llm_failures_as_error_events_with_status_200(
    main_llm, monkeypatch, error, code
):
    response = post_chat(monkeypatch, ChatDelta(text="Hi"), error)

    # The stream had already started, so the failure is an event, not an HTTP status
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert events[0] == ("delta", {"text": "Hi"})
    name, data = events[-1]
    assert name == "error"
    assert data["code"] == code
    assert data["message"]


def test_chat_sends_unexpected_failures_as_internal_error_event(main_llm, monkeypatch):
    response = post_chat(monkeypatch, RuntimeError("bug"))

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["error"]
    assert events[0][1]["code"] == "internal"


def test_chat_rejects_short_transcription_before_streaming(main_llm):
    from app.main import app

    client = TestClient(app)
    response = client.post("/api/v1/estimate/chat", json={"transcription": "short"})

    assert response.status_code == 422
