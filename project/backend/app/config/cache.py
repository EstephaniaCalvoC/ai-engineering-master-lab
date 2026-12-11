from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.env import ENV_FILE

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

    @property
    def is_enabled(self) -> bool:
        return self.REDIS_URL is not None


@lru_cache
def get_cache_settings() -> CacheSettings:
    return CacheSettings()
