from collections.abc import AsyncIterator

import anthropic
from anthropic import AsyncAnthropic
from pydantic import ValidationError

from app.services.llm.attempts import HTTP_EVENT_HOOKS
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
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)


def _usage(response) -> TokenUsage | None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    # input_tokens already excludes the cached tokens. The cache counts can be None.
    return TokenUsage(
        input=usage.input_tokens,
        cache_read=usage.cache_read_input_tokens or 0,
        cache_write=usage.cache_creation_input_tokens or 0,
        output=usage.output_tokens,
    )


class AnthropicAdapter(LLMAdapter):
    provider = "anthropic"

    def __init__(
        self,
        model: str,
        api_key: str,
        max_output_tokens: int,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        super().__init__(model, max_output_tokens, max_retries)
        # Disable the SDK's built-in OpenTelemetry spans so OpenInference does not emit duplicates
        self._client = AsyncAnthropic(
            api_key=api_key,
            open_telemetry=False,
            max_retries=max_retries,
            # The SDK's own client class, so its default timeouts and limits stay
            http_client=anthropic.DefaultAsyncHttpxClient(event_hooks=HTTP_EVENT_HOOKS),
        )

    async def generate(
        self, system_prompt: str, user_message: str, response_model: type[ModelT]
    ) -> LLMResult[ModelT]:
        # parse() sends response_model as output_config.format (a JSON schema), so the reply
        # is JSON that matches the model. The SDK moves constraints the API does not support
        # (such as minimum and minLength) into the schema descriptions, and the reply is then
        # validated against response_model here.
        try:
            response = await self._client.messages.parse(
                model=self.model,
                max_tokens=self.max_output_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
                output_format=response_model,
            )
        except anthropic.RateLimitError as exc:
            raise LLMRateLimited(f"Anthropic rate limit exceeded: {exc}") from exc
        except anthropic.APIResponseValidationError as exc:
            raise LLMInvalidResponse(
                f"Anthropic returned an invalid API response: {exc}"
            ) from exc
        except anthropic.AnthropicError as exc:
            raise LLMUnavailable(f"Anthropic API error: {exc}") from exc
        except ValidationError as exc:
            raise LLMInvalidResponse(
                f"Anthropic reply did not match expected schema: {exc}"
            ) from exc

        # A reply cut off by max_tokens would be incomplete JSON; say so instead of a generic error
        usage = _usage(response)
        if response.stop_reason == "max_tokens":
            raise LLMInvalidResponse(
                "Anthropic reply was cut off at max_tokens; estimate is incomplete",
                usage=usage,
            )
        text_block = next(
            (block for block in response.content if block.type == "text"), None
        )
        parsed = getattr(text_block, "parsed_output", None)
        if parsed is None:
            raise LLMInvalidResponse(
                f"Anthropic did not return a structured estimate "
                f"(stop_reason={response.stop_reason})",
                usage=usage,
            )
        return LLMResult(
            data=parsed, model=self.model, provider=self.provider, usage=usage
        )

    async def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        # Plain text, no schema: the caller collects the pieces and parses them itself.
        try:
            async with self._client.messages.stream(
                model=self.model,
                max_tokens=self.max_output_tokens,
                system=system_prompt,
                messages=messages,
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                final_message = await stream.get_final_message()
        except anthropic.RateLimitError as exc:
            raise LLMRateLimited(f"Anthropic rate limit exceeded: {exc}") from exc
        except anthropic.APIResponseValidationError as exc:
            raise LLMInvalidResponse(
                f"Anthropic returned an invalid API response: {exc}"
            ) from exc
        except anthropic.AnthropicError as exc:
            raise LLMUnavailable(f"Anthropic API error: {exc}") from exc

        usage = _usage(final_message)
        if stats is not None:
            stats.usage = usage

        # The cut-off is only known from the final message, after the last piece was yielded
        if final_message.stop_reason == "max_tokens":
            raise LLMInvalidResponse(
                "Anthropic reply was cut off at max_tokens; the stream is incomplete",
                usage=usage,
            )
