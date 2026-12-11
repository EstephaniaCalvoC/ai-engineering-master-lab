import asyncio
import importlib
import logging

import pytest

from app.config import get_service_settings
from app.config.pricing import DEFAULT_PRICES_FILE, PriceCatalog
from app.prompts.loader import ACTIVE_PROMPT_VERSION
from app.schemas.estimation import (
    DetailLevel,
    EstimationOutputData,
    EstimationRequest,
    OutputFormat,
)
from app.services.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)
from app.services.llm.logged_adapter import LoggedAdapter
from app.services.narrative import render_estimation
from tests.helpers.llm import FakeAdapter, drain, estimate_body, sample_estimate
from tests.helpers.logs import events_named

REQUEST = EstimationRequest(**estimate_body())


def stream_text(service):
    return service.stream_with_fallback(
        "prompt", [{"role": "user", "content": "A" * 120}], service.StreamRoute()
    )


async def collect(pieces) -> list[str]:
    return [piece async for piece in pieces]


def test_generate_estimation_sends_prompt_to_adapter_and_returns_result(
    estimation_service, monkeypatch
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert result == {
        "estimation": render_estimation(sample_estimate(), DetailLevel.DETAILED),
        "estimation_output_data": sample_estimate(),
        "output_format": OutputFormat.NARRATIVE,
        "detail_level": DetailLevel.DETAILED,
        "source": "llm",
        "model": "fake-model",
        "provider": "fake",
        "system_prompt_version": ACTIVE_PROMPT_VERSION,
        "fallback_used": False,
        # FakeAdapter is not wrapped in LoggedAdapter, so there are no records
        "llm_calls": [],
    }
    assert len(fake.calls) == 1
    system_prompt, user_message, response_model = fake.calls[0]
    assert "Example #1" in system_prompt
    assert "Level of detail: detailed" in system_prompt
    assert "A" * 120 in user_message
    assert user_message.startswith("<project_description>")
    assert "Project type: web_saas" in user_message
    assert response_model is EstimationOutputData


def test_fallback_adapter_is_none_when_not_configured(estimation_service):
    assert estimation_service.fallback_llm is None


def test_fallback_adapter_is_built_when_configured(main_llm, monkeypatch):
    monkeypatch.setenv("FALLBACK_LLM_PROVIDER", "openai")
    monkeypatch.setenv("FALLBACK_LLM_MODEL", "gpt-6.2-sol")
    monkeypatch.setenv("FALLBACK_PROVIDER_API_KEY", "TEST_FALLBACK_API_KEY")
    monkeypatch.setenv("TEST_FALLBACK_API_KEY", "sk-test-fallback")
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")
    get_service_settings.cache_clear()

    import app.services.estimation as service

    importlib.reload(service)

    assert service.llm.max_retries == 3
    assert service.fallback_llm is not None
    assert service.fallback_llm.provider == "openai"
    assert service.fallback_llm.model == "gpt-6.2-sol"
    assert service.fallback_llm.max_retries == 3


@pytest.mark.parametrize(
    "provider_error",
    [
        LLMRateLimited("rate limited"),
        LLMUnavailable("provider down"),
    ],
)
def test_generate_estimation_falls_back_on_provider_errors(
    estimation_service, monkeypatch, caplog, provider_error
):
    main = FakeAdapter(provider="anthropic", model="claude-main", error=provider_error)
    fallback = FakeAdapter(
        reply=sample_estimate(), provider="openai", model="gpt-4o-fallback"
    )
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with caplog.at_level(logging.WARNING):
        result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert result["provider"] == "openai"
    assert result["model"] == "gpt-4o-fallback"
    assert result["fallback_used"] is True
    assert result["estimation_output_data"] == sample_estimate()
    assert len(main.calls) == 1
    assert len(fallback.calls) == 1
    [event] = events_named(caplog, "llm_fallback_triggered")
    assert (event["to_provider"], event["to_model"]) == ("openai", "gpt-4o-fallback")
    assert event["from_model"] == "claude-main"
    assert event["error_type"] == type(provider_error).__name__


def test_generate_estimation_does_not_fall_back_on_invalid_response(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMInvalidResponse("bad schema"))
    fallback = FakeAdapter(reply=sample_estimate(), provider="openai", model="gpt-4o")
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with pytest.raises(LLMInvalidResponse, match="bad schema"):
        asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert len(main.calls) == 1
    assert len(fallback.calls) == 0


def test_generate_estimation_propagates_error_when_no_fallback_configured(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMUnavailable("main down"))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    with pytest.raises(LLMUnavailable, match="main down"):
        asyncio.run(estimation_service.generate_estimation(REQUEST))


def test_generate_estimation_propagates_fallback_error_when_both_fail(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMUnavailable("main down"))
    fallback = FakeAdapter(
        provider="openai", model="gpt-4o", error=LLMRateLimited("fallback limited")
    )
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with pytest.raises(LLMRateLimited, match="fallback limited"):
        asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert len(main.calls) == 1
    assert len(fallback.calls) == 1


def test_stream_with_fallback_streams_main_provider_when_it_succeeds(
    estimation_service, monkeypatch
):
    main = FakeAdapter(stream_chunks=("Hel", "lo"))
    fallback = FakeAdapter(provider="openai", stream_chunks=("unused",))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    pieces = asyncio.run(collect(stream_text(estimation_service)))

    assert pieces == ["Hel", "lo"]
    assert len(main.stream_calls) == 1
    assert main.stream_calls[0][1] == [{"role": "user", "content": "A" * 120}]
    assert fallback.stream_calls == []


@pytest.mark.parametrize(
    "provider_error",
    [
        LLMRateLimited("rate limited"),
        LLMUnavailable("provider down"),
    ],
)
def test_stream_with_fallback_falls_back_when_main_fails_before_first_piece(
    estimation_service, monkeypatch, caplog, provider_error
):
    main = FakeAdapter(provider="anthropic", model="claude-main", error=provider_error)
    fallback = FakeAdapter(
        provider="openai",
        model="gpt-4o-fallback",
        stream_chunks=("Fallback", " reply"),
    )
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with caplog.at_level(logging.WARNING):
        pieces = asyncio.run(collect(stream_text(estimation_service)))

    assert pieces == ["Fallback", " reply"]
    assert len(main.stream_calls) == 1
    assert len(fallback.stream_calls) == 1
    [event] = events_named(caplog, "llm_fallback_triggered")
    assert (event["to_provider"], event["to_model"]) == ("openai", "gpt-4o-fallback")
    assert event["from_model"] == "claude-main"
    assert event["error_type"] == type(provider_error).__name__


@pytest.mark.parametrize(
    "provider_error",
    [
        LLMRateLimited("rate limited"),
        LLMUnavailable("connection dropped"),
    ],
)
def test_stream_with_fallback_does_not_fall_back_after_first_piece(
    estimation_service, monkeypatch, provider_error
):
    main = FakeAdapter(stream_chunks=("partial",), mid_stream_error=provider_error)
    fallback = FakeAdapter(provider="openai", stream_chunks=("fallback",))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    received: list[str] = []
    with pytest.raises(type(provider_error), match=str(provider_error)):
        asyncio.run(drain(stream_text(estimation_service), received))

    assert received == ["partial"]
    assert len(main.stream_calls) == 1
    assert fallback.stream_calls == []


def test_stream_with_fallback_does_not_fall_back_on_invalid_response(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMInvalidResponse("bad reply"))
    fallback = FakeAdapter(provider="openai", stream_chunks=("fallback",))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with pytest.raises(LLMInvalidResponse, match="bad reply"):
        asyncio.run(collect(stream_text(estimation_service)))

    assert len(main.stream_calls) == 1
    assert fallback.stream_calls == []


def test_stream_with_fallback_propagates_error_when_no_fallback_configured(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMUnavailable("main down"))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    with pytest.raises(LLMUnavailable, match="main down"):
        asyncio.run(collect(stream_text(estimation_service)))


def test_stream_with_fallback_propagates_fallback_error_when_both_fail(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMUnavailable("main down"))
    fallback = FakeAdapter(
        provider="openai", model="gpt-4o", error=LLMRateLimited("fallback limited")
    )
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    with pytest.raises(LLMRateLimited, match="fallback limited"):
        asyncio.run(collect(stream_text(estimation_service)))

    assert len(main.stream_calls) == 1
    assert len(fallback.stream_calls) == 1


def logged(inner, *, fallback_used=False):
    return LoggedAdapter(
        inner, prices=PriceCatalog(DEFAULT_PRICES_FILE), fallback_used=fallback_used
    )


def use_logged_adapters(service, monkeypatch, main, fallback):
    monkeypatch.setattr(service, "llm", logged(main))
    monkeypatch.setattr(service, "fallback_llm", logged(fallback, fallback_used=True))


def summary(calls):
    return [(c.provider, c.outcome, c.error_type, c.fallback_used) for c in calls]


FAILED_THEN_FALLBACK = [
    ("anthropic", "failed", "LLMUnavailable", False),
    ("openai", "completed", None, True),
]


def test_estimate_reports_the_failed_attempt_and_the_fallback(
    estimation_service, monkeypatch
):
    use_logged_adapters(
        estimation_service,
        monkeypatch,
        FakeAdapter(provider="anthropic", error=LLMUnavailable("down")),
        FakeAdapter(reply=sample_estimate(), provider="openai"),
    )

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    calls = result["llm_calls"]
    assert summary(calls) == FAILED_THEN_FALLBACK
    assert {call.operation for call in calls} == {"estimate"}
    assert {call.prompt_version for call in calls} == {ACTIVE_PROMPT_VERSION}


def test_stream_records_the_failed_attempt_and_the_fallback(
    estimation_service, monkeypatch
):
    use_logged_adapters(
        estimation_service,
        monkeypatch,
        FakeAdapter(provider="anthropic", error=LLMUnavailable("down")),
        FakeAdapter(provider="openai", stream_chunks=("ok",)),
    )
    route = estimation_service.StreamRoute()

    pieces = asyncio.run(
        collect(estimation_service.stream_with_fallback("prompt", [], route))
    )

    assert pieces == ["ok"]
    assert summary(route.calls) == FAILED_THEN_FALLBACK
