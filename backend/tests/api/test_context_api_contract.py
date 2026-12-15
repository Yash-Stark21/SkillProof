"""HTTP contracts for job correction and feature-gated MCP context imports."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_principal
from app.api.dependencies import (
    get_auth_verifier_service,
    get_context_import_service,
    get_job_service,
)
from app.domain.auth import AuthPrincipal
from app.main import create_app
from app.schemas.context import (
    ContextResourcePageResponse,
    ContextSourceResponse,
    ResumePreviewResponse,
    ResumeSnippetResponse,
)
from app.schemas.job import JobDescriptionResponse

JOB_ID = UUID("d2471f88-2baa-44f9-8e48-3a3f54b66193")
PREVIEW_ID = UUID("250b99d8-cba8-44ee-ae42-333efbb346f4")
SNIPPET_ID = UUID("19fe2fe3-3d6a-4ac4-86aa-cd7dabfe2cf3")
CONTEXT_IMPORT_ROUTES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("GET", "/api/v1/context-sources", {}),
    (
        "GET",
        "/api/v1/context-sources/approved/resources",
        {"params": {"cursor": "opaque-current"}},
    ),
    (
        "POST",
        "/api/v1/job-descriptions/import",
        {
            "json": {
                "source_id": "approved",
                "resource_uri": "docs://approved/job",
            }
        },
    ),
    (
        "POST",
        "/api/v1/resume-contexts/preview",
        {
            "json": {
                "source_id": "approved",
                "resource_uri": "docs://approved/resume",
            }
        },
    ),
    (
        "POST",
        f"/api/v1/resume-contexts/{PREVIEW_ID}/snippets",
        {"json": {"selections": [{"start_line": 1, "end_line": 1}]}},
    ),
)


def _job(*, confirmed: bool = False) -> JobDescriptionResponse:
    revision = 2 if confirmed else 1
    return JobDescriptionResponse.model_validate(
        {
            "id": str(JOB_ID),
            "title": "Backend Engineer",
            "company": "Example",
            "text": (
                "We require Python and FastAPI implementation experience. "
                "Pytest experience is preferred."
            ),
            "parser_version": "0.1.0",
            "revision": revision,
            "skills_confirmed": confirmed,
            "skills": [
                {
                    "id": "d6bb8713-5841-42ae-88a8-606a9b20e60a",
                    "canonical_skill_id": "python",
                    "display_name": "Python",
                    "requirement": "required",
                    "source_sentence": "We require Python.",
                    "origin": "user" if confirmed else "parser",
                    "parser_version": None if confirmed else "0.1.0",
                }
            ],
            "created_at": "2026-07-26T10:00:00Z",
            "updated_at": "2026-07-26T10:01:00Z",
        }
    )


@dataclass
class FakeJobService:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def create_job_description(self, **kwargs: Any) -> JobDescriptionResponse:
        self.calls.append(("create", kwargs))
        return _job()

    async def get_job_description(
        self, job_description_id: UUID, *, principal: AuthPrincipal | None = None
    ) -> JobDescriptionResponse:
        self.calls.append(("get", {"job_description_id": job_description_id}))
        return _job()

    async def replace_skills(self, **kwargs: Any) -> JobDescriptionResponse:
        self.calls.append(("replace", kwargs))
        return _job(confirmed=True)


@dataclass
class FakeContextImportService:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def list_sources(self) -> list[ContextSourceResponse]:
        self.calls.append(("sources", {}))
        return [
            ContextSourceResponse(
                id="approved",
                name="Approved documents",
                purposes=["job", "resume"],
            )
        ]

    async def list_resources(
        self, *, source_id: str, cursor: str | None
    ) -> ContextResourcePageResponse:
        self.calls.append(("resources", {"source_id": source_id, "cursor": cursor}))
        return ContextResourcePageResponse.model_validate(
            {
                "data": [
                    {
                        "uri": "docs://approved/job",
                        "name": "job",
                        "mime_type": "text/plain",
                    }
                ],
                "next_cursor": "opaque-next",
            }
        )

    async def import_job_description(self, **kwargs: Any) -> JobDescriptionResponse:
        self.calls.append(("import_job", kwargs))
        return _job()

    async def preview_resume(self, **kwargs: Any) -> ResumePreviewResponse:
        self.calls.append(("preview", kwargs))
        return ResumePreviewResponse.model_validate(
            {
                "id": str(PREVIEW_ID),
                "source_id": kwargs["source_id"],
                "resource_uri": kwargs["resource_uri"],
                "text": "Built a bounded API.",
                "content_hash": "a" * 64,
                "created_at": "2026-07-26T10:00:00Z",
                "expires_at": "2026-07-26T10:15:00Z",
            }
        )

    async def save_resume_snippets(
        self,
        *,
        preview_id: UUID,
        selections: list[tuple[int, int]],
        principal: AuthPrincipal | None = None,
    ) -> list[ResumeSnippetResponse]:
        self.calls.append(
            (
                "snippets",
                {"preview_id": preview_id, "selections": selections},
            )
        )
        return [
            ResumeSnippetResponse.model_validate(
                {
                    "id": str(SNIPPET_ID),
                    "source_id": "approved",
                    "resource_uri": "docs://approved/resume",
                    "text": "Built a bounded API.",
                    "content_hash": "b" * 64,
                    "created_at": "2026-07-26T10:01:00Z",
                }
            )
        ]


@pytest.fixture
def fake_job_service() -> FakeJobService:
    return FakeJobService()


@pytest.fixture
def fake_context_service() -> FakeContextImportService:
    return FakeContextImportService()


@pytest.fixture
def client(
    fake_job_service: FakeJobService,
    fake_context_service: FakeContextImportService,
) -> Iterator[TestClient]:
    test_client = _context_client(
        fake_context_service,
        peer_host="127.0.0.1",
        fake_job_service=fake_job_service,
    )
    yield test_client
    test_client.close()


def _principal() -> AuthPrincipal:
    return AuthPrincipal(
        user_id=UUID("11111111-1111-1111-1111-111111111111"),
        email="alice@example.com",
        role="user",
        session_id=UUID("22222222-2222-2222-2222-222222222222"),
        family_id=UUID("33333333-3333-3333-3333-333333333333"),
    )


def _context_client(
    fake_context_service: FakeContextImportService,
    *,
    peer_host: str,
    fake_job_service: FakeJobService | None = None,
    authenticated: bool = True,
) -> TestClient:
    application = create_app()
    if authenticated:
        application.dependency_overrides[get_current_principal] = _principal
    else:
        class UnconfiguredAuth:
            async def authenticate_access_token(self, token: str) -> AuthPrincipal:
                raise AssertionError("not called when header is absent")

        application.dependency_overrides[get_auth_verifier_service] = lambda: UnconfiguredAuth()
    if fake_job_service is not None:
        application.dependency_overrides[get_job_service] = lambda: fake_job_service
    application.dependency_overrides[get_context_import_service] = (
        lambda: fake_context_service
    )
    return TestClient(
        application,
        raise_server_exceptions=False,
        client=(peer_host, 50000),
    )


def _assert_safe_local_only_error(response: Any) -> None:
    assert response.status_code == 403
    assert response.json() == {
        "code": "CONTEXT_IMPORT_LOCAL_ONLY",
        "message": "Context import is available only to local clients.",
        "request_id": response.headers["x-request-id"],
    }


def test_job_description_create_and_confirmation_paths(
    client: TestClient,
    fake_job_service: FakeJobService,
) -> None:
    created = client.post(
        "/api/v1/job-descriptions",
        json={
            "title": "Backend Engineer",
            "company": "Example",
            "text": (
                "We require Python and FastAPI implementation experience. "
                "Pytest experience is preferred."
            ),
        },
    )
    confirmed = client.patch(
        f"/api/v1/job-descriptions/{JOB_ID}/skills",
        json={
            "expected_revision": 1,
            "confirm": True,
            "skills": [
                {
                    "canonical_skill_id": "python",
                    "requirement": "required",
                    "source_sentence": "We require Python.",
                }
            ],
        },
    )

    assert created.status_code == 201
    assert created.headers["location"] == f"/api/v1/job-descriptions/{JOB_ID}"
    assert created.json()["skills_confirmed"] is False
    assert confirmed.status_code == 200
    assert confirmed.json()["skills_confirmed"] is True
    assert [name for name, _ in fake_job_service.calls] == ["create", "replace"]


def test_context_source_paths_match_the_release_contract(
    client: TestClient,
    fake_context_service: FakeContextImportService,
) -> None:
    sources = client.get("/api/v1/context-sources")
    resources = client.get(
        "/api/v1/context-sources/approved/resources",
        params={"cursor": "opaque-current"},
    )
    imported = client.post(
        "/api/v1/job-descriptions/import",
        json={
            "source_id": "approved",
            "resource_uri": "docs://approved/job",
        },
    )

    assert sources.status_code == 200
    assert sources.json() == [
        {
            "id": "approved",
            "name": "Approved documents",
            "purposes": ["job", "resume"],
        }
    ]
    assert resources.status_code == 200
    assert resources.json()["next_cursor"] == "opaque-next"
    assert imported.status_code == 201
    assert imported.headers["location"] == f"/api/v1/job-descriptions/{JOB_ID}"
    assert [name for name, _ in fake_context_service.calls] == [
        "sources",
        "resources",
        "import_job",
    ]


def test_ipv6_loopback_peer_can_use_context_import_routes(
    fake_context_service: FakeContextImportService,
) -> None:
    ipv6_client = _context_client(fake_context_service, peer_host="::1")
    response = ipv6_client.get("/api/v1/context-sources")
    ipv6_client.close()

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "approved",
            "name": "Approved documents",
            "purposes": ["job", "resume"],
        }
    ]


@pytest.mark.parametrize(("method", "path", "request_kwargs"), CONTEXT_IMPORT_ROUTES)
def test_every_context_import_route_rejects_a_remote_peer(
    method: str,
    path: str,
    request_kwargs: dict[str, Any],
    fake_context_service: FakeContextImportService,
) -> None:
    remote_client = _context_client(
        fake_context_service,
        peer_host="203.0.113.7",
    )
    response = remote_client.request(method, path, **request_kwargs)
    remote_client.close()

    _assert_safe_local_only_error(response)
    assert "203.0.113.7" not in response.text
    assert fake_context_service.calls == []


def test_forwarded_headers_cannot_bypass_direct_peer_check(
    fake_context_service: FakeContextImportService,
) -> None:
    remote_client = _context_client(
        fake_context_service,
        peer_host="198.51.100.24",
    )
    response = remote_client.get(
        "/api/v1/context-sources",
        headers={
            "Forwarded": "for=127.0.0.1",
            "X-Forwarded-For": "127.0.0.1",
            "X-Real-IP": "::1",
        },
    )
    remote_client.close()

    _assert_safe_local_only_error(response)
    assert fake_context_service.calls == []


def test_non_ip_direct_peer_fails_closed_with_safe_envelope(
    fake_context_service: FakeContextImportService,
) -> None:
    invalid_peer_client = _context_client(
        fake_context_service,
        peer_host="local-proxy.internal",
    )
    response = invalid_peer_client.get("/api/v1/context-sources")
    invalid_peer_client.close()

    _assert_safe_local_only_error(response)
    assert "local-proxy.internal" not in response.text
    assert fake_context_service.calls == []


def test_resume_preview_and_explicit_snippet_selection_paths(
    client: TestClient,
    fake_context_service: FakeContextImportService,
) -> None:
    preview = client.post(
        "/api/v1/resume-contexts/preview",
        json={
            "source_id": "approved",
            "resource_uri": "docs://approved/resume",
        },
    )
    snippets = client.post(
        f"/api/v1/resume-contexts/{PREVIEW_ID}/snippets",
        json={"selections": [{"start_line": 1, "end_line": 1}]},
    )

    assert preview.status_code == 201
    assert preview.headers["cache-control"] == "no-store"
    assert preview.json()["id"] == str(PREVIEW_ID)
    assert snippets.status_code == 201
    assert snippets.json()[0]["id"] == str(SNIPPET_ID)
    assert fake_context_service.calls[-1] == (
        "snippets",
        {"preview_id": PREVIEW_ID, "selections": [(1, 1)]},
    )


def test_job_description_length_validation_uses_standard_envelope(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/v1/job-descriptions",
        json={"text": "too short"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_job_and_context_routes_require_authentication_on_loopback(
    fake_context_service: FakeContextImportService,
    fake_job_service: FakeJobService,
) -> None:
    unauthenticated = _context_client(
        fake_context_service,
        peer_host="127.0.0.1",
        fake_job_service=fake_job_service,
        authenticated=False,
    )
    try:
        for method, path, kwargs in [
            ("POST", "/api/v1/job-descriptions", {"json": {"text": "x" * 60}}),
            ("GET", f"/api/v1/job-descriptions/{JOB_ID}", {}),
            ("GET", "/api/v1/context-sources", {}),
            ("POST", "/api/v1/resume-contexts/preview", {"json": {"source_id": "a", "resource_uri": "docs://a/b"}}),
        ]:
            resp = unauthenticated.request(method, path, **kwargs)
            assert resp.status_code == 401
            assert resp.json()["code"] == "AUTH_REQUIRED"
            assert resp.headers["www-authenticate"] == "Bearer"
    finally:
        unauthenticated.close()
