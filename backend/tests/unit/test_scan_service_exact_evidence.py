"""Exact evidence lookup semantics at the application-service boundary."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

import pytest

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.ports import ScanStore
from app.domain.records import ScanRecord, StoredEvidenceRecord
from app.services.scan_service import ScanService

NOW = datetime(2026, 7, 15, 10, 30, 4, tzinfo=UTC)
SCAN_ID = UUID("9ec0aa44-ebac-471e-bbeb-82f34ef0fecd")
EVIDENCE_ID = UUID("4a47e339-b59b-4b4d-ad58-bfc56b4d47d2")
CONTENT_HASH = "e" * 64


def _scan(*, status: str = "completed") -> ScanRecord:
    completed = status == "completed"
    return ScanRecord(
        id=SCAN_ID,
        repository_snapshot={
            "provider": "github",
            "identity": "github:octocat/example",
            "owner": "octocat",
            "name": "example",
            "url": "https://github.com/octocat/example",
        },
        status=status,
        phase="complete" if completed else "queued",
        commit_sha="a" * 40 if completed else None,
        detector_version="0.1.0",
        taxonomy_version="0.1.0",
        redaction_version="0.1.0",
        evidence_contract_version="0.1",
        scan_policy_version="0.1",
        scan_policy_snapshot={},
        scan_policy_observations={},
        coverage_state="complete" if completed else None,
        coverage_reasons=[],
        files_discovered=1 if completed else 0,
        files_inspected=1 if completed else 0,
        files_skipped_by_policy=0,
        bytes_inspected=128 if completed else 0,
        failure_code=None,
        failure_message=None,
        created_at=NOW,
        started_at=NOW if completed else None,
        completed_at=NOW if completed else None,
    )


def _evidence() -> StoredEvidenceRecord:
    return StoredEvidenceRecord(
        id=EVIDENCE_ID,
        canonical_skill_id="fastapi",
        rule_id="python.fastapi.route_decorator",
        detector_version="0.1.0",
        path="backend/app/main.py",
        source_content_hash=CONTENT_HASH,
        start_line=12,
        end_line=14,
        redacted_excerpt='@app.get("/health")',
        evidence_kind="route",
        confidence="high",
        created_at=NOW,
    )


class ExactEvidenceStore:
    def __init__(
        self,
        *,
        scan: ScanRecord | None,
        evidence: StoredEvidenceRecord | None,
    ) -> None:
        self.scan = scan
        self.evidence = evidence
        self.evidence_calls: list[tuple[UUID, UUID]] = []

    async def get_scan(self, scan_id: UUID) -> ScanRecord | None:
        assert scan_id == SCAN_ID
        return self.scan

    async def get_evidence(
        self, *, scan_id: UUID, evidence_id: UUID
    ) -> StoredEvidenceRecord | None:
        self.evidence_calls.append((scan_id, evidence_id))
        return self.evidence


@pytest.mark.asyncio
async def test_exact_evidence_is_serialized_from_the_completed_scan() -> None:
    store = ExactEvidenceStore(scan=_scan(), evidence=_evidence())
    service = ScanService(cast(ScanStore, store))

    result = await service.get_evidence(SCAN_ID, EVIDENCE_ID)

    assert result.id == EVIDENCE_ID
    assert result.repository == "github:octocat/example"
    assert result.commit_sha == "a" * 40
    assert result.claim_eligible is True
    assert store.evidence_calls == [(SCAN_ID, EVIDENCE_ID)]


@pytest.mark.asyncio
async def test_exact_evidence_is_not_read_before_scan_completion() -> None:
    store = ExactEvidenceStore(scan=_scan(status="queued"), evidence=_evidence())
    service = ScanService(cast(ScanStore, store))

    with pytest.raises(ApiError) as raised:
        await service.get_evidence(SCAN_ID, EVIDENCE_ID)

    assert raised.value.code == "SCAN_NOT_COMPLETE"
    assert raised.value.headers == {"Retry-After": "2"}
    assert store.evidence_calls == []


@pytest.mark.asyncio
async def test_exact_evidence_must_belong_to_the_requested_scan() -> None:
    store = ExactEvidenceStore(scan=_scan(), evidence=None)
    service = ScanService(cast(ScanStore, store))

    with pytest.raises(ApiError) as raised:
        await service.get_evidence(SCAN_ID, uuid4())

    assert raised.value.status_code == 404
    assert raised.value.code == "RESOURCE_NOT_FOUND"


@pytest.mark.asyncio
async def test_owned_scan_hides_status_and_evidence_from_non_owners() -> None:
    owner_id = uuid4()
    owner = AuthPrincipal(
        user_id=owner_id,
        email="alice@example.com",
        role="user",
        session_id=uuid4(),
        family_id=uuid4(),
    )
    other = AuthPrincipal(
        user_id=uuid4(),
        email="bob@example.com",
        role="user",
        session_id=uuid4(),
        family_id=uuid4(),
    )
    admin = AuthPrincipal(
        user_id=uuid4(),
        email="admin@example.com",
        role="admin",
        session_id=uuid4(),
        family_id=uuid4(),
    )

    queued_owned = replace(_scan(status="queued"), owner_user_id=owner_id)
    service = ScanService(cast(ScanStore, ExactEvidenceStore(scan=queued_owned, evidence=None)))

    for caller in (None, other):
        with pytest.raises(ApiError) as denied:
            await service.get_evidence(SCAN_ID, EVIDENCE_ID, principal=caller)
        assert denied.value.status_code == 404
        assert denied.value.code == "RESOURCE_NOT_FOUND"

    completed_owned = replace(_scan(status="completed"), owner_user_id=owner_id)
    completed_service = ScanService(
        cast(ScanStore, ExactEvidenceStore(scan=completed_owned, evidence=_evidence()))
    )
    owner_evidence = await completed_service.get_evidence(
        SCAN_ID, EVIDENCE_ID, principal=owner
    )
    assert owner_evidence.id == EVIDENCE_ID
    admin_evidence = await completed_service.get_evidence(
        SCAN_ID, EVIDENCE_ID, principal=admin
    )
    assert admin_evidence.id == EVIDENCE_ID
