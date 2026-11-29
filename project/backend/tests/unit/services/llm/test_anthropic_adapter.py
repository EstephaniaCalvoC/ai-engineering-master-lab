import asyncio
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from pydantic import ValidationError

from app.schemas.estimation import EstimationOutputData
from app.services.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMResult,
    LLMUnavailable,
)
from tests.helpers.llm import (
    MAX_OUTPUT_TOKENS,
    drain,
    make_anthropic_adapter,
    sample_estimate,
)


def _httpx_response(status_code: int) -> httpx.Response:
    return httpx.Response(
        status_code, request=httpx.Request("POST", "https://api.anthropic.com")
    )


class FakeAnthropicStream:
    """Stands in for the async context manager that messages.stream() returns.
    It yields `pieces`, then raises `error` if one is given, like a dropped connection would."""

    def __init__(self, pieces=(), stop_reason="end_turn", error=None):
        self._pieces = pieces
        self._stop_reason = stop_reason
        self._error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    @property
    def text_stream(self):
        return self._text_pieces()

    async def _text_pieces(self):
        for piece in self._pieces:
            yield piece
        if self._error is not None:
            raise self._error

    async def get_final_message(self):
        return SimpleNamespace(stop_reason=self._stop_reason)


def parsed_reply(parsed=None, stop_reason="end_turn"):
    block = SimpleNamespace(type="text", text="{}", parsed_output=parsed)
    return SimpleNamespace(content=[block], stop_reason=stop_reason)


def test_anthropic_requests_structured_output_with_response_model(monkeypatch):
    captured = {}

    async def parse(**kwargs):
        captured.update(kwargs)
        return parsed_reply(parsed=sample_estimate())

    adapter = make_anthropic_adapter(monkeypatch, parse)

    asyncio.run(adapter.generate("system text", "A" * 120, EstimationOutputData))

    assert captured["model"] == "claude-sonnet-5-5"
    assert captured["max_tokens"] == MAX_OUTPUT_TOKENS
    assert captured["system"] == "system text"
    assert captured["messages"] == [{"role": "user", "content": "A" * 120}]
    # The schema goes through output_format, which the SDK sends as output_config.format.
    # No tool is involved.
    assert captured["output_format"] is EstimationOutputData
    assert "tools" not in captured
    assert "tool_choice" not in captured


def test_anthropic_returns_parsed_estimate(monkeypatch):
    async def parse(**kwargs):
        return parsed_reply(parsed=sample_estimate())

    adapter = make_anthropic_adapter(monkeypatch, parse)

    result = asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert result == LLMResult(
        data=sample_estimate(), model="claude-sonnet-5-5", provider="anthropic"
    )
    assert isinstance(result.data, EstimationOutputData)
    assert result.data.total_hours == 120


def test_anthropic_reads_parsed_output_from_text_block(monkeypatch):
    async def parse(**kwargs):
        blocks = [
            SimpleNamespace(type="thinking", thinking="notes"),
            SimpleNamespace(type="text", text="{}", parsed_output=sample_estimate()),
        ]
        return SimpleNamespace(content=blocks, stop_reason="end_turn")

    adapter = make_anthropic_adapter(monkeypatch, parse)

    result = asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert result.data == sample_estimate()


@pytest.mark.parametrize(
    "reply",
    [
        SimpleNamespace(content=[], stop_reason="end_turn"),
        parsed_reply(parsed=None, stop_reason="refusal"),
    ],
)
def test_anthropic_without_structured_output_raises_clear_error(monkeypatch, reply):
    async def parse(**kwargs):
        return reply

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(
        LLMInvalidResponse, match="did not return a structured estimate"
    ):
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_anthropic_truncated_reply_raises_clear_error(monkeypatch):
    async def parse(**kwargs):
        return parsed_reply(parsed=None, stop_reason="max_tokens")

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse, match="cut off at max_tokens"):
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_anthropic_invalid_reply_raises_llm_invalid_response(monkeypatch):
    async def parse(**kwargs):
        # The SDK validates the reply against the response model and raises on mismatch
        raise ValidationError.from_exception_data("EstimationOutputData", [])

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert isinstance(exc_info.value.__cause__, ValidationError)


def test_anthropic_rate_limit_error_maps_to_llm_rate_limited(monkeypatch):
    async def parse(**kwargs):
        raise anthropic.RateLimitError(
            "too many requests", response=_httpx_response(429), body=None
        )

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(LLMRateLimited) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert isinstance(exc_info.value.__cause__, anthropic.RateLimitError)


@pytest.mark.parametrize(
    "sdk_error",
    [
        anthropic.APITimeoutError(
            request=httpx.Request("POST", "https://api.anthropic.com")
        ),
        anthropic.APIConnectionError(
            request=httpx.Request("POST", "https://api.anthropic.com")
        ),
        anthropic.InternalServerError(
            "server error", response=_httpx_response(500), body=None
        ),
        anthropic.AuthenticationError(
            "invalid api key", response=_httpx_response(401), body=None
        ),
    ],
)
def test_anthropic_provider_errors_map_to_llm_unavailable(monkeypatch, sdk_error):
    async def parse(**kwargs):
        raise sdk_error

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(LLMUnavailable) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert exc_info.value.__cause__ is sdk_error


def test_anthropic_response_validation_error_maps_to_llm_invalid_response(monkeypatch):
    async def parse(**kwargs):
        raise anthropic.APIResponseValidationError(
            response=_httpx_response(200), body=None
        )

    adapter = make_anthropic_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert isinstance(exc_info.value.__cause__, anthropic.APIResponseValidationError)


def test_anthropic_stream_yields_text_pieces_in_order(monkeypatch):
    adapter = make_anthropic_adapter(
        monkeypatch,
        stream=lambda **kwargs: FakeAnthropicStream(pieces=("Hel", "lo")),
    )
    received = []

    asyncio.run(
        drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
    )

    assert received == ["Hel", "lo"]


CONVERSATION = [
    {"role": "user", "content": "A" * 120},
    {"role": "assistant", "content": "STATUS: questions\nBudget?"},
    {"role": "user", "content": "40k"},
]


def test_anthropic_stream_sends_model_limits_and_messages_without_schema(monkeypatch):
    captured = {}

    def stream(**kwargs):
        captured.update(kwargs)
        return FakeAnthropicStream(pieces=("x",))

    adapter = make_anthropic_adapter(monkeypatch, stream=stream)

    asyncio.run(drain(adapter.stream("system text", CONVERSATION), []))

    assert captured["model"] == "claude-sonnet-5-5"
    assert captured["max_tokens"] == MAX_OUTPUT_TOKENS
    assert captured["system"] == "system text"
    assert captured["messages"] == CONVERSATION
    # Streaming returns plain text, so no structured output is requested
    assert "output_format" not in captured


def test_anthropic_stream_cut_off_at_max_tokens_raises_after_pieces(monkeypatch):
    adapter = make_anthropic_adapter(
        monkeypatch,
        stream=lambda **kwargs: FakeAnthropicStream(
            pieces=("partial",), stop_reason="max_tokens"
        ),
    )
    received = []

    with pytest.raises(LLMInvalidResponse, match="cut off at max_tokens"):
        asyncio.run(
            drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
        )

    # The pieces that arrived before the cut-off were already yielded
    assert received == ["partial"]


@pytest.mark.parametrize(
    "sdk_error, expected",
    [
        (
            anthropic.RateLimitError(
                "too many requests", response=_httpx_response(429), body=None
            ),
            LLMRateLimited,
        ),
        (
            anthropic.APIConnectionError(
                request=httpx.Request("POST", "https://api.anthropic.com")
            ),
            LLMUnavailable,
        ),
        (
            anthropic.InternalServerError(
                "server error", response=_httpx_response(500), body=None
            ),
            LLMUnavailable,
        ),
        (
            anthropic.APIResponseValidationError(
                response=_httpx_response(200), body=None
            ),
            LLMInvalidResponse,
        ),
    ],
)
def test_anthropic_stream_errors_map_like_generate_after_first_piece(
    monkeypatch, sdk_error, expected
):
    adapter = make_anthropic_adapter(
        monkeypatch,
        stream=lambda **kwargs: FakeAnthropicStream(
            pieces=("partial",), error=sdk_error
        ),
    )
    received = []

    with pytest.raises(expected) as exc_info:
        asyncio.run(
            drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
        )

    assert exc_info.value.__cause__ is sdk_error
    assert received == ["partial"]


def test_anthropic_stream_error_before_first_piece_maps_to_llm_rate_limited(
    monkeypatch,
):
    sdk_error = anthropic.RateLimitError(
        "too many requests", response=_httpx_response(429), body=None
    )
    adapter = make_anthropic_adapter(
        monkeypatch,
        stream=lambda **kwargs: FakeAnthropicStream(error=sdk_error),
    )
    received = []

    with pytest.raises(LLMRateLimited) as exc_info:
        asyncio.run(
            drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
        )

    assert exc_info.value.__cause__ is sdk_error
    # Nothing was yielded, so a caller could still fall back to another provider (D6)
    assert received == []


def test_anthropic_adapter_passes_max_retries_to_sdk_client(monkeypatch):
    from app.services.llm import anthropic_adapter

    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(anthropic_adapter, "AsyncAnthropic", fake_client)

    default_adapter = anthropic_adapter.AnthropicAdapter(
        model="claude-sonnet-5-5",
        api_key="test-key",
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    assert default_adapter.max_retries == 2
    assert captured["max_retries"] == 2
    assert captured["open_telemetry"] is False

    custom_adapter = anthropic_adapter.AnthropicAdapter(
        model="claude-sonnet-5-5",
        api_key="test-key",
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_retries=0,
    )
    assert custom_adapter.max_retries == 0
    assert captured["max_retries"] == 0
