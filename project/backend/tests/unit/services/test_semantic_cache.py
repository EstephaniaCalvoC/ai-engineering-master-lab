import asyncio

import pytest

from app.schemas.estimation import EstimationRequest, ProjectType
from app.services.estimate_cache import CachedEstimate
from app.services.semantic_cache import SemanticEstimateCache, bucket_key
from tests.helpers.llm import estimate_body, sample_estimate
from tests.helpers.semantic import FakeEmbedder, FakeIndex

BAKERY = "A web app for a bakery with online orders and a customer login"
SIMILAR = "A website for a bakery with online orders and a customer login"
OTHER = "A mobile game with multiplayer lobbies and in-app purchases"
VECTORS = {BAKERY: [1.0, 0.0], SIMILAR: [0.99, 0.1], OTHER: [0.0, 1.0]}
VERSION = "v1"


def make_request(description: str = BAKERY, **fields) -> EstimationRequest:
    return EstimationRequest(**estimate_body(description, **fields))


def entry() -> CachedEstimate:
    return CachedEstimate(
        estimation_output_data=sample_estimate(), model="fake-model", provider="fake"
    )


def make_cache(
    index=None, embedder=None, *, mode="on", max_distance=0.1, open_index=None
):
    index = index or FakeIndex()
    cache = SemanticEstimateCache(
        mode=mode,
        max_distance=max_distance,
        main_model="main",
        fallback_model=None,
        embedder=embedder or FakeEmbedder(VECTORS),
        open_index=open_index or (lambda: index),
    )
    return cache, index


def lookup(cache, request):
    return asyncio.run(cache.lookup(request, VERSION))


def store(cache, request, vector):
    asyncio.run(cache.store(request, VERSION, entry(), vector))


def test_a_close_description_is_a_hit():
    cache, _ = make_cache()
    store(cache, make_request(BAKERY), VECTORS[BAKERY])

    result = lookup(cache, make_request(SIMILAR))

    assert result.is_hit
    assert result.nearest == entry()
    assert 0 < result.distance <= 0.1


def test_a_distant_description_is_a_miss_but_reports_the_nearest():
    cache, _ = make_cache()
    store(cache, make_request(BAKERY), VECTORS[BAKERY])

    result = lookup(cache, make_request(OTHER))

    assert not result.is_hit
    assert result.nearest is not None
    assert result.distance > 0.1


def test_log_only_finds_the_match_but_never_serves_it():
    cache, _ = make_cache(mode="log_only")
    store(cache, make_request(BAKERY), VECTORS[BAKERY])

    result = lookup(cache, make_request(SIMILAR))

    assert not result.is_hit
    assert result.nearest == entry()
    assert result.distance < 0.1


def test_the_lookup_returns_the_vector_so_the_store_does_not_embed_again():
    embedder = FakeEmbedder(VECTORS)
    cache, _ = make_cache(embedder=embedder)

    result = lookup(cache, make_request(BAKERY))
    store(cache, make_request(BAKERY), result.vector)

    assert result.vector == VECTORS[BAKERY]
    assert embedder.texts == [BAKERY]


@pytest.mark.parametrize(
    "other",
    [
        {"project_type": ProjectType.MOBILE_APP.value},
    ],
)
def test_a_different_bucket_never_matches(other):
    cache, _ = make_cache()
    store(cache, make_request(BAKERY), VECTORS[BAKERY])

    result = lookup(cache, make_request(BAKERY, **other))

    assert result.nearest is None


def test_the_prompt_version_and_the_models_are_in_the_bucket():
    request = make_request()
    base = bucket_key(request, "v1", main_model="a", fallback_model=None)

    assert base != bucket_key(request, "v2", main_model="a", fallback_model=None)
    assert base != bucket_key(request, "v1", main_model="b", fallback_model=None)
    assert base != bucket_key(request, "v1", main_model="a", fallback_model="c")


def test_the_output_format_and_the_detail_level_are_not_in_the_bucket():
    base = bucket_key(make_request(), "v1", main_model="a", fallback_model=None)
    other = make_request(output_format="line_items", detail_level="summary")

    assert base == bucket_key(other, "v1", main_model="a", fallback_model=None)


def test_a_hit_does_not_extend_the_entry_lifetime():
    cache, index = make_cache()
    lookup(cache, make_request())

    assert index.check_kwargs[0]["refresh_ttl"] is False


def test_an_embedding_failure_is_a_miss_and_nothing_is_stored():
    cache, index = make_cache(embedder=FakeEmbedder({}, error=TimeoutError()))

    result = lookup(cache, make_request())
    store(cache, make_request(), result.vector)

    assert result.nearest is None and result.vector is None
    assert index.entries == []


def test_a_redis_error_is_a_miss():
    cache, _ = make_cache(index=FakeIndex(error=ConnectionError()))

    result = lookup(cache, make_request())

    assert not result.is_hit
    assert result.nearest is None


def test_a_setup_error_turns_the_cache_off_and_is_not_retried():
    calls = []

    def open_index():
        calls.append(1)
        raise ConnectionError

    cache, _ = make_cache(open_index=open_index)

    first = lookup(cache, make_request())
    second = lookup(cache, make_request())

    assert not first.is_hit and not second.is_hit
    assert len(calls) == 1


def test_an_invalid_stored_entry_is_a_miss():
    cache, index = make_cache()
    store(cache, make_request(BAKERY), VECTORS[BAKERY])
    index.entries[0]["response"] = '{"not": "an estimate"}'

    assert not lookup(cache, make_request(SIMILAR)).is_hit
