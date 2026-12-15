"""Unit tests for the bounded sliding-window rate limiter."""

from __future__ import annotations

import pytest

from app.services.rate_limit import SlidingWindowRateLimiter


@pytest.mark.asyncio
async def test_rate_limiter_enforces_sliding_window_and_resets() -> None:
    now = 100.0
    limiter = SlidingWindowRateLimiter(
        max_attempts=2,
        window_seconds=60,
        monotonic_clock=lambda: now,
    )

    assert await limiter.check_and_record("ip:127.0.0.1") is None
    now = 110.0
    assert await limiter.check_and_record("ip:127.0.0.1") is None
    now = 120.0
    retry_after = await limiter.check_and_record("ip:127.0.0.1")
    assert retry_after == 40

    # Window slides past the first attempt at t=100 -> allowed again at t=161.
    now = 161.0
    assert await limiter.check_and_record("ip:127.0.0.1") is None


@pytest.mark.asyncio
async def test_rate_limiter_bounds_key_cardinality_and_respects_disabled_flag() -> None:
    now = 0.0
    limiter = SlidingWindowRateLimiter(
        max_attempts=1,
        window_seconds=60,
        max_keys=2,
        monotonic_clock=lambda: now,
    )
    assert await limiter.check_and_record("k1") is None
    assert await limiter.check_and_record("k2") is None
    # Adding k3 evicts oldest key k1.
    assert await limiter.check_and_record("k3") is None
    assert await limiter.check_and_record("k1") is None

    disabled = SlidingWindowRateLimiter(
        max_attempts=1,
        window_seconds=60,
        enabled=False,
    )
    assert await disabled.check_and_record("k1") is None
    assert await disabled.check_and_record("k1") is None
