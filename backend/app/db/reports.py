"""SQLAlchemy persistence for immutable deterministic reports."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.context_models import JobDescription, JobSkill
from app.db.models import EvidenceItem, Scan
from app.db.report_models import (
    ClaimEvidence,
    GeneratedClaim,
    MatchReport,
    SkillMatch,
    SkillMatchEvidence,
)
from app.domain.reports import (
    GeneratedClaimRecord,
    PortfolioComponent,
    ReportEvidenceInput,
    ReportInputs,
    ReportJobInput,
    ReportJobSkillInput,
    ReportPreconditionChangedError,
    ReportRecord,
    ReportScanInput,
    SkillMatchRecord,
)


class SqlAlchemyReportStore:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def load_inputs(
        self, *, scan_id: UUID, job_description_id: UUID
    ) -> ReportInputs:
        scan = await self.session.get(Scan, scan_id)
        job = await self.session.get(JobDescription, job_description_id)
        if scan is None or job is None:
            return ReportInputs(
                scan=_scan_input(scan),
                job=None if job is None else await self._job_input(job),
                evidence=(),
            )
        evidence_rows = (
            await self.session.scalars(
                select(EvidenceItem)
                .where(EvidenceItem.scan_id == scan.id)
                .order_by(
                    EvidenceItem.canonical_skill_id,
                    EvidenceItem.evidence_kind,
                    EvidenceItem.id,
                )
            )
        ).all()
        return ReportInputs(
            scan=_scan_input(scan),
            job=await self._job_input(job),
            evidence=tuple(
                ReportEvidenceInput(
                    id=item.id,
                    canonical_skill_id=item.canonical_skill_id,
                    evidence_kind=item.evidence_kind,
                    confidence=item.confidence,
                )
                for item in evidence_rows
            ),
        )

    async def save_report(
        self, report: ReportRecord, *, actor_is_admin: bool = False
    ) -> None:
        if any(
            match.awarded != bool(match.evidence_ids)
            for match in report.skill_matches
        ):
            raise ReportPreconditionChangedError
        if any(
            not claim.evidence_ids
            or claim.scan_id != report.scan_id
            or claim.validity_state != "active"
            for claim in report.generated_claims
        ):
            raise ReportPreconditionChangedError
        if any(
            component.value > 0 and not component.evidence_ids
            for component in report.portfolio_quality_components
        ):
            raise ReportPreconditionChangedError
        linked_evidence_ids = {
            evidence_id
            for match in report.skill_matches
            for evidence_id in match.evidence_ids
        } | {
            evidence_id
            for claim in report.generated_claims
            for evidence_id in claim.evidence_ids
        } | {
            evidence_id
            for component in report.portfolio_quality_components
            for evidence_id in component.evidence_ids
        }
        try:
            scan = await self.session.get(Scan, report.scan_id, with_for_update=True)
            job = await self.session.get(
                JobDescription,
                report.job_description_id,
                with_for_update=True,
            )
            if (
                scan is None
                or scan.status != "completed"
                or scan.commit_sha != report.commit_sha
                or scan.coverage_state != report.coverage_state
                or scan.taxonomy_version != report.taxonomy_version
                or job is None
                or job.revision != report.job_description_revision
                or job.confirmed_revision != report.job_description_revision
                or job.taxonomy_version != report.taxonomy_version
                or (
                    not actor_is_admin
                    and report.owner_user_id is not None
                    and (
                        job.owner_user_id != report.owner_user_id
                        or (
                            scan.owner_user_id is not None
                            and scan.owner_user_id != report.owner_user_id
                        )
                    )
                )
            ):
                raise ReportPreconditionChangedError

            job_skills = (
                await self.session.scalars(
                    select(JobSkill).where(
                        JobSkill.job_description_id == report.job_description_id,
                        JobSkill.revision == report.job_description_revision,
                    )
                )
            ).all()
            job_skills_by_id = {item.id: item for item in job_skills}
            if (
                len(report.skill_matches) != len(job_skills_by_id)
                or {item.job_skill_id for item in report.skill_matches}
                != set(job_skills_by_id)
                or any(
                    job_skills_by_id[item.job_skill_id].canonical_skill_id
                    != item.canonical_skill_id
                    or job_skills_by_id[item.job_skill_id].requirement
                    != item.requirement
                    for item in report.skill_matches
                )
            ):
                raise ReportPreconditionChangedError

            eligible_ids: set[UUID] = set()
            evidence_by_id: dict[UUID, EvidenceItem] = {}
            if linked_evidence_ids:
                rows = (
                    await self.session.scalars(
                        select(EvidenceItem).where(
                            EvidenceItem.scan_id == report.scan_id,
                            EvidenceItem.id.in_(linked_evidence_ids),
                            EvidenceItem.confidence.in_(("high", "medium")),
                            EvidenceItem.evidence_kind != "documentation_reference",
                        )
                    )
                ).all()
                eligible_ids = {item.id for item in rows}
                evidence_by_id = {item.id: item for item in rows}
            if linked_evidence_ids != eligible_ids:
                raise ReportPreconditionChangedError
            if any(
                evidence_by_id[evidence_id].canonical_skill_id
                != match.canonical_skill_id
                for match in report.skill_matches
                for evidence_id in match.evidence_ids
            ):
                raise ReportPreconditionChangedError
            awarded_evidence_ids = {
                evidence_id
                for match in report.skill_matches
                if match.awarded
                for evidence_id in match.evidence_ids
            }
            if any(
                not set(claim.evidence_ids).issubset(awarded_evidence_ids)
                for claim in report.generated_claims
            ):
                raise ReportPreconditionChangedError

            self.session.add(
                MatchReport(
                    id=report.id,
                    owner_user_id=report.owner_user_id,
                    scan_id=report.scan_id,
                    job_description_id=report.job_description_id,
                    job_description_revision=report.job_description_revision,
                    taxonomy_version=report.taxonomy_version,
                    matcher_version=report.matcher_version,
                    job_fit_score=Decimal(str(report.job_fit_score)),
                    job_fit_version=report.job_fit_version,
                    required_coverage=_decimal_or_none(report.required_coverage),
                    preferred_coverage=_decimal_or_none(report.preferred_coverage),
                    portfolio_quality_score=Decimal(
                        str(report.portfolio_quality_score)
                    ),
                    portfolio_quality_version=report.portfolio_quality_version,
                    portfolio_quality_components=[
                        {
                            "id": item.id,
                            "value": item.value,
                            "weight": item.weight,
                            "reason": item.reason,
                            "evidence_ids": [
                                str(evidence_id)
                                for evidence_id in item.evidence_ids
                            ],
                        }
                        for item in report.portfolio_quality_components
                    ],
                    warnings=list(report.warnings),
                    created_at=report.created_at,
                )
            )
            await self.session.flush()
            self.session.add_all(
                [
                    SkillMatch(
                        id=item.id,
                        match_report_id=report.id,
                        job_skill_id=item.job_skill_id,
                        match_type=item.match_type,
                        normalized_job_skill=item.normalized_job_skill,
                        normalized_repository_skill=item.normalized_repository_skill,
                        awarded=item.awarded,
                        reason=item.reason,
                        score_contribution=Decimal(str(item.score_contribution)),
                        created_at=report.created_at,
                    )
                    for item in report.skill_matches
                ]
            )
            self.session.add_all(
                [
                    GeneratedClaim(
                        id=item.id,
                        match_report_id=report.id,
                        scan_id=item.scan_id,
                        claim_type=item.claim_type,
                        text=item.text,
                        generation_rule_version=item.generation_rule_version,
                        status=item.validity_state,
                        invalidated_at=None,
                        created_at=report.created_at,
                    )
                    for item in report.generated_claims
                ]
            )
            await self.session.flush()
            self.session.add_all(
                [
                    SkillMatchEvidence(
                        skill_match_id=item.id,
                        evidence_item_id=evidence_id,
                        created_at=report.created_at,
                    )
                    for item in report.skill_matches
                    for evidence_id in item.evidence_ids
                ]
            )
            self.session.add_all(
                [
                    ClaimEvidence(
                        generated_claim_id=item.id,
                        evidence_item_id=evidence_id,
                        created_at=report.created_at,
                    )
                    for item in report.generated_claims
                    for evidence_id in item.evidence_ids
                ]
            )
            await self.session.flush()
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def get_report(self, report_id: UUID) -> ReportRecord | None:
        stored = await self.session.get(MatchReport, report_id)
        if stored is None:
            return None
        scan = await self.session.get(Scan, stored.scan_id)
        if scan is None:  # protected by the restrictive foreign key
            return None
        match_rows = list(
            (
                await self.session.execute(
                    select(SkillMatch, JobSkill)
                    .join(JobSkill, SkillMatch.job_skill_id == JobSkill.id)
                    .where(SkillMatch.match_report_id == report_id)
                    .order_by(
                        JobSkill.canonical_skill_id,
                        JobSkill.requirement,
                        JobSkill.id,
                    )
                )
            ).all()
        )
        match_evidence = await self._match_evidence(report_id)
        claim_rows = list(
            (
                await self.session.scalars(
                    select(GeneratedClaim)
                    .where(GeneratedClaim.match_report_id == report_id)
                    .order_by(GeneratedClaim.claim_type, GeneratedClaim.text, GeneratedClaim.id)
                )
            ).all()
        )
        claim_evidence = await self._claim_evidence(report_id)
        required_weight, preferred_weight = _weights_from_coverages(
            stored.required_coverage,
            stored.preferred_coverage,
        )
        snapshot = dict(scan.repository_snapshot)
        return ReportRecord(
            id=stored.id,
            scan_id=stored.scan_id,
            job_description_id=stored.job_description_id,
            job_description_revision=stored.job_description_revision,
            repository_identity=str(snapshot["identity"]),
            commit_sha=scan.commit_sha or "",
            coverage_state=scan.coverage_state or "complete",
            coverage_reasons=tuple(scan.coverage_reasons),
            taxonomy_version=stored.taxonomy_version,
            matcher_version=stored.matcher_version,
            job_fit_score=float(stored.job_fit_score),
            job_fit_version=stored.job_fit_version,
            required_coverage=_float_or_none(stored.required_coverage),
            preferred_coverage=_float_or_none(stored.preferred_coverage),
            required_weight=required_weight,
            preferred_weight=preferred_weight,
            portfolio_quality_score=float(stored.portfolio_quality_score),
            portfolio_quality_version=stored.portfolio_quality_version,
            portfolio_quality_components=tuple(
                PortfolioComponent(
                    id=str(item["id"]),
                    value=float(item["value"]),
                    weight=float(item["weight"]),
                    reason=str(item["reason"]),
                    evidence_ids=tuple(
                        UUID(str(value)) for value in item["evidence_ids"]
                    ),
                )
                for item in stored.portfolio_quality_components
            ),
            skill_matches=tuple(
                SkillMatchRecord(
                    id=match.id,
                    job_skill_id=job_skill.id,
                    canonical_skill_id=job_skill.canonical_skill_id,
                    normalized_job_skill=match.normalized_job_skill,
                    normalized_repository_skill=match.normalized_repository_skill,
                    taxonomy_version=stored.taxonomy_version,
                    matcher_version=stored.matcher_version,
                    requirement=job_skill.requirement,
                    match_type=match.match_type,
                    awarded=match.awarded,
                    score_contribution=float(match.score_contribution),
                    reason=match.reason,
                    evidence_ids=tuple(match_evidence[match.id]),
                )
                for match, job_skill in match_rows
            ),
            generated_claims=tuple(
                GeneratedClaimRecord(
                    id=item.id,
                    claim_type=item.claim_type,
                    text=item.text,
                    scan_id=item.scan_id,
                    generation_rule_version=item.generation_rule_version,
                    validity_state=item.status,
                    evidence_ids=tuple(claim_evidence[item.id]),
                )
                for item in claim_rows
                if item.status == "active" and claim_evidence[item.id]
            ),
            warnings=tuple(stored.warnings),
            created_at=stored.created_at,
            owner_user_id=stored.owner_user_id,
        )

    async def _job_input(self, job: JobDescription) -> ReportJobInput:
        skills = (
            await self.session.scalars(
                select(JobSkill)
                .where(
                    JobSkill.job_description_id == job.id,
                    JobSkill.revision == job.revision,
                )
                .order_by(
                    JobSkill.canonical_skill_id,
                    JobSkill.requirement,
                    JobSkill.id,
                )
            )
        ).all()
        return ReportJobInput(
            id=job.id,
            revision=job.revision,
            confirmed_revision=job.confirmed_revision,
            taxonomy_version=job.taxonomy_version,
            owner_user_id=job.owner_user_id,
            skills=tuple(
                ReportJobSkillInput(
                    id=item.id,
                    canonical_skill_id=item.canonical_skill_id,
                    display_name=item.display_name,
                    requirement=item.requirement,
                )
                for item in skills
            ),
        )

    async def _match_evidence(self, report_id: UUID) -> dict[UUID, list[UUID]]:
        rows = (
            await self.session.execute(
                select(
                    SkillMatchEvidence.skill_match_id,
                    SkillMatchEvidence.evidence_item_id,
                )
                .join(
                    SkillMatch,
                    SkillMatchEvidence.skill_match_id == SkillMatch.id,
                )
                .where(SkillMatch.match_report_id == report_id)
                .order_by(
                    SkillMatchEvidence.skill_match_id,
                    SkillMatchEvidence.evidence_item_id,
                )
            )
        ).all()
        result: dict[UUID, list[UUID]] = defaultdict(list)
        for match_id, evidence_id in rows:
            result[match_id].append(evidence_id)
        return result

    async def _claim_evidence(self, report_id: UUID) -> dict[UUID, list[UUID]]:
        rows = (
            await self.session.execute(
                select(
                    ClaimEvidence.generated_claim_id,
                    ClaimEvidence.evidence_item_id,
                )
                .join(
                    GeneratedClaim,
                    ClaimEvidence.generated_claim_id == GeneratedClaim.id,
                )
                .where(GeneratedClaim.match_report_id == report_id)
                .order_by(
                    ClaimEvidence.generated_claim_id,
                    ClaimEvidence.evidence_item_id,
                )
            )
        ).all()
        result: dict[UUID, list[UUID]] = defaultdict(list)
        for claim_id, evidence_id in rows:
            result[claim_id].append(evidence_id)
        return result


def _scan_input(scan: Scan | None) -> ReportScanInput | None:
    if scan is None:
        return None

    snapshot = dict(scan.repository_snapshot)
    return ReportScanInput(
        id=scan.id,
        status=scan.status,
        commit_sha=scan.commit_sha,
        repository_identity=str(snapshot["identity"]),
        detector_version=scan.detector_version,
        coverage_state=scan.coverage_state,
        coverage_reasons=tuple(scan.coverage_reasons),
        taxonomy_version=scan.taxonomy_version,
        owner_user_id=scan.owner_user_id,
    )


def _decimal_or_none(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _float_or_none(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _weights_from_coverages(
    required: Decimal | None,
    preferred: Decimal | None,
) -> tuple[float, float]:
    if required is not None and preferred is not None:
        return 0.8, 0.2
    if required is not None:
        return 1.0, 0.0
    return 0.0, 1.0
