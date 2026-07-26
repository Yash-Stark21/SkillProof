"""Static schema controls for reports and evidence-backed claims."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.db.base import Base
from app.db.context_models import JobDescription, JobSkill
from app.db.models import EvidenceItem, Scan
from app.db.report_models import (
    ClaimEvidence,
    GeneratedClaim,
    MatchReport,
    SkillMatch,
    SkillMatchEvidence,
)

_MODELS = (JobDescription, JobSkill, EvidenceItem, Scan)


def _checks(table: object) -> str:
    constraints: Iterable[object] = table.constraints  # type: ignore[attr-defined]
    return " ".join(
        str(item.sqltext).lower()
        for item in constraints
        if isinstance(item, CheckConstraint)
    )


def test_report_metadata_declares_the_complete_immutable_graph() -> None:
    assert {
        "match_reports",
        "skill_matches",
        "skill_match_evidence",
        "generated_claims",
        "claim_evidence",
    }.issubset(Base.metadata.tables)
    assert "combined_score" not in MatchReport.__table__.columns
    assert "overall_score" not in MatchReport.__table__.columns
    assert isinstance(
        MatchReport.__table__.c.portfolio_quality_components.type,
        JSONB,
    )


def test_report_scores_and_match_awards_are_database_constrained() -> None:
    report_checks = _checks(MatchReport.__table__)
    assert "job_description_revision >= 1" in report_checks
    assert "job_fit_score between 0 and 100" in report_checks
    assert "portfolio_quality_score between 0 and 100" in report_checks
    assert "required_coverage is not null or preferred_coverage is not null" in report_checks

    match_checks = _checks(SkillMatch.__table__)
    assert "exact" in match_checks
    assert "equivalent" in match_checks
    assert "score_contribution = 0" in match_checks


def test_each_job_skill_has_only_one_result_per_report() -> None:
    constraints = SkillMatch.__table__.constraints
    unique_sets = {
        frozenset(item.columns.keys())
        for item in constraints
        if isinstance(item, UniqueConstraint)
    }
    assert frozenset({"match_report_id", "job_skill_id"}) in unique_sets


def test_evidence_links_use_restrictive_foreign_keys() -> None:
    foreign_keys: list[ForeignKey] = [
        *SkillMatchEvidence.__table__.foreign_keys,
        *ClaimEvidence.__table__.foreign_keys,
        next(iter(GeneratedClaim.__table__.c.scan_id.foreign_keys)),
    ]
    assert all(item.ondelete == "RESTRICT" for item in foreign_keys)


def test_claim_validity_and_evidence_links_are_not_denormalized() -> None:
    assert "evidence_ids" not in GeneratedClaim.__table__.columns
    assert {"generated_claim_id", "evidence_item_id"} == set(
        ClaimEvidence.__table__.primary_key.columns.keys()
    )
    checks = _checks(GeneratedClaim.__table__)
    assert "status = 'active'" in checks
    assert "invalidated_at is null" in checks
