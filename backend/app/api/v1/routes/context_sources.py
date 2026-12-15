"""Feature-gated read-only MCP context import endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.auth import get_current_principal
from app.api.dependencies import get_context_import_service
from app.api.local_access import require_loopback_peer
from app.domain.auth import AuthPrincipal
from app.schemas.context import (
    ContextImportRequest,
    ContextResourcePageResponse,
    ContextSourceResponse,
    JobDescriptionImportRequest,
    ResumePreviewResponse,
    ResumeSnippetCreateRequest,
    ResumeSnippetResponse,
)
from app.schemas.job import JobDescriptionResponse
from app.services.context_import import ContextImportService

router = APIRouter(
    dependencies=[Depends(require_loopback_peer), Depends(get_current_principal)]
)


@router.get("/context-sources", response_model=list[ContextSourceResponse])
async def list_context_sources(
    service: Annotated[ContextImportService, Depends(get_context_import_service)],
) -> list[ContextSourceResponse]:
    return service.list_sources()


@router.get(
    "/context-sources/{source_id}/resources",
    response_model=ContextResourcePageResponse,
)
async def list_context_resources(
    source_id: str,
    service: Annotated[ContextImportService, Depends(get_context_import_service)],
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> ContextResourcePageResponse:
    return await service.list_resources(source_id=source_id, cursor=cursor)


@router.post(
    "/job-descriptions/import",
    response_model=JobDescriptionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_job_description(
    payload: JobDescriptionImportRequest,
    response: Response,
    service: Annotated[ContextImportService, Depends(get_context_import_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobDescriptionResponse:
    job = await service.import_job_description(
        source_id=payload.source_id,
        resource_uri=payload.resource_uri,
        title=payload.title,
        company=payload.company,
        principal=principal,
    )
    response.headers["Location"] = f"/api/v1/job-descriptions/{job.id}"
    return job


@router.post(
    "/resume-contexts/preview",
    response_model=ResumePreviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def preview_resume_context(
    payload: ContextImportRequest,
    response: Response,
    service: Annotated[ContextImportService, Depends(get_context_import_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> ResumePreviewResponse:
    preview = await service.preview_resume(
        source_id=payload.source_id,
        resource_uri=payload.resource_uri,
        principal=principal,
    )
    response.headers["Cache-Control"] = "no-store"
    return preview


@router.post(
    "/resume-contexts/{preview_id}/snippets",
    response_model=list[ResumeSnippetResponse],
    status_code=status.HTTP_201_CREATED,
)
async def save_resume_snippets(
    preview_id: UUID,
    payload: ResumeSnippetCreateRequest,
    service: Annotated[ContextImportService, Depends(get_context_import_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> list[ResumeSnippetResponse]:
    return await service.save_resume_snippets(
        preview_id=preview_id,
        selections=[
            (selection.start_line, selection.end_line)
            for selection in payload.selections
        ],
        principal=principal,
    )
