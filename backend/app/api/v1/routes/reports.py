"""Synchronous deterministic report endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import get_report_service
from app.schemas.report import ReportCreateRequest, ReportResponse
from app.services.report_service import ReportService

router = APIRouter()


@router.post("", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
async def create_report(
    payload: ReportCreateRequest,
    response: Response,
    service: Annotated[ReportService, Depends(get_report_service)],
) -> ReportResponse:
    report = await service.create_report(
        scan_id=payload.scan_id,
        job_description_id=payload.job_description_id,
    )
    response.headers["Location"] = f"/api/v1/reports/{report.id}"
    return report


@router.get("/{report_id}", response_model=ReportResponse)
async def get_report(
    report_id: UUID,
    service: Annotated[ReportService, Depends(get_report_service)],
) -> ReportResponse:
    return await service.get_report(report_id)
