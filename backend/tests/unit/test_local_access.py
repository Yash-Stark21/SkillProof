"""Direct-peer validation tests for local-only API dependencies."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from app.api.errors import ApiError
from app.api.local_access import require_loopback_peer


@pytest.mark.parametrize("peer", [None, ("not-an-ip", 50000)])
def test_missing_or_non_ip_peer_fails_closed(peer: object) -> None:
    request = Request({"type": "http", "client": peer})

    with pytest.raises(ApiError) as raised:
        require_loopback_peer(request)

    assert raised.value.status_code == 403
    assert raised.value.code == "CONTEXT_IMPORT_LOCAL_ONLY"
    assert raised.value.message == "Context import is available only to local clients."
    assert raised.value.details is None
