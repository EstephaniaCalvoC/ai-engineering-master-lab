"""The adapter for every real provider. LiteLLM types and errors don't leave this module."""

from collections.abc import AsyncIterator

import litellm

# Only for its error classes, never to call a provider. LiteLLM's errors have no base
# class of their own: they subclass these. LiteLLM installs the package anyway.
import openai
from pydantic import ValidationError

from app.services.llm.attempts import report_retries
from app.services.llm.base import (
    DEFAULT_MAX_RETRIES,
    LLMAdapter,
    LLMResult,
    Message,
    ModelT,
    StreamStats,
    TokenUsage,
)
from app.services.llm.errors import (
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMSchemaMismatch,
    LLMUnavailable,
)

# Timeout of each HTTP request, in seconds, so a stalled call cannot hang the server
LLM_TIMEOUT_SECONDS = 300.0

# Without it, LiteLLM prints a help banner as plain text, which would break the JSON logs
litellm.suppress_debug_info = True


def _schema_feedback(exc: ValidationError) -> str:
    """One line per problem. The input values are left out: they hold the reply."""
    return "\n".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'reply'}: {error['msg']}"
        for error in exc.errors(include_url=False, include_input=False)
    )


def _usage(usage) -> TokenUsage | None:
    if usage is None:
        return None
    details = usage.prompt_tokens_details
    cache_read = getattr(details, "cached_tokens", None) or 0
    cache_write = getattr(details, "cache_write_tokens", None) or 0
    # For both providers, LiteLLM's prompt_tokens includes the cached tokens
    return TokenUsage(
        input=max(usage.prompt_tokens - cache_read - cache_write, 0),
        cache_read=cache_read,
        cache_write=cache_write,
        output=usage.completion_tokens,
    )


def _http_status(exc: BaseException) -> int | None:
    """The status the provider answered with, or None when there was no HTTP response.

    LiteLLM's own status_code can't be used: it makes one up for dropped connections and
    timeouts, and changes some real ones. A real response is the one that has headers.
    """
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        response = getattr(current, "response", None)
        if response is not None and len(getattr(response, "headers", ())):
            return response.status_code
        current = current.__cause__ or current.__context__
    return None


class LiteLLMAdapter(LLMAdapter):
    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        max_output_tokens: int,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        super().__init__(model, max_output_tokens, max_retries)
        self.provider = provider
        # The Router only provides the retries: one deployment, and no fallback, which
        # the services handle. Don't add a retry_policy: it also retries errors that
        # can't succeed once the first one was retryable.
        self._router = litellm.Router(
            model_list=[
                {
                    "model_name": model,
                    "litellm_params": {
                        "model": f"{provider}/{model}",
                        "api_key": api_key,
                        # Only the Router retries. Without this, the OpenAI client
                        # would retry too.
                        "max_retries": 0,
                    },
                }
            ],
            num_retries=max_retries,
            # With one deployment, a cooldown would only reject later calls
            disable_cooldowns=True,
        )

    async def generate(
        self,
        system_prompt: str,
        user_message: str,
        response_model: type[ModelT],
        history: list[Message] | None = None,
    ) -> LLMResult[ModelT]:
        # response_format asks for the provider's native JSON schema output
        response = await self._request(
            [
                {"role": "system", "content": system_prompt},
                *(history or []),
                {"role": "user", "content": user_message},
            ],
            response_format=response_model,
        )

        # Every check below keeps the usage: the provider may bill an unusable reply
        usage = _usage(getattr(response, "usage", None))
        if not response.choices:
            raise LLMInvalidResponse(
                f"{self.provider} returned no choices in response", usage=usage
            )
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise LLMInvalidResponse(
                f"{self.provider} reply was cut off at max_tokens; "
                "estimate is incomplete",
                usage=usage,
            )
        refusal = getattr(choice.message, "refusal", None) or (
            choice.message.provider_specific_fields or {}
        ).get("refusal")
        # content_filter also covers an Anthropic refusal
        if refusal or choice.finish_reason == "content_filter":
            raise LLMInvalidResponse(
                f"{self.provider} did not return a structured estimate: "
                f"{refusal or choice.finish_reason}",
                usage=usage,
            )
        # LiteLLM does not check the reply against the schema
        try:
            data = response_model.model_validate_json(choice.message.content or "")
        except ValidationError as exc:
            raise LLMSchemaMismatch(
                f"{self.provider} reply did not match expected schema: {exc}",
                feedback=_schema_feedback(exc),
                usage=usage,
            ) from exc
        return LLMResult(
            data=data, model=self.model, provider=self.provider, usage=usage
        )

    async def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        # Plain text, no schema: the caller collects the pieces and parses them itself.
        chunks = await self._request(
            [{"role": "system", "content": system_prompt}, *messages],
            stream=True,
            # Adds the token usage to the end of the stream
            stream_options={"include_usage": True},
        )
        finish_reason = None
        usage = None
        has_text = False
        try:
            async for chunk in chunks:
                if getattr(chunk, "usage", None) is not None:
                    usage = _usage(chunk.usage)
                    if stats is not None:
                        stats.usage = usage
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.delta.content:
                    has_text = True
                    yield choice.delta.content
                if choice.finish_reason is not None:
                    finish_reason = choice.finish_reason
        except openai.OpenAIError as exc:
            raise self._domain_error(exc) from exc
        finally:
            # Closes the HTTP response even when the caller stops reading early
            await chunks.aclose()

        if finish_reason == "length":
            raise LLMInvalidResponse(
                f"{self.provider} reply was cut off at max_tokens; "
                "the stream is incomplete",
                usage=usage,
            )
        # Invalid rather than unavailable, so there is no fallback: the provider may
        # have billed this reply
        if not has_text:
            raise LLMInvalidResponse(
                f"{self.provider} returned a reply with no text", usage=usage
            )

    async def _request(self, messages: list, **params):
        """One call through the Router, retries included. For a stream, it returns once
        the stream is open."""
        # The Router writes the number of retries it made into this dict
        metadata: dict = {}
        try:
            return await self._router.acompletion(
                model=self.model,
                messages=messages,
                max_tokens=self.max_output_tokens,
                timeout=LLM_TIMEOUT_SECONDS,
                metadata=metadata,
                **params,
            )
        except openai.OpenAIError as exc:
            raise self._domain_error(exc) from exc
        finally:
            # Also after an error or a cancellation. None if the Router didn't set it:
            # an unknown count must not be reported as zero.
            report_retries(metadata.get("attempted_retries"))

    def _domain_error(self, exc: openai.OpenAIError) -> LLMError:
        """Every LiteLLM error subclasses an OpenAI SDK error."""
        if isinstance(exc, openai.APIResponseValidationError):
            error_class = LLMInvalidResponse
            what = "returned an invalid API response"
        elif isinstance(exc, openai.RateLimitError):
            error_class = LLMRateLimited
            what = "rate limit exceeded"
        else:
            error_class = LLMUnavailable
            what = "API error"
        return error_class(
            f"{self.provider} {what}: {exc}", http_status=_http_status(exc)
        )
