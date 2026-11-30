import asyncio
from contextlib import aclosing
from types import SimpleNamespace

import httpx
import openai
import pytest
from pydantic import ValidationError

from app.schemas.estimation import EstimationOutputData
from app.services.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMResult,
    LLMUnavailable,
    openai_adapter,
)
from tests.helpers.llm import (
    MAX_OUTPUT_TOKENS,
    drain,
    make_openai_adapter,
    sample_estimate,
)


def _httpx_response(status_code: int) -> httpx.Response:
    return httpx.Response(
        status_code, request=httpx.Request("POST", "https://api.openai.com")
    )


def parsed_reply(parsed=None, refusal=None):
    message = SimpleNamespace(parsed=parsed, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def chunk(content=None, finish_reason=None):
    delta = SimpleNamespace(content=content)
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)]
    )


# Usage-only chunks (sent with stream_options include_usage) have no choices
USAGE_ONLY_CHUNK = SimpleNamespace(choices=[])


class FakeStream:
    """Like the SDK's AsyncStream: iterable, and closed when its context exits. Yields each
    item. An exception in the list is raised at that point, like a dropped stream."""

    def __init__(self, items):
        self.items = items
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        self.closed = True

    async def __aiter__(self):
        for item in self.items:
            if isinstance(item, BaseException):
                raise item
            yield item


def fake_create(items, captured=None):
    """Stands in for chat.completions.create(stream=True), which returns an async iterator."""

    async def create(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        return FakeStream(items)

    return create


def test_openai_sends_model_limits_timeout_messages_and_schema(monkeypatch):
    captured = {}

    async def parse(**kwargs):
        captured.update(kwargs)
        return parsed_reply(parsed=sample_estimate())

    adapter = make_openai_adapter(monkeypatch, parse)

    asyncio.run(adapter.generate("system text", "A" * 120, EstimationOutputData))

    assert captured["model"] == "gpt-4o"
    assert captured["max_completion_tokens"] == MAX_OUTPUT_TOKENS
    assert captured["timeout"] == openai_adapter.OPENAI_TIMEOUT_SECONDS
    assert captured["response_format"] is EstimationOutputData
    assert captured["messages"] == [
        {"role": "system", "content": "system text"},
        {"role": "user", "content": "A" * 120},
    ]


def test_openai_returns_parsed_estimate(monkeypatch):
    async def parse(**kwargs):
        return parsed_reply(parsed=sample_estimate())

    adapter = make_openai_adapter(monkeypatch, parse)

    result = asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert result == LLMResult(
        data=sample_estimate(), model="gpt-4o", provider="openai"
    )


@pytest.mark.parametrize("refusal", [None, "I can't help with that."])
def test_openai_without_parsed_output_raises_clear_error(monkeypatch, refusal):
    async def parse(**kwargs):
        return parsed_reply(parsed=None, refusal=refusal)

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(
        LLMInvalidResponse, match="did not return a structured estimate"
    ):
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_openai_refusal_text_is_included_in_error(monkeypatch):
    async def parse(**kwargs):
        return parsed_reply(parsed=None, refusal="I can't help with that.")

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse, match="I can't help with that."):
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_openai_empty_choices_raises_llm_invalid_response(monkeypatch):
    async def parse(**kwargs):
        return SimpleNamespace(choices=[])

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse, match="no choices"):
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_openai_rate_limit_error_maps_to_llm_rate_limited(monkeypatch):
    async def parse(**kwargs):
        raise openai.RateLimitError(
            "too many requests", response=_httpx_response(429), body=None
        )

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(LLMRateLimited) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert isinstance(exc_info.value.__cause__, openai.RateLimitError)


@pytest.mark.parametrize(
    "sdk_error",
    [
        openai.APITimeoutError(request=httpx.Request("POST", "https://api.openai.com")),
        openai.APIConnectionError(
            request=httpx.Request("POST", "https://api.openai.com")
        ),
        openai.InternalServerError(
            "server error", response=_httpx_response(500), body=None
        ),
        openai.AuthenticationError(
            "invalid api key", response=_httpx_response(401), body=None
        ),
    ],
)
def test_openai_provider_errors_map_to_llm_unavailable(monkeypatch, sdk_error):
    async def parse(**kwargs):
        raise sdk_error

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(LLMUnavailable) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert exc_info.value.__cause__ is sdk_error


@pytest.mark.parametrize(
    "sdk_error",
    [
        openai.LengthFinishReasonError(completion=SimpleNamespace(usage=None)),
        openai.ContentFilterFinishReasonError(),
        openai.APIResponseValidationError(response=_httpx_response(200), body=None),
        ValidationError.from_exception_data("EstimationOutputData", []),
    ],
)
def test_openai_invalid_response_errors_map_to_llm_invalid_response(
    monkeypatch, sdk_error
):
    async def parse(**kwargs):
        raise sdk_error

    adapter = make_openai_adapter(monkeypatch, parse)

    with pytest.raises(LLMInvalidResponse) as exc_info:
        asyncio.run(adapter.generate("s", "u", EstimationOutputData))

    assert exc_info.value.__cause__ is sdk_error


def test_openai_uses_response_model_passed_by_caller(monkeypatch):
    from pydantic import BaseModel

    class Other(BaseModel):
        value: int

    captured = {}

    async def parse(**kwargs):
        captured.update(kwargs)
        return parsed_reply(parsed=Other(value=1))

    adapter = make_openai_adapter(monkeypatch, parse)

    result = asyncio.run(adapter.generate("s", "u", Other))

    assert captured["response_format"] is Other
    assert result.data == Other(value=1)


def test_openai_stream_yields_content_pieces_in_order(monkeypatch):
    items = [
        chunk("Hel"),
        chunk(None),
        USAGE_ONLY_CHUNK,
        chunk("lo"),
        chunk(None, finish_reason="stop"),
    ]
    adapter = make_openai_adapter(monkeypatch, create=fake_create(items))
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


def test_openai_stream_sends_model_limits_timeout_messages_and_stream_flag(monkeypatch):
    captured = {}
    adapter = make_openai_adapter(
        monkeypatch, create=fake_create([chunk(None, "stop")], captured)
    )

    asyncio.run(drain(adapter.stream("system text", CONVERSATION), []))

    assert captured["model"] == "gpt-4o"
    assert captured["max_completion_tokens"] == MAX_OUTPUT_TOKENS
    assert captured["timeout"] == openai_adapter.OPENAI_TIMEOUT_SECONDS
    assert captured["stream"] is True
    assert captured["messages"] == [
        {"role": "system", "content": "system text"},
        *CONVERSATION,
    ]
    # Streaming returns plain text, so no structured output is requested
    assert "response_format" not in captured


def test_openai_stream_cut_off_at_length_raises_after_pieces(monkeypatch):
    items = [chunk("partial"), chunk(None, finish_reason="length")]
    adapter = make_openai_adapter(monkeypatch, create=fake_create(items))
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
            openai.RateLimitError(
                "too many requests", response=_httpx_response(429), body=None
            ),
            LLMRateLimited,
        ),
        (
            openai.APIConnectionError(
                request=httpx.Request("POST", "https://api.openai.com")
            ),
            LLMUnavailable,
        ),
        (
            openai.InternalServerError(
                "server error", response=_httpx_response(500), body=None
            ),
            LLMUnavailable,
        ),
        (
            openai.APIResponseValidationError(response=_httpx_response(200), body=None),
            LLMInvalidResponse,
        ),
    ],
)
def test_openai_stream_errors_map_like_generate_after_first_piece(
    monkeypatch, sdk_error, expected
):
    adapter = make_openai_adapter(
        monkeypatch, create=fake_create([chunk("partial"), sdk_error])
    )
    received = []

    with pytest.raises(expected) as exc_info:
        asyncio.run(
            drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
        )

    assert exc_info.value.__cause__ is sdk_error
    assert received == ["partial"]


def test_openai_stream_error_before_first_piece_maps_to_llm_rate_limited(monkeypatch):
    sdk_error = openai.RateLimitError(
        "too many requests", response=_httpx_response(429), body=None
    )

    async def create(**kwargs):
        raise sdk_error

    adapter = make_openai_adapter(monkeypatch, create=create)
    received = []

    with pytest.raises(LLMRateLimited) as exc_info:
        asyncio.run(
            drain(adapter.stream("s", [{"role": "user", "content": "u"}]), received)
        )

    assert exc_info.value.__cause__ is sdk_error
    # Nothing was yielded, so a caller could still fall back to another provider (D6)
    assert received == []


def test_openai_adapter_passes_max_retries_to_sdk_client(monkeypatch):
    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(openai_adapter, "AsyncOpenAI", fake_client)

    default_adapter = openai_adapter.OpenAIAdapter(
        model="gpt-4o", api_key="test-key", max_output_tokens=MAX_OUTPUT_TOKENS
    )
    assert default_adapter.max_retries == 2
    assert captured["max_retries"] == 2

    custom_adapter = openai_adapter.OpenAIAdapter(
        model="gpt-4o",
        api_key="test-key",
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_retries=4,
    )
    assert custom_adapter.max_retries == 4
    assert captured["max_retries"] == 4


def test_openai_stream_closes_the_response_when_the_caller_stops_early(monkeypatch):
    stream = FakeStream([chunk("a"), chunk("b")])

    async def create(**kwargs):
        return stream

    adapter = make_openai_adapter(monkeypatch, create=create)

    async def read_one():
        async with aclosing(
            adapter.stream("s", [{"role": "user", "content": "u"}])
        ) as r:
            async for _ in r:
                break

    asyncio.run(read_one())

    assert stream.closed
