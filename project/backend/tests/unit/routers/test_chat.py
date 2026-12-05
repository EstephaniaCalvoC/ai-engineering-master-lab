import json

import pytest
from fastapi.testclient import TestClient

from app.config.pricing import DEFAULT_PRICES_FILE, PriceCatalog
from app.schemas.chat import ChatDelta, ChatFinal
from app.services.chat_sessions import ChatSessionStore
from app.services.llm import LLMInvalidResponse, LLMRateLimited, LLMUnavailable
from app.services.llm.logged_adapter import LoggedAdapter
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Split a text/event-stream body into (event name, JSON data) pairs."""
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def fake_chat(*items):
    """Stands in for stream_refinement_chat: yields each item, or raises it if it is an error."""

    async def fake(turn):
        for item in items:
            if isinstance(item, Exception):
                raise item
            yield item

    return fake


def post_chat(monkeypatch, auth_headers, *items):
    import app.routers.estimation as router_module

    monkeypatch.setattr(router_module, "stream_refinement_chat", fake_chat(*items))

    from app.main import app

    client = TestClient(app, headers=auth_headers)
    return client.post("/api/v1/estimate/chat", json={"transcription": "A" * 120})


def test_chat_streams_delta_events_then_final_event(
    main_llm, auth_headers, monkeypatch
):
    response = post_chat(
        monkeypatch,
        auth_headers,
        ChatDelta(text="1. What "),
        ChatDelta(text="is the budget?"),
        ChatFinal(
            session_id="s1",
            round=1,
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
                "session_id": "s1",
                "round": 1,
                "status": "questions",
                "project_context": None,
                "model": "m",
                "provider": "anthropic",
                "fallback_used": False,
                "llm_calls": [],
            },
        ),
    ]


def test_chat_final_event_carries_the_project_context(
    main_llm, auth_headers, monkeypatch
):
    response = post_chat(
        monkeypatch,
        auth_headers,
        ChatDelta(text="## Goal\nBuild a shop"),
        ChatFinal(
            session_id="s1",
            round=2,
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
            "session_id": "s1",
            "round": 2,
            "status": "context",
            "project_context": "## Goal\nBuild a shop",
            "model": "m",
            "provider": "openai",
            "fallback_used": True,
            "llm_calls": [],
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
    main_llm, auth_headers, monkeypatch, error, code
):
    response = post_chat(monkeypatch, auth_headers, ChatDelta(text="Hi"), error)

    # The stream had already started, so the failure is an event, not an HTTP status
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert events[0] == ("delta", {"text": "Hi"})
    name, data = events[-1]
    assert name == "error"
    assert data["code"] == code
    assert data["message"]


def test_chat_sends_unexpected_failures_as_internal_error_event(
    main_llm, auth_headers, monkeypatch
):
    response = post_chat(monkeypatch, auth_headers, RuntimeError("bug"))

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["error"]
    assert events[0][1]["code"] == "internal"


def test_chat_rejects_short_transcription_before_streaming(main_llm, auth_headers):
    from app.main import app

    client = TestClient(app, headers=auth_headers)
    response = client.post("/api/v1/estimate/chat", json={"transcription": "short"})

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"transcription": "short"}, "too_short"),
        ({"transcription": "A" * 501}, "too_long"),
        ({}, "invalid_round"),
        ({"transcription": "A" * 120, "answer": "x"}, "invalid_round"),
        ({"session_id": "s1"}, "invalid_round"),
        ({"session_id": "s1", "answer": "  "}, "invalid_round"),
        (
            {"session_id": "s1", "answer": "x", "transcription": "A" * 120},
            "invalid_round",
        ),
        # The client cannot send the history or the round number
        ({"transcription": "A" * 120, "round": 1}, "extra_forbidden"),
    ],
)
def test_chat_rejects_invalid_requests_with_a_code(
    main_llm, auth_headers, monkeypatch, body, code
):
    monkeypatch.setenv("MAX_TRANSCRIPTION_LENGTH", "500")
    from app.main import app

    response = TestClient(app, headers=auth_headers).post(
        "/api/v1/estimate/chat", json=body
    )

    assert response.status_code == 422
    assert [error["type"] for error in response.json()["detail"]] == [code]


def test_chat_answers_unknown_session_with_404_before_streaming(main_llm, auth_headers):
    from app.main import app

    response = TestClient(app, headers=auth_headers).post(
        "/api/v1/estimate/chat", json={"session_id": "nope", "answer": "x"}
    )

    assert response.status_code == 404
    assert response.json()["detail"][0]["type"] == "session_not_found"


def test_chat_conversation_over_http_until_the_context_closes_it(
    main_llm, auth_headers, monkeypatch
):
    import app.services.estimation as estimation_service
    from app.main import app
    from app.services import refinement

    monkeypatch.setattr(refinement, "session_store", ChatSessionStore())
    client = TestClient(app, headers=auth_headers)

    def post(chunks, **body):
        main = FakeAdapter(stream_chunks=chunks)
        monkeypatch.setattr(estimation_service, "llm", main)
        return main, client.post("/api/v1/estimate/chat", json=body)

    _, first = post(("STATUS: questions\n", "Budget?"), transcription="A" * 120)
    session_id = parse_sse(first.text)[-1][1]["session_id"]
    main, second = post(
        ("STATUS: context\n", "## Goal"), session_id=session_id, answer="40k"
    )

    assert parse_sse(second.text)[-1][1]["status"] == "context"
    assert len(main.stream_calls[0][1]) == 3
    _, third = post((), session_id=session_id, answer="more")
    assert third.status_code == 409
    assert third.json()["detail"][0]["type"] == "session_closed"


def test_chat_and_estimate_responses_carry_the_call_records(
    main_llm, auth_headers, monkeypatch
):
    import app.services.estimation as estimation_service
    from app.main import app
    from app.services import refinement

    monkeypatch.setattr(refinement, "session_store", ChatSessionStore())
    monkeypatch.setattr(estimation_service, "fallback_llm", None)
    client = TestClient(app, headers=auth_headers)

    def use(**kwargs):
        adapter = LoggedAdapter(
            FakeAdapter(**kwargs),
            prices=PriceCatalog(DEFAULT_PRICES_FILE),
            fallback_used=False,
        )
        monkeypatch.setattr(estimation_service, "llm", adapter)

    use(stream_chunks=("STATUS: context\n", "## Goal"))
    chat = client.post("/api/v1/estimate/chat", json={"transcription": "A" * 120})
    use(reply=sample_estimate())
    estimate = client.post("/api/v1/estimate", json=estimate_body())

    for body, response, operation in (
        (parse_sse(chat.text)[-1][1], chat, "chat"),
        (estimate.json(), estimate, "estimate"),
    ):
        [call] = body["llm_calls"]
        assert (call["operation"], call["outcome"]) == (operation, "completed")
        assert call["request_id"] == response.headers["X-Request-ID"]
        assert not {"system_prompt", "messages", "reply", "error_detail"} & call.keys()
