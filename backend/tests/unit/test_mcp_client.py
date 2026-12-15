"""Security and translation tests for the loopback-only MCP HTTP adapter."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx
import pytest

from app.mcp.client import (
    SkillProofApiClient,
    SkillProofApiError,
    validate_loopback_api_base_url,
)

SCAN_ID = UUID("9ec0aa44-ebac-471e-bbeb-82f34ef0fecd")
EVIDENCE_ID = UUID("4a47e339-b59b-4b4d-ad58-bfc56b4d47d2")
COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567"
CONTENT_HASH = "ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c"


def _scan() -> dict[str, Any]:
    return {
        "id": str(SCAN_ID),
        "repository": {
            "provider": "github",
            "identity": "github:octocat/example",
            "owner": "octocat",
            "name": "example",
            "url": "https://github.com/octocat/example",
        },
        "status": "queued",
        "phase": "queued",
        "commit_sha": None,
        "detector_version": "0.1.0",
        "taxonomy_version": "0.1.0",
        "redaction_version": "0.1.0",
        "evidence_contract_version": "0.1",
        "scan_policy_version": "0.1",
        "coverage": None,
        "error": None,
        "created_at": "2026-07-15T10:30:00Z",
        "started_at": None,
        "completed_at": None,
    }


def _evidence_page() -> dict[str, Any]:
    return {
        "data": [],
        "page": {"next_cursor": "opaque-next", "limit": 25},
        "scan": {
            "id": str(SCAN_ID),
            "status": "completed",
            "coverage": {"state": "partial", "reasons": ["file_count_limit_reached"]},
        },
    }


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/api/v1",
        "http://localhost.evil.example/api/v1",
        "file:///api/v1",
        "http://user:secret@127.0.0.1:8000/api/v1",
        "http://127.0.0.1:8000/api/v1?target=external",
        "http://127.0.0.1:8000/api/../admin",
    ],
)
def test_api_base_url_rejects_nonlocal_or_ambiguous_targets(url: str) -> None:
    with pytest.raises(ValueError):
        validate_loopback_api_base_url(url)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:8000/api/v1", "http://127.0.0.1:8000/api/v1/"),
        ("http://localhost:9000/custom/", "http://localhost:9000/custom/"),
        ("https://[::1]:9443/api/v1", "https://[::1]:9443/api/v1/"),
    ],
)
def test_api_base_url_accepts_only_explicit_loopback_hosts(
    url: str, expected: str
) -> None:
    assert validate_loopback_api_base_url(url) == expected


@pytest.mark.asyncio
async def test_create_scan_propagates_safe_request_and_polling_metadata() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://127.0.0.1:8000/api/v1/scans"
        assert request.headers["x-request-id"].startswith("mcp_")
        assert request.content == b'{"repository_url":"https://github.com/octocat/example"}'
        return httpx.Response(
            202,
            json=_scan(),
            headers={
                "X-Request-ID": "req_safe-123",
                "Retry-After": "2",
            },
        )

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))
    result = await client.create_scan("https://github.com/octocat/example")

    assert result.data.id == SCAN_ID
    assert result.request_id == "req_safe-123"
    assert result.retry_after_seconds == 2


@pytest.mark.asyncio
async def test_evidence_filters_preserve_opaque_cursor_and_repeated_confidence() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/v1/scans/{SCAN_ID}/evidence"
        assert list(request.url.params.multi_items()) == [
            ("limit", "25"),
            ("cursor", "opaque+/cursor=="),
            ("canonical_skill_id", "fastapi"),
            ("confidence", "high"),
            ("confidence", "medium"),
            ("claim_eligible", "true"),
        ]
        return httpx.Response(
            200,
            json=_evidence_page(),
            headers={"X-Request-ID": "req_list"},
        )

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))
    result = await client.list_evidence(
        SCAN_ID,
        limit=25,
        cursor="opaque+/cursor==",
        canonical_skill_id="fastapi",
        confidence=["high", "medium"],
        claim_eligible=True,
    )

    assert result.data.page.next_cursor == "opaque-next"
    assert result.request_id == "req_list"


@pytest.mark.asyncio
async def test_redirect_is_rejected_without_following_location() -> None:
    calls = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            307,
            headers={"Location": "https://example.com/private"},
            text="upstream-secret",
        )

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))

    with pytest.raises(SkillProofApiError) as raised:
        await client.check_health()

    assert raised.value.code == "BACKEND_REDIRECT_REJECTED"
    assert "upstream-secret" not in str(raised.value)
    assert "example.com" not in str(raised.value)
    assert calls == 1


@pytest.mark.asyncio
async def test_http_error_does_not_expose_upstream_body_or_unsafe_request_id() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            json={
                "message": "database password=hunter2",
                "traceback": "private stack",
            },
            headers={
                "X-Request-ID": "../../unsafe",
                "Retry-After": "999999",
            },
        )

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))

    with pytest.raises(SkillProofApiError) as raised:
        await client.get_scan(SCAN_ID)

    rendered = str(raised.value)
    assert raised.value.code == "BACKEND_ERROR"
    assert raised.value.request_id.startswith("mcp_")
    assert raised.value.retry_after_seconds is None
    assert "hunter2" not in rendered
    assert "traceback" not in rendered
    assert "../../unsafe" not in rendered


@pytest.mark.asyncio
async def test_timeout_is_mapped_without_transport_details() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("socket leaked secret-token", request=request)

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))

    with pytest.raises(SkillProofApiError) as raised:
        await client.get_evidence(SCAN_ID, EVIDENCE_ID)

    assert raised.value.code == "BACKEND_TIMEOUT"
    assert "secret-token" not in str(raised.value)


@pytest.mark.asyncio
async def test_connection_failure_becomes_backend_unavailable() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("socket leaked internal-host", request=request)

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))

    with pytest.raises(SkillProofApiError) as raised:
        await client.check_health()

    assert raised.value.code == "BACKEND_UNAVAILABLE"
    assert "internal-host" not in str(raised.value)


@pytest.mark.asyncio
async def test_invalid_success_payload_becomes_a_safe_protocol_error() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"secret": "do-not-echo", "status": "compromised"},
            headers={"X-Request-ID": "req_invalid"},
        )

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))

    with pytest.raises(SkillProofApiError) as raised:
        await client.check_health()

    assert raised.value.code == "BACKEND_PROTOCOL_ERROR"
    assert raised.value.request_id == "req_invalid"
    assert "do-not-echo" not in str(raised.value)


@pytest.mark.asyncio
async def test_optional_api_token_is_sent_on_scans_and_omitted_on_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SKILLPROOF_API_TOKEN", "jwt-token-value")
    seen_headers: list[tuple[str, str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append((request.url.path, request.headers.get("authorization")))
        if request.url.path.endswith("health/ready"):
            return httpx.Response(200, json={"status": "ready", "checks": {"database": "ok"}})
        return httpx.Response(202, json=_scan())

    client = SkillProofApiClient(transport=httpx.MockTransport(handler))
    await client.check_health()
    await client.create_scan("https://github.com/octocat/example")

    assert seen_headers == [
        ("/api/v1/health/ready", None),
        ("/api/v1/scans", "Bearer jwt-token-value"),
    ]


@pytest.mark.parametrize("bad_token", ["", "   ", "tok\r\nInjected: yes", "tok with space"])
def test_api_token_rejects_whitespace_and_control_characters(bad_token: str) -> None:
    with pytest.raises(ValueError, match="SKILLPROOF_API_TOKEN"):
        SkillProofApiClient(api_token=bad_token)


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [(401, "AUTH_REQUIRED"), (403, "FORBIDDEN")],
)
@pytest.mark.asyncio
async def test_auth_errors_translate_safely_without_leaking_token_or_body(
    status_code: int,
    expected_code: str,
) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={"message": "internal detail token=secret-value"},
        )

    client = SkillProofApiClient(
        api_token="secret-value",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(SkillProofApiError) as raised:
        await client.get_scan(SCAN_ID)

    assert raised.value.code == expected_code
    assert "secret-value" not in str(raised.value)
    assert "internal detail" not in str(raised.value)
