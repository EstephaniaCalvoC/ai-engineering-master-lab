from collections.abc import AsyncIterator

import openai
from openai import AsyncOpenAI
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

# Per-request timeout for the OpenAI call, in seconds, so a stalled call cannot hang the server.
OPENAI_TIMEOUT_SECONDS = 300.0


def _usage(usage) -> TokenUsage | None:
    if usage is None:
        return None
    details = usage.prompt_tokens_details
    cache_read = getattr(details, "cached_tokens", None) or 0
    cache_write = getattr(details, "cache_write_tokens", None) or 0
    # prompt_tokens includes the cached tokens, so they are taken out of the input count
    return TokenUsage(
        input=max(usage.prompt_tokens - cache_read - cache_write, 0),
        cache_read=cache_read,
        cache_write=cache_write,
        output=usage.completion_tokens,
    )


class OpenAIAdapter(LLMAdapter):
    provider = "openai"

    def __init__(
        self,
        model: str,
        api_key: str,
        max_output_tokens: int,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        super().__init__(model, max_output_tokens, max_retries)
        self._client = AsyncOpenAI(
            api_key=api_key,
            max_retries=max_retries,
            # The SDK's own client class, so its default timeouts and limits stay
            http_client=openai.DefaultAsyncHttpxClient(event_hooks=HTTP_EVENT_HOOKS),
        )

    async def generate(
        self, system_prompt: str, user_message: str, response_model: type[ModelT]
    ) -> LLMResult[ModelT]:
        # max_completion_tokens is the current OpenAI parameter; max_tokens is deprecated
        # and rejected by newer models. parse() sends the model as a strict JSON schema
        # and validates the reply against it.
        try:
            response = await self._client.chat.completions.parse(
                model=self.model,
                max_completion_tokens=self.max_output_tokens,
                timeout=OPENAI_TIMEOUT_SECONDS,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                response_format=response_model,
            )
        except openai.RateLimitError as exc:
            raise LLMRateLimited(f"OpenAI rate limit exceeded: {exc}") from exc
        except openai.LengthFinishReasonError as exc:
            raise LLMInvalidResponse(
                f"OpenAI returned an unusable response: {exc}",
                usage=_usage(getattr(exc.completion, "usage", None)),
            ) from exc
        except (
            openai.ContentFilterFinishReasonError,
            openai.APIResponseValidationError,
        ) as exc:
            raise LLMInvalidResponse(
                f"OpenAI returned an unusable response: {exc}"
            ) from exc
        except openai.OpenAIError as exc:
            raise LLMUnavailable(f"OpenAI API error: {exc}") from exc
        except ValidationError as exc:
            raise LLMInvalidResponse(
                f"OpenAI reply did not match expected schema: {exc}"
            ) from exc

        usage = _usage(getattr(response, "usage", None))
        if not response.choices:
            raise LLMInvalidResponse(
                "OpenAI returned no choices in response", usage=usage
            )
        message = response.choices[0].message
        # parsed is None after a refusal or when the reply does not fit the schema.
        # Fail here with a clear message instead of returning None.
        if message.parsed is None:
            reason = message.refusal or "no structured content"
            raise LLMInvalidResponse(
                f"OpenAI did not return a structured estimate: {reason}", usage=usage
            )
        return LLMResult(
            data=message.parsed, model=self.model, provider=self.provider, usage=usage
        )

    async def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        # Plain text, no schema: the caller collects the pieces and parses them itself.
        finish_reason = None
        usage = None
        try:
            chunks = await self._client.chat.completions.create(
                model=self.model,
                max_completion_tokens=self.max_output_tokens,
                timeout=OPENAI_TIMEOUT_SECONDS,
                messages=[
                    {"role": "system", "content": system_prompt},
                    *messages,
                ],
                stream=True,
                # Adds a last chunk, with no choices, that carries the token usage
                stream_options={"include_usage": True},
            )
            # Closes the HTTP response even when the caller stops reading early
            async with chunks:
                async for chunk in chunks:
                    if getattr(chunk, "usage", None) is not None:
                        usage = _usage(chunk.usage)
                        if stats is not None:
                            stats.usage = usage
                    # Some chunks carry no choices (for example, usage-only chunks)
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    if choice.delta.content:
                        yield choice.delta.content
                    if choice.finish_reason is not None:
                        finish_reason = choice.finish_reason
        except openai.RateLimitError as exc:
            raise LLMRateLimited(f"OpenAI rate limit exceeded: {exc}") from exc
        except openai.APIResponseValidationError as exc:
            raise LLMInvalidResponse(
                f"OpenAI returned an unusable response: {exc}"
            ) from exc
        except openai.OpenAIError as exc:
            raise LLMUnavailable(f"OpenAI API error: {exc}") from exc

        # OpenAI reports a max_tokens cut-off as finish_reason "length"
        if finish_reason == "length":
            raise LLMInvalidResponse(
                "OpenAI reply was cut off at max_tokens; the stream is incomplete",
                usage=usage,
            )
