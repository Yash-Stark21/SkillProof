"""Versioned report API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ReportCreateRequest(BaseModel):
    scan_id: UUID
    job_description_id: UUID


class ReportRepositoryResponse(BaseModel):
    identity: str
    commit_sha: str


class CoverageSummaryResponse(BaseModel):
    state: Literal["complete", "partial"]
    reasons: list[str]


class JobFitWeightsResponse(BaseModel):
    required: float = Field(ge=0, le=1)
    preferred: float = Field(ge=0, le=1)


class JobFitResponse(BaseModel):
    score: float = Field(ge=0, le=100)
    version: str
    required_coverage: float | None = Field(default=None, ge=0, le=100)
    preferred_coverage: float | None = Field(default=None, ge=0, le=100)
    weights: JobFitWeightsResponse


class PortfolioComponentResponse(BaseModel):
    id: str
    value: float = Field(ge=0, le=100)
    weight: float = Field(ge=0, le=1)
    reason: str
    evidence_ids: list[UUID]


class PortfolioQualityResponse(BaseModel):
    score: float = Field(ge=0, le=100)
    version: str
    components: list[PortfolioComponentResponse]


class SkillMatchResponse(BaseModel):
    job_skill_id: UUID
    canonical_skill_id: str
    normalized_job_skill: str
    normalized_repository_skill: str | None
    taxonomy_version: str
    matcher_version: str
    requirement: Literal["required", "preferred"]
    match_type: Literal["exact", "equivalent", "related", "missing", "unverified"]
    awarded: bool
    score_contribution: float = Field(ge=0, le=100)
    reason: str
    evidence_ids: list[UUID]


class GeneratedClaimResponse(BaseModel):
    id: UUID
    type: Literal["resume_bullet", "interview_talking_point"]
    text: str
    scan_id: UUID
    generation_rule_version: str
    validity_state: Literal["active", "invalidated"]
    evidence_ids: list[UUID] = Field(min_length=1)


class ReportResponse(BaseModel):
    id: UUID
    scan_id: UUID
    job_description_id: UUID
    repository: ReportRepositoryResponse
    coverage: CoverageSummaryResponse
    taxonomy_version: str
    matcher_version: str
    job_fit: JobFitResponse
    portfolio_quality: PortfolioQualityResponse
    skill_matches: list[SkillMatchResponse]
    generated_claims: list[GeneratedClaimResponse]
    warnings: list[str]
    created_at: datetime
