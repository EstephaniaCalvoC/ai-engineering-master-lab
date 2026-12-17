"""What every provider adapter must do, checked over HTTP against a local fake provider.

The tests use the public interface (build_adapter, LLMAdapter and LoggedAdapter), so they
stay the same when the code behind it changes. Only set_timeout and the shortened backoff
depend on that code.
"""

import asyncio
import json
import logging
import time
from contextlib import aclosing

import litellm
import pytest
from pydantic import BaseModel, ConfigDict

from app.config import get_server_settings
from app.config.logger import RESTRICTED_LOGGERS, configure_logging
from app.config.pricing import DEFAULT_PRICES_FILE, PriceCatalog
from app.schemas.estimation import EstimationOutputData
from app.services.llm import (
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMSchemaMismatch,
    LLMUnavailable,
    StreamStats,
    TokenUsage,
    build_adapter,
    litellm_adapter,
)
from app.services.llm.logged_adapter import LoggedAdapter
from tests.helpers.fake_provider import (
    HANG_SECONDS,
    STREAM_REPLY,
    USAGE,
    FakeProvider,
)
from tests.helpers.llm import drain, sample_estimate
from tests.helpers.logs import events_named

PROVIDERS = ("anthropic", "openai")
MODELS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-6-luna"}
API_KEY = "sk-GIVEN-KEY-MARKER"
MAX_OUTPUT_TOKENS = 1234
SYSTEM_PROMPT = "SYSTEM-MARKER"
USER_MESSAGE = "USER-MARKER"
CONVERSATION = [
    {"role": "user", "content": "first"},
    {"role": "assistant", "content": "second"},
    {"role": "user", "content": "third"},
]
EXPECTED_USAGE = TokenUsage(**USAGE)


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    # Setup that depends on the adapter's code: the Router's backoff and jitter
    monkeypatch.setattr(litellm.utils, "INITIAL_RETRY_DELAY", 0.001)
    monkeypatch.setattr(litellm.utils, "JITTER", 0)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
    monkeypatch.setenv("OPENAI_BASE_URL", f"{fake.url}/v1")
    # Keys the adapter must not use: it gets its key as an argument
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ENVIRONMENT-KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ENVIRONMENT-KEY")
    yield fake
    fake.close()


@pytest.fixture
def restore_logging():
    """configure_logging() changes global logging state; put it back after the test."""
    names = (None, *RESTRICTED_LOGGERS)
    loggers = [logging.getLogger(name) for name in names]
    state = [(logger, logger.level, logger.handlers[:]) for logger in loggers]
    yield
    for logger, level, handlers in state:
        logger.setLevel(level)
        logger.handlers[:] = handlers


def make(name, max_retries=0):
    return build_adapter(
        provider=name,
        model=MODELS[name],
        api_key=API_KEY,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_retries=max_retries,
    )


def logged(name, max_retries=0):
    return LoggedAdapter(
        make(name, max_retries),
        prices=PriceCatalog(DEFAULT_PRICES_FILE),
        fallback_used=False,
    )


def generate(adapter):
    return asyncio.run(
        adapter.generate(SYSTEM_PROMPT, USER_MESSAGE, EstimationOutputData)
    )


def stream(adapter, stats=None) -> list[str]:
    """The pieces of a stream. An error carries the pieces received before it."""
    pieces: list[str] = []
    try:
        asyncio.run(drain(adapter.stream(SYSTEM_PROMPT, CONVERSATION, stats), pieces))
    except Exception as exc:
        exc.pieces = pieces
        raise
    return pieces


def call(adapter, mode):
    return generate(adapter) if mode == "generate" else stream(adapter)


def sent_key(headers) -> str:
    # A key can travel in either header, depending on the client
    return headers.get("x-api-key") or headers["authorization"].removeprefix("Bearer ")


def text_of(content) -> str:
    """Message content can be a string or a list of text blocks. Both mean the same."""
    if isinstance(content, str):
        return content
    return "".join(block["text"] for block in content)


def sent_conversation(name, body) -> list[tuple[str, str]]:
    """(role, text) of everything the model reads, the system prompt first."""
    messages = [(m["role"], text_of(m["content"])) for m in body["messages"]]
    if name == "anthropic":
        return [("system", text_of(body["system"])), *messages]
    return messages


def output_limit(name, body) -> int:
    return body["max_tokens" if name == "anthropic" else "max_completion_tokens"]


# Requests


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_request_has_the_model_prompts_limit_and_given_key(provider, name, mode):
    call(make(name), mode)

    [(_, headers, body)] = provider.requests
    assert body["model"] == MODELS[name]
    assert output_limit(name, body) == MAX_OUTPUT_TOKENS
    expected = (
        [("user", USER_MESSAGE)]
        if mode == "generate"
        else [(m["role"], m["content"]) for m in CONVERSATION]
    )
    assert sent_conversation(name, body) == [("system", SYSTEM_PROMPT), *expected]
    assert sent_key(headers) == API_KEY


@pytest.mark.parametrize("name", PROVIDERS)
def test_generate_asks_for_native_json_schema_output(provider, name):
    generate(make(name))

    [(_, _, body)] = provider.requests
    # Native structured output, not a forced tool call
    assert "tools" not in body
    assert "tool_choice" not in body
    # Anthropic has two request fields for it: output_config.format and output_format
    if name == "openai":
        schema_format = body["response_format"]
        assert schema_format["json_schema"]["strict"] is True
        schema = schema_format["json_schema"]["schema"]
    else:
        schema_format = body.get("output_format") or body["output_config"]["format"]
        schema = schema_format["schema"]
    assert schema_format["type"] == "json_schema"
    assert set(schema["properties"]) == set(EstimationOutputData.model_fields)
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("name", PROVIDERS)
def test_stream_asks_for_plain_text(provider, name):
    stream(make(name))

    [(_, _, body)] = provider.requests
    assert body["stream"] is True
    for field in ("response_format", "output_format", "output_config", "tools"):
        assert field not in body


# Successful replies


@pytest.mark.parametrize("name", PROVIDERS)
def test_generate_returns_a_validated_reply_and_usage(provider, name):
    result = generate(make(name))

    assert result.data == sample_estimate()
    assert (result.provider, result.model) == (name, MODELS[name])
    assert result.usage == EXPECTED_USAGE


@pytest.mark.parametrize("name", PROVIDERS)
def test_stream_yields_plain_text_and_reports_usage(provider, name):
    stats = StreamStats()

    pieces = stream(make(name), stats)

    assert "".join(pieces) == STREAM_REPLY
    assert stats.usage == EXPECTED_USAGE


@pytest.mark.parametrize("name", PROVIDERS)
def test_missing_cache_counts_are_zero(provider, name):
    provider.report_cache_usage = False

    usage = generate(make(name)).usage

    assert (usage.cache_read, usage.cache_write) == (0, 0)
    assert usage.output == USAGE["output"]


@pytest.mark.parametrize("name", PROVIDERS)
def test_generate_uses_the_response_model_given_by_the_caller(provider, name):
    class Answer(BaseModel):
        model_config = ConfigDict(extra="forbid")
        answer: str

    provider.estimate_reply = json.dumps({"answer": "42"})

    result = asyncio.run(make(name).generate(SYSTEM_PROMPT, USER_MESSAGE, Answer))

    assert result.data == Answer(answer="42")


# Errors


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(
    "status, error",
    [
        (429, LLMRateLimited),
        (400, LLMUnavailable),
        (401, LLMUnavailable),
        (403, LLMUnavailable),
        (500, LLMUnavailable),
        (529, LLMUnavailable),
    ],
)
def test_http_errors_become_domain_errors_with_their_status(
    provider, name, mode, status, error
):
    provider.mode = str(status)

    with pytest.raises(error) as caught:
        call(logged(name), mode)

    assert caught.value.call.http_status == status


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_dropped_connection_is_unavailable_with_no_status(provider, name, mode):
    provider.mode = "drop"

    with pytest.raises(LLMUnavailable) as caught:
        call(logged(name), mode)

    # There was no HTTP response, so no status may be made up
    assert caught.value.call.http_status is None


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_unreachable_provider_is_unavailable(provider, name, mode):
    adapter = logged(name)
    provider.close()

    with pytest.raises(LLMUnavailable) as caught:
        call(adapter, mode)

    assert caught.value.call.http_status is None


@pytest.mark.parametrize(
    "name, reply",
    [
        ("anthropic", "not JSON"),
        ("anthropic", json.dumps({"phases": []})),
        ("openai", "not JSON"),
        ("openai", json.dumps({"phases": []})),
    ],
)
def test_reply_that_does_not_fit_the_schema_is_invalid(provider, name, reply):
    provider.estimate_reply = reply

    with pytest.raises(LLMInvalidResponse):
        generate(make(name))


@pytest.mark.parametrize("name", PROVIDERS)
def test_schema_mismatch_names_the_problems_without_the_reply(provider, name):
    provider.estimate_reply = json.dumps({"phases": [], "secret": "REPLY-MARKER"})

    with pytest.raises(LLMSchemaMismatch) as caught:
        generate(make(name))

    # The feedback goes back to the model, so it says what is wrong...
    assert "team: Field required" in caught.value.feedback
    assert "phases: " in caught.value.feedback
    # ...and never copies the reply's values
    assert "REPLY-MARKER" not in caught.value.feedback


@pytest.mark.parametrize("name", PROVIDERS)
def test_reply_that_does_not_fit_the_schema_keeps_its_usage(provider, name):
    provider.estimate_reply = "not JSON"

    with pytest.raises(LLMInvalidResponse) as caught:
        generate(make(name))

    assert caught.value.usage == EXPECTED_USAGE


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["cut-off", "refusal"])
def test_unusable_estimate_is_invalid(provider, name, mode):
    provider.mode = mode

    with pytest.raises(LLMInvalidResponse):
        generate(make(name))


def test_filtered_estimate_is_invalid(provider):
    provider.mode = "filtered"

    with pytest.raises(LLMInvalidResponse):
        generate(make("openai"))


def test_refusal_reason_is_in_the_error(provider):
    provider.mode = "refusal"

    with pytest.raises(LLMInvalidResponse, match="No"):
        generate(make("openai"))


def test_estimate_with_no_choices_is_invalid(provider):
    provider.mode = "empty"

    with pytest.raises(LLMInvalidResponse):
        generate(make("openai"))


@pytest.mark.parametrize(
    "name, mode",
    [
        ("anthropic", "cut-off"),
        ("openai", "cut-off"),
        ("anthropic", "refusal"),
        ("openai", "refusal"),
        ("openai", "filtered"),
    ],
)
def test_unusable_but_billed_estimate_keeps_its_usage(provider, name, mode):
    provider.mode = mode

    with pytest.raises(LLMInvalidResponse) as caught:
        generate(make(name))

    assert caught.value.usage == EXPECTED_USAGE


@pytest.mark.parametrize("name", PROVIDERS)
def test_cut_off_stream_is_invalid_and_keeps_its_usage(provider, name):
    provider.mode = "cut-off"

    with pytest.raises(LLMInvalidResponse) as caught:
        stream(make(name))

    assert "".join(caught.value.pieces) == STREAM_REPLY
    assert caught.value.usage == EXPECTED_USAGE


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["mid-error", "mid-429"])
def test_error_event_in_a_stream_is_unavailable(provider, name, mode):
    provider.mode = mode

    # A rate limit reported mid-stream is not LLMRateLimited
    with pytest.raises(LLMUnavailable) as caught:
        stream(make(name))

    assert "".join(caught.value.pieces) == STREAM_REPLY


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["mid-drop", "mid-truncate"])
def test_stream_that_ends_early_is_unavailable(provider, name, mode):
    provider.mode = mode

    with pytest.raises(LLMUnavailable):
        stream(make(name))


@pytest.mark.parametrize("name", PROVIDERS)
def test_estimate_reply_that_is_not_json_is_unavailable(provider, name):
    provider.mode = "not-json"

    with pytest.raises(LLMUnavailable):
        generate(make(name))


@pytest.mark.parametrize("name", PROVIDERS)
def test_stream_reply_with_no_events_is_invalid(provider, name):
    provider.mode = "not-json"

    # Invalid, not unavailable: a fallback could pay for a second reply
    with pytest.raises(LLMInvalidResponse):
        stream(make(name))


@pytest.mark.parametrize("name", PROVIDERS)
def test_stream_with_no_text_is_invalid(provider, name):
    provider.mode = "empty"

    with pytest.raises(LLMInvalidResponse):
        stream(make(name))


# Timeouts


def set_timeout(monkeypatch, name, seconds):
    """Setup that depends on the adapter's code: how its call timeout is shortened."""
    monkeypatch.setattr(litellm_adapter, "LLM_TIMEOUT_SECONDS", seconds)


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_a_call_that_takes_too_long_is_unavailable(provider, monkeypatch, name, mode):
    set_timeout(monkeypatch, name, 0.3)
    provider.mode = "hang"
    started = time.monotonic()

    with pytest.raises(LLMUnavailable) as caught:
        call(logged(name), mode)

    # The call gave up before the provider did
    assert time.monotonic() - started < HANG_SECONDS
    assert caught.value.call.http_status is None


# Retries


def requests_for(provider, name, mode, kind, max_retries) -> tuple[int, int | None]:
    """(requests sent, retry_count reported) for a call that keeps failing."""
    provider.mode = kind
    with pytest.raises((LLMUnavailable, LLMRateLimited)) as caught:
        call(logged(name, max_retries), mode)
    return len(provider.requests), caught.value.call.retry_count


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(
    "kind", ["408", "409", "429", "500", "502", "503", "504", "529", "drop"]
)
def test_transient_errors_are_retried_up_to_the_limit(provider, name, mode, kind):
    assert requests_for(provider, name, mode, kind, max_retries=2) == (3, 2)


@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize(
    "name, kind",
    [
        (name, kind)
        for name in PROVIDERS
        for kind in ("400", "401", "403", "404", "413", "422")
        # An OpenAI 403 is the exception, tested below
        if (name, kind) != ("openai", "403")
    ],
)
def test_other_errors_are_not_retried(provider, name, mode, kind):
    assert requests_for(provider, name, mode, kind, max_retries=2) == (1, 0)


@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_an_openai_403_is_retried(provider, mode):
    # Accepted difference: LiteLLM raises it as a generic APIError, which the Router
    # retries. The provider SDKs did not.
    assert requests_for(provider, "openai", mode, "403", max_retries=2) == (3, 2)


@pytest.mark.parametrize("name", PROVIDERS)
def test_an_estimate_reply_that_is_not_json_is_retried(provider, name):
    # Accepted difference: the Router retries it, and a billed reply can be billed again.
    # The provider SDKs did not.
    assert requests_for(provider, name, "generate", "not-json", max_retries=2) == (3, 2)


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize("kind", ["429", "500", "drop"])
def test_no_retry_is_made_with_a_limit_of_zero(provider, name, mode, kind):
    assert requests_for(provider, name, mode, kind, max_retries=0) == (1, 0)


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_an_error_that_cannot_be_retried_stops_the_retries(provider, name, mode):
    provider.next_modes = ["500", "400"]

    assert requests_for(provider, name, mode, "500", max_retries=2) == (2, 1)


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_a_call_that_succeeds_after_retries_reports_them(provider, caplog, name, mode):
    provider.next_modes = ["500", "429"]

    with caplog.at_level(logging.INFO):
        call(logged(name, max_retries=2), mode)

    assert len(provider.requests) == 3
    [event] = events_named(caplog, "llm_call_completed")
    assert event["retry_count"] == 2


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_retry_after_is_respected(provider, name, mode):
    provider.next_modes = ["429"]
    provider.error_headers = {"retry-after": "1"}
    loop_time = asyncio.run(_timed(logged(name, max_retries=1), mode))

    assert len(provider.requests) == 2
    assert loop_time >= 1


async def _timed(adapter, mode) -> float:
    started = asyncio.get_running_loop().time()
    if mode == "generate":
        await adapter.generate(SYSTEM_PROMPT, USER_MESSAGE, EstimationOutputData)
    else:
        await drain(adapter.stream(SYSTEM_PROMPT, CONVERSATION), [])
    return asyncio.get_running_loop().time() - started


@pytest.mark.parametrize("name", PROVIDERS)
def test_a_stream_is_not_retried_after_its_first_piece(provider, name):
    provider.mode = "mid-error"

    with pytest.raises(LLMUnavailable):
        stream(make(name, max_retries=2))

    assert len(provider.requests) == 1


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
def test_a_call_cancelled_during_a_retry_reports_its_retries(
    provider, caplog, name, mode
):
    provider.next_modes = ["500"]
    provider.mode = "hang"

    async def cancel_during_the_retry():
        task = asyncio.create_task(_timed(logged(name, max_retries=2), mode))
        async with asyncio.timeout(HANG_SECONDS):
            while len(provider.requests) < 2:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.INFO):
        asyncio.run(cancel_during_the_retry())

    [event] = events_named(caplog, "llm_call_cancelled")
    assert event["retry_count"] == 1


# Closing a stream


@pytest.mark.parametrize("name", PROVIDERS)
def test_closing_a_stream_early_closes_the_provider_connection(provider, name):
    provider.mode = "stall"

    async def read_one_piece():
        async with aclosing(make(name).stream(SYSTEM_PROMPT, CONVERSATION)) as pieces:
            await anext(pieces)
        # Checked here: ending the event loop would also close the connection
        return await asyncio.to_thread(provider.disconnected.wait, 1)

    assert asyncio.run(read_one_piece())


@pytest.mark.parametrize("name", PROVIDERS)
def test_cancelling_a_stream_closes_the_provider_connection(provider, name):
    provider.mode = "stall"

    async def cancel_after_the_first_piece():
        received: list[str] = []
        task = asyncio.create_task(
            drain(make(name).stream(SYSTEM_PROMPT, CONVERSATION), received)
        )
        async with asyncio.timeout(2):
            while not received:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return await asyncio.to_thread(provider.disconnected.wait, 1)

    assert asyncio.run(cancel_after_the_first_piece())


# Logs and records


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("mode", ["generate", "stream"])
@pytest.mark.parametrize("reply", ["ok", "500"])
def test_each_attempt_has_one_log_event_and_no_key_in_the_logs(
    provider, caplog, name, mode, reply
):
    provider.mode = reply
    adapter = logged(name, max_retries=1)

    with caplog.at_level(logging.DEBUG):
        try:
            call(adapter, mode)
        except LLMUnavailable:
            pass

    events = [
        event
        for outcome in ("completed", "failed", "cancelled")
        for event in events_named(caplog, f"llm_call_{outcome}")
    ]
    [event] = events
    assert event["provider"] == name
    assert event["retry_count"] == (0 if reply == "ok" else 1)
    assert API_KEY not in caplog.text


@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize(
    "mode, reply",
    [
        *((m, r) for m in ("generate", "stream") for r in ("400", "500", "429")),
        ("generate", "cut-off"),
        ("stream", "cut-off"),
        # Only a stream can fail midway
        ("stream", "mid-error"),
    ],
)
def test_production_output_has_no_content_or_key_even_if_errors_quote_it(
    provider, monkeypatch, capsys, restore_logging, name, mode, reply
):
    # Everything the process writes, with the app's log setup and the lowest level.
    # This covers what LiteLLM logs by itself.
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    get_server_settings.cache_clear()
    configure_logging()
    provider.mode = reply
    provider.error_message = f"rejected: {SYSTEM_PROMPT}"

    try:
        call(logged(name, max_retries=1), mode)
    except LLMError:
        pass

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "llm_call_" in output
    for secret in (SYSTEM_PROMPT, USER_MESSAGE, STREAM_REPLY, API_KEY):
        assert secret not in output
