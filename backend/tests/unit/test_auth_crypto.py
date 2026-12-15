"""Unit tests for Argon2id password hashing, HS256 JWT tokens, and refresh tokens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from app.domain.auth import AuthPrincipal
from app.services.auth_crypto import (
    AuthConfigurationError,
    InvalidAccessTokenError,
    JwtAccessTokenManager,
    PasswordHasher,
    generate_refresh_token,
    hash_refresh_token,
)

TEST_SECRET = "test-only-skillproof-jwt-secret-32-bytes-long"


def _principal(*, role: str = "user") -> AuthPrincipal:
    return AuthPrincipal(
        user_id=uuid4(),
        email="alice@example.com",
        role="admin" if role == "admin" else "user",
        session_id=uuid4(),
        family_id=uuid4(),
    )


def test_password_hasher_verifies_and_rejects_passwords() -> None:
    hasher = PasswordHasher()
    encoded = hasher.hash_password("correct-horse-battery-staple")

    assert encoded.startswith("$argon2id$")
    assert hasher.verify_password(encoded, "correct-horse-battery-staple") is True
    assert hasher.verify_password(encoded, "wrong-password") is False
    assert hasher.verify_password("not-a-valid-argon2-hash", "anything") is False
    # Should not raise on dummy timing equalization path.
    hasher.verify_dummy("any-candidate-password")


def test_jwt_manager_requires_32_byte_secret() -> None:
    manager = JwtAccessTokenManager(
        secret="too-short",
        issuer="skillproof",
        audience="skillproof-api",
        ttl_seconds=900,
    )
    with pytest.raises(AuthConfigurationError):
        manager.issue(_principal())
    with pytest.raises(AuthConfigurationError):
        manager.decode("some.token.value")


def test_jwt_manager_issues_and_decodes_valid_access_token() -> None:
    now = datetime.now(UTC)
    manager = JwtAccessTokenManager(
        secret=TEST_SECRET,
        issuer="skillproof",
        audience="skillproof-api",
        ttl_seconds=900,
        clock=lambda: now,
    )
    principal = _principal(role="admin")
    token, expires_in = manager.issue(principal)

    assert expires_in == 900
    claims = manager.decode(token)
    assert claims.user_id == principal.user_id
    assert claims.session_id == principal.session_id
    assert claims.family_id == principal.family_id
    assert claims.role == "admin"
    assert claims.jti


def test_jwt_manager_rejects_expired_wrong_secret_wrong_issuer_and_alg_none() -> None:
    issued_at = datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC)
    issuer_mgr = JwtAccessTokenManager(
        secret=TEST_SECRET,
        issuer="skillproof",
        audience="skillproof-api",
        ttl_seconds=300,
        clock=lambda: issued_at,
    )
    token, _ = issuer_mgr.issue(_principal())

    # Normal verification uses real wall clock (in 2026+ or after 300s) -> expired;
    # let's force explicit expired payload via PyJWT directly too.
    expired_payload = {
        "sub": str(uuid4()),
        "sid": str(uuid4()),
        "fid": str(uuid4()),
        "role": "user",
        "type": "access",
        "iss": "skillproof",
        "aud": "skillproof-api",
        "iat": 1000,
        "nbf": 1000,
        "exp": 1300,
        "jti": "abc",
    }
    expired_token = jwt.encode(expired_payload, TEST_SECRET, algorithm="HS256")
    with pytest.raises(InvalidAccessTokenError):
        issuer_mgr.decode(expired_token)

    wrong_secret_mgr = JwtAccessTokenManager(
        secret="another-secret-that-is-also-at-least-32-bytes",
        issuer="skillproof",
        audience="skillproof-api",
        ttl_seconds=300,
    )
    with pytest.raises(InvalidAccessTokenError):
        wrong_secret_mgr.decode(token)

    wrong_issuer_mgr = JwtAccessTokenManager(
        secret=TEST_SECRET,
        issuer="other-issuer",
        audience="skillproof-api",
        ttl_seconds=300,
    )
    with pytest.raises(InvalidAccessTokenError):
        wrong_issuer_mgr.decode(token)

    wrong_aud_mgr = JwtAccessTokenManager(
        secret=TEST_SECRET,
        issuer="skillproof",
        audience="other-audience",
        ttl_seconds=300,
    )
    with pytest.raises(InvalidAccessTokenError):
        wrong_aud_mgr.decode(token)

    future_exp = int((datetime.now(UTC) + timedelta(minutes=10)).timestamp())
    now_ts = int(datetime.now(UTC).timestamp())

    alg_none = jwt.encode(
        {
            "sub": str(uuid4()),
            "sid": str(uuid4()),
            "fid": str(uuid4()),
            "role": "user",
            "type": "access",
            "iss": "skillproof",
            "aud": "skillproof-api",
            "iat": now_ts,
            "nbf": now_ts,
            "exp": future_exp,
            "jti": "jti-1",
        },
        "",
        algorithm="none",
    )
    with pytest.raises(InvalidAccessTokenError):
        issuer_mgr.decode(alg_none)

    wrong_type = jwt.encode(
        {
            "sub": str(uuid4()),
            "sid": str(uuid4()),
            "fid": str(uuid4()),
            "role": "user",
            "type": "refresh",
            "iss": "skillproof",
            "aud": "skillproof-api",
            "iat": now_ts,
            "nbf": now_ts,
            "exp": future_exp,
            "jti": "jti-2",
        },
        TEST_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidAccessTokenError):
        issuer_mgr.decode(wrong_type)

    invalid_role = jwt.encode(
        {
            "sub": str(uuid4()),
            "sid": str(uuid4()),
            "fid": str(uuid4()),
            "role": "superadmin",
            "type": "access",
            "iss": "skillproof",
            "aud": "skillproof-api",
            "iat": now_ts,
            "nbf": now_ts,
            "exp": future_exp,
            "jti": "jti-3",
        },
        TEST_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidAccessTokenError):
        issuer_mgr.decode(invalid_role)

    bad_uuid = jwt.encode(
        {
            "sub": "not-a-uuid",
            "sid": str(uuid4()),
            "fid": str(uuid4()),
            "role": "user",
            "type": "access",
            "iss": "skillproof",
            "aud": "skillproof-api",
            "iat": now_ts,
            "nbf": now_ts,
            "exp": future_exp,
            "jti": "jti-4",
        },
        TEST_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidAccessTokenError):
        issuer_mgr.decode(bad_uuid)


def test_refresh_token_generation_and_sha256_digest() -> None:
    raw_one, digest_one = generate_refresh_token()
    raw_two, digest_two = generate_refresh_token()

    assert raw_one != raw_two
    assert len(raw_one) >= 32
    assert len(digest_one) == 64
    assert digest_one == hash_refresh_token(raw_one)
    assert digest_one != digest_two
