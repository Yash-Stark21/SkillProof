"""Add deterministic job inputs and privacy-minimized MCP context imports.

Revision ID: 0002_job_context_imports
Revises: 0001_evidence_ledger
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_job_context_imports"
down_revision: str | None = "0001_evidence_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_descriptions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("company", sa.String(length=200), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=False),
        sa.Column("taxonomy_version", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("confirmed_revision", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 50 AND 20000",
            name="ck_job_descriptions_text_length",
        ),
        sa.CheckConstraint(
            "revision >= 1",
            name="ck_job_descriptions_revision_positive",
        ),
        sa.CheckConstraint(
            "confirmed_revision IS NULL OR confirmed_revision = revision",
            name="ck_job_descriptions_confirmed_current_revision",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_job_descriptions"),
    )

    op.create_table(
        "job_skills",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_description_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("canonical_skill_id", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("requirement", sa.String(length=16), nullable=False),
        sa.Column("source_sentence", sa.Text(), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "revision >= 1",
            name="ck_job_skills_revision_positive",
        ),
        sa.CheckConstraint(
            "requirement IN ('required', 'preferred')",
            name="ck_job_skills_requirement_valid",
        ),
        sa.CheckConstraint(
            "origin IN ('parser', 'user')",
            name="ck_job_skills_origin_valid",
        ),
        sa.ForeignKeyConstraint(
            ["job_description_id"],
            ["job_descriptions.id"],
            name="fk_job_skills_job_description_id_job_descriptions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_job_skills"),
        sa.UniqueConstraint(
            "job_description_id",
            "revision",
            "canonical_skill_id",
            "requirement",
            name="uq_job_skills_revision_skill_requirement",
        ),
    )
    op.create_index(
        "ix_job_skills_job_description_id",
        "job_skills",
        ["job_description_id"],
        unique=False,
    )

    op.create_table(
        "context_imports",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("resource_uri", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("character_count", sa.Integer(), nullable=False),
        sa.Column("job_description_id", sa.UUID(), nullable=True),
        sa.Column(
            "retrieved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('job_description', 'resume')",
            name="ck_context_imports_kind_valid",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_context_imports_content_hash_sha256",
        ),
        sa.CheckConstraint(
            "character_count > 0",
            name="ck_context_imports_character_count_positive",
        ),
        sa.ForeignKeyConstraint(
            ["job_description_id"],
            ["job_descriptions.id"],
            name="fk_context_imports_job_description_id_job_descriptions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_context_imports"),
        sa.UniqueConstraint(
            "job_description_id",
            name="uq_context_imports_job_description_id",
        ),
    )
    op.create_index(
        "ix_context_imports_job_description_id",
        "context_imports",
        ["job_description_id"],
        unique=False,
    )

    op.create_table(
        "resume_snippets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("context_import_id", sa.UUID(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 1 AND 2000",
            name="ck_resume_snippets_text_length",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_resume_snippets_content_hash_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["context_import_id"],
            ["context_imports.id"],
            name="fk_resume_snippets_context_import_id_context_imports",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_resume_snippets"),
    )
    op.create_index(
        "ix_resume_snippets_context_import_id",
        "resume_snippets",
        ["context_import_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_resume_snippets_context_import_id",
        table_name="resume_snippets",
    )
    op.drop_table("resume_snippets")
    op.drop_index(
        "ix_context_imports_job_description_id",
        table_name="context_imports",
    )
    op.drop_table("context_imports")
    op.drop_index("ix_job_skills_job_description_id", table_name="job_skills")
    op.drop_table("job_skills")
    op.drop_table("job_descriptions")
