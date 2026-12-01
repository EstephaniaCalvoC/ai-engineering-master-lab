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
from app.services.llm.mock_adapter import MockAdapter
from tests.helpers.llm import drain

CONTEXT_HEADINGS = [
    "## Goal",
    "## Scope",
    "## Users",
    "## Integrations",
    "## Constraints",
    "## Assumptions",
]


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


def test_first_round_asks_numbered_questions():
    text = stream_text(make_adapter(), [user("transcription")])

    assert text.startswith("STATUS: questions\n[MOCK]")
    assert "\n1. " in text


@pytest.mark.parametrize(
    "messages, system_prompt",
    [
        (
            [
                user("transcription"),
                {"role": "assistant", "content": "STATUS: questions\n1. Why?"},
                user("answer"),
            ],
            "prompt",
        ),
        ([user("transcription")], "prompt\n## Final round notice\n"),
    ],
    ids=["after_an_answer", "final_round"],
)
def test_writes_the_context_with_all_headings_in_order(messages, system_prompt):
    text = stream_text(make_adapter(), messages, system_prompt)

    assert text.startswith("STATUS: context\n[MOCK]")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == CONTEXT_HEADINGS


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

    # Text after the status line arrived, so a client had something on screen
    assert "".join(received).split("\n", 1)[1]


def test_a_marker_in_an_earlier_message_is_ignored():
    messages = [
        user("[[mock:unavailable]]"),
        {"role": "assistant", "content": "STATUS: questions\n1. Why?"},
        user("answer"),
    ]

    assert stream_text(make_adapter(), messages).startswith("STATUS: context")


def test_mock_adapter_invents_usage():
    adapter = make_adapter()
    stats = StreamStats()

    result = generate_default(adapter)
    asyncio.run(drain(adapter.stream("system prompt", [user("u")], stats), []))

    assert result.usage.output > 0
    assert stats.usage.output > 0


def generate_default(adapter):
    return asyncio.run(adapter.generate("s", "u", EstimationOutputData))
