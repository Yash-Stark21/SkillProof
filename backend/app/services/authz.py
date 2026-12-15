"""Pure owner-scoped RBAC authorization helpers."""

from __future__ import annotations

from uuid import UUID

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal


def can_read_scan(principal: AuthPrincipal | None, owner_user_id: UUID | None) -> bool:
    """Allow anonymous/public scans for any caller; restrict owned scans to owner or admin."""
    if owner_user_id is None:
        return True
    if principal is None:
        return False
    return principal.role == "admin" or principal.user_id == owner_user_id


def can_access_owned_resource(
    principal: AuthPrincipal, owner_user_id: UUID | None
) -> bool:
    """Restrict protected resources to their owner or an admin (legacy NULL rows are admin-only)."""
    if principal.role == "admin":
        return True
    return owner_user_id is not None and principal.user_id == owner_user_id


def require_role(principal: AuthPrincipal, allowed_roles: frozenset[str]) -> None:
    """Enforce role-based permissions with an explicit 403 FORBIDDEN."""
    if principal.role not in allowed_roles:
        raise ApiError(
            status_code=403,
            code="FORBIDDEN",
            message="You do not have permission to perform this action.",
        )
