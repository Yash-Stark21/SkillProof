"""Add user accounts, rotating refresh sessions, and resource ownership.

Revision ID: 0006_auth_layer
Revises: 0005_context_privacy
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0006_auth_layer"
down_revision: str | None = "0005_context_privacy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=True),
        sa.Column("role", sa.String(length=16), server_default="user", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
            "email = lower(email) AND char_length(email) BETWEEN 5 AND 320 "
            "AND strpos(email, '@') > 1",
            name="ck_users_email_lowercase_valid",
        ),
        sa.CheckConstraint(
            "char_length(password_hash) > 0",
            name="ck_users_password_hash_nonempty",
        ),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role_valid"),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("family_id", sa.UUID(), nullable=False),
        sa.Column("refresh_token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("replaced_by_session_id", sa.UUID(), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "refresh_token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_user_sessions_refresh_token_hash_sha256",
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_user_sessions_expires_after_created",
        ),
        sa.CheckConstraint(
            "replaced_by_session_id IS NULL OR revoked_at IS NOT NULL",
            name="ck_user_sessions_replacement_requires_revocation",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_user_sessions_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_session_id"],
            ["user_sessions.id"],
            name="fk_user_sessions_replaced_by_session_id_user_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_sessions"),
        sa.UniqueConstraint(
            "refresh_token_hash",
            name="uq_user_sessions_refresh_token_hash",
        ),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"], unique=False)
    op.create_index("ix_user_sessions_family_id", "user_sessions", ["family_id"], unique=False)
    op.create_index(
        "ix_user_sessions_user_active",
        "user_sessions",
        ["user_id", "expires_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    for table_name in ("scans", "job_descriptions", "context_imports", "match_reports"):
        op.add_column(table_name, sa.Column("owner_user_id", sa.UUID(), nullable=True))
        op.create_foreign_key(
            f"fk_{table_name}_owner_user_id_users",
            table_name,
            "users",
            ["owner_user_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(
            f"ix_{table_name}_owner_user_id",
            table_name,
            ["owner_user_id"],
            unique=False,
        )


def downgrade() -> None:
    auth_data_exists_query = """
        SELECT (
            EXISTS (SELECT 1 FROM users)
            OR EXISTS (SELECT 1 FROM user_sessions)
            OR EXISTS (SELECT 1 FROM scans WHERE owner_user_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM job_descriptions WHERE owner_user_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM context_imports WHERE owner_user_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM match_reports WHERE owner_user_id IS NOT NULL)
        )
    """
    if context.is_offline_mode():
        op.execute(
            sa.text(
                f"""
                DO $$
                BEGIN
                    IF ({auth_data_exists_query}) THEN
                        RAISE EXCEPTION
                            '0006 downgrade blocked while user accounts, sessions, or owned records exist.';
                    END IF;
                END
                $$
                """
            )
        )
    else:
        auth_data_exists = op.get_bind().execute(sa.text(auth_data_exists_query)).scalar_one()
        if auth_data_exists:
            raise RuntimeError(
                "Cannot downgrade 0006_auth_layer while user accounts, sessions, "
                "or owner-bound records exist. Remove those records first or retain "
                "this revision."
            )

    for table_name in ("match_reports", "context_imports", "job_descriptions", "scans"):
        op.drop_index(f"ix_{table_name}_owner_user_id", table_name=table_name)
        op.drop_constraint(
            f"fk_{table_name}_owner_user_id_users",
            table_name,
            type_="foreignkey",
        )
        op.drop_column(table_name, "owner_user_id")

    op.drop_index(
        "ix_user_sessions_user_active",
        table_name="user_sessions",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_index("ix_user_sessions_family_id", table_name="user_sessions")
    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_table("users")
