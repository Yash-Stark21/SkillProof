"""Persistence-neutral report, matching, scoring, and claim records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ReportScanInput:
    id: UUID
    status: str
    commit_sha: str | None
    repository_identity: str
    detector_version: str
    coverage_state: str | None
    coverage_reasons: tuple[str, ...]
    taxonomy_version: str
    owner_user_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ReportJobSkillInput:
    id: UUID
    canonical_skill_id: str
    display_name: str
    requirement: str


@dataclass(frozen=True, slots=True)
class ReportJobInput:
    id: UUID
    revision: int
    confirmed_revision: int | None
    taxonomy_version: str
    skills: tuple[ReportJobSkillInput, ...]
    owner_user_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ReportEvidenceInput:
    id: UUID
    canonical_skill_id: str
    evidence_kind: str
    confidence: str

    @property
    def claim_eligible(self) -> bool:
        return (
            self.confidence in {"high", "medium"}
            and self.evidence_kind != "documentation_reference"
        )


@dataclass(frozen=True, slots=True)
class ReportInputs:
    scan: ReportScanInput | None
    job: ReportJobInput | None
    evidence: tuple[ReportEvidenceInput, ...]


@dataclass(frozen=True, slots=True)
class PortfolioComponent:
    id: str
    value: float
    weight: float
    reason: str
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class SkillMatchRecord:
    id: UUID
    job_skill_id: UUID
    canonical_skill_id: str
    normalized_job_skill: str
    normalized_repository_skill: str | None
    taxonomy_version: str
    matcher_version: str
    requirement: str
    match_type: str
    awarded: bool
    score_contribution: float
    reason: str
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class GeneratedClaimRecord:
    id: UUID
    claim_type: str
    text: str
    scan_id: UUID
    generation_rule_version: str
    validity_state: str
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class ReportRecord:
    id: UUID
    scan_id: UUID
    job_description_id: UUID
    job_description_revision: int
    repository_identity: str
    commit_sha: str
    coverage_state: str
    coverage_reasons: tuple[str, ...]
    taxonomy_version: str
    matcher_version: str
    job_fit_score: float
    job_fit_version: str
    required_coverage: float | None
    preferred_coverage: float | None
    required_weight: float
    preferred_weight: float
    portfolio_quality_score: float
    portfolio_quality_version: str
    portfolio_quality_components: tuple[PortfolioComponent, ...]
    skill_matches: tuple[SkillMatchRecord, ...]
    generated_claims: tuple[GeneratedClaimRecord, ...]
    warnings: tuple[str, ...]
    created_at: datetime
    owner_user_id: UUID | None = None


class ReportStore(Protocol):
    async def load_inputs(
        self, *, scan_id: UUID, job_description_id: UUID
    ) -> ReportInputs: ...

    async def save_report(
        self, report: ReportRecord, *, actor_is_admin: bool = False
    ) -> None: ...

    async def get_report(self, report_id: UUID) -> ReportRecord | None: ...


class ReportPreconditionChangedError(RuntimeError):
    """A report input changed between calculation and atomic persistence."""
