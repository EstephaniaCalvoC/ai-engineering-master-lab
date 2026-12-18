import pytest
from pydantic import ValidationError

from app.config import CacheSettings
from app.config.cache import DEFAULT_CACHE_TTL_SECONDS


def test_defaults_when_no_env_is_set():
    settings = CacheSettings()

    assert settings.REDIS_URL is None
    assert settings.CACHE_TTL_SECONDS == 86_400
    assert settings.CACHE_TTL_SECONDS == DEFAULT_CACHE_TTL_SECONDS
    assert settings.is_enabled is False


def test_empty_redis_url_turns_the_cache_off(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "")

    settings = CacheSettings()

    assert settings.REDIS_URL is None
    assert settings.is_enabled is False


@pytest.mark.parametrize(
    "url",
    ["redis://localhost:6379/0", "rediss://user:pass@cache.example.com:6380/1"],
)
def test_redis_url_is_read_from_env_as_a_secret(monkeypatch, url):
    monkeypatch.setenv("REDIS_URL", url)

    settings = CacheSettings()

    assert settings.is_enabled is True
    assert settings.REDIS_URL is not None
    assert settings.REDIS_URL.get_secret_value() == url
    # The URL can hold a password, so repr must not show it
    assert url not in repr(settings)


def test_ttl_is_read_from_env(monkeypatch):
    monkeypatch.setenv("CACHE_TTL_SECONDS", "3600")

    assert CacheSettings().CACHE_TTL_SECONDS == 3600


@pytest.mark.parametrize("value", ["0", "-1"])
def test_ttl_must_be_positive(monkeypatch, value):
    monkeypatch.setenv("CACHE_TTL_SECONDS", value)

    with pytest.raises(ValidationError):
        CacheSettings()


@pytest.mark.parametrize(
    "url",
    ["localhost:6379", "http://localhost:6379", "memcached://localhost:11211"],
)
def test_redis_url_must_use_a_redis_scheme(monkeypatch, url):
    monkeypatch.setenv("REDIS_URL", url)

    with pytest.raises(ValidationError) as error:
        CacheSettings()

    # The value is not echoed, because it can hold a password
    assert url not in str(error.value)


def test_semantic_cache_is_off_by_default():
    settings = CacheSettings()

    assert settings.SEMANTIC_CACHE_MODE == "off"
    assert settings.SEMANTIC_CACHE_MAX_DISTANCE == 0.1


def test_semantic_cache_needs_redis(monkeypatch):
    monkeypatch.setenv("SEMANTIC_CACHE_MODE", "log_only")

    with pytest.raises(ValidationError, match="needs REDIS_URL"):
        CacheSettings()


def test_semantic_cache_can_be_turned_on_with_redis(monkeypatch):
    monkeypatch.setenv("SEMANTIC_CACHE_MODE", "on")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")

    assert CacheSettings().SEMANTIC_CACHE_MODE == "on"


def test_embedding_key_must_be_a_variable_name(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER_API_KEY", "sk-abc 123")

    with pytest.raises(ValidationError, match="name of an environment variable"):
        CacheSettings()
