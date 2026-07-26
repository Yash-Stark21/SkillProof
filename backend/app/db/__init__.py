"""PostgreSQL persistence adapter."""

from app.db.base import Base
from app.db.context_models import (
    ContextImport,
    JobDescription,
    JobSkill,
    ResumeSnippet,
)
from app.db.models import EvidenceItem, RepoFile, Repository, Scan
from app.db.report_models import (
    ClaimEvidence,
    GeneratedClaim,
    MatchReport,
    SkillMatch,
    SkillMatchEvidence,
)

__all__ = [
    "Base",
    "ContextImport",
    "ClaimEvidence",
    "EvidenceItem",
    "GeneratedClaim",
    "JobDescription",
    "JobSkill",
    "MatchReport",
    "RepoFile",
    "Repository",
    "ResumeSnippet",
    "Scan",
    "SkillMatch",
    "SkillMatchEvidence",
]
