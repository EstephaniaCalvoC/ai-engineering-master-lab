"""Exact-match cache of structured estimates (D6, D7).

The key covers only the fields that change the LLM's answer: the description, the project
type, the prompt version, the shape of the response and the configured models (main and
fallback). The configured models are in the key, so changing either one starts a clean
cache. The model that actually answered is not, so a fallback answer and a main answer share
a key and the cache does not depend on which provider was up. The output format and the detail
level are not in it, because the backend always asks the model for the most detailed
answer (D1, D11). The narrative and the view are built for each request, so they are not
stored either.
"""

import hashlib
import json
from typing import Any, Protocol

from pydantic import BaseModel
from redis import Redis

from app.config.cache import CacheSettings
from app.schemas.estimation import EstimationOutputData, EstimationRequest

# Bump the version when the key fields change, so old entries are never read as new ones
KEY_PREFIX = "estimate:v2:"
# Longest wait for one Redis command or connection. Past it the caller fails open and calls
# the LLM (S4-011), so a Redis that accepts connections but never answers cannot hold a request.
REDIS_TIMEOUT_SECONDS = 1.0


class KeyValueStore(Protocol):
    """The part of the Redis client the cache uses. Tests pass a fake with the same methods."""

    def get(self, name: str) -> bytes | None: ...

    def set(self, name: str, value: str, ex: int) -> Any: ...


class CachedEstimate(BaseModel):
    """What the cache stores for one key. Validated again every time it is read."""

    estimation_output_data: EstimationOutputData
    model: str
    provider: str


def canonical_json(value: Any) -> bytes:
    # Sorted keys and no spaces, so the same value always gives the same bytes
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def response_schema_hash() -> str:
    # Changes when the structured output changes, so old entries stop matching
    schema = EstimationOutputData.model_json_schema()
    return hashlib.sha256(canonical_json(schema)).hexdigest()


RESPONSE_SCHEMA_HASH = response_schema_hash()


def cache_key(
    request: EstimationRequest,
    prompt_version: str,
    *,
    main_model: str,
    fallback_model: str | None,
) -> str:
    fields = {
        "description": request.description,
        "project_type": request.project_type.value,
        "prompt_version": prompt_version,
        "response_schema_hash": RESPONSE_SCHEMA_HASH,
        "main_model": main_model,
        "fallback_model": fallback_model,
    }
    return KEY_PREFIX + hashlib.sha256(canonical_json(fields)).hexdigest()


# Enough hex characters to tell estimates apart in the logs, and shorter than the full hash
SHORT_KEY_LENGTH = 12


def short_cache_key(
    request: EstimationRequest,
    prompt_version: str,
    *,
    main_model: str,
    fallback_model: str | None,
) -> str:
    """The start of the cache key, for logs (S4-012). It is a hash, so no description is shown."""
    key = cache_key(
        request,
        prompt_version,
        main_model=main_model,
        fallback_model=fallback_model,
    )
    return key.removeprefix(KEY_PREFIX)[:SHORT_KEY_LENGTH]


class EstimateCache:
    def __init__(
        self,
        store: KeyValueStore,
        ttl_seconds: int,
        *,
        main_model: str,
        fallback_model: str | None,
    ):
        self._store = store
        self._ttl_seconds = ttl_seconds
        self._main_model = main_model
        self._fallback_model = fallback_model

    def _key(self, request: EstimationRequest, prompt_version: str) -> str:
        return cache_key(
            request,
            prompt_version,
            main_model=self._main_model,
            fallback_model=self._fallback_model,
        )

    def get(
        self, request: EstimationRequest, prompt_version: str
    ) -> CachedEstimate | None:
        """Return the stored estimate, or None on a miss.

        Raises pydantic.ValidationError if the stored entry is not a valid estimate. The
        caller decides what to do (S4-011).
        """
        raw = self._store.get(self._key(request, prompt_version))
        if raw is None:
            return None
        return CachedEstimate.model_validate_json(raw)

    def set(
        self,
        request: EstimationRequest,
        prompt_version: str,
        estimate: CachedEstimate,
    ) -> None:
        self._store.set(
            self._key(request, prompt_version),
            estimate.model_dump_json(),
            ex=self._ttl_seconds,
        )


def build_estimate_cache(
    settings: CacheSettings, *, main_model: str, fallback_model: str | None
) -> EstimateCache | None:
    """Return the cache, or None when REDIS_URL is empty.

    The client does not connect here: redis-py connects on the first command, so a Redis
    that is down does not stop the app from starting.
    """
    if settings.REDIS_URL is None:
        return None
    client = Redis.from_url(
        settings.REDIS_URL.get_secret_value(),
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
    )
    return EstimateCache(
        client,
        ttl_seconds=settings.CACHE_TTL_SECONDS,
        main_model=main_model,
        fallback_model=fallback_model,
    )
