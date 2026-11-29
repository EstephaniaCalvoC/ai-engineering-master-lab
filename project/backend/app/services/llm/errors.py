from app.services.llm.base import TokenUsage


class LLMError(Exception):
    """Base error for failures when calling an LLM provider."""

    def __init__(self, message: str, *, usage: TokenUsage | None = None):
        super().__init__(message)
        # Set when the provider replied, and may bill the call, but the reply is unusable
        self.usage = usage


class LLMUnavailable(LLMError):
    """The LLM provider could not be reached, timed out, or returned an API error."""


class LLMRateLimited(LLMError):
    """The LLM provider rejected the request because of rate limits (HTTP 429)."""


class LLMInvalidResponse(LLMError):
    """The LLM provider returned a response that could not be parsed or validated."""
