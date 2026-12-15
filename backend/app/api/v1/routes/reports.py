"""Synchronous deterministic report endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api.auth import get_current_principal
from app.api.dependencies import get_report_service
from app.domain.auth import AuthPrincipal
from app.schemas.report import ReportCreateRequest, ReportResponse
from app.services.report_service import ReportService

router = APIRouter()


@router.post("", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
async def create_report(
    payload: ReportCreateRequest,
    response: Response,
    service: Annotated[ReportService, Depends(get_report_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> ReportResponse:
    report = await service.create_report(
        scan_id=payload.scan_id,
        job_description_id=payload.job_description_id,
        principal=principal,
    )
    response.headers["Location"] = f"/api/v1/reports/{report.id}"
    return report


@router.get("/{report_id}", response_model=ReportResponse)
async def get_report(
    report_id: UUID,
    service: Annotated[ReportService, Depends(get_report_service)],
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> ReportResponse:
    return await service.get_report(report_id, principal=principal)
