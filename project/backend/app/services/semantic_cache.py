"""Semantic cache of structured estimates (S4-O1-B), checked after an exact-match miss.

A description is embedded, and the nearest stored description in the same bucket is
looked up. The bucket holds what must match exactly for an answer to be reusable: the
prompt version, the project type, the shape of the response and the configured models.
Only the description is matched by meaning.

The cache never stops a request. A failed embedding, a Redis error or a setup error is
logged and counts as a miss, and a setup error turns the cache off until the app restarts.
In "log_only" mode the nearest estimate is found and logged but never served, so the
distance threshold can be tuned on real traffic first.
"""

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import litellm
from redisvl.extensions.cache.llm import SemanticCache
from redisvl.query.filter import Tag
from redisvl.utils.vectorize import CustomVectorizer

from app.config.cache import CacheSettings
from app.config.env import read_env_var
from app.config.logger import get_logger
from app.schemas.estimation import EstimationRequest
from app.services.estimate_cache import (
    REDIS_TIMEOUT_SECONDS,
    RESPONSE_SCHEMA_HASH,
    CachedEstimate,
    canonical_json,
)

logger = get_logger(__name__)

# Bump when the bucket fields or the stored entry change, so old entries are never read
INDEX_PREFIX = "estimate_semantic:v1"
BUCKET_FIELD = "bucket"
# The largest cosine distance, so the search returns the nearest entry whatever its
# distance and this module decides whether it is a hit
MAX_COSINE_DISTANCE = 2.0
# Longest wait for one embedding call, in seconds
EMBEDDING_TIMEOUT_SECONDS = 10.0

Mode = Literal["log_only", "on"]


class SemanticIndex(Protocol):
    """The part of RedisVL's SemanticCache this module uses. Tests pass a fake."""

    async def acheck(self, **kwargs: Any) -> list[dict[str, Any]]: ...

    async def astore(self, **kwargs: Any) -> str: ...


class Embedder(Protocol):
    async def embed(self, text: str) -> list[float]: ...


class LiteLLMEmbedder:
    """Embeddings through LiteLLM, so the provider layer stays in one library."""

    def __init__(self, model: str, api_key: str):
        self._model = model
        self._api_key = api_key

    async def embed(self, text: str) -> list[float]:
        response = await litellm.aembedding(
            model=self._model,
            input=[text],
            api_key=self._api_key,
            timeout=EMBEDDING_TIMEOUT_SECONDS,
        )
        return response.data[0]["embedding"]

    def embed_sync(self, text: str) -> list[float]:
        # Only for RedisVL, which embeds one text at setup to learn the vector size
        response = litellm.embedding(
            model=self._model,
            input=[text],
            api_key=self._api_key,
            timeout=EMBEDDING_TIMEOUT_SECONDS,
        )
        return response.data[0]["embedding"]


@dataclass(frozen=True)
class SemanticLookup:
    """The result of one lookup.

    `vector` is None when the description could not be embedded. `nearest` is the closest
    stored estimate in the bucket, whatever its distance, and `distance` is how far it is.
    `is_hit` is true only when the cache serves `nearest`: the mode is "on" and the
    distance is within the threshold. `would_hit` ignores the mode: it is true whenever the
    distance is within the threshold, so `log_only` shows what "on" would have served.
    """

    vector: list[float] | None
    nearest: CachedEstimate | None
    distance: float | None
    is_hit: bool
    would_hit: bool = False


MISS = SemanticLookup(vector=None, nearest=None, distance=None, is_hit=False)


def bucket_key(
    request: EstimationRequest,
    prompt_version: str,
    *,
    main_model: str,
    fallback_model: str | None,
) -> str:
    """Hash of the fields that must match exactly. A hex string, so it is a safe tag value."""
    fields = {
        "prompt_version": prompt_version,
        "project_type": request.project_type.value,
        "response_schema_hash": RESPONSE_SCHEMA_HASH,
        "main_model": main_model,
        "fallback_model": fallback_model,
    }
    return hashlib.sha256(canonical_json(fields)).hexdigest()[:32]


class SemanticEstimateCache:
    def __init__(
        self,
        *,
        mode: Mode,
        max_distance: float,
        main_model: str,
        fallback_model: str | None,
        embedder: Embedder,
        open_index,
    ):
        self._mode = mode
        self._max_distance = max_distance
        self._main_model = main_model
        self._fallback_model = fallback_model
        self._embedder = embedder
        # Called once, on the first use, so Redis or the embedding API being down at
        # startup does not stop the app
        self._open_index = open_index
        self._index: SemanticIndex | None = None
        self._disabled = False
        self._setup_lock = asyncio.Lock()

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def max_distance(self) -> float:
        return self._max_distance

    def _bucket(self, request: EstimationRequest, prompt_version: str) -> str:
        return bucket_key(
            request,
            prompt_version,
            main_model=self._main_model,
            fallback_model=self._fallback_model,
        )

    async def _get_index(self) -> SemanticIndex | None:
        if self._disabled:
            return None
        if self._index is not None:
            return self._index
        async with self._setup_lock:
            if self._index is None and not self._disabled:
                try:
                    # Blocking: RedisVL embeds one text and creates the index
                    self._index = await asyncio.to_thread(self._open_index)
                except Exception as exc:  # noqa: BLE001 - fail open
                    self._disabled = True
                    log_failure("setup", exc, disabled=True)
        return self._index

    async def lookup(
        self, request: EstimationRequest, prompt_version: str
    ) -> SemanticLookup:
        """Find the nearest stored estimate. Never raises: a failure is a miss."""
        index = await self._get_index()
        if index is None:
            return MISS
        vector: list[float] | None = None
        try:
            vector = await self._embedder.embed(request.description)
            hits = await index.acheck(
                vector=vector,
                num_results=1,
                filter_expression=Tag(BUCKET_FIELD)
                == self._bucket(request, prompt_version),
                distance_threshold=MAX_COSINE_DISTANCE,
                # The TTL counts from the write, so a popular entry still expires
                refresh_ttl=False,
            )
            if not hits:
                return SemanticLookup(vector, None, None, False)
            nearest = CachedEstimate.model_validate_json(hits[0]["response"])
            distance = float(hits[0]["vector_distance"])
        except Exception as exc:  # noqa: BLE001 - fail open
            # An invalid stored entry is a miss too: the next stored answer is a new entry
            log_failure("lookup", exc)
            return SemanticLookup(vector, None, None, False)
        would_hit = distance <= self._max_distance
        is_hit = self._mode == "on" and would_hit
        return SemanticLookup(vector, nearest, distance, is_hit, would_hit)

    async def store(
        self,
        request: EstimationRequest,
        prompt_version: str,
        estimate: CachedEstimate,
        vector: list[float] | None,
    ) -> None:
        """Store an estimate under its description. Never raises.

        `vector` comes from the lookup of the same request. When that lookup failed, there is
        no vector and nothing is stored, so a down embedding API is not called a second time.
        """
        if vector is None:
            return
        index = await self._get_index()
        if index is None:
            return
        try:
            await index.astore(
                prompt=request.description,
                response=estimate.model_dump_json(),
                vector=vector,
                filters={BUCKET_FIELD: self._bucket(request, prompt_version)},
            )
        except Exception as exc:  # noqa: BLE001 - fail open
            log_failure("store", exc)


def log_failure(operation: str, exc: Exception, *, disabled: bool = False) -> None:
    # Only the error type: the message can carry the connection details or the reply
    logger.warning(
        "semantic_cache_failed",
        operation=operation,
        error_type=type(exc).__name__,
        disabled=disabled,
    )


def build_semantic_cache(
    settings: CacheSettings, *, main_model: str, fallback_model: str | None
) -> SemanticEstimateCache | None:
    """Return the cache, or None when it is off or Redis is not configured.

    Nothing connects here. The index and the first embedding are made on the first use.
    """
    if settings.SEMANTIC_CACHE_MODE == "off" or settings.REDIS_URL is None:
        return None
    # No key means the embedding call fails, and the failure disables the cache on first use
    api_key = read_env_var(settings.EMBEDDING_PROVIDER_API_KEY) or ""
    embedder = LiteLLMEmbedder(settings.EMBEDDING_MODEL, api_key)
    redis_url = settings.REDIS_URL.get_secret_value()
    # One index for each embedding model, because vectors of different sizes cannot share one
    model_hash = hashlib.sha256(settings.EMBEDDING_MODEL.encode()).hexdigest()[:8]

    def open_index() -> SemanticCache:
        vectorizer = CustomVectorizer(embed=embedder.embed_sync, aembed=embedder.embed)
        return SemanticCache(
            name=f"{INDEX_PREFIX}:{model_hash}",
            distance_threshold=settings.SEMANTIC_CACHE_MAX_DISTANCE,
            ttl=settings.CACHE_TTL_SECONDS,
            vectorizer=vectorizer,
            filterable_fields=[{"name": BUCKET_FIELD, "type": "tag"}],
            redis_url=redis_url,
            connection_kwargs={
                "socket_connect_timeout": REDIS_TIMEOUT_SECONDS,
                "socket_timeout": REDIS_TIMEOUT_SECONDS,
            },
            refresh_ttl_on_hit=False,
        )

    return SemanticEstimateCache(
        mode=settings.SEMANTIC_CACHE_MODE,
        max_distance=settings.SEMANTIC_CACHE_MAX_DISTANCE,
        main_model=main_model,
        fallback_model=fallback_model,
        embedder=embedder,
        open_index=open_index,
    )
