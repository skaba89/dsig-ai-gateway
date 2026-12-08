"""Inference admission control for a CPU-only host.

* exactly one inference runs at a time (Phase 4: "une seule inference
  simultanee");
* at most ``max_waiters`` callers wait, each for at most ``max_wait_s``;
* each credential must leave ``min_interval_s`` between two calls.

Everything else is rejected immediately with a retryable 429 so that the
host never accumulates unbounded work.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class Rejected(Exception):
    def __init__(self, reason: str, retry_after: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class InferenceLimiter:
    def __init__(self, min_interval_s: float, max_waiters: int, max_wait_s: float) -> None:
        self._sem = asyncio.Semaphore(1)
        self._waiting = 0
        self._last: dict[str, float] = {}
        self.min_interval_s = min_interval_s
        self.max_waiters = max_waiters
        self.max_wait_s = max_wait_s

    @property
    def busy(self) -> bool:
        return self._sem.locked()

    @asynccontextmanager
    async def slot(self, credential_id: str) -> AsyncIterator[None]:
        now = time.monotonic()
        last = self._last.get(credential_id)
        if last is not None and now - last < self.min_interval_s:
            raise Rejected("rate_limited", max(1, int(self.min_interval_s - (now - last)) + 1))
        if self._sem.locked() and self._waiting >= self.max_waiters:
            raise Rejected("busy", int(self.max_wait_s))
        self._last[credential_id] = now
        self._waiting += 1
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self.max_wait_s)
        except TimeoutError:
            raise Rejected("busy", int(self.max_wait_s)) from None
        finally:
            self._waiting -= 1
        try:
            yield
        finally:
            self._sem.release()
