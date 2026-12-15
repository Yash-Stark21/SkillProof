"""FastAPI authentication and role-authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from app.api.dependencies import get_auth_verifier_service
from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.services.auth_service import AuthService
from app.services.authz import require_role


def _extract_bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if header is None:
        return None
    scheme, separator, token = header.partition(" ")
    if (
        scheme.casefold() != "bearer"
        or not separator
        or not token
        or " " in token
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in token)
    ):
        raise ApiError(
            status_code=401,
            code="AUTH_INVALID_TOKEN",
            message="The Authorization header is invalid.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


async def get_optional_principal(
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_verifier_service)],
) -> AuthPrincipal | None:
    """Authenticate a bearer token if supplied; return None only when absent."""
    token = _extract_bearer_token(request)
    if token is None:
        return None
    return await auth_service.authenticate_access_token(token)


def get_current_principal(
    principal: Annotated[AuthPrincipal | None, Depends(get_optional_principal)],
) -> AuthPrincipal:
    """Require an authenticated principal for protected endpoints."""
    if principal is None:
        raise ApiError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Authentication is required for this endpoint.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require_roles(*allowed_roles: str) -> Callable[[AuthPrincipal], AuthPrincipal]:
    """Return a dependency enforcing membership in the allowed role set."""
    role_set = frozenset(allowed_roles)

    def _dependency(
        principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    ) -> AuthPrincipal:
        require_role(principal, role_set)
        return principal

    return _dependency
