"""Token usage reported by each adapter."""

import asyncio
from types import SimpleNamespace

import openai
import pytest

from app.schemas.estimation import EstimationOutputData
from app.services.llm import LLMInvalidResponse, StreamStats, TokenUsage
from app.services.llm.mock_adapter import MockAdapter
from tests.helpers.llm import (
    drain,
    make_anthropic_adapter,
    make_openai_adapter,
    sample_estimate,
)
from tests.unit.services.llm.test_openai_adapter import FakeStream

MESSAGES = [{"role": "user", "content": "u"}]


def anthropic_usage(cache_read=300, cache_write=200):
    return SimpleNamespace(
        input_tokens=400,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_write,
        output_tokens=100,
    )


def openai_usage(details=True):
    return SimpleNamespace(
        # Includes the 300 read from the cache and the 200 written to it
        prompt_tokens=900,
        completion_tokens=100,
        prompt_tokens_details=SimpleNamespace(cached_tokens=300, cache_write_tokens=200)
        if details
        else None,
    )


def anthropic_reply(stop_reason="end_turn", usage=None):
    block = SimpleNamespace(type="text", text="{}", parsed_output=sample_estimate())
    return SimpleNamespace(
        content=[block], stop_reason=stop_reason, usage=usage or anthropic_usage()
    )


def generate(adapter):
    return asyncio.run(adapter.generate("s", "u", EstimationOutputData))


def test_anthropic_generate_reports_usage(monkeypatch):
    async def parse(**kwargs):
        return anthropic_reply()

    result = generate(make_anthropic_adapter(monkeypatch, parse))

    assert result.usage == TokenUsage(400, 300, 200, 100)


def test_anthropic_counts_missing_cache_fields_as_zero(monkeypatch):
    async def parse(**kwargs):
        return anthropic_reply(usage=anthropic_usage(None, None))

    result = generate(make_anthropic_adapter(monkeypatch, parse))

    assert result.usage == TokenUsage(400, 0, 0, 100)


def test_anthropic_cut_off_reply_keeps_its_usage(monkeypatch):
    async def parse(**kwargs):
        return anthropic_reply(stop_reason="max_tokens")

    with pytest.raises(LLMInvalidResponse) as exc:
        generate(make_anthropic_adapter(monkeypatch, parse))

    assert exc.value.usage == TokenUsage(400, 300, 200, 100)


@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens"])
def test_anthropic_stream_reports_usage(monkeypatch, stop_reason):
    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        @property
        def text_stream(self):
            async def pieces():
                yield "x"

            return pieces()

        async def get_final_message(self):
            return SimpleNamespace(stop_reason=stop_reason, usage=anthropic_usage())

    adapter = make_anthropic_adapter(monkeypatch, stream=lambda **kwargs: Stream())
    stats = StreamStats()

    try:
        asyncio.run(drain(adapter.stream("s", MESSAGES, stats), []))
    except LLMInvalidResponse as exc:
        assert exc.usage == stats.usage

    assert stats.usage == TokenUsage(400, 300, 200, 100)


def test_openai_generate_separates_cached_tokens_from_input(monkeypatch):
    async def parse(**kwargs):
        message = SimpleNamespace(parsed=sample_estimate(), refusal=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], usage=openai_usage()
        )

    result = generate(make_openai_adapter(monkeypatch, parse))

    assert result.usage == TokenUsage(400, 300, 200, 100)


def test_openai_usage_without_details_has_no_cached_tokens(monkeypatch):
    async def parse(**kwargs):
        message = SimpleNamespace(parsed=None, refusal="no")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], usage=openai_usage(False)
        )

    with pytest.raises(LLMInvalidResponse) as exc:
        generate(make_openai_adapter(monkeypatch, parse))

    assert exc.value.usage == TokenUsage(900, 0, 0, 100)


def test_openai_length_error_keeps_its_usage(monkeypatch):
    async def parse(**kwargs):
        completion = SimpleNamespace(usage=openai_usage())
        raise openai.LengthFinishReasonError(completion=completion)

    with pytest.raises(LLMInvalidResponse) as exc:
        generate(make_openai_adapter(monkeypatch, parse))

    assert exc.value.usage == TokenUsage(400, 300, 200, 100)


def test_openai_stream_asks_for_usage_and_reports_it(monkeypatch):
    captured = {}

    async def create(**kwargs):
        captured.update(kwargs)

        async def chunks():
            delta = SimpleNamespace(content="x")
            choice = SimpleNamespace(delta=delta, finish_reason="stop")
            yield SimpleNamespace(choices=[choice], usage=None)
            yield SimpleNamespace(choices=[], usage=openai_usage())

        return FakeStream([chunk async for chunk in chunks()])

    adapter = make_openai_adapter(monkeypatch, create=create)
    stats = StreamStats()

    asyncio.run(drain(adapter.stream("s", MESSAGES, stats), []))

    assert captured["stream_options"] == {"include_usage": True}
    assert stats.usage == TokenUsage(400, 300, 200, 100)


def test_mock_adapter_invents_usage():
    adapter = MockAdapter(model="mock-1", generate_delay=0, chunk_delay=0, seed=0)
    stats = StreamStats()

    result = generate(adapter)
    asyncio.run(drain(adapter.stream("system prompt", MESSAGES, stats), []))

    assert result.usage.output > 0
    assert stats.usage.output > 0
