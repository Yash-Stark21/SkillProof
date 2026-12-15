"""PostgreSQL models for immutable reports and evidence-backed claims."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models import utc_now


class MatchReport(Base):
    __tablename__ = "match_reports"
    __table_args__ = (
        CheckConstraint(
            "job_description_revision >= 1",
            name="job_description_revision_positive",
        ),
        CheckConstraint(
            "job_fit_score BETWEEN 0 AND 100",
            name="job_fit_score_range",
        ),
        CheckConstraint(
            "required_coverage IS NULL OR required_coverage BETWEEN 0 AND 100",
            name="required_coverage_range",
        ),
        CheckConstraint(
            "preferred_coverage IS NULL OR preferred_coverage BETWEEN 0 AND 100",
            name="preferred_coverage_range",
        ),
        CheckConstraint(
            "required_coverage IS NOT NULL OR preferred_coverage IS NOT NULL",
            name="job_fit_has_a_class",
        ),
        CheckConstraint(
            "portfolio_quality_score BETWEEN 0 AND 100",
            name="portfolio_quality_score_range",
        ),
        CheckConstraint(
            "jsonb_typeof(portfolio_quality_components) = 'array'",
            name="portfolio_components_array",
        ),
        CheckConstraint("jsonb_typeof(warnings) = 'array'", name="warnings_array"),
        Index("ix_match_reports_scan_id", "scan_id"),
        Index("ix_match_reports_job_description_id", "job_description_id"),
        Index("ix_match_reports_owner_user_id", "owner_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_description_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_descriptions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_description_revision: Mapped[int] = mapped_column(nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    matcher_version: Mapped[str] = mapped_column(String(32), nullable=False)
    job_fit_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    job_fit_version: Mapped[str] = mapped_column(String(16), nullable=False)
    required_coverage: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 2), nullable=True
    )
    preferred_coverage: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 2), nullable=True
    )
    portfolio_quality_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False
    )
    portfolio_quality_version: Mapped[str] = mapped_column(String(16), nullable=False)
    portfolio_quality_components: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False
    )
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class SkillMatch(Base):
    __tablename__ = "skill_matches"
    __table_args__ = (
        UniqueConstraint(
            "match_report_id",
            "job_skill_id",
            name="uq_skill_matches_report_job_skill",
        ),
        CheckConstraint(
            "match_type IN ('exact', 'equivalent', 'related', 'missing', 'unverified')",
            name="match_type_valid",
        ),
        CheckConstraint(
            "score_contribution BETWEEN 0 AND 100",
            name="score_contribution_range",
        ),
        CheckConstraint(
            "(awarded AND match_type IN ('exact', 'equivalent') "
            "AND normalized_repository_skill IS NOT NULL "
            "AND score_contribution > 0) OR "
            "(NOT awarded AND match_type IN ('related', 'missing', 'unverified') "
            "AND score_contribution = 0)",
            name="award_consistent",
        ),
        Index("ix_skill_matches_match_report_id", "match_report_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    match_report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("match_reports.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_skills.id", ondelete="RESTRICT"),
        nullable=False,
    )
    match_type: Mapped[str] = mapped_column(String(16), nullable=False)
    normalized_job_skill: Mapped[str] = mapped_column(String(128), nullable=False)
    normalized_repository_skill: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    awarded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    score_contribution: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class SkillMatchEvidence(Base):
    __tablename__ = "skill_match_evidence"

    skill_match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skill_matches.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    evidence_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evidence_items.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class GeneratedClaim(Base):
    __tablename__ = "generated_claims"
    __table_args__ = (
        CheckConstraint(
            "claim_type IN ('resume_bullet', 'interview_talking_point')",
            name="claim_type_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'invalidated')",
            name="status_valid",
        ),
        CheckConstraint(
            "(status = 'active' AND invalidated_at IS NULL) OR "
            "(status = 'invalidated' AND invalidated_at IS NOT NULL)",
            name="validity_consistent",
        ),
        CheckConstraint(
            "char_length(text) BETWEEN 1 AND 2000",
            name="text_length",
        ),
        Index("ix_generated_claims_match_report_id", "match_report_id"),
        Index("ix_generated_claims_scan_id", "scan_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    match_report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("match_reports.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    claim_type: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    generation_rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    invalidated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class ClaimEvidence(Base):
    __tablename__ = "claim_evidence"

    generated_claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("generated_claims.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    evidence_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evidence_items.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
