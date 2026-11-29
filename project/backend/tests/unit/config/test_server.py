import pytest
from pydantic import ValidationError

from app.config import ServerSettings, get_server_settings


def test_defaults_when_no_env_is_set():
    settings = ServerSettings()

    assert settings.APP_ENV == "production"
    assert settings.LOG_LEVEL == "INFO"
    assert settings.HOST == "127.0.0.1"
    assert settings.PORT == 8001


def test_values_are_read_from_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9000")

    settings = ServerSettings()

    assert settings.APP_ENV == "production"
    assert settings.LOG_LEVEL == "INFO"
    assert settings.HOST == "0.0.0.0"
    assert settings.PORT == 9000


@pytest.mark.parametrize(
    "app_env, log_level, expected",
    [
        ("development", "DEBUG", True),
        ("development", "INFO", False),
        ("production", "DEBUG", False),
        ("production", "INFO", False),
    ],
)
def test_content_is_logged_only_at_debug_outside_production(
    app_env, log_level, expected
):
    settings = ServerSettings(APP_ENV=app_env, LOG_LEVEL=log_level)

    assert settings.log_content is expected


def test_content_is_not_logged_when_app_env_is_missing(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    assert ServerSettings().log_content is False


def test_app_env_only_accepts_development_or_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")

    with pytest.raises(ValidationError):
        ServerSettings()


def test_get_server_settings_returns_cached_instance():
    assert get_server_settings() is get_server_settings()
