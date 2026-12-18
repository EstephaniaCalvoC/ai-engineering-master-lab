import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

from app.prompts.loader import ACTIVE_PROMPT_VERSION
from app.schemas.estimation import EstimationRequest
from app.services.estimate_cache import EstimateCache, short_cache_key
from app.services.llm import LLMUnavailable
from tests.helpers.cache import FakeStore
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate
from tests.helpers.logs import events_named

DESCRIPTION = "A" * 120


def make_request() -> EstimationRequest:
    return EstimationRequest(**estimate_body(DESCRIPTION))


def run(service, request: EstimationRequest) -> dict:
    return asyncio.run(service.generate_estimation(request))


@pytest.fixture
def cached(estimation_service, monkeypatch) -> FakeStore:
    store = FakeStore()
    monkeypatch.setattr(
        estimation_service,
        "cache",
        EstimateCache(
            store,
            ttl_seconds=3600,
            main_model=estimation_service.MAIN_MODEL,
            fallback_model=estimation_service.FALLBACK_MODEL,
        ),
    )
    monkeypatch.setattr(estimation_service, "fallback_llm", None)
    return store


def test_llm_answer_logs_one_served_event(
    estimation_service, cached, monkeypatch, caplog
):
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=sample_estimate()))

    with caplog.at_level(logging.INFO):
        run(estimation_service, make_request())

    [event] = events_named(caplog, "estimate_served")
    assert event["source"] == "llm"
    assert event["cache_key"] == short_cache_key(
        make_request(),
        ACTIVE_PROMPT_VERSION,
        main_model=estimation_service.MAIN_MODEL,
        fallback_model=estimation_service.FALLBACK_MODEL,
    )
    assert len(event["cache_key"]) == 12
    assert event["prompt_version"] == ACTIVE_PROMPT_VERSION
    assert event["fallback_used"] is False


def test_cache_hit_logs_no_llm_calls_and_no_cost(
    estimation_service, cached, monkeypatch, caplog
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    with caplog.at_level(logging.INFO):
        run(estimation_service, make_request())
        # Only the hit's event is checked: the first answer also logged one
        caplog.clear()
        run(estimation_service, make_request())

    [event] = events_named(caplog, "estimate_served")
    assert event["source"] == "cache"
    assert event["llm_calls"] == 0
    assert event["cost_usd"] == 0
    assert len(fake.calls) == 1


def test_fallback_answer_logs_fallback_used_with_no_recorded_calls(
    estimation_service, cached, monkeypatch, caplog
):
    monkeypatch.setattr(
        estimation_service,
        "llm",
        FakeAdapter(provider="anthropic", error=LLMUnavailable("down")),
    )
    monkeypatch.setattr(
        estimation_service,
        "fallback_llm",
        FakeAdapter(reply=sample_estimate(), provider="openai"),
    )

    with caplog.at_level(logging.INFO):
        run(estimation_service, make_request())

    [event] = events_named(caplog, "estimate_served")
    assert event["source"] == "llm"
    assert event["fallback_used"] is True
    # Unwrapped adapters leave no call records, so the count and the cost are both zero
    assert event["llm_calls"] == 0
    assert event["cost_usd"] == 0


def test_served_event_has_no_description_or_reply(
    estimation_service, cached, monkeypatch, caplog
):
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=sample_estimate()))

    with caplog.at_level(logging.INFO):
        run(estimation_service, make_request())
        run(estimation_service, make_request())

    for event in events_named(caplog, "estimate_served"):
        text = str(event)
        assert DESCRIPTION not in text
        assert "Backend API" not in text


def test_served_event_carries_the_request_id(
    estimation_service, auth_headers, monkeypatch, caplog
):
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=sample_estimate()))
    monkeypatch.setattr(estimation_service, "fallback_llm", None)
    monkeypatch.setattr(estimation_service, "cache", None)

    from app.main import app

    client = TestClient(app, headers=auth_headers)
    with caplog.at_level(logging.INFO):
        response = client.post("/api/v1/estimate", json=estimate_body(DESCRIPTION))

    assert response.status_code == 200
    [event] = events_named(caplog, "estimate_served")
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert event["prompt_version"] == ACTIVE_PROMPT_VERSION
