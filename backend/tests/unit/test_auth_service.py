"""Unit tests for AuthService registration, login, refresh rotation, and sessions."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.api.errors import ApiError
from app.domain.auth import (
    ActiveSessionContext,
    EmailAlreadyRegisteredError,
    SessionRecord,
    SessionReplayDetectedError,
    UserRecord,
    UserRole,
)
from app.services.auth_crypto import JwtAccessTokenManager, PasswordHasher
from app.services.auth_service import AuthService

TEST_SECRET = "test-only-skillproof-jwt-secret-32-bytes-long"


class FakeAuthStore:
    def __init__(self) -> None:
        self.users_by_id: dict[UUID, UserRecord] = {}
        self.user_ids_by_email: dict[str, UUID] = {}
        self.sessions_by_id: dict[UUID, SessionRecord] = {}
        self.session_ids_by_hash: dict[str, UUID] = {}

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str | None,
        role: UserRole = "user",
    ) -> UserRecord:
        if email in self.user_ids_by_email:
            raise EmailAlreadyRegisteredError
        now = datetime.now(UTC)
        user = UserRecord(
            id=uuid4(),
            email=email,
            password_hash=password_hash,
            display_name=display_name,
            role=role,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self.users_by_id[user.id] = user
        self.user_ids_by_email[email] = user.id
        return user

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        user_id = self.user_ids_by_email.get(email)
        return self.users_by_id.get(user_id) if user_id is not None else None

    async def get_user_by_id(self, user_id: UUID) -> UserRecord | None:
        return self.users_by_id.get(user_id)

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
    ) -> SessionRecord:
        session = SessionRecord(
            id=uuid4(),
            user_id=user_id,
            family_id=family_id,
            user_agent=user_agent,
            ip_address=ip_address,
            created_at=now,
            last_used_at=now,
            expires_at=expires_at,
            revoked_at=None,
        )
        self.sessions_by_id[session.id] = session
        self.session_ids_by_hash[refresh_token_hash] = session.id
        return session

    async def get_active_session_context(
        self,
        session_id: UUID,
        *,
        now: datetime,
    ) -> ActiveSessionContext | None:
        session = self.sessions_by_id.get(session_id)
        if session is None or session.revoked_at is not None or session.expires_at <= now:
            return None
        user = self.users_by_id.get(session.user_id)
        if user is None or not user.is_active:
            return None
        return ActiveSessionContext(user=user, session=session)

    async def rotate_session_by_refresh_hash(
        self,
        refresh_token_hash: str,
        *,
        new_refresh_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
    ) -> ActiveSessionContext | None:
        session_id = self.session_ids_by_hash.get(refresh_token_hash)
        if session_id is None:
            return None
        current = self.sessions_by_id[session_id]
        if current.revoked_at is not None:
            await self.revoke_session_family(current.family_id, now=now)
            raise SessionReplayDetectedError("Replay detected.")
        if current.expires_at <= now:
            return None
        user = self.users_by_id.get(current.user_id)
        if user is None or not user.is_active:
            return None

        self.sessions_by_id[current.id] = replace(
            current,
            revoked_at=now,
            last_used_at=now,
        )
        replacement = await self.create_session(
            user_id=user.id,
            family_id=current.family_id,
            refresh_token_hash=new_refresh_token_hash,
            user_agent=user_agent,
            ip_address=ip_address,
            now=now,
            expires_at=expires_at,
        )
        return ActiveSessionContext(user=user, session=replacement)

    async def revoke_session_family(self, family_id: UUID, *, now: datetime) -> int:
        count = 0
        for sid, session in list(self.sessions_by_id.items()):
            if session.family_id == family_id and session.revoked_at is None:
                self.sessions_by_id[sid] = replace(session, revoked_at=now)
                count += 1
        return count

    async def revoke_session_for_user(
        self,
        session_id: UUID,
        *,
        user_id: UUID,
        now: datetime,
    ) -> bool:
        target = self.sessions_by_id.get(session_id)
        if target is None or target.user_id != user_id:
            return False
        await self.revoke_session_family(target.family_id, now=now)
        return True

    async def revoke_all_user_sessions(self, user_id: UUID, *, now: datetime) -> int:
        count = 0
        for sid, session in list(self.sessions_by_id.items()):
            if session.user_id == user_id and session.revoked_at is None:
                self.sessions_by_id[sid] = replace(session, revoked_at=now)
                count += 1
        return count

    async def list_active_sessions(
        self, user_id: UUID, *, now: datetime
    ) -> list[SessionRecord]:
        return [
            item
            for item in self.sessions_by_id.values()
            if item.user_id == user_id and item.revoked_at is None and item.expires_at > now
        ]


def _service(
    store: FakeAuthStore | None = None,
    *,
    secret: str = TEST_SECRET,
    clock=None,
) -> AuthService:
    actual_clock = clock or (lambda: datetime.now(UTC))
    return AuthService(
        store=store or FakeAuthStore(),
        password_hasher=PasswordHasher(),
        token_manager=JwtAccessTokenManager(
            secret=secret,
            issuer="skillproof",
            audience="skillproof-api",
            ttl_seconds=900,
            clock=actual_clock,
        ),
        refresh_ttl_seconds=604_800,
        clock=actual_clock,
    )


@pytest.mark.asyncio
async def test_register_normalizes_email_hashes_password_and_blocks_duplicates() -> None:
    store = FakeAuthStore()
    service = _service(store)

    user = await service.register(
        email="  Alice@Example.COM ",
        password="correct-horse-battery-staple",
        display_name=" Alice ",
    )

    assert user.email == "alice@example.com"
    assert user.display_name == "Alice"
    assert user.role == "user"
    stored = store.users_by_id[user.id]
    assert stored.password_hash.startswith("$argon2id$")
    assert "correct-horse-battery-staple" not in stored.password_hash

    with pytest.raises(ApiError) as exc_info:
        await service.register(
            email="alice@example.com",
            password="another-very-strong-password",
            display_name=None,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "EMAIL_ALREADY_REGISTERED"


@pytest.mark.asyncio
async def test_register_rejects_invalid_email_and_weak_password() -> None:
    service = _service()

    with pytest.raises(ApiError) as bad_email:
        await service.register(
            email="not-an-email",
            password="long-enough-password",
            display_name=None,
        )
    assert bad_email.value.status_code == 422

    with pytest.raises(ApiError) as short_pw:
        await service.register(email="a@example.com", password="short", display_name=None)
    assert short_pw.value.status_code == 422

    with pytest.raises(ApiError) as blank_pw:
        await service.register(email="a@example.com", password=" " * 16, display_name=None)
    assert blank_pw.value.status_code == 422


@pytest.mark.asyncio
async def test_login_issues_tokens_and_rejects_bad_or_inactive_accounts() -> None:
    store = FakeAuthStore()
    service = _service(store)
    created = await service.register(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        display_name="Alice",
    )

    tokens = await service.login(
        email="ALICE@example.com",
        password="correct-horse-battery-staple",
        user_agent="pytest\r\nagent",
        ip_address="127.0.0.1",
    )
    assert tokens.token_type == "bearer"
    assert tokens.expires_in == 900
    assert tokens.user.id == created.id
    principal = await service.authenticate_access_token(tokens.access_token)
    assert principal.user_id == created.id
    assert principal.session_id == tokens.session_id

    for bad_email, bad_password in [
        ("unknown@example.com", "correct-horse-battery-staple"),
        ("alice@example.com", "wrong-password"),
    ]:
        with pytest.raises(ApiError) as exc_info:
            await service.login(
                email=bad_email,
                password=bad_password,
                user_agent=None,
                ip_address=None,
            )
        assert exc_info.value.status_code == 401
        assert exc_info.value.code == "INVALID_CREDENTIALS"

    store.users_by_id[created.id] = replace(store.users_by_id[created.id], is_active=False)
    with pytest.raises(ApiError) as inactive_exc:
        await service.login(
            email="alice@example.com",
            password="correct-horse-battery-staple",
            user_agent=None,
            ip_address=None,
        )
    assert inactive_exc.value.status_code == 401
    assert inactive_exc.value.code == "INVALID_CREDENTIALS"


@pytest.mark.asyncio
async def test_refresh_rotates_tokens_and_replay_revokes_entire_family() -> None:
    store = FakeAuthStore()
    service = _service(store)
    await service.register(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        display_name=None,
    )
    first = await service.login(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        user_agent=None,
        ip_address="127.0.0.1",
    )

    rotated = await service.refresh(
        refresh_token=first.refresh_token,
        user_agent=None,
        ip_address="127.0.0.1",
    )
    assert rotated.session_id != first.session_id
    assert rotated.refresh_token != first.refresh_token
    # New access token works before replay.
    await service.authenticate_access_token(rotated.access_token)

    # Replaying the already-rotated first refresh token revokes the whole family.
    with pytest.raises(ApiError) as replay_exc:
        await service.refresh(
            refresh_token=first.refresh_token,
            user_agent=None,
            ip_address="127.0.0.1",
        )
    assert replay_exc.value.status_code == 401
    assert replay_exc.value.code == "AUTH_SESSION_REVOKED"

    # Even the rotated successor session is now revoked immediately.
    with pytest.raises(ApiError) as revoked_exc:
        await service.authenticate_access_token(rotated.access_token)
    assert revoked_exc.value.status_code == 401
    assert revoked_exc.value.code == "AUTH_SESSION_REVOKED"


@pytest.mark.asyncio
async def test_logout_logout_all_and_single_session_revocation() -> None:
    store = FakeAuthStore()
    service = _service(store)
    await service.register(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        display_name=None,
    )
    await service.register(
        email="bob@example.com",
        password="correct-horse-battery-staple",
        display_name=None,
    )
    s1 = await service.login(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        user_agent="browser-1",
        ip_address=None,
    )
    s2 = await service.login(
        email="alice@example.com",
        password="correct-horse-battery-staple",
        user_agent="browser-2",
        ip_address=None,
    )
    bob = await service.login(
        email="bob@example.com",
        password="correct-horse-battery-staple",
        user_agent="bob-cli",
        ip_address=None,
    )

    alice_p1 = await service.authenticate_access_token(s1.access_token)
    bob_p = await service.authenticate_access_token(bob.access_token)

    sessions = await service.list_sessions(alice_p1)
    assert {item.id for item in sessions} == {s1.session_id, s2.session_id}
    assert sum(1 for item in sessions if item.is_current) == 1

    # Bob cannot revoke Alice's session.
    with pytest.raises(ApiError) as bob_exc:
        await service.revoke_session(bob_p, s2.session_id)
    assert bob_exc.value.status_code == 404

    await service.logout(alice_p1)
    with pytest.raises(ApiError):
        await service.authenticate_access_token(s1.access_token)
    # Second session remains active until logout_all.
    alice_p2 = await service.authenticate_access_token(s2.access_token)
    revoked_count = await service.logout_all(alice_p2)
    assert revoked_count == 1
    with pytest.raises(ApiError):
        await service.authenticate_access_token(s2.access_token)


@pytest.mark.asyncio
async def test_unconfigured_secret_fails_closed_with_500() -> None:
    service = _service(secret="too-short")
    with pytest.raises(ApiError) as exc_info:
        await service.authenticate_access_token("a.b.c")
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "AUTH_NOT_CONFIGURED"
