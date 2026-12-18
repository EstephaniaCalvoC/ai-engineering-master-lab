import asyncio
import logging

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.config import CacheSettings
from app.prompts.loader import ACTIVE_PROMPT_VERSION
from app.schemas.estimation import EstimationRequest
from app.services.estimate_cache import (
    REDIS_TIMEOUT_SECONDS,
    EstimateCache,
    build_estimate_cache,
    cache_key,
)
from tests.helpers.cache import FakeStore
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate
from tests.helpers.logs import events_named


class FlakyStore(FakeStore):
    """A store whose reads and/or writes raise, as a Redis that is down or slow would."""

    def __init__(self, error: Exception, *, fail_reads: bool, fail_writes: bool):
        super().__init__()
        self.error = error
        self.fail_reads = fail_reads
        self.fail_writes = fail_writes

    def get(self, name: str) -> bytes | None:
        if self.fail_reads:
            raise self.error
        return super().get(name)

    def set(self, name: str, value: str, ex: int) -> bool:
        if self.fail_writes:
            raise self.error
        return super().set(name, value, ex)


def make_request() -> EstimationRequest:
    return EstimationRequest(**estimate_body())


def run(service, request: EstimationRequest) -> dict:
    return asyncio.run(service.generate_estimation(request))


def use_cache(service, monkeypatch, store) -> None:
    monkeypatch.setattr(
        service,
        "cache",
        EstimateCache(
            store,
            ttl_seconds=3600,
            main_model=service.MAIN_MODEL,
            fallback_model=service.FALLBACK_MODEL,
        ),
    )
    monkeypatch.setattr(service, "fallback_llm", None)


@pytest.mark.parametrize(
    "error", [RedisConnectionError("refused"), RedisTimeoutError("slow")]
)
def test_redis_down_still_answers_from_the_llm(
    estimation_service, monkeypatch, caplog, error
):
    store = FlakyStore(error, fail_reads=True, fail_writes=True)
    use_cache(estimation_service, monkeypatch, store)
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    with caplog.at_level(logging.WARNING):
        result = run(estimation_service, make_request())

    assert result["source"] == "llm"
    assert result["estimation_output_data"] == sample_estimate()
    assert len(fake.calls) == 1
    events = events_named(caplog, "estimate_cache_failed")
    assert [(e["operation"], e["error_type"]) for e in events] == [
        ("get", type(error).__name__),
        ("set", type(error).__name__),
    ]


def test_failed_write_still_returns_the_answer(estimation_service, monkeypatch, caplog):
    # Reads work and miss, so the LLM is called, and only the store after it fails
    store = FlakyStore(
        RedisConnectionError("refused"), fail_reads=False, fail_writes=True
    )
    use_cache(estimation_service, monkeypatch, store)
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    with caplog.at_level(logging.WARNING):
        result = run(estimation_service, make_request())

    assert result["source"] == "llm"
    assert len(fake.calls) == 1
    [event] = events_named(caplog, "estimate_cache_failed")
    assert (event["operation"], event["error_type"]) == ("set", "ConnectionError")


def test_invalid_entry_is_a_miss_and_the_next_answer_overwrites_it(
    estimation_service, monkeypatch, caplog
):
    store = FakeStore()
    store.data[
        cache_key(
            make_request(),
            ACTIVE_PROMPT_VERSION,
            main_model=estimation_service.MAIN_MODEL,
            fallback_model=estimation_service.FALLBACK_MODEL,
        )
    ] = b'{"not": "an estimate"}'
    use_cache(estimation_service, monkeypatch, store)
    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(estimation_service, "llm", fake)

    with caplog.at_level(logging.WARNING):
        first = run(estimation_service, make_request())

    assert first["source"] == "llm"
    assert len(fake.calls) == 1
    [event] = events_named(caplog, "estimate_cache_failed")
    assert (event["operation"], event["error_type"]) == ("get", "ValidationError")

    # The LLM answer replaced the invalid entry, so the next request is a valid hit
    second = run(estimation_service, make_request())
    assert second["source"] == "cache"
    assert len(fake.calls) == 1


def test_client_gives_up_on_an_unresponsive_redis_after_a_short_timeout():
    # Without timeouts, a Redis that accepts connections but never answers would hold the
    # request for as long as the OS allows
    built = build_estimate_cache(
        CacheSettings(REDIS_URL="redis://127.0.0.1:1/0", CACHE_TTL_SECONDS=60),
        main_model="main-a",
        fallback_model="fallback-a",
    )

    kwargs = built._store.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == REDIS_TIMEOUT_SECONDS
    assert kwargs["socket_connect_timeout"] == REDIS_TIMEOUT_SECONDS


def test_cache_failure_logs_no_description_or_reply(
    estimation_service, monkeypatch, caplog
):
    store = FlakyStore(
        RedisConnectionError("refused"), fail_reads=True, fail_writes=True
    )
    use_cache(estimation_service, monkeypatch, store)
    monkeypatch.setattr(estimation_service, "llm", FakeAdapter(reply=sample_estimate()))

    with caplog.at_level(logging.WARNING):
        run(estimation_service, make_request())

    logged = " ".join(str(record.msg) for record in caplog.records)
    assert "A" * 120 not in logged
    assert "phases" not in logged
