"""Retry helper for Gmail rate limits and transient server errors."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


class RetryableError(Exception):
    def __init__(self, status: int, message: str = "", retry_after: float | None = None) -> None:
        super().__init__(message or f"Retryable HTTP {status}")
        self.status = status
        self.retry_after = retry_after


class QuotaPacer:
    """Stay under Gmail's per-user limit of about 250 quota units per second."""

    def __init__(
        self,
        *,
        units_per_second: float = 200,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.units_per_second = units_per_second
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._next_ok = 0.0

    def wait(self, units: int) -> None:
        if units <= 0:
            return
        gap = units / self.units_per_second
        now = self._clock()
        delay = self._next_ok - now
        if delay > 0:
            self._sleep(delay)
            now = self._clock()
        self._next_ok = max(self._next_ok, now) + gap


def with_retry(
    fn: Callable[[], T],
    *,
    attempts: int = 5,
    sleep: Callable[[float], None] | None = None,
    statuses: tuple[int, ...] = (403, 429, 500, 503),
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
