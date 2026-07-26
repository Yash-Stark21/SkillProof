"""PostgreSQL checks for data-aware downgrade guards.

These tests use only a database whose name ends in ``_test``. They deliberately
exercise real Alembic downgrades, reconcile the inserted adversarial rows, and
return the schema to head before completing.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine, make_url

from app.core.config import get_settings

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="Set TEST_DATABASE_URL to run PostgreSQL integration tests.",
)
BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _database_identity(url: URL) -> tuple[str, int, str]:
    host = (url.host or "localhost").casefold()
    if host in {"127.0.0.1", "::1"}:
        host = "localhost"
    return host, url.port or 5432, url.database or ""


@pytest.fixture(scope="module")
def migration_database() -> Iterator[tuple[Config, Engine]]:
    assert TEST_DATABASE_URL is not None
    url = make_url(TEST_DATABASE_URL)
    if url.get_backend_name() != "postgresql":
        pytest.fail("Integration migrations require PostgreSQL.")
    if not url.database or not url.database.endswith("_test"):
        pytest.fail("Migration guard tests require a database ending in '_test'.")
    if _database_identity(url) == _database_identity(
        make_url(get_settings().database_url)
    ):
        pytest.fail("TEST_DATABASE_URL must not target the development database.")

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.upgrade(config, "head")
    engine = create_engine(url)
    try:
        yield config, engine
    finally:
        command.upgrade(config, "head")
        engine.dispose()


def _current_revision(engine: Engine) -> str:
    with engine.connect() as connection:
        return connection.scalar(sa.text("SELECT version_num FROM alembic_version"))


def test_0005_upgrade_scrubs_legacy_resume_fingerprints_without_losing_provenance(
    migration_database: tuple[Config, Engine],
) -> None:
    config, engine = migration_database
    context_import_id = uuid4()
    snippet_id = uuid4()
    command.downgrade(config, "0004_repo_identity")

    with engine.begin() as connection:
        connection.execute(
            sa.text(
                """
                INSERT INTO context_imports (
                    id, kind, source_id, resource_uri, content_hash,
                    character_count, job_description_id
                ) VALUES (
                    :id, 'resume', 'legacy-approved-resumes',
                    'resume://approved/legacy-candidate',
                    :content_hash, 321, NULL
                )
                """
            ),
            {"id": context_import_id, "content_hash": "b" * 64},
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO resume_snippets (
                    id, context_import_id, text, content_hash
                ) VALUES (
                    :id, :context_import_id, 'Selected legacy line.',
                    :content_hash
                )
                """
            ),
            {
                "id": snippet_id,
                "context_import_id": context_import_id,
                "content_hash": "a" * 64,
            },
        )

    try:
        command.upgrade(config, "head")
        assert _current_revision(engine) == "0005_context_privacy"
        with engine.connect() as connection:
            import_row = connection.execute(
                sa.text(
                    """
                    SELECT source_id, resource_uri, content_hash, character_count
                    FROM context_imports
                    WHERE id = :id
                    """
                ),
                {"id": context_import_id},
            ).one()
            snippet_row = connection.execute(
                sa.text(
                    """
                    SELECT context_import_id, text, content_hash
                    FROM resume_snippets
                    WHERE id = :id
                    """
                ),
                {"id": snippet_id},
            ).one()

        assert import_row.source_id == "legacy-approved-resumes"
        assert import_row.resource_uri == "resume://approved/legacy-candidate"
        assert import_row.content_hash is None
        assert import_row.character_count is None
        assert snippet_row.context_import_id == context_import_id
        assert snippet_row.text == "Selected legacy line."
        assert snippet_row.content_hash == "a" * 64
    finally:
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "DELETE FROM resume_snippets WHERE context_import_id = :id"
                ),
                {"id": context_import_id},
            )
            connection.execute(
                sa.text("DELETE FROM context_imports WHERE id = :id"),
                {"id": context_import_id},
            )
        command.upgrade(config, "head")


def test_0005_downgrade_rejects_privacy_minimized_resume_rows(
    migration_database: tuple[Config, Engine],
) -> None:
    config, engine = migration_database
    context_import_id = uuid4()
    snippet_id = uuid4()

    with engine.begin() as connection:
        connection.execute(
            sa.text(
                """
                INSERT INTO context_imports (
                    id, kind, source_id, resource_uri, content_hash,
                    character_count, job_description_id
                ) VALUES (
                    :id, 'resume', 'approved-resumes',
                    'resume://approved/candidate', NULL, NULL, NULL
                )
                """
            ),
            {"id": context_import_id},
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO resume_snippets (
                    id, context_import_id, text, content_hash
                ) VALUES (
                    :id, :context_import_id, 'Selected evidence-backed line.',
                    :content_hash
                )
                """
            ),
            {
                "id": snippet_id,
                "context_import_id": context_import_id,
                "content_hash": "a" * 64,
            },
        )

    try:
        with pytest.raises(RuntimeError, match="intentionally never persisted"):
            command.downgrade(config, "0004_repo_identity")
        assert _current_revision(engine) == "0005_context_privacy"
    finally:
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "DELETE FROM resume_snippets WHERE context_import_id = :id"
                ),
                {"id": context_import_id},
            )
            connection.execute(
                sa.text("DELETE FROM context_imports WHERE id = :id"),
                {"id": context_import_id},
            )

    command.downgrade(config, "0004_repo_identity")
    assert _current_revision(engine) == "0004_repo_identity"
    command.upgrade(config, "head")
    assert _current_revision(engine) == "0005_context_privacy"


def test_0004_downgrade_rejects_repository_alias_conflicts(
    migration_database: tuple[Config, Engine],
) -> None:
    config, engine = migration_database
    first_id = uuid4()
    second_id = uuid4()
    command.downgrade(config, "0004_repo_identity")

    with engine.begin() as connection:
        for repository_id, provider_repository_id in (
            (first_id, 8_100_001),
            (second_id, 8_100_002),
        ):
            connection.execute(
                sa.text(
                    """
                    INSERT INTO repositories (
                        id, provider, provider_repository_id,
                        normalized_owner, normalized_name,
                        display_owner, display_name, canonical_url
                    ) VALUES (
                        :id, 'github', :provider_repository_id,
                        'renamed-owner', 'shared-alias',
                        'Renamed-Owner', 'Shared-Alias',
                        'https://github.com/Renamed-Owner/Shared-Alias'
                    )
                    """
                ),
                {
                    "id": repository_id,
                    "provider_repository_id": provider_repository_id,
                },
            )

    try:
        with pytest.raises(RuntimeError, match="Reconcile, merge, or delete"):
            command.downgrade(config, "0003_reports_and_claims")
        assert _current_revision(engine) == "0004_repo_identity"
    finally:
        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM repositories WHERE id IN (:first, :second)"),
                {"first": first_id, "second": second_id},
            )

    command.downgrade(config, "0003_reports_and_claims")
    assert _current_revision(engine) == "0003_reports_and_claims"
    command.upgrade(config, "head")
    assert _current_revision(engine) == "0005_context_privacy"
