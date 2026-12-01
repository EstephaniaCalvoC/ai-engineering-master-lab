"""Carries the number of retries from the adapter to the call that is being logged.

The adapter's LLMResult and errors can't hold it for every outcome (a cancelled call has
neither), so it travels through a context variable.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar


class RetryCounter:
    # None until the adapter reports a count, which the mock adapter never does
    retry_count: int | None = None


_current: ContextVar[RetryCounter | None] = ContextVar("retry_counter", default=None)


@contextmanager
def counting(counter: RetryCounter) -> Iterator[None]:
    """Retries reported inside this block count for `counter`. Don't yield from a
    generator inside it."""
    token = _current.set(counter)
    try:
        yield
    finally:
        _current.reset(token)


def report_retries(count: int | None) -> None:
    """Called by an adapter after a request, with None if the count is unknown."""
    counter = _current.get()
    if counter is not None:
        counter.retry_count = count
