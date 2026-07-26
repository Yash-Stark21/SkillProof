"""Dependencies that enforce local-only HTTP API boundaries."""

from __future__ import annotations

import ipaddress
from typing import Any

from fastapi import Request, status

from app.api.errors import ApiError


def require_loopback_peer(request: Request) -> None:
    """Allow a request only when its direct ASGI peer is a loopback IP address."""
    peer: Any = request.scope.get("client")
    host = peer[0] if isinstance(peer, tuple) and peer else None

    try:
        address = ipaddress.ip_address(host) if isinstance(host, str) else None
    except ValueError:
        address = None

    if address is not None and address.is_loopback:
        return

    raise ApiError(
        status_code=status.HTTP_403_FORBIDDEN,
        code="CONTEXT_IMPORT_LOCAL_ONLY",
        message="Context import is available only to local clients.",
    )
