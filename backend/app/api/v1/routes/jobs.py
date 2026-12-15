"""Deterministic job-description parsing and confirmation endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api.auth import get_current_principal
from app.api.dependencies import get_job_service
from app.domain.auth import AuthPrincipal
from app.schemas.job import (
    JobDescriptionCreateRequest,
    JobDescriptionResponse,
    JobSkillReplaceRequest,
)
from app.services.job_service import JobService

router = APIRouter()


@router.post("", response_model=JobDescriptionResponse, status_code=status.HTTP_201_CREATED)
async def create_job_description(
    payload: JobDescriptionCreateRequest,
    response: Response,
    service: Annotated[JobService, Depends(get_job_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobDescriptionResponse:
    job = await service.create_job_description(
        title=payload.title,
        company=payload.company,
        text=payload.text,
        principal=principal,
    )
    response.headers["Location"] = f"/api/v1/job-descriptions/{job.id}"
    return job


@router.get("/{job_description_id}", response_model=JobDescriptionResponse)
async def get_job_description(
    job_description_id: UUID,
    service: Annotated[JobService, Depends(get_job_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobDescriptionResponse:
    return await service.get_job_description(job_description_id, principal=principal)


@router.patch(
    "/{job_description_id}/skills",
    response_model=JobDescriptionResponse,
)
async def replace_job_skills(
    job_description_id: UUID,
    payload: JobSkillReplaceRequest,
    service: Annotated[JobService, Depends(get_job_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobDescriptionResponse:
    return await service.replace_skills(
        job_description_id=job_description_id,
        expected_revision=payload.expected_revision,
        skills=payload.skills,
        principal=principal,
    )
