"""Unit checks for the unresolved-name to provider-ID identity boundary."""

from datetime import UTC, datetime

from sqlalchemy.dialects import postgresql

from app.db.repositories import _repository_alias_upsert_statement
from app.services.repository_url import normalize_github_repository_url


def test_scan_creation_upsert_can_conflict_only_with_an_unresolved_alias() -> None:
    repository = normalize_github_repository_url(
        "https://github.com/OctoCat/Reused-Name"
    )
    statement = _repository_alias_upsert_statement(
        repository,
        now=datetime(2026, 7, 26, tzinfo=UTC),
    )

    sql = " ".join(
        str(
            statement.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        ).split()
    )

    assert (
        "ON CONFLICT (provider, normalized_owner, normalized_name) "
        "WHERE provider_repository_id IS NULL DO UPDATE"
    ) in sql
    assert "provider_repository_id = excluded.provider_repository_id" not in sql.lower()
