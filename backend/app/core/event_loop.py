"""Event-loop factories for runtime integrations."""

from __future__ import annotations

import asyncio


def selector_event_loop() -> asyncio.AbstractEventLoop:
    """Return the loop required by Psycopg's async implementation on Windows."""

    return asyncio.SelectorEventLoop()
