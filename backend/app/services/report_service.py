"""Deterministic evidence-only matching, scoring, and claim generation."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID, uuid4

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.policy import DETECTOR_SKILL_IDS_BY_VERSION
from app.domain.reports import (
    GeneratedClaimRecord,
    PortfolioComponent,
    ReportEvidenceInput,
    ReportInputs,
    ReportJobSkillInput,
    ReportPreconditionChangedError,
    ReportRecord,
    ReportStore,
    SkillMatchRecord,
)
from app.schemas.report import (
    CoverageSummaryResponse,
    GeneratedClaimResponse,
    JobFitResponse,
    JobFitWeightsResponse,
    PortfolioComponentResponse,
    PortfolioQualityResponse,
    ReportRepositoryResponse,
    ReportResponse,
    SkillMatchResponse,
)
from app.services.authz import can_access_owned_resource, can_read_scan

MATCHER_VERSION = "0.1.1"
JOB_FIT_VERSION = "0.1"
PORTFOLIO_QUALITY_VERSION = "0.1"
CLAIM_RULE_VERSION = "0.1.0"

# Portfolio Quality v0.1 is frozen independently from Job Fit. A test signal is
# worth 30%; implementation breadth across three distinct evidenced skills is
# worth 70%. Neither component reads job-description data.
PORTFOLIO_TESTS_WEIGHT = 0.3
PORTFOLIO_IMPLEMENTATION_BREADTH_WEIGHT = 0.7
PORTFOLIO_IMPLEMENTATION_BREADTH_TARGET = 3
PORTFOLIO_IMPLEMENTATION_EVIDENCE_KINDS = frozenset(
    {"import", "route", "component", "hook", "language_syntax"}
)


class ReportService:
    def __init__(self, store: ReportStore) -> None:
        self.store = store

    async def create_report(
        self,
        *,
        scan_id: UUID,
        job_description_id: UUID,
        principal: AuthPrincipal,
    ) -> ReportResponse:
        inputs = await self.store.load_inputs(
            scan_id=scan_id,
            job_description_id=job_description_id,
        )
        if (
            inputs.scan is None
            or inputs.job is None
            or not can_read_scan(principal, inputs.scan.owner_user_id)
            or not can_access_owned_resource(principal, inputs.job.owner_user_id)
        ):
            raise ApiError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="The requested scan or job description could not be found.",
            )
        report = build_report(inputs, owner_user_id=principal.user_id)
        try:
            await self.store.save_report(
                report,
                actor_is_admin=(principal.role == "admin"),
            )
        except ReportPreconditionChangedError as error:
            raise ApiError(
                status_code=409,
                code="RESOURCE_VERSION_CONFLICT",
                message="A report input changed before the report could be saved.",
            ) from error
        return serialize_report(report)

    async def get_report(
        self,
        report_id: UUID,
        *,
        principal: AuthPrincipal,
    ) -> ReportResponse:
        report = await self.store.get_report(report_id)
        if report is None or not can_access_owned_resource(principal, report.owner_user_id):
            raise ApiError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="The requested report could not be found.",
            )
        return serialize_report(report)


def build_report(
    inputs: ReportInputs,
    *,
    owner_user_id: UUID | None = None,
) -> ReportRecord:
    scan = inputs.scan
    job = inputs.job
    if scan is None or job is None:
        raise ApiError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="The requested scan or job description could not be found.",
        )
    if scan.status != "completed" or not scan.commit_sha or scan.coverage_state is None:
        raise ApiError(
            status_code=409,
            code="SCAN_NOT_COMPLETE",
            message="The scan must be complete before a report can be created.",
        )
    if job.confirmed_revision != job.revision or not job.skills:
        raise ApiError(
            status_code=409,
            code="JOB_SKILLS_NOT_CONFIRMED",
            message="Job skills must be explicitly confirmed before reporting.",
        )
    if scan.taxonomy_version != job.taxonomy_version:
        raise ApiError(
            status_code=409,
            code="RESOURCE_VERSION_CONFLICT",
            message="The scan and job description use incompatible taxonomy versions.",
        )

    detector_skill_ids = DETECTOR_SKILL_IDS_BY_VERSION.get(
        scan.detector_version,
        frozenset(),
    )
    qualifying = tuple(
        sorted(
            (
                item
                for item in inputs.evidence
                if item.claim_eligible
                and item.canonical_skill_id in detector_skill_ids
            ),
            key=lambda item: (
                item.canonical_skill_id,
                item.evidence_kind,
                str(item.id),
            ),
        )
    )
    evidence_by_skill: dict[str, list[ReportEvidenceInput]] = defaultdict(list)
    for item in qualifying:
        evidence_by_skill[item.canonical_skill_id].append(item)

    required_count = sum(skill.requirement == "required" for skill in job.skills)
    preferred_count = sum(skill.requirement == "preferred" for skill in job.skills)
    required_weight, preferred_weight = _job_fit_weights(
        required_count=required_count,
        preferred_count=preferred_count,
    )

    sorted_skills = sorted(
        job.skills,
        key=lambda item: (item.canonical_skill_id, item.requirement, str(item.id)),
    )
    awarded_required = sum(
        skill.requirement == "required"
        and bool(evidence_by_skill[skill.canonical_skill_id])
        for skill in sorted_skills
    )
    awarded_preferred = sum(
        skill.requirement == "preferred"
        and bool(evidence_by_skill[skill.canonical_skill_id])
        for skill in sorted_skills
    )
    required_coverage = _coverage(awarded_required, required_count)
    preferred_coverage = _coverage(awarded_preferred, preferred_count)
    job_fit_score = _job_fit_score(
        required_coverage=required_coverage,
        preferred_coverage=preferred_coverage,
        required_weight=required_weight,
        preferred_weight=preferred_weight,
    )
    contributions = _skill_contributions(
        skills=sorted_skills,
        evidence_by_skill=evidence_by_skill,
        required_count=required_count,
        preferred_count=preferred_count,
        required_weight=required_weight,
        preferred_weight=preferred_weight,
        job_fit_score=job_fit_score,
    )

    matches: list[SkillMatchRecord] = []
    claims: list[GeneratedClaimRecord] = []
    for skill in sorted_skills:
        supporting = tuple(item.id for item in evidence_by_skill[skill.canonical_skill_id])
        awarded = bool(supporting)
        if awarded:
            match_type = "exact"
            repository_skill: str | None = skill.canonical_skill_id
            reason = f"Qualifying {skill.display_name} evidence was detected."
            contribution = contributions[skill.id]
        elif skill.canonical_skill_id not in detector_skill_ids:
            match_type = "unverified"
            repository_skill = None
            reason = (
                f"{skill.display_name} is outside detector "
                f"{scan.detector_version} capability."
            )
            contribution = 0.0
        else:
            match_type = "unverified" if scan.coverage_state == "partial" else "missing"
            repository_skill = None
            reason = (
                f"{skill.display_name} was not observed within partial scan coverage."
                if match_type == "unverified"
                else f"No qualifying {skill.display_name} evidence was detected."
            )
            contribution = 0.0

        match = SkillMatchRecord(
            id=uuid4(),
            job_skill_id=skill.id,
            canonical_skill_id=skill.canonical_skill_id,
            normalized_job_skill=skill.canonical_skill_id,
            normalized_repository_skill=repository_skill,
            taxonomy_version=job.taxonomy_version,
            matcher_version=MATCHER_VERSION,
            requirement=skill.requirement,
            match_type=match_type,
            awarded=awarded,
            score_contribution=contribution,
            reason=reason,
            evidence_ids=supporting,
        )
        matches.append(match)
        if awarded:
            claims.append(
                GeneratedClaimRecord(
                    id=uuid4(),
                    claim_type="interview_talking_point",
                    text=(
                        f"Produced qualifying {skill.display_name} evidence "
                        "in a public repository at the pinned commit."
                    ),
                    scan_id=scan.id,
                    generation_rule_version=CLAIM_RULE_VERSION,
                    validity_state="active",
                    evidence_ids=supporting,
                )
            )

    portfolio_components, portfolio_score = _portfolio_quality(qualifying)
    return ReportRecord(
        id=uuid4(),
        scan_id=scan.id,
        job_description_id=job.id,
        job_description_revision=job.revision,
        repository_identity=scan.repository_identity,
        commit_sha=scan.commit_sha,
        coverage_state=scan.coverage_state,
        coverage_reasons=scan.coverage_reasons,
        taxonomy_version=job.taxonomy_version,
        matcher_version=MATCHER_VERSION,
        job_fit_score=job_fit_score,
        job_fit_version=JOB_FIT_VERSION,
        required_coverage=required_coverage,
        preferred_coverage=preferred_coverage,
        required_weight=required_weight,
        preferred_weight=preferred_weight,
        portfolio_quality_score=portfolio_score,
        portfolio_quality_version=PORTFOLIO_QUALITY_VERSION,
        portfolio_quality_components=portfolio_components,
        skill_matches=tuple(matches),
        generated_claims=tuple(claims),
        warnings=("PARTIAL_SCAN",) if scan.coverage_state == "partial" else (),
        created_at=datetime.now(UTC),
        owner_user_id=owner_user_id,
    )


def _job_fit_weights(*, required_count: int, preferred_count: int) -> tuple[float, float]:
    if required_count and preferred_count:
        return 0.8, 0.2
    if required_count:
        return 1.0, 0.0
    return 0.0, 1.0


def _coverage(awarded: int, total: int) -> float | None:
    if total == 0:
        return None
    return _round_one(100 * awarded / total)


def _job_fit_score(
    *,
    required_coverage: float | None,
    preferred_coverage: float | None,
    required_weight: float,
    preferred_weight: float,
) -> float:
    value = (required_coverage or 0.0) * required_weight
    value += (preferred_coverage or 0.0) * preferred_weight
    return _round_one(value)


def _skill_contributions(
    *,
    skills: list[ReportJobSkillInput],
    evidence_by_skill: dict[str, list[ReportEvidenceInput]],
    required_count: int,
    preferred_count: int,
    required_weight: float,
    preferred_weight: float,
    job_fit_score: float,
) -> dict[UUID, float]:
    awarded = [
        skill
        for skill in skills
        if evidence_by_skill[skill.canonical_skill_id]
    ]
    cents: dict[UUID, int] = {}
    for skill in awarded:
        class_count = (
            required_count if skill.requirement == "required" else preferred_count
        )
        class_weight = (
            required_weight if skill.requirement == "required" else preferred_weight
        )
        cents[skill.id] = int(
            Decimal(str(100 * class_weight / class_count))
            .quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            .scaleb(2)
        )

    target_cents = int(Decimal(str(job_fit_score)).scaleb(2))
    remainder = target_cents - sum(cents.values())
    if awarded:
        direction = 1 if remainder > 0 else -1
        for index in range(abs(remainder)):
            skill = awarded[index % len(awarded)]
            cents[skill.id] += direction
    return {skill_id: value / 100 for skill_id, value in cents.items()}


def _portfolio_quality(
    evidence: tuple[ReportEvidenceInput, ...],
) -> tuple[tuple[PortfolioComponent, ...], float]:
    test_ids = tuple(
        item.id for item in evidence if item.evidence_kind == "test"
    )
    implementation = tuple(
        item
        for item in evidence
        if item.evidence_kind in PORTFOLIO_IMPLEMENTATION_EVIDENCE_KINDS
    )
    implementation_skills = sorted(
        {item.canonical_skill_id for item in implementation}
    )
    implementation_ids = tuple(item.id for item in implementation)
    tests_value = 100.0 if test_ids else 0.0
    breadth_value = _round_one(
        min(
            100.0,
            100.0
            * len(implementation_skills)
            / PORTFOLIO_IMPLEMENTATION_BREADTH_TARGET,
        )
    )
    components = (
        PortfolioComponent(
            id="tests",
            value=tests_value,
            weight=PORTFOLIO_TESTS_WEIGHT,
            reason=(
                "Qualifying test evidence was detected."
                if test_ids
                else "No qualifying test evidence was detected."
            ),
            evidence_ids=test_ids,
        ),
        PortfolioComponent(
            id="implementation_breadth",
            value=breadth_value,
            weight=PORTFOLIO_IMPLEMENTATION_BREADTH_WEIGHT,
            reason=(
                f"Qualifying implementation evidence covers "
                f"{len(implementation_skills)} of "
                f"{PORTFOLIO_IMPLEMENTATION_BREADTH_TARGET} target skills."
            ),
            evidence_ids=implementation_ids,
        ),
    )
    score = _round_one(
        tests_value * PORTFOLIO_TESTS_WEIGHT
        + breadth_value * PORTFOLIO_IMPLEMENTATION_BREADTH_WEIGHT
    )
    return components, score


def _round_one(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _round_two(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def serialize_report(report: ReportRecord) -> ReportResponse:
    return ReportResponse(
        id=report.id,
        scan_id=report.scan_id,
        job_description_id=report.job_description_id,
        repository=ReportRepositoryResponse(
            identity=report.repository_identity,
            commit_sha=report.commit_sha,
        ),
        coverage=CoverageSummaryResponse(
            state=report.coverage_state,
            reasons=list(report.coverage_reasons),
        ),
        taxonomy_version=report.taxonomy_version,
        matcher_version=report.matcher_version,
        job_fit=JobFitResponse(
            score=report.job_fit_score,
            version=report.job_fit_version,
            required_coverage=report.required_coverage,
            preferred_coverage=report.preferred_coverage,
            weights=JobFitWeightsResponse(
                required=report.required_weight,
                preferred=report.preferred_weight,
            ),
        ),
        portfolio_quality=PortfolioQualityResponse(
            score=report.portfolio_quality_score,
            version=report.portfolio_quality_version,
            components=[
                PortfolioComponentResponse(
                    id=item.id,
                    value=item.value,
                    weight=item.weight,
                    reason=item.reason,
                    evidence_ids=list(item.evidence_ids),
                )
                for item in report.portfolio_quality_components
            ],
        ),
        skill_matches=[
            SkillMatchResponse(
                job_skill_id=item.job_skill_id,
                canonical_skill_id=item.canonical_skill_id,
                normalized_job_skill=item.normalized_job_skill,
                normalized_repository_skill=item.normalized_repository_skill,
                taxonomy_version=item.taxonomy_version,
                matcher_version=item.matcher_version,
                requirement=item.requirement,
                match_type=item.match_type,
                awarded=item.awarded,
                score_contribution=item.score_contribution,
                reason=item.reason,
                evidence_ids=list(item.evidence_ids),
            )
            for item in report.skill_matches
        ],
        generated_claims=[
            GeneratedClaimResponse(
                id=item.id,
                type=item.claim_type,
                text=item.text,
                scan_id=item.scan_id,
                generation_rule_version=item.generation_rule_version,
                validity_state=item.validity_state,
                evidence_ids=list(item.evidence_ids),
            )
            for item in report.generated_claims
        ],
        warnings=list(report.warnings),
        created_at=report.created_at,
    )
