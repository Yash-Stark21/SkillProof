"""Repository scan and evidence endpoints."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status

from app.api.auth import get_optional_principal
from app.api.dependencies import get_scan_coordinator, get_scan_service
from app.domain.auth import AuthPrincipal
from app.schemas.scan import (
    EvidencePageResponse,
    EvidenceResponse,
    ScanCreateRequest,
    ScanResponse,
)
from app.services.scan_coordinator import ScanCoordinator
from app.services.scan_service import ScanService

router = APIRouter()


@router.post("", response_model=ScanResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_scan(
    payload: ScanCreateRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    service: Annotated[ScanService, Depends(get_scan_service)],
    coordinator: Annotated[ScanCoordinator, Depends(get_scan_coordinator)],
    principal: Annotated[AuthPrincipal | None, Depends(get_optional_principal)],
) -> ScanResponse:
    scan = await service.create_scan(payload.repository_url, principal=principal)
    response.headers["Location"] = f"/api/v1/scans/{scan.id}"
    response.headers["Retry-After"] = "2"
    coordinator.schedule(background_tasks, scan.id)
    return scan


@router.get("/{scan_id}", response_model=ScanResponse)
async def get_scan(
    scan_id: UUID,
    response: Response,
    service: Annotated[ScanService, Depends(get_scan_service)],
    principal: Annotated[AuthPrincipal | None, Depends(get_optional_principal)],
) -> ScanResponse:
    scan = await service.get_scan(scan_id, principal=principal)
    if scan.status in {"queued", "running"}:
        response.headers["Retry-After"] = "2"
    return scan


@router.get("/{scan_id}/evidence", response_model=EvidencePageResponse)
async def list_scan_evidence(
    scan_id: UUID,
    service: Annotated[ScanService, Depends(get_scan_service)],
    principal: Annotated[AuthPrincipal | None, Depends(get_optional_principal)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
    canonical_skill_id: Annotated[
        str | None,
        Query(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9._-]*$"),
    ] = None,
    confidence: Annotated[list[Literal["high", "medium", "low"]] | None, Query()] = None,
    claim_eligible: bool | None = None,
) -> EvidencePageResponse:
    return await service.list_evidence(
        scan_id,
        limit=limit,
        cursor=cursor,
        canonical_skill_id=canonical_skill_id,
        confidence=confidence or [],
        claim_eligible=claim_eligible,
        principal=principal,
    )


@router.get("/{scan_id}/evidence/{evidence_id}", response_model=EvidenceResponse)
async def get_scan_evidence(
    scan_id: UUID,
    evidence_id: UUID,
    service: Annotated[ScanService, Depends(get_scan_service)],
    principal: Annotated[AuthPrincipal | None, Depends(get_optional_principal)],
) -> EvidenceResponse:
    return await service.get_evidence(scan_id, evidence_id, principal=principal)
