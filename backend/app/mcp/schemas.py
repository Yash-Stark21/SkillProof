"""Typed HTTP and MCP output contracts for the local adapter."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.scan import EvidencePageResponse, EvidenceResponse, ScanResponse

SafeRequestId = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
]
ScanResourceUri = Annotated[
    str,
    Field(
        pattern=(
            r"^skillproof://scans/"
            r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$"
        )
    ),
]
EvidenceResourceUri = Annotated[
    str,
    Field(
        pattern=(
            r"^skillproof://scans/"
            r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/evidence/"
            r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$"
        )
    ),
]


class HealthResponse(BaseModel):
    """The FastAPI readiness response consumed by the MCP adapter."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready"]
    checks: dict[str, str]


class McpHealthResult(HealthResponse):
    """Structured result for ``check_skillproof_health``."""

    request_id: SafeRequestId


class McpScanResult(ScanResponse):
    """Structured scan result with MCP polling and resource metadata."""

    request_id: SafeRequestId
    retry_after_seconds: int | None = Field(default=None, ge=0, le=3600)
    resource_uri: ScanResourceUri


class McpEvidencePageResult(EvidencePageResponse):
    """Structured evidence page with the originating API request ID."""

    request_id: SafeRequestId


class McpEvidenceResult(EvidenceResponse):
    """Structured exact evidence result with its stable resource URI."""

    request_id: SafeRequestId
    resource_uri: EvidenceResourceUri


class ScanResourceDocument(BaseModel):
    """JSON document returned by a scan MCP resource."""

    request_id: SafeRequestId
    retry_after_seconds: int | None = Field(default=None, ge=0, le=3600)
    scan: ScanResponse


class EvidenceResourceDocument(BaseModel):
    """JSON document returned by an exact-evidence MCP resource."""

    request_id: SafeRequestId
    evidence: EvidenceResponse
