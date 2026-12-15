"""PostgreSQL-only persistence checks.

These tests are intentionally skipped unless ``TEST_DATABASE_URL`` is supplied.
The session migrates an isolated ``*_test`` database through Alembic. Each test
runs in a transaction that is rolled back, so no application data is retained.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker, create_async_engine

from app.api.errors import ApiError
from app.context.registry import ConfiguredContextSourceRegistry
from app.core.config import get_settings
from app.db.auth import SqlAlchemyAuthStore
from app.db.context_models import (
    ContextImport,
    JobDescription,
    JobSkill,
    ResumeSnippet,
)
from app.db.job_context import SqlAlchemyJobContextStore
from app.db.ledger import InvalidScanTransitionError, SqlAlchemyEvidenceLedgerStore
from app.db.lifecycle import SqlAlchemyScanLifecycleStore
from app.db.models import EvidenceItem, RepoFile, Repository, Scan
from app.db.report_models import (
    ClaimEvidence,
    GeneratedClaim,
    MatchReport,
    SkillMatch,
    SkillMatchEvidence,
)
from app.db.reports import SqlAlchemyReportStore
from app.db.repositories import SqlAlchemyScanRepository
from app.domain.auth import AuthPrincipal
from app.domain.ledger import CompletedScanLedger, EvidenceCandidate, FileInventoryRecord
from app.domain.reports import ReportPreconditionChangedError
from app.services.context_import import ContextImportService
from app.services.context_preview import ResumePreviewStore
from app.services.evidence_ledger import EvidenceLedgerService
from app.services.job_service import JobService
from app.services.report_service import build_report, serialize_report
from app.services.scan_service import ScanService

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.skipif(
        not TEST_DATABASE_URL,
        reason="Set TEST_DATABASE_URL to run PostgreSQL integration tests.",
    ),
]

NOW = datetime(2026, 7, 15, 10, 30, 4, tzinfo=UTC)
COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567"
CONTENT_HASH = "ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c"
BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _async_url(value: str) -> URL:
    url = make_url(value)
    if url.get_backend_name() == "postgresql" and url.drivername != "postgresql+psycopg":
        return url.set(drivername="postgresql+psycopg")
    return url


def _database_identity(url: URL) -> tuple[str, int, str]:
    """Return the server/database identity used by destructive migration guards."""

    host = (url.host or "localhost").casefold()
    if host in {"127.0.0.1", "::1"}:
        host = "localhost"
    return host, url.port or 5432, url.database or ""


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    assert TEST_DATABASE_URL is not None  # guarded by the module skip marker
    url = make_url(TEST_DATABASE_URL)
    if url.get_backend_name() != "postgresql":
        pytest.fail("Integration migrations require PostgreSQL; SQLite is not supported.")
    if not url.database or not url.database.endswith("_test"):
        pytest.fail("PostgreSQL integration tests require a database ending in '_test'.")

    development_url = make_url(get_settings().database_url)
    if _database_identity(url) == _database_identity(development_url):
        pytest.fail("TEST_DATABASE_URL must not target the development database.")

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)
    yield
    command.downgrade(config, "base")


@pytest_asyncio.fixture
async def postgres_connection(
    migrated_database: None,
) -> AsyncIterator[AsyncConnection]:
    assert TEST_DATABASE_URL is not None  # guarded by the module skip marker
    engine = create_async_engine(_async_url(TEST_DATABASE_URL))

    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()
    await engine.dispose()


async def _insert_repository_and_scan(
    connection: AsyncConnection,
) -> tuple[UUID, UUID]:
    repository_id = uuid4()
    scan_id = uuid4()
    await connection.execute(
        Repository.__table__.insert().values(
            id=repository_id,
            provider="github",
            provider_repository_id=123456,
            normalized_owner="octocat",
            normalized_name="example",
            display_owner="OctoCat",
            display_name="Example",
            canonical_url="https://github.com/OctoCat/Example",
            default_branch="main",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    await connection.execute(
        Scan.__table__.insert().values(
            id=scan_id,
            repository_id=repository_id,
            repository_snapshot={
                "provider": "github",
                "identity": "github:octocat/example",
                "owner": "OctoCat",
                "name": "Example",
                "url": "https://github.com/OctoCat/Example",
            },
            status="completed",
            phase="complete",
            commit_sha=COMMIT_SHA,
            detector_version="0.1.0",
            taxonomy_version="0.1.0",
            redaction_version="0.1.0",
            evidence_contract_version="0.1",
            scan_policy_version="0.1",
            scan_policy_snapshot={"file_blobs": 40, "total_file_bytes": 5_242_880},
            scan_policy_observations={"file_blobs": 1, "total_file_bytes": 512},
            coverage_state="complete",
            coverage_reasons=[],
            files_discovered=2,
            files_inspected=1,
            files_skipped_by_policy=1,
            bytes_inspected=512,
            failure_code=None,
            failure_message=None,
            created_at=NOW,
            started_at=NOW,
            completed_at=NOW,
        )
    )
    return repository_id, scan_id


async def _insert_file_and_evidence(
    connection: AsyncConnection, scan_id: UUID
) -> tuple[UUID, UUID]:
    repo_file_id = uuid4()
    evidence_id = uuid4()
    await connection.execute(
        RepoFile.__table__.insert().values(
            id=repo_file_id,
            scan_id=scan_id,
            path="backend/app/main.py",
            git_blob_sha="a" * 40,
            size_bytes=512,
            purpose="source",
            inspected=True,
            skip_reason=None,
            content_hash=CONTENT_HASH,
            created_at=NOW,
        )
    )
    await connection.execute(
        EvidenceItem.__table__.insert().values(
            id=evidence_id,
            scan_id=scan_id,
            repo_file_id=repo_file_id,
            canonical_skill_id="fastapi",
            rule_id="python.fastapi.route_decorator",
            detector_version="0.1.0",
            evidence_kind="route",
            confidence="high",
            start_line=12,
            end_line=14,
            source_content_hash=CONTENT_HASH,
            redacted_excerpt='@app.get("/health")',
            created_at=NOW,
        )
    )
    return repo_file_id, evidence_id


async def _insert_repository_and_running_scan(connection: AsyncConnection) -> UUID:
    repository_id = uuid4()
    scan_id = uuid4()
    await connection.execute(
        Repository.__table__.insert().values(
            id=repository_id,
            provider="github",
            normalized_owner="octocat",
            normalized_name="atomic-ledger",
            display_owner="OctoCat",
            display_name="Atomic-Ledger",
            canonical_url="https://github.com/OctoCat/Atomic-Ledger",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    await connection.execute(
        Scan.__table__.insert().values(
            id=scan_id,
            repository_id=repository_id,
            repository_snapshot={
                "provider": "github",
                "identity": "github:octocat/atomic-ledger",
                "owner": "OctoCat",
                "name": "Atomic-Ledger",
                "url": "https://github.com/OctoCat/Atomic-Ledger",
            },
            status="running",
            phase="detecting",
            commit_sha=COMMIT_SHA,
            detector_version="0.1.0",
            taxonomy_version="0.1.0",
            redaction_version="0.1.0",
            evidence_contract_version="0.1",
            scan_policy_version="0.1",
            scan_policy_snapshot={"file_blobs": 40},
            scan_policy_observations={},
            coverage_reasons=[],
            started_at=NOW,
            created_at=NOW,
        )
    )
    return scan_id


@pytest.mark.asyncio
async def test_evidence_graph_round_trips_with_exact_provenance(
    postgres_connection: AsyncConnection,
) -> None:
    _, scan_id = await _insert_repository_and_scan(postgres_connection)
    _, evidence_id = await _insert_file_and_evidence(postgres_connection, scan_id)

    row = (
        await postgres_connection.execute(
            select(
                EvidenceItem.id,
                EvidenceItem.canonical_skill_id,
                EvidenceItem.source_content_hash,
                RepoFile.path,
                Scan.commit_sha,
                Scan.repository_snapshot,
            )
            .join(RepoFile, EvidenceItem.repo_file_id == RepoFile.id)
            .join(Scan, EvidenceItem.scan_id == Scan.id)
            .where(EvidenceItem.id == evidence_id)
        )
    ).one()

    assert row.id == evidence_id
    assert row.canonical_skill_id == "fastapi"
    assert row.source_content_hash == CONTENT_HASH
    assert row.path == "backend/app/main.py"
    assert row.commit_sha == COMMIT_SHA
    assert row.repository_snapshot["identity"] == "github:octocat/example"

    session_factory = async_sessionmaker(
        bind=postgres_connection,
        expire_on_commit=False,
    )
    async with session_factory() as read_session:
        evidence = await ScanService(
            SqlAlchemyScanRepository(read_session)
        ).get_evidence(scan_id, evidence_id)

    assert evidence.id == evidence_id
    assert evidence.repository == "github:octocat/example"
    assert evidence.commit_sha == COMMIT_SHA
    assert evidence.path == "backend/app/main.py"


@pytest.mark.asyncio
async def test_validated_ledger_completes_atomically(
    postgres_connection: AsyncConnection,
) -> None:
    scan_id = await _insert_repository_and_running_scan(postgres_connection)
    session_factory = async_sessionmaker(
        bind=postgres_connection,
        expire_on_commit=False,
    )
    service = EvidenceLedgerService(SqlAlchemyEvidenceLedgerStore(session_factory))

    await service.complete_scan(
        scan_id,
        CompletedScanLedger(
            commit_sha=COMMIT_SHA,
            coverage_state="complete",
            coverage_reasons=[],
            scan_policy_observations={"file_blobs": 1, "total_file_bytes": 512},
            files=[
                FileInventoryRecord(
                    path="backend/app/main.py",
                    git_blob_sha="a" * 40,
                    size_bytes=512,
                    purpose="source",
                    inspected=True,
                    skip_reason=None,
                    content_hash=CONTENT_HASH,
                )
            ],
            evidence=[
                EvidenceCandidate(
                    file_path="backend/app/main.py",
                    canonical_skill_id="fastapi",
                    rule_id="python.fastapi.route_decorator",
                    detector_version="0.1.0",
                    evidence_kind="route",
                    confidence="high",
                    start_line=12,
                    end_line=14,
                    source_content_hash=CONTENT_HASH,
                    redacted_excerpt='@app.get("/health")',
                )
            ],
        ),
    )

    scan = (
        await postgres_connection.execute(
            select(Scan.status, Scan.commit_sha, Scan.files_inspected).where(Scan.id == scan_id)
        )
    ).one()
    assert scan.status == "completed"
    assert scan.commit_sha == COMMIT_SHA
    assert scan.files_inspected == 1
    assert (
        await postgres_connection.scalar(
            select(EvidenceItem.id).where(EvidenceItem.scan_id == scan_id)
        )
        is not None
    )

    async with session_factory() as read_session:
        page = await ScanService(SqlAlchemyScanRepository(read_session)).list_evidence(
            scan_id,
            limit=50,
            cursor=None,
            canonical_skill_id="fastapi",
            confidence=["high"],
            claim_eligible=True,
        )
    assert page.page.next_cursor is None
    assert len(page.data) == 1
    assert page.data[0].path == "backend/app/main.py"
    assert page.data[0].claim_eligible is True


@pytest.mark.asyncio
async def test_ledger_commit_must_match_the_already_resolved_scan_commit(
    postgres_connection: AsyncConnection,
) -> None:
    scan_id = await _insert_repository_and_running_scan(postgres_connection)
    session_factory = async_sessionmaker(
        bind=postgres_connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    service = EvidenceLedgerService(SqlAlchemyEvidenceLedgerStore(session_factory))

    with pytest.raises(
        InvalidScanTransitionError,
        match="must match the resolved scan commit",
    ):
        await service.complete_scan(
            scan_id,
            CompletedScanLedger(
                commit_sha="f" * 40,
                coverage_state="complete",
                coverage_reasons=[],
                scan_policy_observations={"file_blobs": 1},
                files=[
                    FileInventoryRecord(
                        path="backend/app/main.py",
                        git_blob_sha="a" * 40,
                        size_bytes=512,
                        purpose="source",
                        inspected=True,
                        skip_reason=None,
                        content_hash=CONTENT_HASH,
                    )
                ],
                evidence=[
                    EvidenceCandidate(
                        file_path="backend/app/main.py",
                        canonical_skill_id="fastapi",
                        rule_id="python.fastapi.route_decorator",
                        detector_version="0.1.0",
                        evidence_kind="route",
                        confidence="high",
                        start_line=12,
                        end_line=14,
                        source_content_hash=CONTENT_HASH,
                        redacted_excerpt='@app.get("/health")',
                    )
                ],
            ),
        )

    scan = (
        await postgres_connection.execute(
            select(Scan.status, Scan.commit_sha).where(Scan.id == scan_id)
        )
    ).one()
    assert scan.status == "running"
    assert scan.commit_sha == COMMIT_SHA
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(RepoFile).where(RepoFile.scan_id == scan_id)
        )
        == 0
    )
    assert (
        await postgres_connection.scalar(
            select(func.count())
            .select_from(EvidenceItem)
            .where(EvidenceItem.scan_id == scan_id)
        )
        == 0
    )


@pytest.mark.asyncio
async def test_database_rejects_inconsistent_inspection_state(
    postgres_connection: AsyncConnection,
) -> None:
    _, scan_id = await _insert_repository_and_scan(postgres_connection)

    with pytest.raises(IntegrityError):
        await postgres_connection.execute(
            RepoFile.__table__.insert().values(
                id=uuid4(),
                scan_id=scan_id,
                path="backend/app/broken.py",
                git_blob_sha=None,
                size_bytes=10,
                purpose="source",
                inspected=True,
                skip_reason="fetch_failed",
                content_hash=None,
                created_at=NOW,
            )
        )


@pytest.mark.asyncio
async def test_database_rejects_duplicate_semantic_evidence(
    postgres_connection: AsyncConnection,
) -> None:
    _, scan_id = await _insert_repository_and_scan(postgres_connection)
    repo_file_id, _ = await _insert_file_and_evidence(postgres_connection, scan_id)

    with pytest.raises(IntegrityError):
        await postgres_connection.execute(
            EvidenceItem.__table__.insert().values(
                id=uuid4(),
                scan_id=scan_id,
                repo_file_id=repo_file_id,
                canonical_skill_id="fastapi",
                rule_id="python.fastapi.route_decorator",
                detector_version="0.1.0",
                evidence_kind="route",
                confidence="high",
                start_line=12,
                end_line=14,
                source_content_hash=CONTENT_HASH,
                redacted_excerpt='@app.get("/health")',
                created_at=NOW,
            )
        )


@pytest.mark.asyncio
async def test_database_rejects_completed_scan_without_provenance(
    postgres_connection: AsyncConnection,
) -> None:
    repository_id = uuid4()
    await postgres_connection.execute(
        Repository.__table__.insert().values(
            id=repository_id,
            provider="github",
            provider_repository_id=None,
            normalized_owner="octocat",
            normalized_name="missing-commit",
            display_owner="octocat",
            display_name="missing-commit",
            canonical_url="https://github.com/octocat/missing-commit",
            default_branch=None,
            created_at=NOW,
            updated_at=NOW,
        )
    )

    with pytest.raises(IntegrityError):
        await postgres_connection.execute(
            Scan.__table__.insert().values(
                id=uuid4(),
                repository_id=repository_id,
                repository_snapshot={
                    "provider": "github",
                    "identity": "github:octocat/missing-commit",
                    "owner": "octocat",
                    "name": "missing-commit",
                    "url": "https://github.com/octocat/missing-commit",
                },
                status="completed",
                phase="complete",
                commit_sha=None,
                detector_version="0.1.0",
                taxonomy_version="0.1.0",
                redaction_version="0.1.0",
                evidence_contract_version="0.1",
                scan_policy_version="0.1",
                scan_policy_snapshot={},
                scan_policy_observations={},
                coverage_state="complete",
                coverage_reasons=[],
                files_discovered=0,
                files_inspected=0,
                files_skipped_by_policy=0,
                bytes_inspected=0,
                failure_code=None,
                failure_message=None,
                created_at=NOW,
                started_at=NOW,
                completed_at=NOW,
            )
        )


@pytest.mark.asyncio
async def test_report_graph_persists_atomically_and_rejects_unsupported_claim(
    postgres_connection: AsyncConnection,
) -> None:
    _, scan_id = await _insert_repository_and_scan(postgres_connection)
    _, evidence_id = await _insert_file_and_evidence(postgres_connection, scan_id)
    job_id = uuid4()
    job_skill_id = uuid4()
    await postgres_connection.execute(
        JobDescription.__table__.insert().values(
            id=job_id,
            title="Backend Engineer",
            company="Example",
            text=(
                "FastAPI is required for this backend engineering role, "
                "including evidence-backed route implementation experience."
            ),
            parser_version="0.1.0",
            taxonomy_version="0.1.0",
            revision=1,
            confirmed_revision=1,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    await postgres_connection.execute(
        JobSkill.__table__.insert().values(
            id=job_skill_id,
            job_description_id=job_id,
            revision=1,
            canonical_skill_id="fastapi",
            display_name="FastAPI",
            requirement="required",
            source_sentence="FastAPI is required.",
            origin="user",
            created_at=NOW,
        )
    )
    session_factory = async_sessionmaker(
        bind=postgres_connection,
        expire_on_commit=False,
    )
    async with session_factory() as report_session:
        store = SqlAlchemyReportStore(report_session)
        valid = build_report(
            await store.load_inputs(
                scan_id=scan_id,
                job_description_id=job_id,
            )
        )
        await store.save_report(valid)
        response = serialize_report(valid)
        unsupported = replace(
            valid,
            id=uuid4(),
            generated_claims=(
                replace(
                    valid.generated_claims[0],
                    id=uuid4(),
                    evidence_ids=(),
                ),
            ),
        )
        with pytest.raises(ReportPreconditionChangedError):
            await store.save_report(unsupported)

    assert response.job_fit.score == 100.0
    assert response.generated_claims[0].evidence_ids == [evidence_id]
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(MatchReport)
        )
        == 1
    )
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(SkillMatchEvidence)
        )
        == 1
    )
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(ClaimEvidence)
        )
        == 1
    )

    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(MatchReport)
        )
        == 1
    )
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(GeneratedClaim)
        )
        == 1
    )
    assert (
        await postgres_connection.scalar(
            select(func.count()).select_from(SkillMatch)
        )
        == 1
    )


@pytest.mark.asyncio
async def test_resume_import_persists_only_selected_snippets_and_provenance(
    postgres_connection: AsyncConnection,
) -> None:
    source_id = "approved-local-resumes"
    resource_uri = "resume://approved/candidate-42"
    selected_snippet = "Built deterministic FastAPI evidence ingestion."
    unselected_text = "PRIVATE FULL RESUME DETAILS MUST NEVER BE PERSISTED."
    full_preview_text = f"{selected_snippet}\n{unselected_text}"
    selected_hash = hashlib.sha256(selected_snippet.encode("utf-8")).hexdigest()
    full_preview_hash = hashlib.sha256(full_preview_text.encode("utf-8")).hexdigest()
    retrieval_time = datetime(2026, 7, 26, 9, 0, tzinfo=UTC)
    preview_clock = [retrieval_time]

    session_factory = async_sessionmaker(
        bind=postgres_connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with session_factory() as context_session:
        user = await SqlAlchemyAuthStore(context_session).create_user(
            email="resume-test@example.com",
            password_hash="argon2-placeholder-hash",
            display_name="Resume Tester",
        )
        principal = AuthPrincipal(
            user_id=user.id,
            email=user.email,
            role="user",
            session_id=uuid4(),
            family_id=uuid4(),
        )
        store = SqlAlchemyJobContextStore(context_session)
        previews = ResumePreviewStore(clock=lambda: preview_clock[0])
        service = ContextImportService(
            enabled=True,
            registry=ConfiguredContextSourceRegistry({}),
            previews=previews,
            job_service=JobService(store),
            store=store,
            redact=lambda text: text,
        )
        rejected_preview = await previews.create(
            source_id=source_id,
            resource_uri=resource_uri,
            sanitized_text=full_preview_text,
            owner_user_id=user.id,
        )
        with pytest.raises(ApiError, match="complete resume"):
            await service.save_resume_snippets(
                preview_id=rejected_preview.id,
                selections=[(1, 1), (2, 2)],
                principal=principal,
            )

        accepted_preview = await previews.create(
            source_id=source_id,
            resource_uri=resource_uri,
            sanitized_text=full_preview_text,
            owner_user_id=user.id,
        )
        preview_clock[0] += timedelta(minutes=10)
        records = await service.save_resume_snippets(
            preview_id=accepted_preview.id,
            selections=[(1, 1)],
            principal=principal,
        )

    context_row = (
        await postgres_connection.execute(
            select(
                ContextImport.id,
                ContextImport.kind,
                ContextImport.source_id,
                ContextImport.resource_uri,
                ContextImport.retrieved_at,
                ContextImport.content_hash,
                ContextImport.character_count,
                ContextImport.job_description_id,
            )
        )
    ).one()
    snippet_rows = (
        await postgres_connection.execute(
            select(
                ResumeSnippet.context_import_id,
                ResumeSnippet.text,
                ResumeSnippet.content_hash,
            )
        )
    ).all()

    assert len(records) == 1
    assert context_row.kind == "resume"
    assert context_row.source_id == source_id
    assert context_row.resource_uri == resource_uri
    assert context_row.retrieved_at == accepted_preview.created_at
    assert context_row.retrieved_at == retrieval_time
    assert context_row.retrieved_at != preview_clock[0]
    assert context_row.content_hash is None
    assert context_row.character_count is None
    assert context_row.job_description_id is None
    assert [
        (row.context_import_id, row.text, row.content_hash)
        for row in snippet_rows
    ] == [(context_row.id, selected_snippet, selected_hash)]
    assert full_preview_text not in {row.text for row in snippet_rows}
    assert unselected_text not in "\n".join(row.text for row in snippet_rows)
    assert full_preview_hash not in {row.content_hash for row in snippet_rows}


async def _create_scan_attempt(
    connection: AsyncConnection,
    repository_url: str,
) -> UUID:
    session_factory = async_sessionmaker(
        bind=connection,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        response = await ScanService(
            SqlAlchemyScanRepository(session)
        ).create_scan(repository_url)
    return response.id


async def _resolve_scan_attempt(
    connection: AsyncConnection,
    scan_id: UUID,
    *,
    provider_repository_id: int,
    default_branch: str = "main",
) -> None:
    session_factory = async_sessionmaker(
        bind=connection,
        expire_on_commit=False,
    )
    lifecycle = SqlAlchemyScanLifecycleStore(session_factory)
    assert await lifecycle.mark_running(scan_id) is True
    assert (
        await lifecycle.record_resolution(
            scan_id,
            commit_sha=COMMIT_SHA,
            provider_repository_id=provider_repository_id,
            default_branch=default_branch,
        )
        is True
    )


@pytest.mark.asyncio
async def test_repository_rename_rebinds_to_provider_identity_without_mutating_snapshots(
    postgres_connection: AsyncConnection,
) -> None:
    provider_repository_id = 900_001
    old_scan_id = await _create_scan_attempt(
        postgres_connection,
        "https://github.com/OldOwner/OldName",
    )
    await _resolve_scan_attempt(
        postgres_connection,
        old_scan_id,
        provider_repository_id=provider_repository_id,
        default_branch="master",
    )
    new_scan_id = await _create_scan_attempt(
        postgres_connection,
        "https://github.com/NewOwner/NewName",
    )
    await _resolve_scan_attempt(
        postgres_connection,
        new_scan_id,
        provider_repository_id=provider_repository_id,
    )

    scans = (
        await postgres_connection.execute(
            select(
                Scan.id,
                Scan.repository_id,
                Scan.repository_snapshot,
            ).where(Scan.id.in_([old_scan_id, new_scan_id]))
        )
    ).all()
    scans_by_id = {scan.id: scan for scan in scans}
    assert scans_by_id[old_scan_id].repository_id == scans_by_id[new_scan_id].repository_id
    assert (
        scans_by_id[old_scan_id].repository_snapshot["identity"]
        == "github:oldowner/oldname"
    )
    assert (
        scans_by_id[new_scan_id].repository_snapshot["identity"]
        == "github:newowner/newname"
    )

    repositories = (
        await postgres_connection.execute(
            select(
                Repository.normalized_owner,
                Repository.normalized_name,
                Repository.canonical_url,
                Repository.default_branch,
            ).where(Repository.provider_repository_id == provider_repository_id)
        )
    ).all()
    assert len(repositories) == 1
    assert repositories[0].normalized_owner == "newowner"
    assert repositories[0].normalized_name == "newname"
    assert repositories[0].canonical_url == "https://github.com/NewOwner/NewName"
    assert repositories[0].default_branch == "main"
    assert (
        await postgres_connection.scalar(
            select(func.count())
            .select_from(Repository)
            .where(Repository.provider_repository_id.is_(None))
        )
        == 0
    )


@pytest.mark.asyncio
async def test_same_name_resolving_to_different_provider_ids_never_conflates_scans(
    postgres_connection: AsyncConnection,
) -> None:
    repository_url = "https://github.com/OctoCat/Reused-Name"
    first_scan_id = await _create_scan_attempt(postgres_connection, repository_url)
    await _resolve_scan_attempt(
        postgres_connection,
        first_scan_id,
        provider_repository_id=910_001,
    )
    second_scan_id = await _create_scan_attempt(postgres_connection, repository_url)

    pre_resolution_rows = (
        await postgres_connection.execute(
            select(
                Scan.id,
                Scan.repository_id,
                Repository.provider_repository_id,
            )
            .join(Repository, Repository.id == Scan.repository_id)
            .where(Scan.id.in_([first_scan_id, second_scan_id]))
        )
    ).all()
    pre_resolution_by_scan = {row.id: row for row in pre_resolution_rows}
    assert (
        pre_resolution_by_scan[first_scan_id].repository_id
        != pre_resolution_by_scan[second_scan_id].repository_id
    )
    assert pre_resolution_by_scan[first_scan_id].provider_repository_id == 910_001
    assert pre_resolution_by_scan[second_scan_id].provider_repository_id is None

    await _resolve_scan_attempt(
        postgres_connection,
        second_scan_id,
        provider_repository_id=910_002,
    )

    rows = (
        await postgres_connection.execute(
            select(
                Scan.id,
                Scan.repository_id,
                Scan.repository_snapshot,
                Repository.provider_repository_id,
                Repository.normalized_owner,
                Repository.normalized_name,
            )
            .join(Repository, Repository.id == Scan.repository_id)
            .where(Scan.id.in_([first_scan_id, second_scan_id]))
        )
    ).all()
    rows_by_scan = {row.id: row for row in rows}
    assert rows_by_scan[first_scan_id].provider_repository_id == 910_001
    assert rows_by_scan[second_scan_id].provider_repository_id == 910_002
    assert (
        rows_by_scan[first_scan_id].repository_id
        != rows_by_scan[second_scan_id].repository_id
    )
    assert {
        (row.normalized_owner, row.normalized_name)
        for row in rows
    } == {("octocat", "reused-name")}
    assert {
        row.repository_snapshot["identity"] for row in rows
    } == {"github:octocat/reused-name"}


@pytest.mark.asyncio
async def test_inflight_name_reuse_rebinds_only_the_scan_with_the_new_provider_id(
    postgres_connection: AsyncConnection,
) -> None:
    repository_url = "https://github.com/OctoCat/InFlight-Reuse"
    first_scan_id = await _create_scan_attempt(postgres_connection, repository_url)
    second_scan_id = await _create_scan_attempt(postgres_connection, repository_url)

    repository_ids_before_resolution = (
        await postgres_connection.execute(
            select(Scan.repository_id).where(
                Scan.id.in_([first_scan_id, second_scan_id])
            )
        )
    ).scalars().all()
    assert len(set(repository_ids_before_resolution)) == 1

    await _resolve_scan_attempt(
        postgres_connection,
        first_scan_id,
        provider_repository_id=920_001,
    )
    await _resolve_scan_attempt(
        postgres_connection,
        second_scan_id,
        provider_repository_id=920_002,
    )

    bindings = (
        await postgres_connection.execute(
            select(
                Scan.id,
                Scan.repository_id,
                Repository.provider_repository_id,
            )
            .join(Repository, Repository.id == Scan.repository_id)
            .where(Scan.id.in_([first_scan_id, second_scan_id]))
        )
    ).all()
    bindings_by_scan = {row.id: row for row in bindings}
    assert bindings_by_scan[first_scan_id].provider_repository_id == 920_001
    assert bindings_by_scan[second_scan_id].provider_repository_id == 920_002
    assert (
        bindings_by_scan[first_scan_id].repository_id
        != bindings_by_scan[second_scan_id].repository_id
    )
