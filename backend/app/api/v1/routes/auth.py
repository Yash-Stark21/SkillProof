"""Authentication, token refresh, and session-management endpoints."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.auth import get_current_principal
from app.api.dependencies import get_auth_rate_limiter, get_auth_service
from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    SessionResponse,
    TokenResponse,
    UserResponse,
)
from app.services.auth_service import AuthService, normalize_email
from app.services.rate_limit import SlidingWindowRateLimiter

router = APIRouter()


def _client_ip(request: Request) -> str | None:
    peer: Any = request.scope.get("client")
    if isinstance(peer, tuple) and peer and isinstance(peer[0], str):
        return peer[0]
    return None


async def _enforce_rate_limit(
    limiter: SlidingWindowRateLimiter,
    key: str,
) -> None:
    retry_after = await limiter.check_and_record(key)
    if retry_after is not None:
        raise ApiError(
            status_code=429,
            code="RATE_LIMITED",
            message="Too many authentication attempts. Wait a moment and try again.",
            headers={"Retry-After": str(retry_after)},
        )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_auth_rate_limiter)],
) -> UserResponse:
    peer_ip = _client_ip(request) or "unknown"
    await _enforce_rate_limit(limiter, f"register:ip:{peer_ip}")
    response.headers["Cache-Control"] = "no-store"
    return await service.register(
        email=payload.email,
        password=payload.password,
        display_name=payload.display_name,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_auth_rate_limiter)],
) -> TokenResponse:
    peer_ip = _client_ip(request) or "unknown"
    await _enforce_rate_limit(limiter, f"login:ip:{peer_ip}")
    await _enforce_rate_limit(limiter, f"login:email:{normalize_email(payload.email)}")
    response.headers["Cache-Control"] = "no-store"
    return await service.login(
        email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("User-Agent"),
        ip_address=_client_ip(request),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    payload: RefreshRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_auth_rate_limiter)],
) -> TokenResponse:
    peer_ip = _client_ip(request) or "unknown"
    await _enforce_rate_limit(limiter, f"refresh:ip:{peer_ip}")
    response.headers["Cache-Control"] = "no-store"
    return await service.refresh(
        refresh_token=payload.refresh_token,
        user_agent=request.headers.get("User-Agent"),
        ip_address=_client_ip(request),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    await service.logout(principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    await service.logout_all(principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=CurrentUserResponse)
async def get_me(
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> CurrentUserResponse:
    response.headers["Cache-Control"] = "no-store"
    user = await service.get_current_user(principal)
    return CurrentUserResponse(user=user, session_id=principal.session_id)


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> list[SessionResponse]:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_sessions(principal)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: UUID,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    await service.revoke_session(principal, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
