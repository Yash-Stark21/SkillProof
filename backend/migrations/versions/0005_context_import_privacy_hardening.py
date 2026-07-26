"""Remove full-resume fingerprints from persisted import provenance.

Revision ID: 0005_context_privacy
Revises: 0004_repo_identity
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0005_context_privacy"
down_revision: str | None = "0004_repo_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_context_imports_kind_valid",
        "context_imports",
        type_="check",
    )
    op.drop_constraint(
        "ck_context_imports_content_hash_sha256",
        "context_imports",
        type_="check",
    )
    op.drop_constraint(
        "ck_context_imports_character_count_positive",
        "context_imports",
        type_="check",
    )
    op.alter_column(
        "context_imports",
        "content_hash",
        existing_type=sa.String(length=64),
        nullable=True,
    )
    op.alter_column(
        "context_imports",
        "character_count",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.execute(
        sa.text(
            """
            UPDATE context_imports
            SET content_hash = NULL,
                character_count = NULL
            WHERE kind = 'resume'
            """
        )
    )
    op.create_check_constraint(
        "ck_context_imports_kind_fields_consistent",
        "context_imports",
        "(kind = 'job_description' AND job_description_id IS NOT NULL "
        "AND content_hash IS NOT NULL AND character_count BETWEEN 50 AND 20000) "
        "OR (kind = 'resume' AND job_description_id IS NULL "
        "AND content_hash IS NULL AND character_count IS NULL)",
    )
    op.create_check_constraint(
        "ck_context_imports_content_hash_sha256",
        "context_imports",
        "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
    )


def downgrade() -> None:
    privacy_minimized_resume_query = """
            SELECT EXISTS (
                SELECT 1
                FROM context_imports
                WHERE kind = 'resume'
                  AND (content_hash IS NULL OR character_count IS NULL)
            )
    """
    if context.is_offline_mode():
        op.execute(
            sa.text(
                f"""
                DO $$
                BEGIN
                    IF ({privacy_minimized_resume_query}) THEN
                        RAISE EXCEPTION
                            '0005 downgrade blocked by privacy-minimized resume imports.';
                    END IF;
                END
                $$
                """
            )
        )
    else:
        privacy_minimized_resume_exists = op.get_bind().execute(
            sa.text(privacy_minimized_resume_query)
        ).scalar_one()
        if privacy_minimized_resume_exists:
            raise RuntimeError(
                "Cannot downgrade 0005_context_privacy while privacy-minimized "
                "resume imports exist. Their full-resume hash and character count "
                "were intentionally never persisted and cannot be reconstructed. "
                "Delete the affected resume snippets/import rows, or retain this "
                "revision, before retrying."
            )

    op.drop_constraint(
        "ck_context_imports_content_hash_sha256",
        "context_imports",
        type_="check",
    )
    op.drop_constraint(
        "ck_context_imports_kind_fields_consistent",
        "context_imports",
        type_="check",
    )
    op.alter_column(
        "context_imports",
        "character_count",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.alter_column(
        "context_imports",
        "content_hash",
        existing_type=sa.String(length=64),
        nullable=False,
    )
    op.create_check_constraint(
        "ck_context_imports_character_count_positive",
        "context_imports",
        "character_count > 0",
    )
    op.create_check_constraint(
        "ck_context_imports_content_hash_sha256",
        "context_imports",
        "content_hash ~ '^[0-9a-f]{64}$'",
    )
    op.create_check_constraint(
        "ck_context_imports_kind_valid",
        "context_imports",
        "kind IN ('job_description', 'resume')",
    )
