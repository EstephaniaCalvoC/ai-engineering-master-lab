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
    LLMResult,
    LLMSchemaMismatch,
    LLMUnavailable,
)
from app.services.llm.logged_adapter import LoggedAdapter
from app.services.narrative import render_estimation
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate
from tests.helpers.logs import events_named

REQUEST = EstimationRequest(**estimate_body())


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


class ScriptedAdapter(FakeAdapter):
    """Answers each call with the next outcome: a reply, or an exception to raise."""

    def __init__(self, *outcomes, **kwargs):
        super().__init__(**kwargs)
        self.outcomes = list(outcomes)

    async def generate(self, system_prompt, user_message, response_model):
        self.calls.append((system_prompt, user_message, response_model))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return LLMResult(data=outcome, model=self.model, provider=self.provider)


def schema_mismatch() -> LLMSchemaMismatch:
    return LLMSchemaMismatch(
        "fake reply did not match expected schema",
        feedback="team: each role must appear only once in the team",
    )


def test_schema_mismatch_is_sent_back_with_its_feedback(
    estimation_service, monkeypatch
):
    main = ScriptedAdapter(schema_mismatch(), sample_estimate())
    fallback = FakeAdapter(reply=sample_estimate(), provider="openai")
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert result["provider"] == "fake"
    assert result["fallback_used"] is False
    assert result["estimation_output_data"] == sample_estimate()
    assert len(main.calls) == 2
    first_message, second_message = main.calls[0][1], main.calls[1][1]
    assert second_message.startswith(first_message)
    assert "team: each role must appear only once in the team" in second_message
    assert len(fallback.calls) == 0


def test_schema_mismatch_is_logged_as_a_reprompt(
    estimation_service, monkeypatch, caplog
):
    main = ScriptedAdapter(schema_mismatch(), sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    with caplog.at_level(logging.INFO):
        asyncio.run(estimation_service.generate_estimation(REQUEST))

    [event] = events_named(caplog, "llm_reprompt")
    assert event["reprompt"] == 1
    assert event["error_type"] == "LLMSchemaMismatch"
    assert event["provider"] == "fake"


def test_schema_mismatch_falls_back_when_the_re_prompts_run_out(
    estimation_service, monkeypatch
):
    main = ScriptedAdapter(*[schema_mismatch() for _ in range(3)])
    fallback = FakeAdapter(reply=sample_estimate(), provider="openai")
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert len(main.calls) == 1 + estimation_service.MAX_RE_PROMPTS
    assert len(fallback.calls) == 1
    assert result["provider"] == "openai"
    assert result["fallback_used"] is True


def test_schema_mismatch_without_fallback_raises_after_the_re_prompts(
    estimation_service, monkeypatch
):
    main = ScriptedAdapter(*[schema_mismatch() for _ in range(3)])
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    with pytest.raises(LLMSchemaMismatch):
        asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert len(main.calls) == 1 + estimation_service.MAX_RE_PROMPTS


@pytest.mark.parametrize(
    "invalid_reply",
    [
        LLMInvalidResponse("openai reply was cut off at max_tokens"),
        LLMInvalidResponse("anthropic did not return a structured estimate: refusal"),
        LLMInvalidResponse("openai returned no choices in response"),
    ],
)
def test_other_invalid_replies_fall_back_without_a_re_prompt(
    estimation_service, monkeypatch, invalid_reply
):
    main = FakeAdapter(error=invalid_reply)
    fallback = FakeAdapter(reply=sample_estimate(), provider="openai", model="gpt-4o")
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert result["provider"] == "openai"
    assert result["fallback_used"] is True
    assert len(main.calls) == 1
    assert len(fallback.calls) == 1


def test_other_invalid_reply_without_fallback_is_raised(
    estimation_service, monkeypatch
):
    main = FakeAdapter(error=LLMInvalidResponse("bad schema"))
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", None)

    with pytest.raises(LLMInvalidResponse, match="bad schema"):
        asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert len(main.calls) == 1


def test_re_prompts_are_recorded_as_separate_attempts(estimation_service, monkeypatch):
    use_logged_adapters(
        estimation_service,
        monkeypatch,
        ScriptedAdapter(schema_mismatch(), sample_estimate()),
        FakeAdapter(reply=sample_estimate(), provider="openai"),
    )

    result = asyncio.run(estimation_service.generate_estimation(REQUEST))

    assert summary(result["llm_calls"]) == [
        ("fake", "failed", "LLMSchemaMismatch", False),
        ("fake", "completed", None, False),
    ]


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
