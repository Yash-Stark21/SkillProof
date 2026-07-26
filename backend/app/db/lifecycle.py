"""PostgreSQL adapter for in-process scan lifecycle transitions."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Repository, Scan
from app.db.repositories import SqlAlchemyScanRepository
from app.domain.records import ScanRecord
from app.domain.scan import ScanPhase, ScanStatus

_MAX_POSTGRES_BIGINT = (1 << 63) - 1


class SqlAlchemyScanLifecycleStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def mark_running(self, scan_id: UUID) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                scan = await session.get(Scan, scan_id, with_for_update=True)
                if scan is None or scan.status != ScanStatus.QUEUED.value:
                    return False
                scan.status = ScanStatus.RUNNING.value
                scan.phase = ScanPhase.RESOLVING_REPOSITORY.value
                scan.started_at = datetime.now(UTC)
                return True

    async def get_scan(self, scan_id: UUID) -> ScanRecord | None:
        async with self.session_factory() as session:
            return await SqlAlchemyScanRepository(session).get_scan(scan_id)

    async def record_resolution(
        self,
        scan_id: UUID,
        *,
        commit_sha: str,
        provider_repository_id: int,
        default_branch: str,
    ) -> bool:
        """Bind a scan to stable provider identity before reading repository content.

        Name-based repository rows are deliberately provisional. The provider ID
        advisory lock serializes resolutions for one GitHub repository, while row
        locks protect the scan and the provisional row. A rename/transfer reuses
        the provider-ID row and rebinds only this scan. If the same normalized name
        now resolves to a different provider ID, a distinct stable row is created;
        older scans remain attached to the former provider identity and every
        scan's repository snapshot remains untouched.
        """

        if not 0 < provider_repository_id <= _MAX_POSTGRES_BIGINT:
            raise ValueError("provider_repository_id must be a positive PostgreSQL bigint")

        async with self.session_factory() as session:
            async with session.begin():
                # A row lock cannot protect a provider identity that has not been
                # inserted yet. This transaction-scoped lock closes that race.
                await session.execute(
                    select(func.pg_advisory_xact_lock(provider_repository_id))
                )
                scan = await session.get(Scan, scan_id, with_for_update=True)
                if scan is None or scan.status != ScanStatus.RUNNING.value:
                    return False
                current_repository = await session.get(
                    Repository, scan.repository_id, with_for_update=True
                )
                if current_repository is None:
                    return False
                observed_identity = (
                    current_repository.normalized_owner,
                    current_repository.normalized_name,
                    current_repository.display_owner,
                    current_repository.display_name,
                    current_repository.canonical_url,
                )

                resolved_repository = (
                    await session.execute(
                        select(Repository)
                        .where(
                            Repository.provider == current_repository.provider,
                            Repository.provider_repository_id
                            == provider_repository_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                now = datetime.now(UTC)

                if resolved_repository is None:
                    if current_repository.provider_repository_id is None:
                        resolved_repository = current_repository
                        resolved_repository.provider_repository_id = (
                            provider_repository_id
                        )
                    else:
                        # A legacy/in-flight scan may still point at a stable row
                        # selected by name. Never overwrite that row's provider ID.
                        resolved_repository = Repository(
                            provider=current_repository.provider,
                            provider_repository_id=provider_repository_id,
                            normalized_owner=current_repository.normalized_owner,
                            normalized_name=current_repository.normalized_name,
                            display_owner=current_repository.display_owner,
                            display_name=current_repository.display_name,
                            canonical_url=current_repository.canonical_url,
                            default_branch=default_branch,
                            created_at=now,
                            updated_at=now,
                        )
                        session.add(resolved_repository)
                        await session.flush()

                if resolved_repository is not current_repository:
                    # The immutable per-scan snapshot is intentionally not changed.
                    scan.repository_id = resolved_repository.id
                    await session.flush()
                    if current_repository.provider_repository_id is None:
                        remaining_scan_id = await session.scalar(
                            select(Scan.id)
                            .where(Scan.repository_id == current_repository.id)
                            .limit(1)
                        )
                        if remaining_scan_id is None:
                            await session.delete(current_repository)

                (
                    resolved_repository.normalized_owner,
                    resolved_repository.normalized_name,
                    resolved_repository.display_owner,
                    resolved_repository.display_name,
                    resolved_repository.canonical_url,
                ) = observed_identity
                resolved_repository.default_branch = default_branch
                resolved_repository.updated_at = now
                scan.commit_sha = commit_sha
                scan.phase = ScanPhase.ENUMERATING_TREE.value
                return True

    async def set_phase(self, scan_id: UUID, phase: str) -> bool:
        allowed = {
            ScanPhase.ENUMERATING_TREE.value,
            ScanPhase.FETCHING_FILES.value,
            ScanPhase.DETECTING.value,
            ScanPhase.PERSISTING.value,
        }
        if phase not in allowed:
            raise ValueError("phase is not a running scan phase")
        async with self.session_factory() as session:
            async with session.begin():
                scan = await session.get(Scan, scan_id, with_for_update=True)
                if scan is None or scan.status != ScanStatus.RUNNING.value:
                    return False
                scan.phase = phase
                return True

    async def mark_failed(self, scan_id: UUID, *, code: str, message: str) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                scan = await session.get(Scan, scan_id, with_for_update=True)
                if scan is None or scan.status != ScanStatus.RUNNING.value:
                    return False
                scan.status = ScanStatus.FAILED.value
                scan.phase = ScanPhase.FAILED.value
                scan.coverage_state = None
                scan.coverage_reasons = []
                scan.failure_code = code
                scan.failure_message = message
                scan.completed_at = datetime.now(UTC)
                return True

    async def reconcile_abandoned(self) -> int:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            async with session.begin():
                result = await session.execute(
                    update(Scan)
                    .where(Scan.status.in_([ScanStatus.QUEUED.value, ScanStatus.RUNNING.value]))
                    .values(
                        status=ScanStatus.FAILED.value,
                        phase=ScanPhase.FAILED.value,
                        coverage_state=None,
                        coverage_reasons=[],
                        failure_code="SCAN_INTERRUPTED",
                        failure_message="The scan was interrupted before it completed.",
                        completed_at=now,
                    )
                )
                return int(getattr(result, "rowcount", 0) or 0)
