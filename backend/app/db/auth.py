"""SQLAlchemy persistence adapter for user accounts and refresh sessions."""

from __future__ import annotations

from datetime import datetime
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.auth_models import User, UserSession
from app.domain.auth import (
    ActiveSessionContext,
    AuthStore,
    EmailAlreadyRegisteredError,
    SessionRecord,
    SessionReplayDetectedError,
    UserRecord,
    UserRole,
)


class SqlAlchemyAuthStore(AuthStore):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str | None,
        role: UserRole = "user",
    ) -> UserRecord:
        try:
            async with self.session.begin():
                user = User(
                    id=uuid4(),
                    email=email,
                    password_hash=password_hash,
                    display_name=display_name,
                    role=role,
                    is_active=True,
                )
                self.session.add(user)
                await self.session.flush()
        except IntegrityError as error:
            raise EmailAlreadyRegisteredError from error
        return _user_record(user)

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        async with self.session.begin():
            statement = select(User).where(User.email == email)
            user = (await self.session.scalars(statement)).one_or_none()
        return _user_record(user) if user is not None else None

    async def get_user_by_id(self, user_id: UUID) -> UserRecord | None:
        async with self.session.begin():
            user = await self.session.get(User, user_id)
        return _user_record(user) if user is not None else None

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
        async with self.session.begin():
            row = UserSession(
                id=uuid4(),
                user_id=user_id,
                family_id=family_id,
                refresh_token_hash=refresh_token_hash,
                replaced_by_session_id=None,
                user_agent=user_agent,
                ip_address=ip_address,
                created_at=now,
                last_used_at=now,
                expires_at=expires_at,
                revoked_at=None,
            )
            self.session.add(row)
            await self.session.flush()
        return _session_record(row)

    async def get_active_session_context(
        self,
        session_id: UUID,
        *,
        now: datetime,
    ) -> ActiveSessionContext | None:
        async with self.session.begin():
            statement = (
                select(UserSession, User)
                .join(User, UserSession.user_id == User.id)
                .where(
                    UserSession.id == session_id,
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > now,
                    User.is_active.is_(True),
                )
            )
            row = (await self.session.execute(statement)).one_or_none()
        if row is None:
            return None
        session_row, user_row = row
        return ActiveSessionContext(
            user=_user_record(user_row),
            session=_session_record(session_row),
        )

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
        replay_detected = False
        result: ActiveSessionContext | None = None

        async with self.session.begin():
            statement = (
                select(UserSession)
                .where(UserSession.refresh_token_hash == refresh_token_hash)
                .with_for_update()
            )
            current = (await self.session.scalars(statement)).one_or_none()
            if current is None:
                return None

            if current.revoked_at is not None:
                # Commit family-wide revocation before raising so the replay defense persists.
                await self.session.execute(
                    update(UserSession)
                    .where(
                        UserSession.family_id == current.family_id,
                        UserSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                replay_detected = True
            elif current.expires_at > now:
                user = await self.session.get(User, current.user_id)
                if user is not None and user.is_active:
                    replacement = UserSession(
                        id=uuid4(),
                        user_id=user.id,
                        family_id=current.family_id,
                        refresh_token_hash=new_refresh_token_hash,
                        replaced_by_session_id=None,
                        user_agent=user_agent,
                        ip_address=ip_address,
                        created_at=now,
                        last_used_at=now,
                        expires_at=expires_at,
                        revoked_at=None,
                    )
                    self.session.add(replacement)
                    await self.session.flush()
                    current.revoked_at = now
                    current.last_used_at = now
                    current.replaced_by_session_id = replacement.id
                    await self.session.flush()
                    result = ActiveSessionContext(
                        user=_user_record(user),
                        session=_session_record(replacement),
                    )

        if replay_detected:
            raise SessionReplayDetectedError("Refresh token replay detected.")
        return result

    async def revoke_session_family(self, family_id: UUID, *, now: datetime) -> int:
        async with self.session.begin():
            statement = (
                update(UserSession)
                .where(
                    UserSession.family_id == family_id,
                    UserSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            cursor = await self.session.execute(statement)
            return int(getattr(cursor, "rowcount", 0) or 0)

    async def revoke_session_for_user(
        self,
        session_id: UUID,
        *,
        user_id: UUID,
        now: datetime,
    ) -> bool:
        async with self.session.begin():
            statement = select(UserSession).where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
            )
            target = (await self.session.scalars(statement)).one_or_none()
            if target is None:
                return False
            await self.session.execute(
                update(UserSession)
                .where(
                    UserSession.family_id == target.family_id,
                    UserSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            return True

    async def revoke_all_user_sessions(self, user_id: UUID, *, now: datetime) -> int:
        async with self.session.begin():
            statement = (
                update(UserSession)
                .where(
                    UserSession.user_id == user_id,
                    UserSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            cursor = await self.session.execute(statement)
            return int(getattr(cursor, "rowcount", 0) or 0)

    async def list_active_sessions(
        self, user_id: UUID, *, now: datetime
    ) -> list[SessionRecord]:
        async with self.session.begin():
            statement = (
                select(UserSession)
                .where(
                    UserSession.user_id == user_id,
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > now,
                )
                .order_by(UserSession.created_at.desc(), UserSession.id.desc())
            )
            rows = (await self.session.scalars(statement)).all()
        return [_session_record(item) for item in rows]


def _user_record(user: User) -> UserRecord:
    return UserRecord(
        id=user.id,
        email=user.email,
        password_hash=user.password_hash,
        display_name=user.display_name,
        role=cast(UserRole, user.role),
        is_active=user.is_active,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


def _session_record(row: UserSession) -> SessionRecord:
    return SessionRecord(
        id=row.id,
        user_id=row.user_id,
        family_id=row.family_id,
        user_agent=row.user_agent,
        ip_address=row.ip_address,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )
