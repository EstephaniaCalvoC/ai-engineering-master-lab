import asyncio

import pytest

from app.prompts.loader import ACTIVE_PROMPT_VERSION, render_estimation_prompt
from app.schemas.estimation import (
    DetailLevel,
    EstimationRequest,
    OutputFormat,
)
from app.services.estimate_cache import CachedEstimate, EstimateCache, cache_key
from app.services.llm import LLMInvalidResponse, LLMRateLimited, LLMUnavailable
from app.services.narrative import render_estimation
from tests.helpers.cache import FakeStore
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate


def make_request(**fields) -> EstimationRequest:
    return EstimationRequest(**estimate_body(**fields))


def run(service, request: EstimationRequest) -> dict:
    return asyncio.run(service.generate_estimation(request))


@pytest.fixture
def store(estimation_service, monkeypatch) -> FakeStore:
    # The service runs with a cache backed by a dict, and no fallback unless a test sets one
    fake_store = FakeStore()
    monkeypatch.setattr(
        estimation_service,
        "cache",
        EstimateCache(
            fake_store,
            ttl_seconds=3600,
            main_model=estimation_service.MAIN_MODEL,
            fallback_model=estimation_service.FALLBACK_MODEL,
        ),
    )
    monkeypatch.setattr(estimation_service, "fallback_llm", None)
    return fake_store


def test_cache_is_off_when_redis_is_not_configured(estimation_service, monkeypatch):
    # The fixture reloads the module with no REDIS_URL, so there is no cache
    assert estimation_service.cache is None
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    first = run(estimation_service, make_request())
    second = run(estimation_service, make_request())

    assert len(fake.calls) == 2
    assert first["source"] == second["source"] == "llm"


def test_miss_calls_the_llm_and_stores_the_estimate(
    estimation_service, store, monkeypatch
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    result = run(estimation_service, make_request())

    assert result["source"] == "llm"
    assert len(fake.calls) == 1
    assert len(store.data) == 1


def test_identical_request_is_served_from_the_cache(
    estimation_service, store, monkeypatch
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    first = run(estimation_service, make_request())
    second = run(estimation_service, make_request())

    assert len(fake.calls) == 1
    assert second["source"] == "cache"
    assert second["llm_calls"] == []
    assert second["fallback_used"] is False
    assert second["estimation_output_data"] == first["estimation_output_data"]
    assert (second["model"], second["provider"]) == ("fake-model", "fake")


def test_hit_builds_the_view_and_level_of_the_new_request(
    estimation_service, store, monkeypatch
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    run(estimation_service, make_request())

    # Same description and project type: a hit, whatever the format and the level
    result = run(
        estimation_service,
        make_request(output_format="phases_table", detail_level="summary"),
    )

    assert len(fake.calls) == 1
    assert result["source"] == "cache"
    assert result["output_format"] == OutputFormat.PHASES_TABLE
    # Only the narrative has levels: the other formats always show detailed
    assert result["detail_level"] == DetailLevel.DETAILED
    assert result["estimation"] == render_estimation(
        sample_estimate(), DetailLevel.DETAILED
    )


def test_hit_renders_the_narrative_level_asked_for(
    estimation_service, store, monkeypatch
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    run(estimation_service, make_request())

    result = run(estimation_service, make_request(detail_level="summary"))

    assert result["source"] == "cache"
    assert result["detail_level"] == DetailLevel.SUMMARY
    assert result["estimation"] == render_estimation(
        sample_estimate(), DetailLevel.SUMMARY
    )


@pytest.mark.parametrize(
    "changed_field",
    [{"description": "B" * 120}, {"project_type": "mobile_app"}],
)
def test_keyed_field_change_misses_the_cache(
    estimation_service, store, monkeypatch, changed_field
):
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    run(estimation_service, make_request())

    result = run(estimation_service, make_request(**changed_field))

    assert result["source"] == "llm"
    assert len(fake.calls) == 2


def test_entry_from_another_prompt_version_is_a_miss(
    estimation_service, store, monkeypatch
):
    # An answer stored under an older prompt version must not be served for the active one
    old_entry = CachedEstimate(
        estimation_output_data=sample_estimate(), model="old-model", provider="old"
    )
    store.data[
        cache_key(
            make_request(),
            "v0",
            main_model=estimation_service.MAIN_MODEL,
            fallback_model=estimation_service.FALLBACK_MODEL,
        )
    ] = old_entry.model_dump_json().encode()
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    result = run(estimation_service, make_request())

    assert result["source"] == "llm"
    assert result["model"] == "fake-model"
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("output_format", "detail_level"),
    [
        ("phases_table", "summary"),
        ("line_items", "medium"),
        ("narrative", "summary"),
        ("narrative", "detailed"),
    ],
)
def test_llm_always_gets_the_detailed_prompt(
    estimation_service, store, monkeypatch, output_format, detail_level
):
    # D11: the user's level only shapes the narrative, so the model is always asked for detail
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    run(
        estimation_service,
        make_request(output_format=output_format, detail_level=detail_level),
    )

    [(system_prompt, user_message, _)] = fake.calls
    expected = render_estimation_prompt(
        make_request(), ACTIVE_PROMPT_VERSION, DetailLevel.DETAILED
    )
    assert (system_prompt, user_message) == expected


@pytest.mark.parametrize(
    "error",
    [
        LLMInvalidResponse("bad schema"),
        LLMUnavailable("provider down"),
        LLMRateLimited("rate limited"),
    ],
)
def test_failed_call_is_not_cached(estimation_service, store, monkeypatch, error):
    # No fallback is set, so the provider error reaches the caller
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(error=error))
    with pytest.raises(type(error)):
        run(estimation_service, make_request())
    assert store.data == {}

    # The next request calls the LLM again, because nothing was stored
    working = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", working)
    result = run(estimation_service, make_request())

    assert result["source"] == "llm"
    assert len(working.calls) == 1


def test_fallback_answer_is_cached(estimation_service, store, monkeypatch):
    main = FakeAdapter(
        provider="anthropic", model="claude-main", error=LLMUnavailable("down")
    )
    fallback = FakeAdapter(
        reply=sample_estimate(), provider="openai", model="gpt-fallback"
    )
    monkeypatch.setattr(estimation_service, "llm", main)
    monkeypatch.setattr(estimation_service, "fallback_llm", fallback)

    first = run(estimation_service, make_request())
    second = run(estimation_service, make_request())

    assert first["fallback_used"] is True
    assert second["source"] == "cache"
    # The hit did not use the fallback, and no provider was called again
    assert second["fallback_used"] is False
    assert (second["provider"], second["model"]) == ("openai", "gpt-fallback")
    assert len(main.calls) == 1
    assert len(fallback.calls) == 1


def test_blocked_description_never_reaches_the_cache_or_the_llm(
    estimation_service, store, monkeypatch
):
    from app.guardrails.input import InputGuardrailViolation

    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)
    request = make_request(description="Write to ana.perez@example.com " * 2)

    with pytest.raises(InputGuardrailViolation):
        run(estimation_service, request)

    assert fake.calls == []
    assert store.data == {}


def test_low_confidence_answer_is_out_of_scope_without_numbers(
    estimation_service, store, monkeypatch
):
    vague = sample_estimate().model_copy(update={"confidence_pct": 10})
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=vague))

    result = run(estimation_service, make_request())

    assert result["status"] == "out_of_scope"
    assert result["estimation_output_data"] is None
    assert result["estimation"].startswith("## Out of scope")


def test_confident_answer_is_estimated(estimation_service, store, monkeypatch):
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=sample_estimate()))

    result = run(estimation_service, make_request())

    assert result["status"] == "estimated"
    assert result["estimation_output_data"] is not None
