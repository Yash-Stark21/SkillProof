"""Bounded in-process sliding-window rate limiter for authentication endpoints."""

from __future__ import annotations

import asyncio
import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class SlidingWindowRateLimiter:
    """Per-key monotonic sliding-window limiter with bounded key storage."""

    def __init__(
        self,
        *,
        max_attempts: int,
        window_seconds: int,
        max_keys: int = 4096,
        enabled: bool = True,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive.")
        if window_seconds < 1:
            raise ValueError("window_seconds must be positive.")
        if max_keys < 1:
            raise ValueError("max_keys must be positive.")
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self.enabled = enabled
        self._clock = monotonic_clock or time.monotonic
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def check_and_record(self, key: str) -> int | None:
        """Record an attempt if allowed; return Retry-After seconds when blocked."""
        if not self.enabled:
            return None

        now = self._clock()
        cutoff = now - self.window_seconds
        async with self._lock:
            bucket = self._events.get(key)
            if bucket is None:
                if len(self._events) >= self.max_keys:
                    self._events.popitem(last=False)
                bucket = deque()
                self._events[key] = bucket
            else:
                self._events.move_to_end(key)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + self.window_seconds - now))
                return retry_after

            bucket.append(now)
            return None
