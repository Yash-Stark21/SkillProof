"""Reconcile repository aliases through stable provider identifiers.

Revision ID: 0004_repo_identity
Revises: 0003_reports_and_claims
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0004_repo_identity"
down_revision: str | None = "0003_reports_and_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_repositories_normalized_identity",
        "repositories",
        type_="unique",
    )
    op.drop_constraint(
        "uq_repositories_provider_canonical_url",
        "repositories",
        type_="unique",
    )
    op.create_index(
        "uq_repositories_unresolved_normalized_identity",
        "repositories",
        ["provider", "normalized_owner", "normalized_name"],
        unique=True,
        postgresql_where=sa.text("provider_repository_id IS NULL"),
    )
    op.create_index(
        "uq_repositories_unresolved_canonical_url",
        "repositories",
        ["provider", "canonical_url"],
        unique=True,
        postgresql_where=sa.text("provider_repository_id IS NULL"),
    )


def downgrade() -> None:
    duplicate_query = """
        SELECT EXISTS (
            SELECT 1
            FROM repositories
            GROUP BY provider, canonical_url
            HAVING count(*) > 1
        ) OR EXISTS (
            SELECT 1
            FROM repositories
            GROUP BY provider, normalized_owner, normalized_name
            HAVING count(*) > 1
        )
    """
    if context.is_offline_mode():
        op.execute(
            sa.text(
                f"""
                DO $$
                BEGIN
                    IF ({duplicate_query}) THEN
                        RAISE EXCEPTION
                            '0004 downgrade blocked by repository alias conflicts.';
                    END IF;
                END
                $$
                """
            )
        )
    else:
        conflicting_alias = op.get_bind().execute(sa.text(duplicate_query)).scalar_one()
        if conflicting_alias:
            raise RuntimeError(
                "Cannot downgrade 0004_repo_identity while resolved repositories "
                "share a canonical URL or normalized owner/name alias. Reconcile, "
                "merge, or delete the conflicting repository rows before retrying."
            )

    op.drop_index(
        "uq_repositories_unresolved_canonical_url",
        table_name="repositories",
    )
    op.drop_index(
        "uq_repositories_unresolved_normalized_identity",
        table_name="repositories",
    )
    op.create_unique_constraint(
        "uq_repositories_provider_canonical_url",
        "repositories",
        ["provider", "canonical_url"],
    )
    op.create_unique_constraint(
        "uq_repositories_normalized_identity",
        "repositories",
        ["provider", "normalized_owner", "normalized_name"],
    )
