import json
import logging

import pytest

from app.config import get_server_settings
from app.config.logger import (
    LITELLM_LOGGERS,
    RESTRICTED_LOGGERS,
    configure_logging,
    get_logger,
)

SECRET = "SECRET-CONTENT"


@pytest.fixture(autouse=True)
def restore_logging():
    """configure_logging() changes global logging state; put it back after each test."""
    root = logging.getLogger()
    names = (*RESTRICTED_LOGGERS, "uvicorn", "uvicorn.error", "uvicorn.access")
    loggers = [logging.getLogger(name) for name in names]
    state = [(lg, lg.level, lg.handlers[:], lg.propagate) for lg in loggers]
    level, handlers = root.level, root.handlers[:]
    yield
    root.setLevel(level)
    root.handlers[:] = handlers
    for logger, old_level, old_handlers, propagate in state:
        logger.setLevel(old_level)
        logger.handlers[:] = old_handlers
        logger.propagate = propagate


def configure(monkeypatch, app_env="production", log_level="DEBUG"):
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("LOG_LEVEL", log_level)
    get_server_settings.cache_clear()
    configure_logging()


def json_lines(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_configure_logging_applies_log_level(monkeypatch):
    configure(monkeypatch, log_level="WARNING")

    assert logging.getLogger().level == logging.WARNING


def test_production_writes_one_json_object_per_line_to_stdout(monkeypatch, capsys):
    configure(monkeypatch)

    get_logger("app.example").info("something_happened", count=2)
    logging.getLogger("some.library").warning("plain %s", "message")

    ours, theirs = json_lines(capsys)
    assert (ours["event"], ours["count"], ours["level"]) == (
        "something_happened",
        2,
        "info",
    )
    assert ours["logger"] == "app.example"
    assert ours["timestamp"].endswith("Z")
    assert (theirs["event"], theirs["level"]) == ("plain message", "warning")


def test_development_writes_readable_lines(monkeypatch, capsys):
    configure(monkeypatch, app_env="development")

    get_logger("app.example").info("something_happened", count=2)

    out = capsys.readouterr().out
    assert "something_happened" in out and "count=2" in out
    assert not out.startswith("{")


def test_calling_it_twice_does_not_duplicate_lines(monkeypatch, capsys):
    configure(monkeypatch)
    configure_logging()

    get_logger("app.example").info("once")

    assert len(json_lines(capsys)) == 1


@pytest.mark.parametrize("name", RESTRICTED_LOGGERS)
@pytest.mark.parametrize("app_env", ["development", "production"])
def test_sdk_and_http_loggers_cannot_log_below_warning(
    monkeypatch, capsys, name, app_env
):
    configure(monkeypatch, app_env=app_env)
    child = logging.getLogger(f"{name}._base_client")

    child.debug("Request options: %s", SECRET)
    child.info(SECRET)
    # Even if something lowers the level afterwards, as OPENAI_LOG would
    logging.getLogger(name).setLevel(logging.DEBUG)
    child.debug(SECRET)
    child.warning("still visible")

    out = capsys.readouterr().out
    assert SECRET not in out
    assert "still visible" in out


@pytest.mark.parametrize("name", LITELLM_LOGGERS)
def test_litellm_warnings_are_written_once_in_the_app_format(monkeypatch, capsys, name):
    import litellm  # noqa: F401  (adds LiteLLM's own handlers to its loggers)

    monkeypatch.setenv("APP_ENV", "production")
    get_server_settings.cache_clear()
    configure_logging()

    logging.getLogger(name).warning("from-litellm")

    captured = capsys.readouterr()
    [line] = [line for line in captured.out.splitlines() if "from-litellm" in line]
    assert json.loads(line)["event"] == "from-litellm"
    assert "from-litellm" not in captured.err
    assert logging.getLogger(name).handlers == []


def fail_with_content():
    transcription = SECRET + "-LOCAL"
    try:
        try:
            raise ValueError(f"cause quotes {SECRET}")
        except ValueError as cause:
            raise RuntimeError(f"error quotes {SECRET}") from cause
    except RuntimeError:
        get_logger("app.example").exception("unexpected", error_detail=SECRET)
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    return transcription


def test_production_tracebacks_have_types_and_frames_but_no_content(
    monkeypatch, capsys
):
    configure(monkeypatch)

    fail_with_content()

    lines = json_lines(capsys)
    assert len(lines) == 2
    for line in lines:
        assert line["error_type"] == "RuntimeError"
        assert [item["type"] for item in line["exception"]] == [
            "ValueError",
            "RuntimeError",
        ]
        assert "in fail_with_content" in line["exception"][-1]["frames"][0]
        assert SECRET not in json.dumps(line)


def test_development_debug_tracebacks_have_messages_but_no_locals(monkeypatch, capsys):
    configure(monkeypatch, app_env="development")

    fail_with_content()

    out = capsys.readouterr().out
    assert f"error quotes {SECRET}" in out
    assert f"{SECRET}-LOCAL" not in out


@pytest.mark.parametrize(
    "app_env, log_level, visible",
    [
        ("development", "DEBUG", True),
        ("development", "INFO", False),
        ("production", "DEBUG", False),
    ],
)
def test_content_keys_follow_the_content_rule(
    monkeypatch, capsys, app_env, log_level, visible
):
    configure(monkeypatch, app_env=app_env, log_level=log_level)

    get_logger("app.example").warning(
        "event",
        system_prompt=SECRET,
        messages=[SECRET],
        reply=SECRET,
        error_detail=SECRET,
    )

    assert (SECRET in capsys.readouterr().out) is visible
