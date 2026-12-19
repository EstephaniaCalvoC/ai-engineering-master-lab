from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Generic, Literal, TypedDict, TypeVar

from pydantic import BaseModel, ConfigDict

from app.schemas.llm_call import LLMCallRecord

ModelT = TypeVar("ModelT", bound=BaseModel)

# Default number of retries on transient provider errors (429, 5xx, timeouts).
DEFAULT_MAX_RETRIES = 2


class Message(TypedDict):
    """One turn of a conversation, in the shape LiteLLM expects."""

    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class TokenUsage:
    """Tokens billed for one call. The three input counts don't overlap, so their sum is
    all the input. The output count includes reasoning tokens."""

    # Input that was neither read from nor written to the provider's prompt cache
    input: int
    cache_read: int
    cache_write: int
    output: int


@dataclass
class StreamStats:
    """What is only known once a stream ends. The adapter fills it in."""

    usage: TokenUsage | None = None
    # Set by LoggedAdapter when the stream ends, however it ends
    record: LLMCallRecord | None = None


class LLMResult(BaseModel, Generic[ModelT]):
    # Immutable, so nothing downstream can change the reply after the adapter returns it.
    model_config = ConfigDict(frozen=True)

    # The reply, already validated against the response model the caller asked for
    data: ModelT
    model: str
    provider: str
    usage: TokenUsage | None = None
    # Set by LoggedAdapter
    call: LLMCallRecord | None = None


class LLMAdapter(ABC):
    """Common interface for LLM providers. An adapter hides the library that calls them."""

    # Name used in settings (MAIN_LLM_PROVIDER) and in results. Set by each subclass.
    provider: str

    def __init__(
        self,
        model: str,
        max_output_tokens: int,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        self.model = model
        # Output ceiling per reply, from settings (MAX_OUTPUT_TOKENS)
        self.max_output_tokens = max_output_tokens
        # Transient-error retry ceiling (LLM_MAX_RETRIES)
        self.max_retries = max_retries

    @abstractmethod
    async def generate(
        self,
        system_prompt: str,
        user_message: str,
        response_model: type[ModelT],
        history: list[Message] | None = None,
    ) -> LLMResult[ModelT]:
        """Send one system prompt and one user message, and return a reply that matches
        response_model. `history` holds earlier turns of a conversation, placed between
        the system prompt and the user message. Raises LLMRateLimited, LLMUnavailable, or LLMInvalidResponse
        when the provider call fails or returns an unusable reply."""

    @abstractmethod
    def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        """Send a system prompt and a conversation that ends with a user message, and
        yield the plain-text reply in pieces as the provider produces them. Raises
        LLMRateLimited, LLMUnavailable, or LLMInvalidResponse. Errors can arrive after
        some pieces were already yielded. When given, `stats` gets the token usage, if
        the provider reports it before the stream ends or fails.
        Implemented as an async generator in each subclass."""
