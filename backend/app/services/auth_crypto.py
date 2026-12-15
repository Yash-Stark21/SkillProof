"""Argon2id password hashing, HS256 JWT access tokens, and refresh-token helpers."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher as Argon2PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.domain.auth import AuthPrincipal, UserRole

MIN_JWT_SECRET_BYTES = 32


class AuthConfigurationError(RuntimeError):
    """Raised when JWT signing or verification is invoked without a valid secret."""


class InvalidAccessTokenError(RuntimeError):
    """Raised when a bearer JWT fails signature, claim, or lifetime checks."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    """Validated identity and session claims extracted from an access JWT."""

    user_id: UUID
    session_id: UUID
    family_id: UUID
    role: UserRole
    jti: str


class PasswordHasher:
    """Argon2id password hasher with constant-time dummy verification support."""

    def __init__(self) -> None:
        self._hasher = Argon2PasswordHasher()
        self._dummy_hash = self._hasher.hash("skillproof-dummy-password-verification")

    def hash_password(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify_password(self, password_hash: str, password: str) -> bool:
        try:
            return bool(self._hasher.verify(password_hash, password))
        except (VerifyMismatchError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> None:
        """Execute one Argon2id verification to equalize unknown-email login timing."""
        try:
            self._hasher.verify(self._dummy_hash, password)
        except VerifyMismatchError:
            return


class JwtAccessTokenManager:
    """HS256 JWT issuer and strict verifier for short-lived access tokens."""

    def __init__(
        self,
        *,
        secret: str,
        issuer: str,
        audience: str,
        ttl_seconds: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self._ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    def _require_secret(self) -> str:
        if len(self._secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
            raise AuthConfigurationError(
                "AUTH_JWT_SECRET must be configured with at least 32 UTF-8 bytes."
            )
        return self._secret

    def issue(self, principal: AuthPrincipal) -> tuple[str, int]:
        secret = self._require_secret()
        now = self._clock()
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        payload: dict[str, Any] = {
            "sub": str(principal.user_id),
            "sid": str(principal.session_id),
            "fid": str(principal.family_id),
            "role": principal.role,
            "type": "access",
            "iss": self._issuer,
            "aud": self._audience,
            "iat": int(now.timestamp()),
            "nbf": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": uuid4().hex,
        }
        token = jwt.encode(payload, secret, algorithm="HS256")
        return token, self._ttl_seconds

    def decode(self, token: str) -> AccessTokenClaims:
        secret = self._require_secret()
        try:
            raw: dict[str, Any] = jwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={
                    "require": [
                        "sub",
                        "sid",
                        "fid",
                        "role",
                        "type",
                        "iss",
                        "aud",
                        "iat",
                        "nbf",
                        "exp",
                        "jti",
                    ],
                },
            )
        except jwt.PyJWTError as error:
            raise InvalidAccessTokenError("The access token is invalid or expired.") from error

        if raw.get("type") != "access":
            raise InvalidAccessTokenError("The token type is not valid for API access.")

        role_raw = raw.get("role")
        if role_raw not in {"user", "admin"}:
            raise InvalidAccessTokenError("The token role claim is invalid.")
        role: UserRole = "admin" if role_raw == "admin" else "user"

        jti = raw.get("jti")
        if not isinstance(jti, str) or not jti:
            raise InvalidAccessTokenError("The token jti claim is invalid.")

        try:
            user_id = UUID(str(raw["sub"]))
            session_id = UUID(str(raw["sid"]))
            family_id = UUID(str(raw["fid"]))
        except (ValueError, TypeError) as error:
            raise InvalidAccessTokenError(
                "The token subject or session identifier is invalid."
            ) from error

        return AccessTokenClaims(
            user_id=user_id,
            session_id=session_id,
            family_id=family_id,
            role=role,
            jti=jti,
        )


def hash_refresh_token(raw_token: str) -> str:
    """Return the lowercase SHA-256 hex digest persisted for a refresh token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> tuple[str, str]:
    """Generate a high-entropy opaque refresh token and its SHA-256 hex digest."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_refresh_token(raw)
