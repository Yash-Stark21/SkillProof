"""End-to-end orchestration against mocked GitHub HTTP and in-memory ports."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest

from app.domain.ledger import CompletedScanLedger
from app.domain.policy import SCAN_POLICY_LIMITS
from app.domain.records import ScanRecord
from app.integrations.github import GitHubGateway
from app.services.scan_coordinator import ScanCoordinator

COMMIT_SHA = "1" * 40
BLOB_SHA = "2" * 40
TREE_SHA = "3" * 40


def _metadata(*, private: bool = False) -> dict[str, object]:
    return {
        "id": 42,
        "name": "example",
        "full_name": "octocat/example",
        "owner": {"login": "octocat"},
        "default_branch": "main",
        "private": private,
    }


class FakeLifecycle:
    def __init__(self, scan: ScanRecord) -> None:
        self.scan = scan
        self.running = False
        self.resolved_commit: str | None = None
        self.phases: list[str] = []
        self.failures: list[tuple[str, str]] = []

    async def mark_running(self, scan_id: UUID) -> bool:
        assert scan_id == self.scan.id
        self.running = True
        return True

    async def get_scan(self, scan_id: UUID) -> ScanRecord | None:
        assert self.running
        return self.scan

    async def record_resolution(
        self,
        scan_id: UUID,
        *,
        commit_sha: str,
        provider_repository_id: int,
        default_branch: str,
    ) -> bool:
        assert scan_id == self.scan.id
        assert provider_repository_id == 42
        assert default_branch == "main"
        self.resolved_commit = commit_sha
        self.phases.append("enumerating_tree")
        return True

    async def set_phase(self, scan_id: UUID, phase: str) -> bool:
        assert scan_id == self.scan.id
        self.phases.append(phase)
        return True

    async def mark_failed(self, scan_id: UUID, *, code: str, message: str) -> bool:
        self.failures.append((code, message))
        return True


class FakeLedger:
    def __init__(self) -> None:
        self.completed: list[tuple[UUID, CompletedScanLedger]] = []

    async def complete_scan(self, scan_id: UUID, ledger: CompletedScanLedger) -> None:
        self.completed.append((scan_id, ledger))


def _scan() -> ScanRecord:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    return ScanRecord(
        id=uuid4(),
        repository_snapshot={
            "provider": "github",
            "identity": "github:octocat/example",
            "owner": "octocat",
            "name": "example",
            "url": "https://github.com/octocat/example",
        },
        status="running",
        phase="resolving_repository",
        commit_sha=None,
        detector_version="0.1.0",
        taxonomy_version="0.1.0",
        redaction_version="0.1.0",
        evidence_contract_version="0.1",
        scan_policy_version="0.1",
        scan_policy_snapshot=dict(SCAN_POLICY_LIMITS),
        scan_policy_observations={},
        coverage_state=None,
        coverage_reasons=[],
        files_discovered=0,
        files_inspected=0,
        files_skipped_by_policy=0,
        bytes_inspected=0,
        failure_code=None,
        failure_message=None,
        created_at=now,
        started_at=now,
        completed_at=None,
    )


@pytest.mark.asyncio
async def test_coordinator_persists_commit_before_tree_and_completes_ledger() -> None:
    content = b"from fastapi import FastAPI\n"
    lifecycle = FakeLifecycle(_scan())
    ledger = FakeLedger()
    metadata_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls
        if request.url.path == "/repos/octocat/example":
            metadata_calls += 1
            return httpx.Response(200, json=_metadata())
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(
                200,
                json={"sha": COMMIT_SHA, "commit": {"tree": {"sha": TREE_SHA}}},
            )
        if "/git/trees/" in request.url.path:
            assert lifecycle.resolved_commit == COMMIT_SHA
            assert request.url.path.endswith(TREE_SHA)
            return httpx.Response(
                200,
                json={
                    "sha": TREE_SHA,
                    "truncated": False,
                    "tree": [
                        {
                            "path": "app/main.py",
                            "type": "blob",
                            "mode": "100644",
                            "sha": BLOB_SHA,
                            "size": len(content),
                        }
                    ],
                },
            )
        if "/git/blobs/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "sha": BLOB_SHA,
                    "encoding": "base64",
                    "size": len(content),
                    "content": base64.b64encode(content).decode(),
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    coordinator = ScanCoordinator(
        lifecycle,
        ledger=ledger,
        github=GitHubGateway(token="", transport=httpx.MockTransport(handler)),
    )
    await coordinator.run(lifecycle.scan.id)

    assert lifecycle.failures == []
    assert lifecycle.phases == [
        "enumerating_tree",
        "fetching_files",
        "detecting",
        "persisting",
    ]
    assert len(ledger.completed) == 1
    assert ledger.completed[0][1].commit_sha == COMMIT_SHA
    assert ledger.completed[0][1].coverage_state == "complete"
    assert ledger.completed[0][1].scan_policy_observations["github_requests"] == 5
    assert metadata_calls == 2


@pytest.mark.asyncio
async def test_coordinator_rejects_public_to_private_transition_after_blob_fetch() -> None:
    content = b"from fastapi import FastAPI\n"
    lifecycle = FakeLifecycle(_scan())
    ledger = FakeLedger()
    metadata_calls = 0
    blob_fetched = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal blob_fetched, metadata_calls
        if request.url.path == "/repos/octocat/example":
            metadata_calls += 1
            return httpx.Response(200, json=_metadata(private=metadata_calls == 2))
        if request.url.path == "/repos/octocat/example/commits/main":
            return httpx.Response(
                200,
                json={"sha": COMMIT_SHA, "commit": {"tree": {"sha": TREE_SHA}}},
            )
        if request.url.path.endswith(f"/git/trees/{TREE_SHA}"):
            return httpx.Response(
                200,
                json={
                    "sha": TREE_SHA,
                    "truncated": False,
                    "tree": [
                        {
                            "path": "app/main.py",
                            "type": "blob",
                            "mode": "100644",
                            "sha": BLOB_SHA,
                            "size": len(content),
                        }
                    ],
                },
            )
        if request.url.path.endswith(f"/git/blobs/{BLOB_SHA}"):
            blob_fetched = True
            return httpx.Response(
                200,
                json={
                    "sha": BLOB_SHA,
                    "encoding": "base64",
                    "size": len(content),
                    "content": base64.b64encode(content).decode(),
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    coordinator = ScanCoordinator(
        lifecycle,
        ledger=ledger,
        github=GitHubGateway(token="", transport=httpx.MockTransport(handler)),
    )
    await coordinator.run(lifecycle.scan.id)

    assert blob_fetched is True
    assert metadata_calls == 2
    assert ledger.completed == []
    assert lifecycle.failures == [
        ("REPOSITORY_NOT_PUBLIC", "Only public GitHub repositories are supported.")
    ]
    assert lifecycle.phases == ["enumerating_tree", "fetching_files"]


@pytest.mark.asyncio
async def test_coordinator_records_safe_github_failure() -> None:
    lifecycle = FakeLifecycle(_scan())
    ledger = FakeLedger()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="private upstream details")

    coordinator = ScanCoordinator(
        lifecycle,
        ledger=ledger,
        github=GitHubGateway(token="", transport=httpx.MockTransport(handler)),
    )
    await coordinator.run(lifecycle.scan.id)

    assert ledger.completed == []
    assert lifecycle.failures == [
        ("REPOSITORY_NOT_FOUND", "The public repository could not be found.")
    ]
