"""HTTP contract tests for authentication and session-management endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_principal
from app.api.dependencies import (
    get_auth_rate_limiter,
    get_auth_service,
    get_auth_verifier_service,
)
from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.main import create_app
from app.schemas.auth import SessionResponse, TokenResponse, UserResponse
from app.services.rate_limit import SlidingWindowRateLimiter

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
SESSION_ID = UUID("22222222-2222-2222-2222-222222222222")
FAMILY_ID = UUID("33333333-3333-3333-3333-333333333333")
NOW = datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC)


def _principal() -> AuthPrincipal:
    return AuthPrincipal(
        user_id=USER_ID,
        email="alice@example.com",
        role="user",
        session_id=SESSION_ID,
        family_id=FAMILY_ID,
    )


def _user_response() -> UserResponse:
    return UserResponse(
        id=USER_ID,
        email="alice@example.com",
        display_name="Alice",
        role="user",
        created_at=NOW,
    )


def _token_response(*, session_id: UUID = SESSION_ID) -> TokenResponse:
    return TokenResponse(
        access_token="jwt-access-token",
        refresh_token="opaque-refresh-token",
        token_type="bearer",
        expires_in=900,
        session_id=session_id,
        user=_user_response(),
    )


@dataclass
class FakeAuthService:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    principal: AuthPrincipal | None = field(default_factory=_principal)

    async def register(self, **kwargs: Any) -> UserResponse:
        self.calls.append(("register", kwargs))
        return _user_response()

    async def login(self, **kwargs: Any) -> TokenResponse:
        self.calls.append(("login", kwargs))
        return _token_response()

    async def refresh(self, **kwargs: Any) -> TokenResponse:
        self.calls.append(("refresh", kwargs))
        return _token_response(session_id=uuid4())

    async def authenticate_access_token(self, token: str) -> AuthPrincipal:
        self.calls.append(("authenticate", {"token": token}))
        if self.principal is None or token != "valid-token":
            raise ApiError(
                status_code=401,
                code="AUTH_INVALID_TOKEN",
                message="The access token is invalid or expired.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return self.principal

    async def get_current_user(self, principal: AuthPrincipal) -> UserResponse:
        self.calls.append(("me", {"user_id": principal.user_id}))
        return _user_response()

    async def logout(self, principal: AuthPrincipal) -> None:
        self.calls.append(("logout", {"family_id": principal.family_id}))

    async def logout_all(self, principal: AuthPrincipal) -> int:
        self.calls.append(("logout_all", {"user_id": principal.user_id}))
        return 2

    async def list_sessions(self, principal: AuthPrincipal) -> list[SessionResponse]:
        self.calls.append(("list_sessions", {"user_id": principal.user_id}))
        return [
            SessionResponse(
                id=SESSION_ID,
                created_at=NOW,
                last_used_at=NOW,
                expires_at=NOW + timedelta(days=7),
                user_agent="pytest-client",
                is_current=True,
            )
        ]

    async def revoke_session(
        self, principal: AuthPrincipal, session_id: UUID
    ) -> None:
        self.calls.append(
            ("revoke_session", {"user_id": principal.user_id, "session_id": session_id})
        )


@pytest.fixture
def fake_auth_service() -> FakeAuthService:
    return FakeAuthService()


@pytest.fixture
def client(fake_auth_service: FakeAuthService) -> Iterator[TestClient]:
    application = create_app()
    limiter = SlidingWindowRateLimiter(max_attempts=3, window_seconds=60)
    application.dependency_overrides[get_auth_service] = lambda: fake_auth_service
    application.dependency_overrides[get_auth_verifier_service] = (
        lambda: fake_auth_service
    )
    application.dependency_overrides[get_auth_rate_limiter] = lambda: limiter
    test_client = TestClient(application, raise_server_exceptions=False)
    yield test_client
    test_client.close()


def test_register_login_refresh_and_mass_assignment_rejection(
    client: TestClient,
    fake_auth_service: FakeAuthService,
) -> None:
    rejected = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "password": "correct-horse-battery-staple",
            "role": "admin",
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "VALIDATION_ERROR"

    registered = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "password": "correct-horse-battery-staple",
            "display_name": "Alice",
        },
    )
    assert registered.status_code == 201
    assert registered.headers["cache-control"] == "no-store"
    assert registered.json()["role"] == "user"

    logged_in = client.post(
        "/api/v1/auth/login",
        json={
            "email": "alice@example.com",
            "password": "correct-horse-battery-staple",
        },
    )
    assert logged_in.status_code == 200
    assert logged_in.headers["cache-control"] == "no-store"
    assert logged_in.json()["access_token"] == "jwt-access-token"

    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": "opaque-refresh-token"},
    )
    assert refreshed.status_code == 200
    assert refreshed.headers["cache-control"] == "no-store"
    assert [name for name, _ in fake_auth_service.calls] == [
        "register",
        "login",
        "refresh",
    ]


def test_protected_auth_endpoints_require_bearer_and_support_session_lifecycle(
    client: TestClient,
    fake_auth_service: FakeAuthService,
) -> None:
    unauthenticated = client.get("/api/v1/auth/me")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["code"] == "AUTH_REQUIRED"
    assert unauthenticated.headers["www-authenticate"] == "Bearer"

    headers = {"Authorization": "Bearer valid-token"}
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.headers["cache-control"] == "no-store"
    assert me.json()["session_id"] == str(SESSION_ID)

    sessions = client.get("/api/v1/auth/sessions", headers=headers)
    assert sessions.status_code == 200
    assert sessions.headers["cache-control"] == "no-store"
    assert sessions.json()[0]["is_current"] is True

    revoked = client.delete(f"/api/v1/auth/sessions/{SESSION_ID}", headers=headers)
    assert revoked.status_code == 204

    logged_out = client.post("/api/v1/auth/logout", headers=headers)
    assert logged_out.status_code == 204

    logged_out_all = client.post("/api/v1/auth/logout-all", headers=headers)
    assert logged_out_all.status_code == 204


def test_login_rate_limiting_returns_429_with_retry_after(
    fake_auth_service: FakeAuthService,
) -> None:
    application = create_app()
    limiter = SlidingWindowRateLimiter(max_attempts=2, window_seconds=60)
    application.dependency_overrides[get_auth_service] = lambda: fake_auth_service
    application.dependency_overrides[get_auth_rate_limiter] = lambda: limiter
    application.dependency_overrides[get_current_principal] = _principal

    with TestClient(application, raise_server_exceptions=False) as test_client:
        payload = {
            "email": "alice@example.com",
            "password": "correct-horse-battery-staple",
        }
        assert test_client.post("/api/v1/auth/login", json=payload).status_code == 200
        assert test_client.post("/api/v1/auth/login", json=payload).status_code == 200
        blocked = test_client.post("/api/v1/auth/login", json=payload)
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"
        assert int(blocked.headers["retry-after"]) >= 1
