import json

import pytest
from pydantic import ValidationError

from app.config import CacheSettings
from app.schemas.estimation import EstimationRequest, OutputFormat
from app.services import estimate_cache as cache_module
from app.services.estimate_cache import (
    CachedEstimate,
    EstimateCache,
    build_estimate_cache,
    cache_key,
)
from tests.helpers.cache import FakeStore
from tests.helpers.llm import estimate_body, sample_estimate


def request(**fields) -> EstimationRequest:
    return EstimationRequest(**estimate_body(**fields))


def stored_estimate() -> CachedEstimate:
    return CachedEstimate(
        estimation_output_data=sample_estimate(),
        model="claude-sonnet-5-5",
        provider="anthropic",
    )


MODELS = {"main_model": "main-a", "fallback_model": "fallback-a"}


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
def cache(store) -> EstimateCache:
    return EstimateCache(
        store, ttl_seconds=3600, main_model="main-a", fallback_model="fallback-a"
    )


def test_miss_returns_none(cache):
    assert cache.get(request(), "v1") is None


def test_set_then_get_returns_the_same_estimate(cache):
    cache.set(request(), "v1", stored_estimate())

    found = cache.get(request(), "v1")

    assert found == stored_estimate()


def test_set_writes_with_the_configured_ttl(cache, store):
    cache.set(request(), "v1", stored_estimate())

    assert list(store.ttls.values()) == [3600]


def test_key_has_the_prefix_and_no_description_text(store, cache):
    cache.set(
        request(description="Secret client wording " * 5), "v1", stored_estimate()
    )

    (key,) = store.data
    assert key.startswith("estimate:")
    assert "Secret client wording" not in key


def test_same_request_gives_the_same_key():
    assert cache_key(request(), "v1", **MODELS) == cache_key(request(), "v1", **MODELS)


@pytest.mark.parametrize(
    "changed",
    [
        {"description": "A different project description, long enough to pass"},
        {"project_type": "mobile_app"},
    ],
)
def test_fields_that_shape_the_answer_change_the_key(changed):
    assert cache_key(request(), "v1", **MODELS) != cache_key(
        request(**changed), "v1", **MODELS
    )


def test_prompt_version_changes_the_key():
    assert cache_key(request(), "v1", **MODELS) != cache_key(request(), "v2", **MODELS)


@pytest.mark.parametrize(
    "changed",
    [
        {"main_model": "main-b"},
        {"fallback_model": "fallback-b"},
        {"fallback_model": None},
    ],
)
def test_configured_models_change_the_key(changed):
    assert cache_key(request(), "v1", **MODELS) != cache_key(
        request(), "v1", **{**MODELS, **changed}
    )


def test_output_format_and_detail_level_do_not_change_the_key():
    base = cache_key(request(), "v1", **MODELS)

    assert cache_key(request(output_format="phases_table"), "v1", **MODELS) == base
    assert cache_key(request(output_format="line_items"), "v1", **MODELS) == base
    assert cache_key(request(detail_level="summary"), "v1", **MODELS) == base


def test_schema_hash_changes_the_key(monkeypatch):
    before = cache_key(request(), "v1", **MODELS)

    monkeypatch.setattr(cache_module, "RESPONSE_SCHEMA_HASH", "another-schema")

    assert cache_key(request(), "v1", **MODELS) != before


def test_stored_value_holds_the_estimate_and_its_provider_only(cache, store):
    cache.set(request(), "v1", stored_estimate())

    (raw,) = store.data.values()
    stored = json.loads(raw)
    assert stored["model"] == "claude-sonnet-5-5"
    assert stored["provider"] == "anthropic"
    assert "estimation" not in stored
    assert "output_format" not in stored
    assert "detail_level" not in stored


def test_invalid_stored_entry_raises_on_read(cache, store):
    # A team that does not match the task roles: the schema rejects it on read
    entry = json.loads(stored_estimate().model_dump_json())
    entry["estimation_output_data"]["team"] = [
        {"role": "Data engineer", "count": 1, "part_time": False}
    ]
    store.data[cache_key(request(), "v1", **MODELS)] = json.dumps(entry).encode()

    with pytest.raises(ValidationError):
        cache.get(request(), "v1")


def test_garbage_stored_entry_raises_on_read(cache, store):
    store.data[cache_key(request(), "v1", **MODELS)] = b"not json"

    with pytest.raises(ValidationError):
        cache.get(request(), "v1")


def test_build_returns_none_when_redis_url_is_empty():
    assert build_estimate_cache(CacheSettings(), **MODELS) is None


def test_build_does_not_connect_to_an_unreachable_redis():
    # Nothing listens on this port. Building the cache must still work, because the
    # client connects on its first command.
    settings = CacheSettings(REDIS_URL="redis://127.0.0.1:1/0", CACHE_TTL_SECONDS=60)

    built = build_estimate_cache(settings, **MODELS)

    assert isinstance(built, EstimateCache)


def test_output_format_is_not_read_from_the_stored_entry(cache):
    # The entry carries no view: two requests that differ only in format both get the
    # same stored estimate, and the caller builds each view from it
    cache.set(
        request(output_format=OutputFormat.NARRATIVE.value), "v1", stored_estimate()
    )

    found = cache.get(request(output_format=OutputFormat.LINE_ITEMS.value), "v1")

    assert found == stored_estimate()
