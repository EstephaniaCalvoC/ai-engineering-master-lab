"""Counts the retries the provider SDKs make internally.

Each SDK numbers its HTTP attempts in the x-stainless-retry-count header. A request hook on
the SDK's HTTP client reads it for the call that is being tracked.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

RETRY_COUNT_HEADER = "x-stainless-retry-count"


class RetryCounter:
    # None until a request is sent, for example with the mock adapter
    retry_count: int | None = None


_current: ContextVar[RetryCounter | None] = ContextVar("retry_counter", default=None)


@contextmanager
def counting(counter: RetryCounter) -> Iterator[None]:
    """Requests sent inside this block count for `counter`. Don't yield from a generator
    inside it."""
    token = _current.set(counter)
    try:
        yield
    finally:
        _current.reset(token)


async def record_attempt(request) -> None:
    """Request hook for the SDKs' HTTP clients."""
    counter = _current.get()
    value = request.headers.get(RETRY_COUNT_HEADER, "")
    if counter is not None and value.isdigit():
        counter.retry_count = max(counter.retry_count or 0, int(value))


HTTP_EVENT_HOOKS = {"request": [record_attempt]}
