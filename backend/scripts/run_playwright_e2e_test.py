"""Run the real API with only GitHub I/O replaced by a frozen test transport."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
GOLDEN_MANIFEST = (
    PROJECT_ROOT / "tests" / "fixtures" / "golden" / "positive_fastapi" / "manifest.json"
)
TEST_ONLY_JWT_SECRET = "playwright-e2e-test-only-jwt-secret-32-bytes-min"

# Permit the guarded launcher to work from either the repository root or backend
# directory without changing how the application itself is packaged.
sys.path.insert(0, str(BACKEND_ROOT))


def _isolated_database_url() -> str:
    if os.getenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST") != "1":
        raise RuntimeError(
            "Set SKILLPROOF_PLAYWRIGHT_E2E_TEST=1 to enable the test-only launcher."
        )

    from app.core.config import Settings

    settings = Settings()
    if not settings.test_database_url:
        raise RuntimeError("TEST_DATABASE_URL is required for the Playwright E2E test.")
    test_url = make_url(settings.test_database_url)
    if (
        test_url.get_backend_name() != "postgresql"
        or not test_url.database
        or not test_url.database.endswith("_test")
    ):
        raise RuntimeError(
            "Playwright E2E requires an isolated PostgreSQL database ending in '_test'."
        )
    return settings.test_database_url


def _migrate(database_url: str) -> None:
    alembic = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(alembic, "head")


def _ensure_test_auth_secret() -> str:
    if os.getenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST") != "1":
        raise RuntimeError(
            "Set SKILLPROOF_PLAYWRIGHT_E2E_TEST=1 to enable the test-only launcher."
        )

    from app.core.config import Settings, get_settings
    from app.services.auth_crypto import MIN_JWT_SECRET_BYTES

    secret = Settings().auth_jwt_secret
    if len(secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        secret = TEST_ONLY_JWT_SECRET
        os.environ["AUTH_JWT_SECRET"] = secret
        get_settings.cache_clear()
    return secret


def _build_application(database_url: str) -> FastAPI:
    # The database module constructs its engine at import time, so set the
    # isolated URL before importing any application dependency wiring.
    os.environ["DATABASE_URL"] = database_url
    _ensure_test_auth_secret()

    from golden_github_test import build_golden_github_transport

    from app.api.dependencies import get_scan_coordinator
    from app.db.ledger import SqlAlchemyEvidenceLedgerStore
    from app.db.lifecycle import SqlAlchemyScanLifecycleStore
    from app.db.session import async_session_factory
    from app.integrations.github import GitHubGateway
    from app.main import create_app
    from app.services.evidence_ledger import EvidenceLedgerService
    from app.services.scan_coordinator import ScanCoordinator

    coordinator = ScanCoordinator(
        SqlAlchemyScanLifecycleStore(async_session_factory),
        ledger=EvidenceLedgerService(
            SqlAlchemyEvidenceLedgerStore(async_session_factory)
        ),
        github=GitHubGateway(
            token="",
            transport=build_golden_github_transport(GOLDEN_MANIFEST),
        ),
    )
    application = create_app()

    def test_scan_coordinator() -> ScanCoordinator:
        return coordinator

    application.dependency_overrides[get_scan_coordinator] = test_scan_coordinator
    return application


def main() -> None:
    database_url = _isolated_database_url()
    # Set this before Alembic imports the model metadata.
    os.environ["DATABASE_URL"] = database_url
    _migrate(database_url)
    application = _build_application(database_url)

    import uvicorn

    uvicorn.run(
        application,
        host="127.0.0.1",
        port=8000,
        loop="app.core.event_loop:selector_event_loop",
    )


if __name__ == "__main__":
    main()
