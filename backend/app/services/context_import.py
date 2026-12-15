"""User-controlled imports from approved read-only MCP resources."""

from __future__ import annotations

import re
from collections.abc import Callable
from uuid import UUID

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.context import (
    ContextImportPurpose,
    ContextSource,
    ContextSourceError,
    ContextSourceRegistry,
)
from app.domain.job_context import ContextImportMetadata, JobContextStore
from app.schemas.context import (
    ContextResourcePageResponse,
    ContextResourceResponse,
    ContextSourceResponse,
    ResumePreviewResponse,
    ResumeSnippetResponse,
)
from app.schemas.job import JobDescriptionResponse
from app.services.context_preview import ResumePreviewStore, select_resume_snippets
from app.services.job_service import JobService


class ContextImportService:
    def __init__(
        self,
        *,
        enabled: bool,
        registry: ContextSourceRegistry,
        previews: ResumePreviewStore,
        job_service: JobService,
        store: JobContextStore,
        redact: Callable[[str], str],
    ) -> None:
        self.enabled = enabled
        self.registry = registry
        self.previews = previews
        self.job_service = job_service
        self.store = store
        self.redact = redact

    def list_sources(self) -> list[ContextSourceResponse]:
        self._require_enabled()
        return [
            ContextSourceResponse(
                id=item.id,
                name=self._metadata(item.name, 100) or "Unnamed source",
                purposes=list(item.purposes),
            )
            for item in self.registry.list_sources()
        ]

    async def list_resources(
        self,
        *,
        source_id: str,
        cursor: str | None,
    ) -> ContextResourcePageResponse:
        source = self._source(source_id)
        try:
            page = await source.list_resources(cursor)
        except ContextSourceError as error:
            raise _api_error(error) from error
        return ContextResourcePageResponse(
            data=[
                ContextResourceResponse(
                    uri=self._resource_uri(item.uri, from_source=True),
                    name=self._metadata(item.name, 500) or "Unnamed resource",
                    title=self._metadata(item.title, 2_000),
                    description=self._metadata(item.description, 2_000),
                    mime_type=self._metadata(item.mime_type, 500),
                )
                for item in page.data
            ],
            next_cursor=page.next_cursor,
        )

    async def import_job_description(
        self,
        *,
        source_id: str,
        resource_uri: str,
        title: str | None,
        company: str | None,
        principal: AuthPrincipal,
    ) -> JobDescriptionResponse:
        resource_uri = self._resource_uri(resource_uri, from_source=False)
        text = await self._read_text(
            source_id,
            resource_uri,
            purpose=ContextImportPurpose.JOB,
        )
        return await self.job_service.create_job_description(
            title=title,
            company=company,
            text=text,
            principal=principal,
            import_source_id=source_id,
            import_resource_uri=resource_uri,
        )

    async def preview_resume(
        self,
        *,
        source_id: str,
        resource_uri: str,
        principal: AuthPrincipal,
    ) -> ResumePreviewResponse:
        resource_uri = self._resource_uri(resource_uri, from_source=False)
        text = await self._read_text(
            source_id,
            resource_uri,
            purpose=ContextImportPurpose.RESUME,
        )
        try:
            preview = await self.previews.create(
                source_id=source_id,
                resource_uri=resource_uri,
                sanitized_text=text,
                owner_user_id=principal.user_id,
            )
        except ValueError as error:
            raise ApiError(
                status_code=422,
                code="INVALID_CONTEXT_RESOURCE",
                message=str(error),
            ) from error
        return ResumePreviewResponse(
            id=preview.id,
            source_id=preview.source_id,
            resource_uri=preview.resource_uri,
            text=preview.text,
            content_hash=preview.content_hash,
            created_at=preview.created_at,
            expires_at=preview.expires_at,
        )

    async def save_resume_snippets(
        self,
        *,
        preview_id: UUID,
        selections: list[tuple[int, int]],
        principal: AuthPrincipal,
    ) -> list[ResumeSnippetResponse]:
        self._require_enabled()
        preview = await self.previews.consume(
            preview_id,
            owner_user_id=principal.user_id,
            is_admin=(principal.role == "admin"),
        )
        if preview is None:
            raise ApiError(
                status_code=404,
                code="RESUME_PREVIEW_EXPIRED",
                message="The resume preview was not found or has expired.",
            )
        try:
            snippets = select_resume_snippets(preview.text, selections)
        except ValueError as error:
            raise ApiError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=str(error),
            ) from error
        records = await self.store.save_resume_snippets(
            metadata=ContextImportMetadata(
                source_id=preview.source_id,
                resource_uri=preview.resource_uri,
                content_hash=None,
                character_count=None,
                retrieved_at=preview.created_at,
            ),
            snippets=snippets,
            owner_user_id=principal.user_id,
        )
        return [
            ResumeSnippetResponse(
                id=item.id,
                source_id=item.source_id,
                resource_uri=item.resource_uri,
                text=item.text,
                content_hash=item.content_hash,
                created_at=item.created_at,
            )
            for item in records
        ]

    async def _read_text(
        self,
        source_id: str,
        resource_uri: str,
        *,
        purpose: ContextImportPurpose,
    ) -> str:
        source = self._source(source_id)
        if not source.allows_import(resource_uri, purpose):
            raise ApiError(
                status_code=422,
                code="CONTEXT_RESOURCE_NOT_ALLOWED",
                message="The requested resource is not approved for this import purpose.",
            )
        try:
            document = await source.read_resource(resource_uri)
        except ContextSourceError as error:
            raise _api_error(error) from error
        return self.redact(document.text)

    def _metadata(self, value: str | None, maximum: int) -> str | None:
        if value is None:
            return None
        redacted = self.redact(value)
        without_controls = re.sub(r"[\x00-\x1f\x7f]", " ", redacted)
        return without_controls[:maximum]

    def _resource_uri(self, value: str, *, from_source: bool) -> str:
        invalid = (
            not value
            or len(value) > 2_048
            or any(ord(character) < 32 for character in value)
            or self.redact(value) != value
        )
        if invalid:
            raise ApiError(
                status_code=502 if from_source else 422,
                code=(
                    "CONTEXT_SOURCE_PROTOCOL_ERROR"
                    if from_source
                    else "CONTEXT_RESOURCE_NOT_ALLOWED"
                ),
                message=(
                    "The MCP context source returned an unsafe resource URI."
                    if from_source
                    else "The requested resource URI is not allowed."
                ),
            )
        return value

    def _source(self, source_id: str) -> ContextSource:
        self._require_enabled()
        source = self.registry.get_source(source_id)
        if source is None:
            raise ApiError(
                status_code=404,
                code="CONTEXT_SOURCE_NOT_FOUND",
                message="The requested context source is not configured.",
            )
        return source

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise ApiError(
                status_code=404,
                code="FEATURE_DISABLED",
                message="MCP context imports are disabled.",
            )


def _api_error(error: ContextSourceError) -> ApiError:
    status = 422 if error.code in {
        "CONTEXT_RESOURCE_NOT_ALLOWED",
        "CONTEXT_RESOURCE_TOO_LARGE",
        "INVALID_CONTEXT_RESOURCE",
        "UNSUPPORTED_CONTEXT_RESOURCE",
    } else 502
    return ApiError(status_code=status, code=error.code, message=error.message)
