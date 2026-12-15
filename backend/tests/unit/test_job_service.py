"""Job-description parsing and correction service tests."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.job_context import (
    ContextImportMetadata,
    JobDescriptionRecord,
    JobRevisionConflictError,
    JobSkillInput,
    JobSkillRecord,
    ResumeSnippetRecord,
)
from app.schemas.job import JobSkillReplaceInput
from app.services.job_service import JobService

OWNER_A = AuthPrincipal(
    user_id=uuid4(),
    email="alice@example.com",
    role="user",
    session_id=uuid4(),
    family_id=uuid4(),
)
OWNER_B = AuthPrincipal(
    user_id=uuid4(),
    email="bob@example.com",
    role="user",
    session_id=uuid4(),
    family_id=uuid4(),
)
ADMIN = AuthPrincipal(
    user_id=uuid4(),
    email="admin@example.com",
    role="admin",
    session_id=uuid4(),
    family_id=uuid4(),
)


class FakeJobStore:
    def __init__(self) -> None:
        self.record: JobDescriptionRecord | None = None
        self.import_metadata: ContextImportMetadata | None = None

    async def create_job_description(
        self,
        *,
        title: str | None,
        company: str | None,
        text: str,
        parser_version: str,
        taxonomy_version: str,
        skills: list[JobSkillInput],
        import_metadata: ContextImportMetadata | None = None,
        owner_user_id: UUID | None = None,
    ) -> JobDescriptionRecord:
        now = datetime.now(UTC)
        self.import_metadata = import_metadata
        self.record = JobDescriptionRecord(
            id=uuid4(),
            title=title,
            company=company,
            text=text,
            parser_version=parser_version,
            taxonomy_version=taxonomy_version,
            revision=1,
            confirmed_revision=None,
            skills=[
                JobSkillRecord(
                    id=uuid4(),
                    canonical_skill_id=item.canonical_skill_id,
                    display_name=item.display_name,
                    requirement=item.requirement,
                    source_sentence=item.source_sentence,
                    origin=item.origin,
                )
                for item in skills
            ],
            created_at=now,
            updated_at=now,
            owner_user_id=owner_user_id,
        )
        return self.record

    async def get_job_description(
        self, job_description_id: UUID
    ) -> JobDescriptionRecord | None:
        if self.record and self.record.id == job_description_id:
            return self.record
        return None

    async def replace_job_skills(
        self,
        *,
        job_description_id: UUID,
        expected_revision: int,
        skills: list[JobSkillInput],
        owner_user_id: UUID | None = None,
        is_admin: bool = False,
    ) -> JobDescriptionRecord | None:
        if self.record is None or self.record.id != job_description_id:
            return None
        if not is_admin and (
            owner_user_id is None or self.record.owner_user_id != owner_user_id
        ):
            return None
        if self.record.revision != expected_revision:
            raise JobRevisionConflictError
        self.record = JobDescriptionRecord(
            id=self.record.id,
            title=self.record.title,
            company=self.record.company,
            text=self.record.text,
            parser_version=self.record.parser_version,
            taxonomy_version=self.record.taxonomy_version,
            revision=expected_revision + 1,
            confirmed_revision=expected_revision + 1,
            skills=[
                JobSkillRecord(
                    id=uuid4(),
                    canonical_skill_id=item.canonical_skill_id,
                    display_name=item.display_name,
                    requirement=item.requirement,
                    source_sentence=item.source_sentence,
                    origin=item.origin,
                )
                for item in skills
            ],
            created_at=self.record.created_at,
            updated_at=datetime.now(UTC),
            owner_user_id=self.record.owner_user_id,
        )
        return self.record

    async def save_resume_snippets(
        self,
        *,
        metadata: ContextImportMetadata,
        snippets: list[str],
        owner_user_id: UUID | None = None,
    ) -> list[ResumeSnippetRecord]:
        raise AssertionError("not used")


@pytest.mark.asyncio
async def test_create_job_description_parses_without_confirming() -> None:
    store = FakeJobStore()
    response = await JobService(store).create_job_description(
        title=" Backend Engineer ",
        company="Example",
        text=(
            "We require Python and FastAPI experience building reliable services. "
            "React experience is preferred for occasional frontend work."
        ),
        principal=OWNER_A,
    )

    assert store.record is not None
    assert store.record.owner_user_id == OWNER_A.user_id
    assert response.title == "Backend Engineer"
    assert response.skills_confirmed is False
    assert [
        (item.canonical_skill_id, item.requirement, item.origin)
        for item in response.skills
    ] == [
        ("python", "required", "parser"),
        ("fastapi", "required", "parser"),
        ("react", "preferred", "parser"),
    ]


@pytest.mark.asyncio
async def test_import_records_source_hash_without_changing_parser() -> None:
    store = FakeJobStore()
    text = "Python and Pytest are required for this backend engineering position."

    await JobService(store).create_job_description(
        title=None,
        company=None,
        text=text,
        principal=OWNER_A,
        import_source_id="jobs",
        import_resource_uri="jobs://approved/123",
    )

    assert store.import_metadata is not None
    assert store.import_metadata.source_id == "jobs"
    assert store.import_metadata.character_count == len(text)
    assert len(store.import_metadata.content_hash) == 64


@pytest.mark.asyncio
async def test_replace_skills_confirms_a_taxonomy_valid_revision() -> None:
    store = FakeJobStore()
    created = await JobService(store).create_job_description(
        title=None,
        company=None,
        text="Python is required for this role, with FastAPI experience highly valued.",
        principal=OWNER_A,
    )

    corrected = await JobService(store).replace_skills(
        job_description_id=created.id,
        expected_revision=1,
        skills=[
            JobSkillReplaceInput(
                canonical_skill_id="python",
                requirement="required",
                source_sentence="Python is required.",
            )
        ],
        principal=OWNER_A,
    )

    assert corrected.revision == 2
    assert corrected.skills_confirmed is True
    assert corrected.skills[0].origin == "user"
    assert corrected.skills[0].parser_version is None


@pytest.mark.asyncio
async def test_replace_skills_rejects_unknown_taxonomy_value() -> None:
    store = FakeJobStore()

    with pytest.raises(ApiError) as error:
        await JobService(store).replace_skills(
            job_description_id=uuid4(),
            expected_revision=1,
            skills=[
                JobSkillReplaceInput(
                    canonical_skill_id="kubernetes",
                    requirement="required",
                    source_sentence=None,
                )
            ],
            principal=OWNER_A,
        )

    assert error.value.code == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_job_description_enforces_owner_isolation_and_admin_access() -> None:
    store = FakeJobStore()
    service = JobService(store)
    created = await service.create_job_description(
        title="Backend",
        company=None,
        text="Python is required for this role, with FastAPI experience highly valued.",
        principal=OWNER_A,
    )

    with pytest.raises(ApiError) as get_denied:
        await service.get_job_description(created.id, principal=OWNER_B)
    assert get_denied.value.status_code == 404

    # Even with a stale expected_revision, non-owner sees 404 (not 409).
    with pytest.raises(ApiError) as patch_denied:
        await service.replace_skills(
            job_description_id=created.id,
            expected_revision=999,
            skills=[
                JobSkillReplaceInput(
                    canonical_skill_id="python",
                    requirement="required",
                    source_sentence=None,
                )
            ],
            principal=OWNER_B,
        )
    assert patch_denied.value.status_code == 404

    admin_view = await service.get_job_description(created.id, principal=ADMIN)
    assert admin_view.id == created.id
