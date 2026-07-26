"""Windows-compatible runtime loop selection."""

from __future__ import annotations

import asyncio

from app.core.event_loop import selector_event_loop


def test_selector_event_loop_factory_returns_selector_loop() -> None:
    loop = selector_event_loop()
    try:
        assert isinstance(loop, asyncio.SelectorEventLoop)
    finally:
        loop.close()
