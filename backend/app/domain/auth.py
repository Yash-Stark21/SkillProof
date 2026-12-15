"""Persistence-neutral records and ports for authentication and sessions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

UserRole = Literal["user", "admin"]


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    """Authenticated caller identity verified from an access token and active session."""

    user_id: UUID
    email: str
    role: UserRole
    session_id: UUID
    family_id: UUID


@dataclass(frozen=True, slots=True)
class UserRecord:
    """Stored user account state."""

    id: UUID
    email: str
    password_hash: str
    display_name: str | None
    role: UserRole
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """Stored refresh-token session metadata."""

    id: UUID
    user_id: UUID
    family_id: UUID
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class ActiveSessionContext:
    """Active user and session pair returned during access-token verification."""

    user: UserRecord
    session: SessionRecord


class EmailAlreadyRegisteredError(RuntimeError):
    """Raised when registering an email address that already exists."""


class SessionReplayDetectedError(RuntimeError):
    """Raised when an already-rotated or revoked refresh token is presented."""


class AuthStore(Protocol):
    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str | None,
        role: UserRole = "user",
    ) -> UserRecord: ...

    async def get_user_by_email(self, email: str) -> UserRecord | None: ...

    async def get_user_by_id(self, user_id: UUID) -> UserRecord | None: ...

    async def create_session(
        self,
        *,
        user_id: UUID,
        family_id: UUID,
        refresh_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
    ) -> SessionRecord: ...

    async def get_active_session_context(
        self,
        session_id: UUID,
        *,
        now: datetime,
    ) -> ActiveSessionContext | None: ...

    async def rotate_session_by_refresh_hash(
        self,
        refresh_token_hash: str,
        *,
        new_refresh_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
    ) -> ActiveSessionContext | None: ...

    async def revoke_session_family(self, family_id: UUID, *, now: datetime) -> int: ...

    async def revoke_session_for_user(
        self,
        session_id: UUID,
        *,
        user_id: UUID,
        now: datetime,
    ) -> bool: ...

    async def revoke_all_user_sessions(self, user_id: UUID, *, now: datetime) -> int: ...

    async def list_active_sessions(
        self, user_id: UUID, *, now: datetime
    ) -> list[SessionRecord]: ...
