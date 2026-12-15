"""PostgreSQL integration checks for auth sessions, rotation, isolation, and 0006 guards.

These tests are intentionally skipped unless ``TEST_DATABASE_URL`` is supplied and
points to a PostgreSQL database whose name ends in ``_test``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker, create_async_engine

from app.api.errors import ApiError
from app.core.config import get_settings
from app.db.auth import SqlAlchemyAuthStore
from app.db.job_context import SqlAlchemyJobContextStore
from app.db.reports import SqlAlchemyReportStore
from app.db.repositories import SqlAlchemyScanRepository
from app.domain.records import ScanAttempt
from app.domain.repository import NormalizedRepository
from app.schemas.job import JobSkillReplaceInput
from app.services.auth_crypto import JwtAccessTokenManager, PasswordHasher
from app.services.auth_service import AuthService
from app.services.job_service import JobService
from app.services.report_service import ReportService
from app.services.scan_service import ScanService

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="Set TEST_DATABASE_URL to run PostgreSQL integration tests.",
)
BACKEND_ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "integration-test-jwt-secret-at-least-32-bytes"


def _async_url(value: str) -> URL:
    url = make_url(value)
    if url.get_backend_name() == "postgresql" and url.drivername != "postgresql+psycopg":
        return url.set(drivername="postgresql+psycopg")
    return url


def _database_identity(url: URL) -> tuple[str, int, str]:
    host = (url.host or "localhost").casefold()
    if host in {"127.0.0.1", "::1"}:
        host = "localhost"
    return host, url.port or 5432, url.database or ""


@pytest.fixture(scope="module")
def migrated_auth_database() -> Iterator[Config]:
    assert TEST_DATABASE_URL is not None
    url = make_url(TEST_DATABASE_URL)
    if url.get_backend_name() != "postgresql":
        pytest.fail("Integration tests require PostgreSQL.")
    if not url.database or not url.database.endswith("_test"):
        pytest.fail("Integration tests require a database ending in '_test'.")
    if _database_identity(url) == _database_identity(
        make_url(get_settings().database_url)
    ):
        pytest.fail("TEST_DATABASE_URL must not target the development database.")

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.upgrade(config, "head")
    try:
        yield config
    finally:
        command.upgrade(config, "head")


@pytest_asyncio.fixture
async def pg_connection(migrated_auth_database: Config) -> AsyncIterator[AsyncConnection]:
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(_async_url(TEST_DATABASE_URL), pool_pre_ping=True)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()
    await engine.dispose()


def _auth_service(session) -> AuthService:
    return AuthService(
        store=SqlAlchemyAuthStore(session),
        password_hasher=PasswordHasher(),
        token_manager=JwtAccessTokenManager(
            secret=TEST_SECRET,
            issuer="skillproof",
            audience="skillproof-api",
            ttl_seconds=900,
        ),
        refresh_ttl_seconds=604_800,
    )


@pytest.mark.asyncio
async def test_postgres_auth_session_rotation_replay_and_logout(
    pg_connection: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(
        bind=pg_connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with session_factory() as session:
        auth = _auth_service(session)
        user = await auth.register(
            email="Alice@Example.com",
            password="correct-horse-battery-staple",
            display_name="Alice",
        )
        assert user.email == "alice@example.com"

        with pytest.raises(ApiError) as duplicate:
            await auth.register(
                email="alice@example.com",
                password="correct-horse-battery-staple",
                display_name=None,
            )
        assert duplicate.value.status_code == 409

        first = await auth.login(
            email="alice@example.com",
            password="correct-horse-battery-staple",
            user_agent="pg-test",
            ip_address="127.0.0.1",
        )
        rotated = await auth.refresh(
            refresh_token=first.refresh_token,
            user_agent="pg-test",
            ip_address="127.0.0.1",
        )
        principal = await auth.authenticate_access_token(rotated.access_token)
        assert principal.user_id == user.id

        # Replay of consumed refresh token revokes the entire session family.
        with pytest.raises(ApiError) as replay:
            await auth.refresh(
                refresh_token=first.refresh_token,
                user_agent="pg-test",
                ip_address="127.0.0.1",
            )
        assert replay.value.code == "AUTH_SESSION_REVOKED"

        with pytest.raises(ApiError) as revoked_access:
            await auth.authenticate_access_token(rotated.access_token)
        assert revoked_access.value.code == "AUTH_SESSION_REVOKED"

        fresh = await auth.login(
            email="alice@example.com",
            password="correct-horse-battery-staple",
            user_agent="pg-test",
            ip_address="127.0.0.1",
        )
        fresh_principal = await auth.authenticate_access_token(fresh.access_token)
        await auth.logout(fresh_principal)
        with pytest.raises(ApiError):
            await auth.authenticate_access_token(fresh.access_token)


@pytest.mark.asyncio
async def test_postgres_owner_isolation_across_scans_jobs_and_reports(
    pg_connection: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(
        bind=pg_connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with session_factory() as auth_session:
        auth = _auth_service(auth_session)
        await auth.register(
            email="owner-a@example.com",
            password="correct-horse-battery-staple",
            display_name="Owner A",
        )
        await auth.register(
            email="owner-b@example.com",
            password="correct-horse-battery-staple",
            display_name="Owner B",
        )
        tok_a = await auth.login(
            email="owner-a@example.com",
            password="correct-horse-battery-staple",
            user_agent=None,
            ip_address="127.0.0.1",
        )
        tok_b = await auth.login(
            email="owner-b@example.com",
            password="correct-horse-battery-staple",
            user_agent=None,
            ip_address="127.0.0.1",
        )
        principal_a = await auth.authenticate_access_token(tok_a.access_token)
        principal_b = await auth.authenticate_access_token(tok_b.access_token)

    async with session_factory() as scan_create_session:
        scan_store = SqlAlchemyScanRepository(scan_create_session)
        repo = NormalizedRepository(
            provider="github",
            normalized_owner="octocat",
            normalized_name="example",
            display_owner="octocat",
            display_name="example",
            canonical_url="https://github.com/octocat/example",
        )
        owned_scan = await scan_store.create_attempt(
            repo,
            ScanAttempt(
                repository_snapshot=repo.api_snapshot(),
                detector_version="0.1.0",
                taxonomy_version="0.1.0",
                redaction_version="0.1.0",
                evidence_contract_version="0.1",
                scan_policy_version="0.1",
                scan_policy_snapshot={},
                scan_policy_observations={},
                owner_user_id=principal_a.user_id,
            ),
        )

    async with session_factory() as scan_read_session:
        scan_service = ScanService(SqlAlchemyScanRepository(scan_read_session))
        loaded_scan = await scan_service.get_scan(owned_scan.id, principal=principal_a)
        assert loaded_scan.id == owned_scan.id
        with pytest.raises(ApiError) as scan_denied:
            await scan_service.get_scan(owned_scan.id, principal=principal_b)
        assert scan_denied.value.status_code == 404

    async with session_factory() as job_create_session:
        job_service = JobService(SqlAlchemyJobContextStore(job_create_session))
        job = await job_service.create_job_description(
            title="Backend",
            company="Example",
            text="We require Python and FastAPI experience in production APIs.",
            principal=principal_a,
        )

    async with session_factory() as job_read_session:
        job_read_service = JobService(SqlAlchemyJobContextStore(job_read_session))
        with pytest.raises(ApiError) as job_denied:
            await job_read_service.get_job_description(job.id, principal=principal_b)
        assert job_denied.value.status_code == 404

    async with session_factory() as job_patch_session:
        job_patch_service = JobService(SqlAlchemyJobContextStore(job_patch_session))
        with pytest.raises(ApiError) as patch_denied:
            await job_patch_service.replace_skills(
                job_description_id=job.id,
                expected_revision=1,
                skills=[
                    JobSkillReplaceInput(
                        canonical_skill_id="python",
                        requirement="required",
                        source_sentence=None,
                    )
                ],
                principal=principal_b,
            )
        assert patch_denied.value.status_code == 404

    async with session_factory() as report_session:
        report_service = ReportService(SqlAlchemyReportStore(report_session))
        with pytest.raises(ApiError) as report_denied:
            await report_service.create_report(
                scan_id=owned_scan.id,
                job_description_id=job.id,
                principal=principal_b,
            )
        assert report_denied.value.status_code == 404


def test_0006_downgrade_guard_blocks_when_auth_data_exists(
    migrated_auth_database: Config,
) -> None:
    assert TEST_DATABASE_URL is not None
    sync_engine = create_engine(make_url(TEST_DATABASE_URL))
    user_id = uuid4()
    try:
        with sync_engine.begin() as connection:
            connection.execute(
                sa.text(
                    """
                    INSERT INTO users (id, email, password_hash, role, is_active)
                    VALUES (:id, 'guard@example.com', 'hash', 'user', true)
                    """
                ),
                {"id": user_id},
            )
        with pytest.raises(RuntimeError, match="0006_auth_layer"):
            command.downgrade(migrated_auth_database, "0005_context_privacy")
    finally:
        with sync_engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM users WHERE id = :id"),
                {"id": user_id},
            )
        command.upgrade(migrated_auth_database, "head")
        sync_engine.dispose()
