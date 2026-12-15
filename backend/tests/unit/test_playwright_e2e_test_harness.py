"""Safety and determinism checks for the browser E2E GitHub fixture."""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import pytest

from app.core.config import get_settings
from app.domain.policy import SCAN_POLICY_LIMITS
from app.integrations.github import GitHubGateway
from app.services.auth_crypto import MIN_JWT_SECRET_BYTES
from app.services.repository_ingestion import RepositoryIngestionService
from scripts.golden_github_test import build_golden_github_transport
from scripts.run_playwright_e2e_test import (
    TEST_ONLY_JWT_SECRET,
    _ensure_test_auth_secret,
    _isolated_database_url,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_MANIFEST = (
    PROJECT_ROOT / "tests" / "fixtures" / "golden" / "positive_fastapi" / "manifest.json"
)
CI_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
COMMIT_SHA = "1" * 40


def test_windows_ci_owns_backend_for_the_entire_playwright_step() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    _, separator, tail = workflow.partition(
        "      - name: Run guarded repository journey\n"
    )
    assert separator
    journey_step, separator, _ = tail.partition(
        "      - name: Upload E2E diagnostics\n"
    )
    assert separator

    assert "Start-Process python" in journey_step
    assert "& npm.cmd run test:e2e" in journey_step
    assert "finally {" in journey_step
    assert "Stop-Process -Id $backend.Id" in journey_step
    assert "SKILLPROOF_E2E_BACKEND_PID" not in workflow
    assert "- name: Stop guarded acceptance backend" not in workflow


def test_golden_fixture_checkout_is_forced_to_lf() -> None:
    fixture_paths = [
        "tests/fixtures/golden/positive_fastapi/manifest.json",
        "tests/fixtures/golden/positive_fastapi/repo/README.md",
        "tests/fixtures/golden/positive_fastapi/repo/app/main.py",
        "tests/fixtures/golden/positive_fastapi/repo/pyproject.toml",
        "tests/fixtures/golden/positive_fastapi/repo/tests/test_main.py",
    ]
    result = subprocess.run(
        ["git", "check-attr", "text", "eol", "--", *fixture_paths],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    reported = set(result.stdout.splitlines())
    assert len(reported) == len(fixture_paths) * 2
    for path in fixture_paths:
        assert f"{path}: text: set" in reported
        assert f"{path}: eol: lf" in reported


@pytest.mark.asyncio
async def test_golden_transport_drives_the_real_gateway_and_ingestion() -> None:
    gateway = GitHubGateway(
        token="",
        transport=build_golden_github_transport(GOLDEN_MANIFEST),
    )

    async with gateway.open_scan(
        request_limit=SCAN_POLICY_LIMITS["github_requests"],
        concurrency=SCAN_POLICY_LIMITS["concurrency"],
        timeout_seconds=SCAN_POLICY_LIMITS["request_timeout_seconds"],
    ) as client:
        resolved = await client.resolve_repository(
            "skillproof-fixtures", "positive-fastapi"
        )
        await client.reserve_repository_verification()
        tree = await client.get_tree(
            resolved.canonical_owner,
            resolved.canonical_repository,
            resolved.tree_sha,
        )
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner=resolved.canonical_owner,
            repository=resolved.canonical_repository,
            commit_sha=resolved.commit_sha,
            tree=tree,
            limits=SCAN_POLICY_LIMITS,
        )
        await client.verify_repository_identity(
            "skillproof-fixtures",
            "positive-fastapi",
            resolved,
        )

    semantics = [
        (
            item.canonical_skill_id,
            item.rule_id,
            item.file_path,
            item.start_line,
            item.end_line,
        )
        for item in ledger.evidence
    ]
    assert resolved.commit_sha == COMMIT_SHA
    assert ledger.commit_sha == COMMIT_SHA
    assert ledger.coverage_state == "complete"
    assert ledger.coverage_reasons == []
    assert len(ledger.files) == 4
    assert all(item.inspected for item in ledger.files)
    assert semantics == [
        ("fastapi", "fastapi.documentation_reference", "README.md", 1, 1),
        ("fastapi", "fastapi.import", "app/main.py", 1, 1),
        ("fastapi", "fastapi.route_decorator", "app/main.py", 8, 9),
        ("fastapi", "fastapi.manifest_dependency", "pyproject.toml", 5, 5),
        ("pytest", "pytest.manifest_dependency", "pyproject.toml", 10, 10),
        ("pytest", "pytest.test_function", "tests/test_main.py", 7, 9),
        ("python", "python.import", "app/main.py", 1, 1),
    ]
    assert client.requests_made == 8


@pytest.mark.asyncio
async def test_golden_transport_has_no_network_fallback() -> None:
    transport = build_golden_github_transport(GOLDEN_MANIFEST)

    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(
            AssertionError,
            match="rejected an unsupported request",
        ):
            await client.get("https://api.github.com/user")


def test_e2e_launcher_requires_explicit_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST", raising=False)

    with pytest.raises(RuntimeError, match="SKILLPROOF_PLAYWRIGHT_E2E_TEST=1"):
        _isolated_database_url()


def test_e2e_launcher_rejects_non_test_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST", "1")
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://skillproof:skillproof@localhost:5432/skillproof",
    )

    with pytest.raises(RuntimeError, match="ending in '_test'"):
        _isolated_database_url()


def test_windows_ci_configures_e2e_auth_jwt_secret() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    _, start_sep, tail = workflow.partition("  windows-playwright-e2e:\n")
    assert start_sep
    e2e_job, end_sep, _ = tail.partition("  windows-mcp-stdio:\n")
    assert end_sep

    secret_line = next(
        (
            line.strip()
            for line in e2e_job.splitlines()
            if line.strip().startswith("AUTH_JWT_SECRET:")
        ),
        None,
    )
    assert secret_line is not None
    secret = secret_line.split(":", 1)[1].strip().strip("\"'")
    assert len(secret.encode("utf-8")) >= MIN_JWT_SECRET_BYTES


def test_e2e_launcher_auth_secret_requires_explicit_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST", raising=False)

    with pytest.raises(RuntimeError, match="SKILLPROOF_PLAYWRIGHT_E2E_TEST=1"):
        _ensure_test_auth_secret()


def test_e2e_launcher_sets_fallback_auth_secret_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST", "1")
    monkeypatch.setenv("AUTH_JWT_SECRET", "")
    get_settings.cache_clear()
    try:
        secret = _ensure_test_auth_secret()
        assert secret == TEST_ONLY_JWT_SECRET
        assert len(secret.encode("utf-8")) >= MIN_JWT_SECRET_BYTES
        assert get_settings().auth_jwt_secret == TEST_ONLY_JWT_SECRET
    finally:
        get_settings.cache_clear()


def test_e2e_launcher_preserves_valid_configured_auth_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configured = "custom-e2e-jwt-secret-with-at-least-32-bytes"
    monkeypatch.setenv("SKILLPROOF_PLAYWRIGHT_E2E_TEST", "1")
    monkeypatch.setenv("AUTH_JWT_SECRET", configured)
    get_settings.cache_clear()
    try:
        secret = _ensure_test_auth_secret()
        assert secret == configured
        assert get_settings().auth_jwt_secret == configured
    finally:
        get_settings.cache_clear()
