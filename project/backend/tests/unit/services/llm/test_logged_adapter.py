import asyncio
import logging
from contextlib import aclosing

import pytest
from structlog.contextvars import bound_contextvars, clear_contextvars

from app.config import get_server_settings
from app.config.pricing import DEFAULT_PRICES_FILE, PriceCatalog
from app.schemas.estimation import EstimationOutputData
from app.services.llm import (
    LLMInvalidResponse,
    LLMUnavailable,
    StreamStats,
    TokenUsage,
)
from app.services.llm.logged_adapter import LoggedAdapter
from tests.helpers.llm import FakeAdapter, drain, sample_estimate
from tests.helpers.logs import events_named

PROMPT = "SECRET-PROMPT"
TRANSCRIPTION = "SECRET-TRANSCRIPTION"
MESSAGES = [{"role": "user", "content": TRANSCRIPTION}]
CALL_EVENTS = ("llm_call_completed", "llm_call_failed", "llm_call_cancelled")


class UsageAdapter(FakeAdapter):
    async def generate(self, system_prompt, user_message, response_model):
        result = await super().generate(system_prompt, user_message, response_model)
        return result.model_copy(update={"usage": TokenUsage(1000, 500, 0, 200)})

    async def stream(self, system_prompt, messages, stats=None):
        async for piece in super().stream(system_prompt, messages):
            yield piece
        stats.usage = TokenUsage(1000, 0, 0, 200)


@pytest.fixture(autouse=True)
def capture_everything(caplog):
    caplog.set_level(logging.DEBUG)
    clear_contextvars()
    yield
    clear_contextvars()


def wrap(inner, fallback_used=False):
    return LoggedAdapter(
        inner, prices=PriceCatalog(DEFAULT_PRICES_FILE), fallback_used=fallback_used
    )


def sonnet(**kwargs):
    return UsageAdapter(provider="anthropic", model="claude-sonnet-5-5", **kwargs)


def generate(adapter):
    return asyncio.run(adapter.generate(PROMPT, TRANSCRIPTION, EstimationOutputData))


def call_events(caplog):
    return [event for name in CALL_EVENTS for event in events_named(caplog, name)]


def set_env(monkeypatch, app_env, log_level):
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("LOG_LEVEL", log_level)
    get_server_settings.cache_clear()


def test_completed_call_logs_tokens_costs_and_context(caplog):
    adapter = wrap(sonnet(reply=sample_estimate()))

    with bound_contextvars(request_id="r-1", operation="estimate"):
        generate(adapter)

    [event] = call_events(caplog)
    assert event["event"] == "llm_call_completed"
    assert event["level"] == "info"
    assert event["timestamp"].endswith("Z")
    expected = {
        "request_id": "r-1",
        "operation": "estimate",
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "tokens_in": 1000,
        "tokens_cache_read": 500,
        "tokens_cache_write": 0,
        "tokens_out": 200,
        "cost_input_usd": 0.002,
        "cost_cache_read_usd": 0.00005,
        "cost_cache_write_usd": 0.0,
        "cost_output_usd": 0.002,
        "cost_usd": 0.00405,
        "cache_hit": True,
        "fallback_used": False,
    }
    assert {key: event[key] for key in expected} == expected
    assert event["latency_ms"] >= 0


def test_unknown_usage_and_prices_are_null_not_zero(caplog):
    generate(wrap(FakeAdapter(reply=sample_estimate()), fallback_used=True))

    [event] = call_events(caplog)
    assert event["tokens_in"] is None
    assert event["cost_usd"] is None
    assert event["cache_hit"] is None
    assert event["fallback_used"] is True


def test_failed_call_is_logged_and_the_error_is_raised(caplog):
    error = LLMInvalidResponse("bad", usage=TokenUsage(10, 0, 0, 5))

    with pytest.raises(LLMInvalidResponse):
        generate(wrap(sonnet(error=error)))

    [event] = call_events(caplog)
    assert (event["event"], event["level"]) == ("llm_call_failed", "warning")
    assert event["error_type"] == "LLMInvalidResponse"
    assert event["tokens_in"] == 10
    assert event["cost_usd"] > 0


def test_completed_stream_is_logged_once(caplog):
    received = []

    asyncio.run(
        drain(wrap(sonnet(stream_chunks=("a", "b"))).stream(PROMPT, MESSAGES), received)
    )

    assert received == ["a", "b"]
    [event] = call_events(caplog)
    assert (event["event"], event["tokens_out"]) == ("llm_call_completed", 200)


def test_stream_that_fails_partway_is_logged_as_failed(caplog):
    inner = sonnet(stream_chunks=("a",), mid_stream_error=LLMUnavailable("dropped"))

    with pytest.raises(LLMUnavailable):
        asyncio.run(drain(wrap(inner).stream(PROMPT, MESSAGES), []))

    [event] = call_events(caplog)
    assert event["event"] == "llm_call_failed"
    assert event["tokens_out"] is None


def test_stream_closed_early_is_logged_as_cancelled(caplog):
    async def read_one():
        stream = wrap(sonnet(stream_chunks=("a", "b"))).stream(PROMPT, MESSAGES)
        with bound_contextvars(request_id="r-2"):
            async with aclosing(stream):
                async for _ in stream:
                    break

    asyncio.run(read_one())

    [event] = call_events(caplog)
    assert (event["event"], event["request_id"]) == ("llm_call_cancelled", "r-2")


def test_cancelled_task_is_logged_as_cancelled(caplog):
    class Hanging(FakeAdapter):
        async def generate(self, *args):
            await asyncio.sleep(60)

    async def cancel():
        call = wrap(Hanging()).generate(PROMPT, TRANSCRIPTION, EstimationOutputData)
        task = asyncio.create_task(call)
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())

    [event] = call_events(caplog)
    assert event["event"] == "llm_call_cancelled"


def run_every_outcome():
    """A success, a streamed success and a failure whose message quotes the reply."""
    generate(wrap(sonnet(reply=sample_estimate())))
    asyncio.run(
        drain(
            wrap(sonnet(stream_chunks=("SECRET-REPLY",))).stream(PROMPT, MESSAGES), []
        )
    )
    with pytest.raises(LLMInvalidResponse):
        generate(wrap(sonnet(error=LLMInvalidResponse("quotes SECRET-REPLY"))))


@pytest.mark.parametrize(
    "app_env, log_level",
    [("development", "INFO"), ("production", "DEBUG"), ("production", "INFO")],
)
def test_content_never_appears_unless_allowed(monkeypatch, caplog, app_env, log_level):
    set_env(monkeypatch, app_env, log_level)

    run_every_outcome()

    assert len(call_events(caplog)) == 3
    assert events_named(caplog, "llm_call_content") == []
    logged = " ".join(str(record.msg) for record in caplog.records)
    for secret in ("SECRET", "UI/UX design"):
        assert secret not in logged


def test_content_appears_at_debug_in_development(monkeypatch, caplog):
    set_env(monkeypatch, "development", "DEBUG")

    run_every_outcome()

    content = events_named(caplog, "llm_call_content")
    assert [event["level"] for event in content] == ["debug"] * 3
    assert content[0]["system_prompt"] == PROMPT
    assert content[0]["messages"] == MESSAGES
    assert "UI/UX design" in content[0]["reply"]
    assert content[1]["reply"] == "SECRET-REPLY"
    [failed] = events_named(caplog, "llm_call_failed")
    assert failed["error_detail"] == "quotes SECRET-REPLY"


def assert_record_matches_log(record, event):
    """Every record field that the log also has must hold the same value."""
    fields = record.model_dump()
    shared = fields.keys() & event.keys()
    assert {"latency_ms", "tokens_in", "cost_usd", "provider"} <= shared
    assert {key: fields[key] for key in shared} == {key: event[key] for key in shared}


def test_result_carries_the_same_record_as_the_log(caplog):
    with bound_contextvars(request_id="r-1", operation="estimate"):
        result = generate(wrap(sonnet(reply=sample_estimate())))

    [event] = call_events(caplog)
    assert_record_matches_log(result.call, event)
    assert (result.call.outcome, result.call.request_id) == ("completed", "r-1")


def test_error_carries_the_record_of_the_failed_call(caplog):
    error = LLMInvalidResponse("bad", usage=TokenUsage(10, 0, 0, 5))

    with pytest.raises(LLMInvalidResponse) as caught:
        generate(wrap(sonnet(error=error)))

    [event] = call_events(caplog)
    assert_record_matches_log(caught.value.call, event)
    assert caught.value.call.outcome == "failed"


def test_stream_stats_carry_the_record(caplog):
    stats = StreamStats()
    adapter = wrap(sonnet(stream_chunks=("a",)))

    asyncio.run(drain(adapter.stream(PROMPT, MESSAGES, stats), []))

    [event] = call_events(caplog)
    assert_record_matches_log(stats.record, event)
    assert stats.record.time_to_first_token_ms is not None


def test_records_never_hold_content_even_when_logs_may(monkeypatch):
    # The records reach API clients, so the logging setting must not affect them
    set_env(monkeypatch, "development", "DEBUG")
    stats = StreamStats()
    streamed = wrap(sonnet(stream_chunks=("SECRET-REPLY",)))
    asyncio.run(drain(streamed.stream(PROMPT, MESSAGES, stats), []))
    success = generate(wrap(sonnet(reply=sample_estimate()))).call
    with pytest.raises(LLMInvalidResponse) as caught:
        generate(wrap(sonnet(error=LLMInvalidResponse("quotes SECRET-REPLY"))))

    for record in (stats.record, success, caught.value.call):
        dumped = record.model_dump_json()
        assert "SECRET" not in dumped
        assert "UI/UX design" not in dumped
