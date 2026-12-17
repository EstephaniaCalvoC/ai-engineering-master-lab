from app.schemas.llm_call import LLMCallRecord
from app.services.llm.base import TokenUsage


class LLMError(Exception):
    """Base error for failures when calling an LLM provider."""

    def __init__(
        self,
        message: str,
        *,
        usage: TokenUsage | None = None,
        http_status: int | None = None,
    ):
        super().__init__(message)
        # The status the provider answered with. None when there was no HTTP response.
        self.http_status = http_status
        # Set when the provider replied, and may bill the call, but the reply is unusable
        self.usage = usage
        # Set by LoggedAdapter, so a failed attempt can be reported if a fallback succeeds
        self.call: LLMCallRecord | None = None


class LLMUnavailable(LLMError):
    """The LLM provider could not be reached, timed out, or returned an API error."""


class LLMRateLimited(LLMError):
    """The LLM provider rejected the request because of rate limits (HTTP 429)."""


class LLMInvalidResponse(LLMError):
    """The LLM provider returned a response that could not be parsed or validated."""


class LLMSchemaMismatch(LLMInvalidResponse):
    """The reply is not valid for the response model: bad JSON, a wrong field or a broken
    rule. Asking again with `feedback` can fix it. Other invalid replies (cut off,
    refused, empty) are not, so they go straight to the fallback."""

    def __init__(
        self,
        message: str,
        *,
        feedback: str,
        usage: TokenUsage | None = None,
        http_status: int | None = None,
    ):
        super().__init__(message, usage=usage, http_status=http_status)
        # One line per problem, without the reply. Sent back to the model, never logged.
        self.feedback = feedback
