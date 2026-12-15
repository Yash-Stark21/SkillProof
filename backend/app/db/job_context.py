"""SQLAlchemy persistence for deterministic job and context-import workflows."""

from __future__ import annotations

import hashlib
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.context_models import ContextImport, JobDescription, JobSkill, ResumeSnippet
from app.domain.job_context import (
    ContextImportMetadata,
    JobContextStore,
    JobDescriptionRecord,
    JobRevisionConflictError,
    JobSkillInput,
    JobSkillRecord,
    ResumeSnippetRecord,
)


class SqlAlchemyJobContextStore(JobContextStore):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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
        async with self.session.begin():
            job = JobDescription(
                owner_user_id=owner_user_id,
                title=title,
                company=company,
                text=text,
                parser_version=parser_version,
                taxonomy_version=taxonomy_version,
                revision=1,
                confirmed_revision=None,
            )
            self.session.add(job)
            await self.session.flush()
            stored_skills = _new_skills(job.id, 1, skills)
            self.session.add_all(stored_skills)
            if import_metadata is not None:
                self.session.add(
                    ContextImport(
                        owner_user_id=owner_user_id,
                        kind="job_description",
                        source_id=import_metadata.source_id,
                        resource_uri=import_metadata.resource_uri,
                        content_hash=import_metadata.content_hash,
                        character_count=import_metadata.character_count,
                        job_description_id=job.id,
                        retrieved_at=import_metadata.retrieved_at,
                    )
                )
            await self.session.flush()
        return _job_record(job, stored_skills)

    async def get_job_description(
        self, job_description_id: UUID
    ) -> JobDescriptionRecord | None:
        job = await self.session.get(JobDescription, job_description_id)
        if job is None:
            return None
        skills = await self._current_skills(job)
        return _job_record(job, skills)

    async def replace_job_skills(
        self,
        *,
        job_description_id: UUID,
        expected_revision: int,
        skills: list[JobSkillInput],
        owner_user_id: UUID | None = None,
        is_admin: bool = False,
    ) -> JobDescriptionRecord | None:
        async with self.session.begin():
            statement = (
                select(JobDescription)
                .where(JobDescription.id == job_description_id)
                .with_for_update()
            )
            job = (await self.session.execute(statement)).scalar_one_or_none()
            if job is None:
                return None
            if not is_admin and (owner_user_id is None or job.owner_user_id != owner_user_id):
                return None
            if job.revision != expected_revision:
                raise JobRevisionConflictError
            job.revision += 1
            job.confirmed_revision = job.revision
            stored_skills = _new_skills(job.id, job.revision, skills)
            self.session.add_all(stored_skills)
            await self.session.flush()
        return _job_record(job, stored_skills)

    async def save_resume_snippets(
        self,
        *,
        metadata: ContextImportMetadata,
        snippets: list[str],
        owner_user_id: UUID | None = None,
    ) -> list[ResumeSnippetRecord]:
        async with self.session.begin():
            imported = ContextImport(
                owner_user_id=owner_user_id,
                kind="resume",
                source_id=metadata.source_id,
                resource_uri=metadata.resource_uri,
                content_hash=metadata.content_hash,
                character_count=metadata.character_count,
                job_description_id=None,
                retrieved_at=metadata.retrieved_at,
            )
            self.session.add(imported)
            await self.session.flush()
            stored = [
                ResumeSnippet(
                    context_import_id=imported.id,
                    text=text,
                    content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
                for text in snippets
            ]
            self.session.add_all(stored)
            await self.session.flush()
        return [
            ResumeSnippetRecord(
                id=item.id,
                source_id=metadata.source_id,
                resource_uri=metadata.resource_uri,
                text=item.text,
                content_hash=item.content_hash,
                created_at=item.created_at,
            )
            for item in stored
        ]

    async def _current_skills(self, job: JobDescription) -> list[JobSkill]:
        statement = (
            select(JobSkill)
            .where(
                JobSkill.job_description_id == job.id,
                JobSkill.revision == job.revision,
            )
            .order_by(JobSkill.canonical_skill_id, JobSkill.requirement)
        )
        return list((await self.session.scalars(statement)).all())


def _new_skills(
    job_description_id: UUID,
    revision: int,
    skills: list[JobSkillInput],
) -> list[JobSkill]:
    return [
        JobSkill(
            job_description_id=job_description_id,
            revision=revision,
            canonical_skill_id=item.canonical_skill_id,
            display_name=item.display_name,
            requirement=item.requirement,
            source_sentence=item.source_sentence,
            origin=item.origin,
        )
        for item in skills
    ]


def _job_record(
    job: JobDescription,
    skills: list[JobSkill],
) -> JobDescriptionRecord:
    return JobDescriptionRecord(
        id=job.id,
        title=job.title,
        company=job.company,
        text=job.text,
        parser_version=job.parser_version,
        taxonomy_version=job.taxonomy_version,
        revision=job.revision,
        confirmed_revision=job.confirmed_revision,
        skills=[
            JobSkillRecord(
                id=item.id,
                canonical_skill_id=item.canonical_skill_id,
                display_name=item.display_name,
                requirement=item.requirement,
                source_sentence=item.source_sentence,
                origin=item.origin,
            )
            for item in skills
        ],
        created_at=job.created_at,
        updated_at=job.updated_at,
        owner_user_id=job.owner_user_id,
    )
