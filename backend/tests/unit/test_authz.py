"""Unit tests for owner-scoped RBAC authorization helpers."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.services.authz import can_access_owned_resource, can_read_scan, require_role

OWNER_ID = uuid4()
OTHER_ID = uuid4()
ADMIN_ID = uuid4()


def _principal(user_id=OWNER_ID, *, role: str = "user") -> AuthPrincipal:
    return AuthPrincipal(
        user_id=user_id,
        email="user@example.com",
        role="admin" if role == "admin" else "user",
        session_id=uuid4(),
        family_id=uuid4(),
    )


def test_can_read_scan_truth_table() -> None:
    owner = _principal(OWNER_ID)
    other = _principal(OTHER_ID)
    admin = _principal(ADMIN_ID, role="admin")

    # Public / anonymous scans (owner_user_id is None) are readable by everyone.
    assert can_read_scan(None, None) is True
    assert can_read_scan(owner, None) is True
    assert can_read_scan(admin, None) is True

    # Owned scans are restricted to owner or admin.
    assert can_read_scan(None, OWNER_ID) is False
    assert can_read_scan(other, OWNER_ID) is False
    assert can_read_scan(owner, OWNER_ID) is True
    assert can_read_scan(admin, OWNER_ID) is True


def test_can_access_owned_resource_truth_table() -> None:
    owner = _principal(OWNER_ID)
    other = _principal(OTHER_ID)
    admin = _principal(ADMIN_ID, role="admin")

    assert can_access_owned_resource(owner, OWNER_ID) is True
    assert can_access_owned_resource(other, OWNER_ID) is False
    assert can_access_owned_resource(admin, OWNER_ID) is True

    # Legacy pre-auth NULL-owned rows on protected resources are isolated to admin.
    assert can_access_owned_resource(owner, None) is False
    assert can_access_owned_resource(admin, None) is True


def test_require_role_enforces_allowed_roles() -> None:
    user = _principal(OWNER_ID, role="user")
    admin = _principal(ADMIN_ID, role="admin")

    require_role(admin, frozenset({"admin"}))
    require_role(user, frozenset({"user", "admin"}))

    with pytest.raises(ApiError) as exc_info:
        require_role(user, frozenset({"admin"}))
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "FORBIDDEN"
