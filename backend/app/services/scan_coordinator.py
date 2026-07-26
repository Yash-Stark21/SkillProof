"""In-process orchestration for one bounded, commit-pinned repository scan."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Protocol
from uuid import UUID

from fastapi import BackgroundTasks

from app.domain.ledger import CompletedScanLedger
from app.domain.ports import ScanLifecycleStore
from app.domain.records import ScanRecord
from app.domain.scan import ScanPhase
from app.integrations.github import GitHubGateway, GitHubGatewayError
from app.services.repository_ingestion import (
    RepositoryIngestionError,
    RepositoryIngestionService,
)

logger = logging.getLogger(__name__)


class ScanTaskStore(Protocol):
    async def mark_running(self, scan_id: UUID) -> bool: ...

    async def get_scan(self, scan_id: UUID) -> ScanRecord | None: ...

    async def record_resolution(
        self,
        scan_id: UUID,
        *,
        commit_sha: str,
        provider_repository_id: int,
        default_branch: str,
    ) -> bool: ...

    async def set_phase(self, scan_id: UUID, phase: str) -> bool: ...

    async def mark_failed(self, scan_id: UUID, *, code: str, message: str) -> bool: ...


class CompletedLedgerWriter(Protocol):
    async def complete_scan(self, scan_id: UUID, ledger: CompletedScanLedger) -> None: ...


class ScanCoordinator:
    """Schedule scan work only after the queued row has committed."""

    def __init__(
        self,
        lifecycle: ScanTaskStore,
        *,
        ledger: CompletedLedgerWriter,
        github: GitHubGateway,
        ingestion: RepositoryIngestionService | None = None,
    ) -> None:
        self.lifecycle = lifecycle
        self.ledger = ledger
        self.github = github
        self.ingestion = ingestion or RepositoryIngestionService()

    def schedule(self, background_tasks: BackgroundTasks, scan_id: UUID) -> None:
        background_tasks.add_task(self.run, scan_id)

    async def run(self, scan_id: UUID) -> None:
        if not await self.lifecycle.mark_running(scan_id):
            return
        try:
            scan = await self.lifecycle.get_scan(scan_id)
            if scan is None:
                raise RepositoryIngestionError(
                    "SCAN_INTERNAL_ERROR", "The scan could not be loaded."
                )
            snapshot = scan.repository_snapshot
            owner = snapshot.get("owner")
            repository = snapshot.get("name")
            if not isinstance(owner, str) or not isinstance(repository, str):
                raise RepositoryIngestionError(
                    "SCAN_INTERNAL_ERROR", "The stored repository identity is invalid."
                )
            limits = dict(scan.scan_policy_snapshot)
            request_limit = _positive_int_limit(limits, "github_requests")
            concurrency = _positive_int_limit(limits, "concurrency")
            timeout_seconds = _positive_number_limit(limits, "request_timeout_seconds")

            async with self.github.open_scan(
                request_limit=request_limit,
                concurrency=concurrency,
                timeout_seconds=timeout_seconds,
            ) as client:
                resolved = await client.resolve_repository(owner, repository)
                await client.reserve_repository_verification()
                if not await self.lifecycle.record_resolution(
                    scan_id,
                    commit_sha=resolved.commit_sha,
                    provider_repository_id=resolved.provider_repository_id,
                    default_branch=resolved.default_branch,
                ):
                    return
                tree = await client.get_tree(
                    resolved.canonical_owner,
                    resolved.canonical_repository,
                    resolved.tree_sha,
                )
                if not await self.lifecycle.set_phase(
                    scan_id, ScanPhase.FETCHING_FILES.value
                ):
                    return
                completed = await self.ingestion.build_ledger(
                    client=client,
                    owner=resolved.canonical_owner,
                    repository=resolved.canonical_repository,
                    commit_sha=resolved.commit_sha,
                    tree=tree,
                    limits=limits,
                )
                await client.verify_repository_identity(owner, repository, resolved)
                observations = dict(completed.scan_policy_observations)
                observations["github_requests"] = client.requests_made
                completed = replace(
                    completed,
                    scan_policy_observations=observations,
                )

            if not await self.lifecycle.set_phase(scan_id, ScanPhase.DETECTING.value):
                return
            if not await self.lifecycle.set_phase(scan_id, ScanPhase.PERSISTING.value):
                return
            await self.ledger.complete_scan(scan_id, completed)
        except (GitHubGatewayError, RepositoryIngestionError) as error:
            await self.lifecycle.mark_failed(
                scan_id,
                code=error.code,
                message=error.safe_message,
            )
        except Exception:
            logger.error(
                "repository_scan_failed scan_id=%s code=SCAN_INTERNAL_ERROR", scan_id
            )
            await self.lifecycle.mark_failed(
                scan_id,
                code="SCAN_INTERNAL_ERROR",
                message="The repository scan could not be completed.",
            )


def _positive_int_limit(limits: dict[str, int | float], name: str) -> int:
    value = limits.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise RepositoryIngestionError(
            "SCAN_INTERNAL_ERROR", "The stored scan policy is invalid."
        )
    return value


def _positive_number_limit(limits: dict[str, int | float], name: str) -> float:
    value = limits.get(name)
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or value <= 0
    ):
        raise RepositoryIngestionError(
            "SCAN_INTERNAL_ERROR", "The stored scan policy is invalid."
        )
    return float(value)


async def reconcile_abandoned_scans(
    lifecycle: ScanLifecycleStore,
) -> int:
    """Mark work owned by a previous single-process runtime as interrupted."""

    return await lifecycle.reconcile_abandoned()
