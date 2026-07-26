"""Add deterministic reports, matches, scores, and evidence-backed claims.

Revision ID: 0003_reports_and_claims
Revises: 0002_job_context_imports
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_reports_and_claims"
down_revision: str | None = "0002_job_context_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "match_reports",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("scan_id", sa.UUID(), nullable=False),
        sa.Column("job_description_id", sa.UUID(), nullable=False),
        sa.Column("job_description_revision", sa.Integer(), nullable=False),
        sa.Column("taxonomy_version", sa.String(length=32), nullable=False),
        sa.Column("matcher_version", sa.String(length=32), nullable=False),
        sa.Column("job_fit_score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("job_fit_version", sa.String(length=16), nullable=False),
        sa.Column(
            "required_coverage",
            sa.Numeric(precision=5, scale=2),
            nullable=True,
        ),
        sa.Column(
            "preferred_coverage",
            sa.Numeric(precision=5, scale=2),
            nullable=True,
        ),
        sa.Column(
            "portfolio_quality_score",
            sa.Numeric(precision=5, scale=2),
            nullable=False,
        ),
        sa.Column(
            "portfolio_quality_version",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column(
            "portfolio_quality_components",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "job_description_revision >= 1",
            name="ck_match_reports_job_description_revision_positive",
        ),
        sa.CheckConstraint(
            "job_fit_score BETWEEN 0 AND 100",
            name="ck_match_reports_job_fit_score_range",
        ),
        sa.CheckConstraint(
            "required_coverage IS NULL OR required_coverage BETWEEN 0 AND 100",
            name="ck_match_reports_required_coverage_range",
        ),
        sa.CheckConstraint(
            "preferred_coverage IS NULL OR preferred_coverage BETWEEN 0 AND 100",
            name="ck_match_reports_preferred_coverage_range",
        ),
        sa.CheckConstraint(
            "required_coverage IS NOT NULL OR preferred_coverage IS NOT NULL",
            name="ck_match_reports_job_fit_has_a_class",
        ),
        sa.CheckConstraint(
            "portfolio_quality_score BETWEEN 0 AND 100",
            name="ck_match_reports_portfolio_quality_score_range",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(portfolio_quality_components) = 'array'",
            name="ck_match_reports_portfolio_components_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(warnings) = 'array'",
            name="ck_match_reports_warnings_array",
        ),
        sa.ForeignKeyConstraint(
            ["job_description_id"],
            ["job_descriptions.id"],
            name="fk_match_reports_job_description_id_job_descriptions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scans.id"],
            name="fk_match_reports_scan_id_scans",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_match_reports"),
    )
    op.create_index(
        "ix_match_reports_scan_id",
        "match_reports",
        ["scan_id"],
        unique=False,
    )
    op.create_index(
        "ix_match_reports_job_description_id",
        "match_reports",
        ["job_description_id"],
        unique=False,
    )

    op.create_table(
        "skill_matches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("match_report_id", sa.UUID(), nullable=False),
        sa.Column("job_skill_id", sa.UUID(), nullable=False),
        sa.Column("match_type", sa.String(length=16), nullable=False),
        sa.Column("normalized_job_skill", sa.String(length=128), nullable=False),
        sa.Column(
            "normalized_repository_skill",
            sa.String(length=128),
            nullable=True,
        ),
        sa.Column("awarded", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "score_contribution",
            sa.Numeric(precision=5, scale=2),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "match_type IN ('exact', 'equivalent', 'related', 'missing', 'unverified')",
            name="ck_skill_matches_match_type_valid",
        ),
        sa.CheckConstraint(
            "score_contribution BETWEEN 0 AND 100",
            name="ck_skill_matches_score_contribution_range",
        ),
        sa.CheckConstraint(
            "(awarded AND match_type IN ('exact', 'equivalent') "
            "AND normalized_repository_skill IS NOT NULL "
            "AND score_contribution > 0) OR "
            "(NOT awarded AND match_type IN ('related', 'missing', 'unverified') "
            "AND score_contribution = 0)",
            name="ck_skill_matches_award_consistent",
        ),
        sa.ForeignKeyConstraint(
            ["job_skill_id"],
            ["job_skills.id"],
            name="fk_skill_matches_job_skill_id_job_skills",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["match_report_id"],
            ["match_reports.id"],
            name="fk_skill_matches_match_report_id_match_reports",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_skill_matches"),
        sa.UniqueConstraint(
            "match_report_id",
            "job_skill_id",
            name="uq_skill_matches_report_job_skill",
        ),
    )
    op.create_index(
        "ix_skill_matches_match_report_id",
        "skill_matches",
        ["match_report_id"],
        unique=False,
    )

    op.create_table(
        "skill_match_evidence",
        sa.Column("skill_match_id", sa.UUID(), nullable=False),
        sa.Column("evidence_item_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["evidence_item_id"],
            ["evidence_items.id"],
            name="fk_skill_match_evidence_evidence_item_id_evidence_items",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["skill_match_id"],
            ["skill_matches.id"],
            name="fk_skill_match_evidence_skill_match_id_skill_matches",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "skill_match_id",
            "evidence_item_id",
            name="pk_skill_match_evidence",
        ),
    )

    op.create_table(
        "generated_claims",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("match_report_id", sa.UUID(), nullable=False),
        sa.Column("scan_id", sa.UUID(), nullable=False),
        sa.Column("claim_type", sa.String(length=32), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("generation_rule_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "claim_type IN ('resume_bullet', 'interview_talking_point')",
            name="ck_generated_claims_claim_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'invalidated')",
            name="ck_generated_claims_status_valid",
        ),
        sa.CheckConstraint(
            "(status = 'active' AND invalidated_at IS NULL) OR "
            "(status = 'invalidated' AND invalidated_at IS NOT NULL)",
            name="ck_generated_claims_validity_consistent",
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 1 AND 2000",
            name="ck_generated_claims_text_length",
        ),
        sa.ForeignKeyConstraint(
            ["match_report_id"],
            ["match_reports.id"],
            name="fk_generated_claims_match_report_id_match_reports",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scans.id"],
            name="fk_generated_claims_scan_id_scans",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_generated_claims"),
    )
    op.create_index(
        "ix_generated_claims_match_report_id",
        "generated_claims",
        ["match_report_id"],
        unique=False,
    )
    op.create_index(
        "ix_generated_claims_scan_id",
        "generated_claims",
        ["scan_id"],
        unique=False,
    )

    op.create_table(
        "claim_evidence",
        sa.Column("generated_claim_id", sa.UUID(), nullable=False),
        sa.Column("evidence_item_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["evidence_item_id"],
            ["evidence_items.id"],
            name="fk_claim_evidence_evidence_item_id_evidence_items",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["generated_claim_id"],
            ["generated_claims.id"],
            name="fk_claim_evidence_generated_claim_id_generated_claims",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "generated_claim_id",
            "evidence_item_id",
            name="pk_claim_evidence",
        ),
    )


def downgrade() -> None:
    op.drop_table("claim_evidence")
    op.drop_index("ix_generated_claims_scan_id", table_name="generated_claims")
    op.drop_index(
        "ix_generated_claims_match_report_id",
        table_name="generated_claims",
    )
    op.drop_table("generated_claims")
    op.drop_table("skill_match_evidence")
    op.drop_index(
        "ix_skill_matches_match_report_id",
        table_name="skill_matches",
    )
    op.drop_table("skill_matches")
    op.drop_index(
        "ix_match_reports_job_description_id",
        table_name="match_reports",
    )
    op.drop_index("ix_match_reports_scan_id", table_name="match_reports")
    op.drop_table("match_reports")
