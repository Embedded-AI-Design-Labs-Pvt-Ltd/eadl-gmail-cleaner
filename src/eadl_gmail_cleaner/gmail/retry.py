"""Retry helper for Gmail rate limits and transient server errors."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


class RetryableError(Exception):
    def __init__(self, status: int, message: str = "", retry_after: float | None = None) -> None:
        super().__init__(message or f"Retryable HTTP {status}")
        self.status = status
        self.retry_after = retry_after


def with_retry(
    fn: Callable[[], T],
    *,
    attempts: int = 5,
    sleep: Callable[[float], None] | None = None,
    statuses: tuple[int, ...] = (429, 500, 503),
) -> T:
    delay = 1.0
    sleeper = sleep or (lambda _seconds: None)
    last: RetryableError | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except RetryableError as exc:
            last = exc
            if exc.status not in statuses or attempt == attempts - 1:
                raise
            sleeper(exc.retry_after if exc.retry_after is not None else delay)
            delay = min(delay * 2, 32)
    assert last is not None
    raise last
