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
from collections import OrderedDict
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager


class Rejected(Exception):
    def __init__(self, reason: str, retry_after: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class InferenceLimiter:
    def __init__(self, min_interval_s: float, max_waiters: int, max_wait_s: float,
                 priorities: Mapping[str, int] | None = None) -> None:
        self._busy = False
        self._waiting: dict[asyncio.Future[None], int] = {}
        self._priorities = dict(priorities or {})
        self._last: OrderedDict[str, float] = OrderedDict()
        self.min_interval_s = min_interval_s
        self.max_waiters = max_waiters
        self.max_wait_s = max_wait_s

    @property
    def busy(self) -> bool:
        return self._busy

    def _release(self) -> None:
        if not self._waiting:
            self._busy = False
            return
        # A dict preserves arrival order. Equal priorities are served FIFO.
        ticket = max(self._waiting, key=self._waiting.__getitem__)
        del self._waiting[ticket]
        ticket.set_result(None)

    @asynccontextmanager
    async def slot(self, credential_id: str, *, application: str = "") -> AsyncIterator[None]:
        now = time.monotonic()
        last = self._last.get(credential_id)
        if last is not None and now - last < self.min_interval_s:
            raise Rejected("rate_limited", max(1, int(self.min_interval_s - (now - last)) + 1))
        retry_after = max(1, int(self.max_wait_s))
        if self._busy and len(self._waiting) >= self.max_waiters:
            raise Rejected("busy", retry_after)
        # Monotonic insertion order allows amortized expiry without a timer.
        if self.min_interval_s > 0:
            while self._last:
                oldest = next(iter(self._last))
                if now - self._last[oldest] < self.min_interval_s:
                    break
                del self._last[oldest]
            self._last[credential_id] = now
        if self._busy:
            ticket = asyncio.get_running_loop().create_future()
            self._waiting[ticket] = self._priorities.get(application, 0)
            try:
                await asyncio.wait_for(asyncio.shield(ticket), timeout=self.max_wait_s)
            except (TimeoutError, asyncio.CancelledError) as exc:
                if ticket.done():
                    # Handoff and cancellation can race before this waiter resumes.
                    self._release()
                else:
                    del self._waiting[ticket]
                    ticket.cancel()
                if isinstance(exc, TimeoutError):
                    raise Rejected("busy", retry_after) from None
                raise
        else:
            self._busy = True
        try:
            yield
        finally:
            self._release()
