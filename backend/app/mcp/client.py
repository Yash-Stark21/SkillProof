"""Loopback-only asynchronous client for the SkillProof FastAPI service."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ValidationError

from app.mcp.schemas import HealthResponse
from app.schemas.scan import EvidencePageResponse, EvidenceResponse, ScanResponse

DEFAULT_API_BASE_URL = "http://127.0.0.1:8000/api/v1"
DEFAULT_TIMEOUT_SECONDS = 10.0
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_MAX_RETRY_AFTER_SECONDS = 3600
_ModelT = TypeVar("_ModelT", bound=BaseModel)
QueryValue = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class ApiResult[ResultModelT: BaseModel]:
    """A validated API model plus safe response metadata."""

    data: ResultModelT
    request_id: str
    retry_after_seconds: int | None


class SkillProofApiError(RuntimeError):
    """A safe, body-free error suitable for an MCP execution result."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        request_id: str,
        retry_after_seconds: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.request_id = request_id
        self.retry_after_seconds = retry_after_seconds
        suffix = f" request_id={request_id}"
        if retry_after_seconds is not None:
            suffix += f" retry_after_seconds={retry_after_seconds}"
        super().__init__(f"{code}: {message}{suffix}")


def validate_loopback_api_base_url(value: str) -> str:
    """Validate and normalize the administrator-controlled local API base URL."""

    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("SKILLPROOF_API_BASE_URL must use http or https.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("SKILLPROOF_API_BASE_URL must not contain credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("SKILLPROOF_API_BASE_URL must not contain a query or fragment.")
    if parsed.hostname is None or not _is_loopback_host(parsed.hostname):
        raise ValueError("SKILLPROOF_API_BASE_URL must target a loopback host.")
    if "\\" in parsed.path or any(part == ".." for part in parsed.path.split("/")):
        raise ValueError("SKILLPROOF_API_BASE_URL contains an invalid path.")
    return value.rstrip("/") + "/"


def _is_loopback_host(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _safe_request_id(value: str | None, fallback: str) -> str:
    if value is not None and _REQUEST_ID_PATTERN.fullmatch(value):
        return value
    return fallback


def _retry_after_seconds(value: str | None) -> int | None:
    if value is None or not value.isascii() or not value.isdecimal():
        return None
    seconds = int(value)
    if seconds > _MAX_RETRY_AFTER_SECONDS:
        return None
    return seconds


def _validate_api_token(value: str | None) -> str | None:
    if value is None:
        return None
    if (
        not value
        or not value.strip()
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError("SKILLPROOF_API_TOKEN must be a non-empty token without whitespace.")
    return value


class SkillProofApiClient:
    """Stateless HTTP adapter with a fixed set of SkillProof API operations."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_token: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("The SkillProof API timeout must be greater than zero.")
        configured_url = (
            base_url
            if base_url is not None
            else os.environ.get("SKILLPROOF_API_BASE_URL", DEFAULT_API_BASE_URL)
        )
        self.base_url = validate_loopback_api_base_url(configured_url)
        raw_token = (
            api_token
            if api_token is not None
            else (os.environ.get("SKILLPROOF_API_TOKEN") or None)
        )
        self._api_token = _validate_api_token(raw_token)
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def check_health(self) -> ApiResult[HealthResponse]:
        return await self._request_model(
            "GET", "health/ready", HealthResponse, include_auth=False
        )

    async def create_scan(self, repository_url: str) -> ApiResult[ScanResponse]:
        return await self._request_model(
            "POST",
            "scans",
            ScanResponse,
            json={"repository_url": repository_url},
        )

    async def get_scan(self, scan_id: UUID) -> ApiResult[ScanResponse]:
        return await self._request_model("GET", f"scans/{scan_id}", ScanResponse)

    async def list_evidence(
        self,
        scan_id: UUID,
        *,
        limit: int,
        cursor: str | None,
        canonical_skill_id: str | None,
        confidence: list[str],
        claim_eligible: bool | None,
    ) -> ApiResult[EvidencePageResponse]:
        params: list[tuple[str, QueryValue]] = [("limit", str(limit))]
        if cursor is not None:
            params.append(("cursor", cursor))
        if canonical_skill_id is not None:
            params.append(("canonical_skill_id", canonical_skill_id))
        params.extend(("confidence", item) for item in confidence)
        if claim_eligible is not None:
            params.append(("claim_eligible", str(claim_eligible).lower()))
        return await self._request_model(
            "GET",
            f"scans/{scan_id}/evidence",
            EvidencePageResponse,
            params=params,
        )

    async def get_evidence(
        self, scan_id: UUID, evidence_id: UUID
    ) -> ApiResult[EvidenceResponse]:
        return await self._request_model(
            "GET",
            f"scans/{scan_id}/evidence/{evidence_id}",
            EvidenceResponse,
        )

    async def _request_model(
        self,
        method: str,
        path: str,
        model: type[_ModelT],
        *,
        params: list[tuple[str, QueryValue]] | None = None,
        json: dict[str, Any] | None = None,
        include_auth: bool = True,
    ) -> ApiResult[_ModelT]:
        outbound_request_id = f"mcp_{uuid4().hex}"
        headers = {
            "Accept": "application/json",
            "X-Request-ID": outbound_request_id,
        }
        if include_auth and self._api_token is not None:
            headers["Authorization"] = f"Bearer {self._api_token}"
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
                headers=headers,
            ) as client:
                response = await client.request(
                    method,
                    path,
                    params=httpx.QueryParams(params) if params is not None else None,
                    json=json,
                )
        except httpx.TimeoutException as error:
            raise SkillProofApiError(
                code="BACKEND_TIMEOUT",
                message="The local SkillProof API request timed out.",
                request_id=outbound_request_id,
            ) from error
        except httpx.RequestError as error:
            raise SkillProofApiError(
                code="BACKEND_UNAVAILABLE",
                message="The local SkillProof API is unavailable.",
                request_id=outbound_request_id,
            ) from error

        request_id = _safe_request_id(
            response.headers.get("X-Request-ID"),
            outbound_request_id,
        )
        retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
        if 300 <= response.status_code < 400:
            raise SkillProofApiError(
                code="BACKEND_REDIRECT_REJECTED",
                message="The local SkillProof API returned a redirect.",
                request_id=request_id,
            )
        if response.is_error:
            code, message = _safe_http_error(response.status_code)
            raise SkillProofApiError(
                code=code,
                message=message,
                request_id=request_id,
                retry_after_seconds=retry_after,
            )

        try:
            payload = response.json()
            validated = model.model_validate(payload)
        except (ValueError, ValidationError) as error:
            raise SkillProofApiError(
                code="BACKEND_PROTOCOL_ERROR",
                message="The local SkillProof API returned an invalid response.",
                request_id=request_id,
            ) from error
        return ApiResult(
            data=validated,
            request_id=request_id,
            retry_after_seconds=retry_after,
        )


def _safe_http_error(status_code: int) -> tuple[str, str]:
    if status_code == 400:
        return "INVALID_REQUEST", "SkillProof rejected the request."
    if status_code == 401:
        return "AUTH_REQUIRED", "SkillProof requires valid authentication for this operation."
    if status_code == 403:
        return "FORBIDDEN", "SkillProof denied access to this operation."
    if status_code == 404:
        return "RESOURCE_NOT_FOUND", "The requested SkillProof resource was not found."
    if status_code == 409:
        return "SCAN_NOT_COMPLETE", "The scan is not ready for this operation."
    if status_code == 422:
        return "VALIDATION_ERROR", "SkillProof rejected one or more request fields."
    if status_code == 429:
        return "RATE_LIMITED", "The local SkillProof API rate limit was reached."
    if status_code == 503:
        return "BACKEND_UNAVAILABLE", "The local SkillProof API is not ready."
    return "BACKEND_ERROR", "The local SkillProof API could not complete the request."
