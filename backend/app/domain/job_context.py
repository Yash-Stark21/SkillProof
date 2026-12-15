"""Persistence-neutral records and ports for job and context-import workflows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class JobSkillInput:
    canonical_skill_id: str
    display_name: str
    requirement: str
    source_sentence: str | None
    origin: str


@dataclass(frozen=True, slots=True)
class JobSkillRecord:
    id: UUID
    canonical_skill_id: str
    display_name: str
    requirement: str
    source_sentence: str | None
    origin: str


@dataclass(frozen=True, slots=True)
class JobDescriptionRecord:
    id: UUID
    title: str | None
    company: str | None
    text: str
    parser_version: str
    taxonomy_version: str
    revision: int
    confirmed_revision: int | None
    skills: list[JobSkillRecord]
    created_at: datetime
    updated_at: datetime
    owner_user_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ContextImportMetadata:
    source_id: str
    resource_uri: str
    content_hash: str | None
    character_count: int | None
    retrieved_at: datetime


@dataclass(frozen=True, slots=True)
class ResumeSnippetRecord:
    id: UUID
    source_id: str
    resource_uri: str
    text: str
    content_hash: str
    created_at: datetime


class JobContextStore(Protocol):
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
    ) -> JobDescriptionRecord: ...

    async def get_job_description(
        self, job_description_id: UUID
    ) -> JobDescriptionRecord | None: ...

    async def replace_job_skills(
        self,
        *,
        job_description_id: UUID,
        expected_revision: int,
        skills: list[JobSkillInput],
        owner_user_id: UUID | None = None,
        is_admin: bool = False,
    ) -> JobDescriptionRecord | None: ...

    async def save_resume_snippets(
        self,
        *,
        metadata: ContextImportMetadata,
        snippets: list[str],
        owner_user_id: UUID | None = None,
    ) -> list[ResumeSnippetRecord]: ...


class JobRevisionConflictError(RuntimeError):
    pass
