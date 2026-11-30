from collections.abc import AsyncIterator
from types import SimpleNamespace

from pydantic import BaseModel

from app.schemas.estimation import (
    Contingency,
    DurationRange,
    EstimationOutputData,
    Phase,
    Task,
    TeamMember,
)
from app.services.llm import (
    LLMAdapter,
    LLMResult,
    Message,
    anthropic_adapter,
    openai_adapter,
)
from app.services.llm.anthropic_adapter import AnthropicAdapter
from app.services.llm.openai_adapter import OpenAIAdapter

# Output ceiling used in tests. Matches the MAX_OUTPUT_TOKENS default in app/config/service.py.
MAX_OUTPUT_TOKENS = 16_000


def sample_estimate() -> EstimationOutputData:
    """A valid estimate: 40 + 60 + 20 = 120 task hours, plus 10% contingency."""
    return EstimationOutputData(
        phases=[
            Phase(
                name="Design",
                tasks=[Task(name="UI/UX design", role="Product designer", hours=40)],
            ),
            Phase(
                name="Development",
                tasks=[
                    Task(name="Backend API", role="Backend developer", hours=60),
                    Task(name="Authentication", role="Backend developer", hours=20),
                ],
            ),
        ],
        team=[
            TeamMember(role="Backend developer", count=2, part_time=False),
            TeamMember(role="Product designer", count=1, part_time=True),
        ],
        duration=DurationRange(min_weeks=6, max_weeks=8),
        contingency=Contingency(percent=10, reason="Unknown integrations"),
    )


class FakeAdapter(LLMAdapter):
    """Stands in for a real adapter in service tests. Records every call it receives."""

    provider = "fake"

    def __init__(
        self,
        reply: BaseModel | None = None,
        *,
        provider: str = "fake",
        model: str = "fake-model",
        error: Exception | None = None,
        stream_chunks: tuple[str, ...] = (),
        mid_stream_error: Exception | None = None,
    ):
        super().__init__(model, MAX_OUTPUT_TOKENS)
        self.provider = provider
        self.reply = reply
        self.error = error
        self.stream_chunks = stream_chunks
        # Raised after all stream_chunks have been yielded, to simulate a failure mid-stream
        self.mid_stream_error = mid_stream_error
        self.calls: list[tuple[str, str, type[BaseModel]]] = []
        self.stream_calls: list[tuple[str, list[Message]]] = []

    async def generate(self, system_prompt: str, user_message: str, response_model):
        self.calls.append((system_prompt, user_message, response_model))
        if self.error is not None:
            raise self.error
        return LLMResult(data=self.reply, model=self.model, provider=self.provider)

    async def stream(self, system_prompt: str, messages: list[Message], stats=None):
        self.stream_calls.append((system_prompt, messages))
        if self.error is not None:
            raise self.error
        for chunk in self.stream_chunks:
            yield chunk
        if self.mid_stream_error is not None:
            raise self.mid_stream_error


async def drain(pieces: AsyncIterator[str], received: list[str]) -> None:
    """Consume a stream into `received`, so a test can see the pieces yielded before an error."""
    async for piece in pieces:
        received.append(piece)


def make_anthropic_adapter(monkeypatch, parse=None, max_retries: int = 2, stream=None):
    """Build a real AnthropicAdapter whose SDK client's messages.parse() and messages.stream()
    are replaced by `parse` and `stream`."""
    client = SimpleNamespace(messages=SimpleNamespace(parse=parse, stream=stream))
    monkeypatch.setattr(
        anthropic_adapter, "AsyncAnthropic", lambda api_key, **kwargs: client
    )
    return AnthropicAdapter(
        model="claude-sonnet-5-5",
        api_key="test-key",
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_retries=max_retries,
    )


def make_openai_adapter(monkeypatch, parse=None, max_retries: int = 2, create=None):
    """Build a real OpenAIAdapter whose SDK client's parse() and create() are replaced by
    `parse` and `create`."""
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=parse, create=create))
    )
    monkeypatch.setattr(openai_adapter, "AsyncOpenAI", lambda api_key, **kwargs: client)
    return OpenAIAdapter(
        model="gpt-4o",
        api_key="test-key",
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_retries=max_retries,
    )
