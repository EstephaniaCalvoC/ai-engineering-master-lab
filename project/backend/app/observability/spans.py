"""The spans the app adds to the automatic ones from FastAPI and OpenInference.

They are CHAIN spans. Only the automatic provider spans are LLM spans with llm.* token
counts, so Arize doesn't count tokens twice. Traces always hold the full content, including
error messages. API keys must never be added.

A span can stay open while an async generator is suspended, so it is not left as the
current span: activate() wraps each step instead (see iterate_in_span).
"""

import json
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

import structlog
from openinference.instrumentation import (
    get_attributes_from_context,
    using_attributes,
)
from openinference.semconv.trace import (
    OpenInferenceMimeTypeValues,
    OpenInferenceSpanKindValues,
    SpanAttributes,
)
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from app.config import get_server_settings

tracer = trace.get_tracer("app")

Item = TypeVar("Item")

# Log context fields that spans carry too
_CONTEXT_KEYS = ("request_id", "operation", "prompt_version")


class AppSpan:
    def __init__(
        self, name: str, *, session_id: str | None = None, **attributes: Any
    ) -> None:
        context = structlog.contextvars.get_contextvars()
        shared = {key: context[key] for key in _CONTEXT_KEYS if key in context}
        shared["environment"] = get_server_settings().APP_ENV
        # OpenInference copies these onto every span started while activate() is on, the
        # automatic provider spans included
        self._inherited: dict[str, Any] = {}
        if session_id is not None:
            self._inherited = {"session_id": session_id}
        if "request_id" in context:
            self._inherited["metadata"] = shared
        self._started = time.perf_counter()
        with using_attributes(**self._inherited):
            self.span = tracer.start_span(
                name,
                attributes={
                    **dict(get_attributes_from_context()),
                    SpanAttributes.OPENINFERENCE_SPAN_KIND: (
                        OpenInferenceSpanKindValues.CHAIN.value
                    ),
                },
            )
        self.set(**shared, **attributes)

    @contextmanager
    def activate(self) -> Iterator[None]:
        """Make this the current span. Don't yield from a generator inside it."""
        with (
            using_attributes(**self._inherited),
            trace.use_span(
                self.span,
                end_on_exit=False,
                record_exception=False,
                set_status_on_exception=False,
            ),
        ):
            yield

    def set(self, **attributes: Any) -> None:
        # OpenTelemetry has no null value, so unknown values are left out
        for key, value in attributes.items():
            if value is not None:
                self.span.set_attribute(key, value)

    def set_input(self, value: Any) -> None:
        self._set_content(
            SpanAttributes.INPUT_VALUE, SpanAttributes.INPUT_MIME_TYPE, value
        )

    def set_output(self, value: Any) -> None:
        self._set_content(
            SpanAttributes.OUTPUT_VALUE, SpanAttributes.OUTPUT_MIME_TYPE, value
        )

    def _set_content(self, key: str, mime_key: str, value: Any) -> None:
        if value is None or not self.span.is_recording():
            return
        if isinstance(value, str):
            mime = OpenInferenceMimeTypeValues.TEXT
        else:
            mime = OpenInferenceMimeTypeValues.JSON
            value = json.dumps(value, ensure_ascii=False)
        self.span.set_attribute(key, value)
        self.span.set_attribute(mime_key, mime.value)

    def completed(self) -> None:
        self.set(outcome="completed")
        self.span.set_status(Status(StatusCode.OK))

    def cancelled(self) -> None:
        # Not an error: the status stays unset
        self.set(outcome="cancelled")

    def failed(self, exc: BaseException) -> None:
        self.set(outcome="failed", error_type=type(exc).__name__)
        self.span.record_exception(exc)
        self.span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))

    def elapsed_ms(self) -> int:
        return round((time.perf_counter() - self._started) * 1000)

    def end(self, latency_ms: int | None = None) -> None:
        self.set(latency_ms=self.elapsed_ms() if latency_ms is None else latency_ms)
        self.span.end()


async def iterate_in_span(
    span: AppSpan, iterator: AsyncIterator[Item]
) -> AsyncIterator[Item]:
    """Yield from `iterator`, with `span` current while it produces each item."""
    while True:
        with span.activate():
            try:
                item = await anext(iterator)
            except StopAsyncIteration:
                return
        yield item
