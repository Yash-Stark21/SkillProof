"""Versioned scan and evidence API representations."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

ScanStatusValue = Literal["queued", "running", "completed", "failed"]
ScanPhaseValue = Literal[
    "queued",
    "resolving_repository",
    "enumerating_tree",
    "fetching_files",
    "detecting",
    "persisting",
    "complete",
    "failed",
]
CoverageStateValue = Literal["complete", "partial"]
ConfidenceValue = Literal["high", "medium", "low"]
EvidenceKindValue = Literal[
    "manifest_dependency",
    "import",
    "route",
    "test",
    "component",
    "hook",
    "configuration",
    "language_syntax",
    "documentation_reference",
]
EvidenceContractVersion = Literal["0.1"]
CommitSha = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
ContentSha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
LineNumber = Annotated[int, Field(ge=1, le=2_147_483_647)]
CanonicalSkillId = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_]*$"),
]
RuleId = Annotated[
    str,
    Field(min_length=1, max_length=255, pattern=r"^[a-z][a-z0-9_.-]*$"),
]
DetectorVersion = Annotated[str, Field(min_length=1, max_length=32)]
RepositoryIdentity = Annotated[
    str,
    Field(pattern=r"^github:[A-Za-z0-9-]+/[A-Za-z0-9._-]+$"),
]
RepositoryPath = Annotated[
    str,
    Field(min_length=1, pattern=r"^[^/\\][^\\]*$"),
]
RedactedExcerpt = Annotated[str, Field(min_length=1, max_length=2_000)]


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["github"]
    identity: str
    owner: str
    name: str
    url: str


class CoverageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: CoverageStateValue
    reasons: list[str]
    files_discovered: int = Field(ge=0)
    files_inspected: int = Field(ge=0)
    files_skipped_by_policy: int = Field(ge=0)
    bytes_inspected: int = Field(ge=0)
    limits: dict[str, int | float]
    observed: dict[str, int]


class ScanErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class ScanResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    repository: RepositoryResponse
    status: ScanStatusValue
    phase: ScanPhaseValue
    commit_sha: CommitSha | None
    detector_version: DetectorVersion
    taxonomy_version: str
    redaction_version: str
    evidence_contract_version: EvidenceContractVersion
    scan_policy_version: str
    coverage: CoverageResponse | None
    error: ScanErrorResponse | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ScanCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_url: str = Field(min_length=1, max_length=2048)


class EvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    contract_version: EvidenceContractVersion
    canonical_skill_id: CanonicalSkillId
    rule_id: RuleId
    detector_version: DetectorVersion
    repository: RepositoryIdentity
    commit_sha: CommitSha
    path: RepositoryPath
    content_hash: ContentSha256
    start_line: LineNumber
    end_line: LineNumber
    redacted_excerpt: RedactedExcerpt
    evidence_kind: EvidenceKindValue
    confidence: ConfidenceValue
    coverage_state: CoverageStateValue
    created_at: datetime
    claim_eligible: bool

    @model_validator(mode="after")
    def validate_line_range(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line")
        if ".." in self.path.split("/"):
            raise ValueError("path must not contain parent traversal segments")
        return self


class PageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    next_cursor: str | None = Field(max_length=4096)
    limit: int = Field(ge=1, le=100)


class EvidenceCoverageSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: CoverageStateValue
    reasons: list[str]


class EvidenceScanSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    status: ScanStatusValue
    coverage: EvidenceCoverageSummary | CoverageResponse | None


class EvidencePageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: list[EvidenceResponse]
    page: PageResponse
    scan: EvidenceScanSummary
