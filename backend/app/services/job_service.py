"""Deterministic job-description parsing and correction use cases."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import UUID

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.job_context import (
    ContextImportMetadata,
    JobContextStore,
    JobDescriptionRecord,
    JobRevisionConflictError,
    JobSkillInput,
)
from app.domain.policy import TAXONOMY_VERSION
from app.schemas.job import (
    JobDescriptionResponse,
    JobSkillReplaceInput,
    JobSkillResponse,
)
from app.services.authz import can_access_owned_resource
from app.services.job_parser import PARSER_VERSION, parse_job_skills, taxonomy_display_name


class JobService:
    def __init__(self, store: JobContextStore) -> None:
        self.store = store

    async def create_job_description(
        self,
        *,
        title: str | None,
        company: str | None,
        text: str,
        principal: AuthPrincipal,
        import_source_id: str | None = None,
        import_resource_uri: str | None = None,
    ) -> JobDescriptionResponse:
        _validate_text(text)
        parsed = parse_job_skills(text)
        metadata = None
        if import_source_id is not None and import_resource_uri is not None:
            metadata = ContextImportMetadata(
                source_id=import_source_id,
                resource_uri=import_resource_uri,
                content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                character_count=len(text),
                retrieved_at=datetime.now(UTC),
            )
        record = await self.store.create_job_description(
            title=_blank_to_none(title),
            company=_blank_to_none(company),
            text=text,
            parser_version=PARSER_VERSION,
            taxonomy_version=TAXONOMY_VERSION,
            skills=[
                JobSkillInput(
                    canonical_skill_id=item.canonical_skill_id,
                    display_name=item.display_name,
                    requirement=item.requirement,
                    source_sentence=item.source_sentence,
                    origin="parser",
                )
                for item in parsed
            ],
            import_metadata=metadata,
            owner_user_id=principal.user_id,
        )
        return serialize_job_description(record)

    async def get_job_description(
        self,
        job_description_id: UUID,
        *,
        principal: AuthPrincipal,
    ) -> JobDescriptionResponse:
        record = await self.store.get_job_description(job_description_id)
        if record is None or not can_access_owned_resource(principal, record.owner_user_id):
            raise ApiError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="The requested job description could not be found.",
            )
        return serialize_job_description(record)

    async def replace_skills(
        self,
        *,
        job_description_id: UUID,
        expected_revision: int,
        skills: list[JobSkillReplaceInput],
        principal: AuthPrincipal,
    ) -> JobDescriptionResponse:
        seen: set[tuple[str, str]] = set()
        replacements: list[JobSkillInput] = []
        invalid: list[str] = []
        for item in skills:
            display_name = taxonomy_display_name(item.canonical_skill_id)
            if display_name is None:
                invalid.append(item.canonical_skill_id)
                continue
            key = (item.canonical_skill_id, item.requirement)
            if key in seen:
                raise ApiError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="The corrected skill list contains duplicates.",
                )
            seen.add(key)
            replacements.append(
                JobSkillInput(
                    canonical_skill_id=item.canonical_skill_id,
                    display_name=display_name,
                    requirement=item.requirement,
                    source_sentence=item.source_sentence,
                    origin="user",
                )
            )
        if invalid:
            raise ApiError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="One or more skills are outside taxonomy 0.1.",
                details={"unsupported_skills": sorted(set(invalid))},
            )
        try:
            record = await self.store.replace_job_skills(
                job_description_id=job_description_id,
                expected_revision=expected_revision,
                skills=replacements,
                owner_user_id=principal.user_id,
                is_admin=(principal.role == "admin"),
            )
        except JobRevisionConflictError as error:
            raise ApiError(
                status_code=409,
                code="RESOURCE_VERSION_CONFLICT",
                message="The job description was changed by another request.",
            ) from error
        if record is None or not can_access_owned_resource(principal, record.owner_user_id):
            raise ApiError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="The requested job description could not be found.",
            )
        return serialize_job_description(record)


def serialize_job_description(record: JobDescriptionRecord) -> JobDescriptionResponse:
    return JobDescriptionResponse(
        id=record.id,
        title=record.title,
        company=record.company,
        text=record.text,
        parser_version=record.parser_version,
        revision=record.revision,
        skills_confirmed=record.confirmed_revision == record.revision,
        skills=[
            JobSkillResponse(
                id=item.id,
                canonical_skill_id=item.canonical_skill_id,
                display_name=item.display_name,
                requirement=item.requirement,
                source_sentence=item.source_sentence,
                origin=item.origin,
                parser_version=record.parser_version if item.origin == "parser" else None,
            )
            for item in record.skills
        ],
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _validate_text(text: str) -> None:
    if not text.strip() or not 50 <= len(text) <= 20_000:
        raise ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Job description text must contain 50 through 20,000 characters.",
        )


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None
