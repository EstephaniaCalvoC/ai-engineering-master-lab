"""One log event per LLM call, whichever way it ends:

- llm_call_completed: the call succeeded
- llm_call_failed: the provider returned an error or an unusable reply
- llm_call_cancelled: the caller stopped before the reply ended

With content logging allowed, llm_call_content adds the prompt and the reply.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

import structlog

from app.config import get_server_settings
from app.config.logger import get_logger
from app.config.pricing import PriceCatalog
from app.services.llm.base import (
    LLMAdapter,
    LLMResult,
    Message,
    ModelT,
    StreamStats,
    TokenUsage,
)
from app.services.llm.cost import compute_cost

logger = get_logger(__name__)


class LoggedAdapter(LLMAdapter):
    """Wraps an adapter, so every service logs its calls the same way."""

    def __init__(self, inner: LLMAdapter, *, prices: PriceCatalog, fallback_used: bool):
        super().__init__(inner.model, inner.max_output_tokens, inner.max_retries)
        self.provider = inner.provider
        self.inner = inner
        self.prices = prices
        # True for the adapter of the fallback provider
        self.fallback_used = fallback_used

    async def generate(
        self, system_prompt: str, user_message: str, response_model: type[ModelT]
    ) -> LLMResult[ModelT]:
        call = _Call(self, system_prompt, [{"role": "user", "content": user_message}])
        try:
            result = await self.inner.generate(
                system_prompt, user_message, response_model
            )
        except asyncio.CancelledError:
            call.cancelled(None)
            raise
        except Exception as exc:
            call.failed(exc, getattr(exc, "usage", None))
            raise
        reply = (
            result.data.model_dump_json() if get_server_settings().log_content else None
        )
        call.completed(result.usage, reply)
        return result

    async def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        stats = stats if stats is not None else StreamStats()
        call = _Call(self, system_prompt, messages)
        pieces: list[str] = []
        try:
            async with aclosing(
                self.inner.stream(system_prompt, messages, stats)
            ) as reply:
                async for piece in reply:
                    pieces.append(piece)
                    yield piece
        except (asyncio.CancelledError, GeneratorExit):
            # The client disconnected, or the caller rejected the reply and stopped
            call.cancelled(stats.usage, "".join(pieces))
            raise
        except Exception as exc:
            call.failed(
                exc, getattr(exc, "usage", None) or stats.usage, "".join(pieces)
            )
            raise
        call.completed(stats.usage, "".join(pieces))


class _Call:
    """One call in progress: when it started and what its events need."""

    def __init__(
        self, adapter: LoggedAdapter, system_prompt: str, messages: list[Message]
    ):
        self.adapter = adapter
        self.system_prompt = system_prompt
        self.messages = messages
        # Copied now: a stream that is closed late can run outside the request's context
        self.context = structlog.contextvars.get_contextvars()
        self.started = time.perf_counter()

    def completed(self, usage: TokenUsage | None, reply: str | None) -> None:
        self._log(logger.info, "llm_call_completed", usage, reply)

    def cancelled(self, usage: TokenUsage | None, reply: str | None = None) -> None:
        self._log(logger.info, "llm_call_cancelled", usage, reply)

    def failed(
        self, exc: Exception, usage: TokenUsage | None, reply: str | None = None
    ) -> None:
        self._log(
            logger.warning,
            "llm_call_failed",
            usage,
            reply,
            error_type=type(exc).__name__,
            # The provider's HTTP status, when its SDK error has one
            http_status=getattr(exc.__cause__, "status_code", None),
            # Removed unless content may be logged: it can quote the reply
            error_detail=str(exc),
        )

    def _log(self, log, event, usage, reply, **extra) -> None:
        adapter = self.adapter
        # Includes any retries made by the provider SDK
        latency_ms = round((time.perf_counter() - self.started) * 1000)
        cost = compute_cost(adapter.prices.get(adapter.provider, adapter.model), usage)
        fields = {
            **self.context,
            "provider": adapter.provider,
            "model": adapter.model,
            "tokens_in": usage.input if usage else None,
            "tokens_cache_read": usage.cache_read if usage else None,
            "tokens_cache_write": usage.cache_write if usage else None,
            "tokens_out": usage.output if usage else None,
            "cost_input_usd": cost.input if cost else None,
            "cost_cache_read_usd": cost.cache_read if cost else None,
            "cost_cache_write_usd": cost.cache_write if cost else None,
            "cost_output_usd": cost.output if cost else None,
            "cost_usd": cost.total if cost else None,
            "latency_ms": latency_ms,
            # The provider read input from its prompt cache
            "cache_hit": usage.cache_read > 0 if usage else None,
            "fallback_used": adapter.fallback_used,
        }
        if get_server_settings().log_content:
            logger.debug(
                "llm_call_content",
                **self.context,
                provider=adapter.provider,
                model=adapter.model,
                system_prompt=self.system_prompt,
                messages=self.messages,
                reply=reply,
            )
        log(event, **fields, **extra)
