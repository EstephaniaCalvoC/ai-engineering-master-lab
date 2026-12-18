from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.env import ENV_FILE, ENV_VAR_NAME

REDIS_URL_SCHEMES = ("redis://", "rediss://")
# 24 hours. The cache key ignores the model and provider, so the TTL bounds how long
# an answer from a previous model can be served after a model change.
DEFAULT_CACHE_TTL_SECONDS = 86_400


class CacheSettings(BaseSettings):
    # hide_input_in_errors keeps a password inside the Redis URL out of validation errors
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    # Redis URL for the exact-match cache, such as redis://localhost:6379/0. It can hold a
    # password, so it is a secret. Empty (the default) turns the cache off.
    REDIS_URL: SecretStr | None = None
    # How long a cached estimate is kept, in seconds
    CACHE_TTL_SECONDS: int = Field(default=DEFAULT_CACHE_TTL_SECONDS, gt=0)

    # Semantic cache (S4-O1-B), checked after an exact-match miss. "off" turns it off.
    # "log_only" looks up and logs the nearest stored estimate but never serves it, so the
    # distance threshold can be tuned on real traffic. "on" serves hits.
    SEMANTIC_CACHE_MODE: Literal["off", "log_only", "on"] = "off"
    # Largest cosine distance (1 - similarity, from 0 to 2) that counts as a hit. Not tuned
    # yet: read the logged distances in log_only mode before using "on".
    SEMANTIC_CACHE_MAX_DISTANCE: float = Field(default=0.1, ge=0, le=2)
    # Embedding model, in LiteLLM's naming
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    # Name of the env var that holds the embedding provider's API key
    EMBEDDING_PROVIDER_API_KEY: str = "OPENAI_API_KEY"

    @field_validator("REDIS_URL", mode="before")
    @classmethod
    def empty_to_none(cls, value):
        # An empty value in .env means "not set"
        return None if value == "" else value

    @field_validator("REDIS_URL")
    @classmethod
    def must_be_a_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(
            REDIS_URL_SCHEMES
        ):
            # Not echoing the value: it may hold a password
            raise ValueError("must start with redis:// or rediss://")
        return value

    @field_validator("EMBEDDING_PROVIDER_API_KEY")
    @classmethod
    def must_name_an_env_var(cls, value: str) -> str:
        # Catch someone pasting the key itself instead of its variable name
        if not ENV_VAR_NAME.fullmatch(value):
            raise ValueError(
                "must be the name of an environment variable, such as "
                "OPENAI_API_KEY, not the API key itself"
            )
        return value

    @model_validator(mode="after")
    def semantic_cache_needs_redis(self):
        if self.SEMANTIC_CACHE_MODE != "off" and self.REDIS_URL is None:
            raise ValueError("SEMANTIC_CACHE_MODE needs REDIS_URL")
        return self

    @property
    def is_enabled(self) -> bool:
        return self.REDIS_URL is not None


@lru_cache
def get_cache_settings() -> CacheSettings:
    return CacheSettings()
