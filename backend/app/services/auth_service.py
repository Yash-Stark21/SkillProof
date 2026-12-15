"""Authentication, session rotation, and audit-logging service."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.api.errors import ApiError
from app.domain.auth import (
    AuthPrincipal,
    AuthStore,
    EmailAlreadyRegisteredError,
    SessionRecord,
    SessionReplayDetectedError,
    UserRecord,
)
from app.schemas.auth import SessionResponse, TokenResponse, UserResponse
from app.services.auth_crypto import (
    AuthConfigurationError,
    InvalidAccessTokenError,
    JwtAccessTokenManager,
    PasswordHasher,
    generate_refresh_token,
    hash_refresh_token,
)

logger = logging.getLogger(__name__)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def sanitize_user_agent(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()
    return cleaned[:255] if cleaned else None


def sanitize_ip_address(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[\x00-\x1f\x7f\s]", "", value)
    return cleaned[:64] if cleaned else None


class AuthService:
    """Coordinates user registration, login, session rotation, and JWT validation."""

    def __init__(
        self,
        *,
        store: AuthStore,
        password_hasher: PasswordHasher,
        token_manager: JwtAccessTokenManager,
        refresh_ttl_seconds: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.password_hasher = password_hasher
        self.token_manager = token_manager
        self.refresh_ttl_seconds = refresh_ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    async def register(
        self,
        *,
        email: str,
        password: str,
        display_name: str | None,
    ) -> UserResponse:
        normalized_email = _validate_email(email)
        _validate_password(password)
        cleaned_display_name = _clean_display_name(display_name)
        password_hash = self.password_hasher.hash_password(password)

        try:
            user = await self.store.create_user(
                email=normalized_email,
                password_hash=password_hash,
                display_name=cleaned_display_name,
                role="user",
            )
        except EmailAlreadyRegisteredError as error:
            logger.info("auth_register outcome=duplicate_email")
            raise ApiError(
                status_code=409,
                code="EMAIL_ALREADY_REGISTERED",
                message="An account with that email address already exists.",
            ) from error

        logger.info("auth_register outcome=created user_id=%s", user.id)
        return serialize_user(user)

    async def login(
        self,
        *,
        email: str,
        password: str,
        user_agent: str | None,
        ip_address: str | None,
    ) -> TokenResponse:
        normalized_email = normalize_email(email)
        user = await self.store.get_user_by_email(normalized_email)
        if user is None:
            self.password_hasher.verify_dummy(password)
            logger.info("auth_login outcome=failed reason=unknown_user")
            raise _invalid_credentials()

        if not self.password_hasher.verify_password(user.password_hash, password):
            logger.info("auth_login outcome=failed reason=bad_password user_id=%s", user.id)
            raise _invalid_credentials()

        if not user.is_active:
            logger.info("auth_login outcome=failed reason=inactive user_id=%s", user.id)
            raise _invalid_credentials()

        now = self._clock()
        expires_at = now + timedelta(seconds=self.refresh_ttl_seconds)
        raw_refresh, refresh_hash = generate_refresh_token()
        family_id = uuid4()
        session = await self.store.create_session(
            user_id=user.id,
            family_id=family_id,
            refresh_token_hash=refresh_hash,
            user_agent=sanitize_user_agent(user_agent),
            ip_address=sanitize_ip_address(ip_address),
            now=now,
            expires_at=expires_at,
        )
        token_response = self._issue_tokens(user=user, session=session, raw_refresh=raw_refresh)
        logger.info(
            "auth_login outcome=succeeded user_id=%s session_id=%s",
            user.id,
            session.id,
        )
        return token_response

    async def refresh(
        self,
        *,
        refresh_token: str,
        user_agent: str | None,
        ip_address: str | None,
    ) -> TokenResponse:
        raw_token = refresh_token.strip()
        if not raw_token:
            raise ApiError(
                status_code=401,
                code="AUTH_INVALID_TOKEN",
                message="The refresh token is invalid or expired.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        now = self._clock()
        expires_at = now + timedelta(seconds=self.refresh_ttl_seconds)
        new_raw_refresh, new_refresh_hash = generate_refresh_token()

        try:
            rotated = await self.store.rotate_session_by_refresh_hash(
                hash_refresh_token(raw_token),
                new_refresh_token_hash=new_refresh_hash,
                user_agent=sanitize_user_agent(user_agent),
                ip_address=sanitize_ip_address(ip_address),
                now=now,
                expires_at=expires_at,
            )
        except SessionReplayDetectedError as error:
            logger.warning("auth_refresh outcome=replay_revoked")
            raise ApiError(
                status_code=401,
                code="AUTH_SESSION_REVOKED",
                message="The session has been revoked. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from error

        if rotated is None:
            logger.info("auth_refresh outcome=invalid_or_expired")
            raise ApiError(
                status_code=401,
                code="AUTH_INVALID_TOKEN",
                message="The refresh token is invalid or expired.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        token_response = self._issue_tokens(
            user=rotated.user,
            session=rotated.session,
            raw_refresh=new_raw_refresh,
        )
        logger.info(
            "auth_refresh outcome=succeeded user_id=%s session_id=%s",
            rotated.user.id,
            rotated.session.id,
        )
        return token_response

    async def authenticate_access_token(self, token: str) -> AuthPrincipal:
        try:
            claims = self.token_manager.decode(token)
        except AuthConfigurationError as error:
            raise ApiError(
                status_code=500,
                code="AUTH_NOT_CONFIGURED",
                message="Authentication is not configured on this server.",
            ) from error
        except InvalidAccessTokenError as error:
            raise ApiError(
                status_code=401,
                code="AUTH_INVALID_TOKEN",
                message="The access token is invalid or expired.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from error

        context = await self.store.get_active_session_context(
            claims.session_id,
            now=self._clock(),
        )
        if (
            context is None
            or context.user.id != claims.user_id
            or context.session.family_id != claims.family_id
        ):
            raise ApiError(
                status_code=401,
                code="AUTH_SESSION_REVOKED",
                message="The session is no longer active. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return AuthPrincipal(
            user_id=context.user.id,
            email=context.user.email,
            role=context.user.role,
            session_id=context.session.id,
            family_id=context.session.family_id,
        )

    async def get_current_user(self, principal: AuthPrincipal) -> UserResponse:
        user = await self.store.get_user_by_id(principal.user_id)
        if user is None or not user.is_active:
            raise ApiError(
                status_code=401,
                code="AUTH_SESSION_REVOKED",
                message="The session is no longer active. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return serialize_user(user)

    async def logout(self, principal: AuthPrincipal) -> None:
        await self.store.revoke_session_family(principal.family_id, now=self._clock())
        logger.info(
            "auth_logout outcome=revoked user_id=%s session_id=%s",
            principal.user_id,
            principal.session_id,
        )

    async def logout_all(self, principal: AuthPrincipal) -> int:
        revoked = await self.store.revoke_all_user_sessions(
            principal.user_id,
            now=self._clock(),
        )
        logger.info(
            "auth_logout_all outcome=revoked user_id=%s count=%s",
            principal.user_id,
            revoked,
        )
        return revoked

    async def list_sessions(self, principal: AuthPrincipal) -> list[SessionResponse]:
        sessions = await self.store.list_active_sessions(
            principal.user_id,
            now=self._clock(),
        )
        return [
            serialize_session(item, is_current=(item.id == principal.session_id))
            for item in sessions
        ]

    async def revoke_session(self, principal: AuthPrincipal, session_id: UUID) -> None:
        revoked = await self.store.revoke_session_for_user(
            session_id,
            user_id=principal.user_id,
            now=self._clock(),
        )
        if not revoked:
            raise ApiError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="The requested session could not be found.",
            )
        logger.info(
            "auth_session_revoke outcome=revoked user_id=%s session_id=%s",
            principal.user_id,
            session_id,
        )

    def _issue_tokens(
        self,
        *,
        user: UserRecord,
        session: SessionRecord,
        raw_refresh: str,
    ) -> TokenResponse:
        principal = AuthPrincipal(
            user_id=user.id,
            email=user.email,
            role=user.role,
            session_id=session.id,
            family_id=session.family_id,
        )
        try:
            access_token, expires_in = self.token_manager.issue(principal)
        except AuthConfigurationError as error:
            raise ApiError(
                status_code=500,
                code="AUTH_NOT_CONFIGURED",
                message="Authentication is not configured on this server.",
            ) from error
        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            token_type="bearer",
            expires_in=expires_in,
            session_id=session.id,
            user=serialize_user(user),
        )


def serialize_user(user: UserRecord) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        created_at=user.created_at,
    )


def serialize_session(session: SessionRecord, *, is_current: bool) -> SessionResponse:
    return SessionResponse(
        id=session.id,
        created_at=session.created_at,
        last_used_at=session.last_used_at,
        expires_at=session.expires_at,
        user_agent=session.user_agent,
        is_current=is_current,
    )


def _validate_email(email: str) -> str:
    normalized = normalize_email(email)
    if (
        not 5 <= len(normalized) <= 320
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in normalized)
        or not _EMAIL_PATTERN.fullmatch(normalized)
    ):
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Enter a valid email address.",
            details={
                "fields": [
                    {
                        "field": "email",
                        "code": "invalid_email",
                        "message": "Enter a valid email address.",
                    }
                ]
            },
        )
    return normalized


def _validate_password(password: str) -> None:
    if (
        not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH
        or not password.strip()
    ):
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message=(
                f"Password must be between {MIN_PASSWORD_LENGTH} and "
                f"{MAX_PASSWORD_LENGTH} characters and cannot be blank."
            ),
            details={
                "fields": [
                    {
                        "field": "password",
                        "code": "invalid_password",
                        "message": (
                            f"Password must be between {MIN_PASSWORD_LENGTH} and "
                            f"{MAX_PASSWORD_LENGTH} characters."
                        ),
                    }
                ]
            },
        )


def _clean_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Display name cannot exceed 120 characters.",
        )
    return cleaned


def _invalid_credentials() -> ApiError:
    return ApiError(
        status_code=401,
        code="INVALID_CREDENTIALS",
        message="Invalid email or password.",
        headers={"WWW-Authenticate": "Bearer"},
    )
