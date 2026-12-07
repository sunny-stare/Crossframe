"""Async rate-limit guard for outbound model adapter calls."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


class AsyncRateLimiter:
    """Enforces a minimum interval between dispatches across concurrent tasks."""

    def __init__(
        self,
        max_calls_per_second: float | None,
        *,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._min_interval = (
            1.0 / max_calls_per_second
            if max_calls_per_second is not None and max_calls_per_second > 0
            else 0.0
        )
        self._monotonic = monotonic_fn
        self._sleep = sleep_fn
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def acquire(self) -> None:
        """Wait until the rate limit window permits the next request."""
        if self._min_interval <= 0:
            return
        async with self._lock:
            now = self._monotonic()
            if now < self._next_allowed:
                delay = self._next_allowed - now
                await self._sleep(delay)
                now = self._monotonic()
            self._next_allowed = now + self._min_interval
