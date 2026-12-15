"""FastAPI dependency wiring for application services."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.context.registry import build_context_source_registry
from app.core.config import get_settings
from app.db.auth import SqlAlchemyAuthStore
from app.db.job_context import SqlAlchemyJobContextStore
from app.db.ledger import SqlAlchemyEvidenceLedgerStore
from app.db.lifecycle import SqlAlchemyScanLifecycleStore
from app.db.reports import SqlAlchemyReportStore
from app.db.repositories import SqlAlchemyScanRepository
from app.db.session import async_session_factory, engine, get_db_session
from app.integrations.github import GitHubGateway
from app.services.auth_crypto import JwtAccessTokenManager, PasswordHasher
from app.services.auth_service import AuthService
from app.services.context_import import ContextImportService
from app.services.context_preview import ResumePreviewStore
from app.services.evidence_ledger import EvidenceLedgerService
from app.services.job_service import JobService
from app.services.rate_limit import SlidingWindowRateLimiter
from app.services.readiness import DatabaseReadinessService
from app.services.redaction import redact_text
from app.services.report_service import ReportService
from app.services.scan_coordinator import ScanCoordinator
from app.services.scan_service import ScanService

DbSession = Annotated[AsyncSession, Depends(get_db_session)]


def get_scan_service(session: DbSession) -> ScanService:
    return ScanService(SqlAlchemyScanRepository(session))


def get_job_service(session: DbSession) -> JobService:
    return JobService(SqlAlchemyJobContextStore(session))


def get_report_service(session: DbSession) -> ReportService:
    return ReportService(SqlAlchemyReportStore(session))


_readiness_service = DatabaseReadinessService(engine)
_scan_lifecycle = SqlAlchemyScanLifecycleStore(async_session_factory)
_evidence_ledger = EvidenceLedgerService(
    SqlAlchemyEvidenceLedgerStore(async_session_factory)
)
_scan_coordinator = ScanCoordinator(
    _scan_lifecycle,
    ledger=_evidence_ledger,
    github=GitHubGateway(),
)
_settings = get_settings()
_context_source_registry = build_context_source_registry(
    enabled=_settings.mcp_context_imports_enabled,
    sources_json=_settings.mcp_context_sources_json,
)
_resume_previews = ResumePreviewStore()
_password_hasher = PasswordHasher()
_auth_rate_limiter = SlidingWindowRateLimiter(
    max_attempts=_settings.auth_rate_limit_max_attempts,
    window_seconds=_settings.auth_rate_limit_window_seconds,
    enabled=_settings.auth_rate_limit_enabled,
)


def _build_auth_service(session: AsyncSession) -> AuthService:
    settings = get_settings()
    token_manager = JwtAccessTokenManager(
        secret=settings.auth_jwt_secret,
        issuer=settings.auth_jwt_issuer,
        audience=settings.auth_jwt_audience,
        ttl_seconds=settings.auth_access_token_ttl_seconds,
    )
    return AuthService(
        store=SqlAlchemyAuthStore(session),
        password_hasher=_password_hasher,
        token_manager=token_manager,
        refresh_ttl_seconds=settings.auth_refresh_token_ttl_seconds,
    )


def get_auth_service(session: DbSession) -> AuthService:
    return _build_auth_service(session)


async def get_auth_verifier_service() -> AsyncIterator[AuthService]:
    """Use an isolated DB session so auth verification never collides with route transactions."""
    async with async_session_factory() as session:
        yield _build_auth_service(session)


def get_auth_rate_limiter() -> SlidingWindowRateLimiter:
    return _auth_rate_limiter


def get_readiness_service() -> DatabaseReadinessService:
    return _readiness_service


def get_scan_coordinator() -> ScanCoordinator:
    return _scan_coordinator


def get_context_import_service(session: DbSession) -> ContextImportService:
    store = SqlAlchemyJobContextStore(session)
    return ContextImportService(
        enabled=_settings.mcp_context_imports_enabled,
        registry=_context_source_registry,
        previews=_resume_previews,
        job_service=JobService(store),
        store=store,
        redact=redact_text,
    )
