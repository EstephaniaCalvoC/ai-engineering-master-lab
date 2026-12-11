import asyncio

import pytest
from pydantic import BaseModel

from app.schemas.estimation import EstimationOutputData
from app.services.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
    StreamStats,
    build_adapter,
)
from app.services.llm.mock_adapter import STREAM_REPLY, MockAdapter
from tests.helpers.llm import drain


def make_adapter(seed: int = 0) -> MockAdapter:
    return MockAdapter(model="mock-1", generate_delay=0, chunk_delay=0, seed=seed)


def user(content: str) -> dict:
    return {"role": "user", "content": content}


def stream_text(adapter, messages, system_prompt="prompt") -> str:
    pieces: list[str] = []
    asyncio.run(drain(adapter.stream(system_prompt, messages), pieces))
    return "".join(pieces)


def generate(adapter, user_message="u", response_model=EstimationOutputData):
    return asyncio.run(adapter.generate("s", user_message, response_model))


def test_factory_builds_the_mock_adapter():
    adapter = build_adapter("mock", "mock-1", api_key="", max_output_tokens=100)

    assert isinstance(adapter, MockAdapter)
    assert adapter.model == "mock-1"


def test_generate_returns_marked_estimates():
    # Many seeds, so that a random branch that breaks a model rule fails here
    for seed in range(200):
        result = generate(make_adapter(seed))

        assert isinstance(result.data, EstimationOutputData)
        assert all(phase.name.startswith("[MOCK]") for phase in result.data.phases)
        assert (result.provider, result.model) == ("mock", "mock-1")


def test_generate_rejects_an_unknown_response_model():
    class Other(BaseModel):
        value: str

    with pytest.raises(NotImplementedError, match="Other"):
        generate(make_adapter(), response_model=Other)


def test_stream_yields_the_plain_text_reply():
    assert stream_text(make_adapter(), [user("text")]) == STREAM_REPLY
    assert STREAM_REPLY.startswith("[MOCK]")


@pytest.mark.parametrize(
    "marker, error",
    [
        ("[[mock:rate_limited]]", LLMRateLimited),
        ("[[mock:unavailable]]", LLMUnavailable),
        ("[[mock:invalid]]", LLMInvalidResponse),
    ],
)
def test_marker_makes_both_methods_fail(marker, error):
    with pytest.raises(error):
        generate(make_adapter(), f"text {marker}")
    with pytest.raises(error):
        stream_text(make_adapter(), [user(f"text {marker}")])


def test_mid_stream_marker_fails_after_some_text():
    received: list[str] = []

    with pytest.raises(LLMUnavailable):
        asyncio.run(
            drain(make_adapter().stream("s", [user("[[mock:mid_stream]]")]), received)
        )

    # Some text arrived before the failure, so a client had something on screen
    assert "".join(received)


def test_a_marker_in_an_earlier_message_is_ignored():
    messages = [
        user("[[mock:unavailable]]"),
        {"role": "assistant", "content": "An earlier reply."},
        user("answer"),
    ]

    assert stream_text(make_adapter(), messages) == STREAM_REPLY


def test_mock_adapter_invents_usage():
    adapter = make_adapter()
    stats = StreamStats()

    result = generate_default(adapter)
    asyncio.run(drain(adapter.stream("system prompt", [user("u")], stats), []))

    assert result.usage.output > 0
    assert stats.usage.output > 0


def generate_default(adapter):
    return asyncio.run(adapter.generate("s", "u", EstimationOutputData))
