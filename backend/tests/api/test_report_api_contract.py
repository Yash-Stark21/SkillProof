"""HTTP contract tests for synchronous deterministic reports."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_principal
from app.api.dependencies import get_auth_verifier_service, get_report_service
from app.domain.auth import AuthPrincipal
from app.main import create_app
from app.schemas.report import ReportResponse

REPORT_ID = UUID("3f39cd31-acf1-408d-a239-0ef0581c8955")
SCAN_ID = UUID("9ec0aa44-ebac-471e-bbeb-82f34ef0fecd")
JOB_ID = UUID("d2471f88-2baa-44f9-8e48-3a3f54b66193")


def _report() -> ReportResponse:
    return ReportResponse.model_validate(
        {
            "id": str(REPORT_ID),
            "scan_id": str(SCAN_ID),
            "job_description_id": str(JOB_ID),
            "repository": {
                "identity": "github:octocat/example",
                "commit_sha": "0123456789abcdef0123456789abcdef01234567",
            },
            "coverage": {"state": "complete", "reasons": []},
            "taxonomy_version": "0.1.0",
            "matcher_version": "0.1.1",
            "job_fit": {
                "score": 80.0,
                "version": "0.1",
                "required_coverage": 100.0,
                "preferred_coverage": 0.0,
                "weights": {"required": 0.8, "preferred": 0.2},
            },
            "portfolio_quality": {
                "score": 53.3,
                "version": "0.1",
                "components": [
                    {
                        "id": "tests",
                        "value": 100.0,
                        "weight": 0.3,
                        "reason": "Qualifying test evidence was detected.",
                        "evidence_ids": [
                            "4a47e339-b59b-4b4d-ad58-bfc56b4d47d2"
                        ],
                    },
                    {
                        "id": "implementation_breadth",
                        "value": 33.3,
                        "weight": 0.7,
                        "reason": (
                            "Qualifying implementation evidence covers "
                            "1 of 3 target skills."
                        ),
                        "evidence_ids": [
                            "a9043ecf-c2e8-43f8-bfed-d1d714d6f948"
                        ],
                    },
                ],
            },
            "skill_matches": [
                {
                    "job_skill_id": "d6bb8713-5841-42ae-88a8-606a9b20e60a",
                    "canonical_skill_id": "fastapi",
                    "normalized_job_skill": "fastapi",
                    "normalized_repository_skill": "fastapi",
                    "taxonomy_version": "0.1.0",
                    "matcher_version": "0.1.1",
                    "requirement": "required",
                    "match_type": "exact",
                    "awarded": True,
                    "score_contribution": 80.0,
                    "reason": "Qualifying FastAPI evidence was detected.",
                    "evidence_ids": [
                        "a9043ecf-c2e8-43f8-bfed-d1d714d6f948"
                    ],
                },
                {
                    "job_skill_id": "431aeabe-080e-4ae0-b9c0-7bde952bce92",
                    "canonical_skill_id": "react",
                    "normalized_job_skill": "react",
                    "normalized_repository_skill": None,
                    "taxonomy_version": "0.1.0",
                    "matcher_version": "0.1.1",
                    "requirement": "preferred",
                    "match_type": "unverified",
                    "awarded": False,
                    "score_contribution": 0.0,
                    "reason": "React is outside detector 0.1.0 capability.",
                    "evidence_ids": [],
                },
            ],
            "generated_claims": [
                {
                    "id": "fc013568-e5f4-4d1f-8604-d47c42afc37e",
                    "type": "interview_talking_point",
                    "text": (
                        "Produced qualifying FastAPI evidence in a public repository "
                        "at the pinned commit."
                    ),
                    "scan_id": str(SCAN_ID),
                    "generation_rule_version": "0.1.0",
                    "validity_state": "active",
                    "evidence_ids": [
                        "a9043ecf-c2e8-43f8-bfed-d1d714d6f948"
                    ],
                }
            ],
            "warnings": [],
            "created_at": "2026-07-26T10:00:00Z",
        }
    )


@dataclass
class FakeReportService:
    create_calls: list[tuple[UUID, UUID]] = field(default_factory=list)
    get_calls: list[UUID] = field(default_factory=list)

    async def create_report(
        self, *, scan_id: UUID, job_description_id: UUID, principal: AuthPrincipal
    ) -> ReportResponse:
        self.create_calls.append((scan_id, job_description_id))
        return _report()

    async def get_report(
        self, report_id: UUID, *, principal: AuthPrincipal
    ) -> ReportResponse:
        self.get_calls.append(report_id)
        return _report()


def _principal() -> AuthPrincipal:
    return AuthPrincipal(
        user_id=UUID("11111111-1111-1111-1111-111111111111"),
        email="alice@example.com",
        role="user",
        session_id=UUID("22222222-2222-2222-2222-222222222222"),
        family_id=UUID("33333333-3333-3333-3333-333333333333"),
    )


@pytest.fixture
def fake_report_service() -> FakeReportService:
    return FakeReportService()


@pytest.fixture
def client(fake_report_service: FakeReportService) -> Iterator[TestClient]:
    application = create_app()
    application.dependency_overrides[get_report_service] = lambda: fake_report_service
    application.dependency_overrides[get_current_principal] = _principal
    test_client = TestClient(application, raise_server_exceptions=False)
    yield test_client
    test_client.close()


def test_create_report_returns_separate_scores_and_location(
    client: TestClient,
    fake_report_service: FakeReportService,
) -> None:
    response = client.post(
        "/api/v1/reports",
        json={
            "scan_id": str(SCAN_ID),
            "job_description_id": str(JOB_ID),
        },
    )

    assert response.status_code == 201
    assert response.headers["location"] == f"/api/v1/reports/{REPORT_ID}"
    body = response.json()
    assert body["job_fit"]["version"] == "0.1"
    assert body["portfolio_quality"]["version"] == "0.1"
    assert body["matcher_version"] == "0.1.1"
    assert "combined_score" not in body
    assert body["coverage"] == {"state": "complete", "reasons": []}
    assert body["skill_matches"][1]["match_type"] == "unverified"
    assert body["skill_matches"][1]["reason"] == (
        "React is outside detector 0.1.0 capability."
    )
    assert body["generated_claims"][0]["evidence_ids"]
    assert fake_report_service.create_calls == [(SCAN_ID, JOB_ID)]


def test_read_report_preserves_evidence_links(
    client: TestClient,
    fake_report_service: FakeReportService,
) -> None:
    response = client.get(f"/api/v1/reports/{REPORT_ID}")

    assert response.status_code == 200
    assert response.json()["id"] == str(REPORT_ID)
    assert response.json()["skill_matches"][0]["evidence_ids"]
    assert fake_report_service.get_calls == [REPORT_ID]


def test_report_request_validation_uses_the_standard_envelope(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/v1/reports",
        json={"scan_id": "not-a-uuid", "job_description_id": str(JOB_ID)},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_report_routes_require_authentication(
    fake_report_service: FakeReportService,
) -> None:
    class UnconfiguredAuth:
        async def authenticate_access_token(self, token: str) -> AuthPrincipal:
            raise AssertionError("not called when header is absent")

    application = create_app()
    application.dependency_overrides[get_report_service] = lambda: fake_report_service
    application.dependency_overrides[get_auth_verifier_service] = lambda: UnconfiguredAuth()

    with TestClient(application, raise_server_exceptions=False) as unauth_client:
        create_resp = unauth_client.post(
            "/api/v1/reports",
            json={"scan_id": str(SCAN_ID), "job_description_id": str(JOB_ID)},
        )
        assert create_resp.status_code == 401
        assert create_resp.json()["code"] == "AUTH_REQUIRED"
        assert create_resp.headers["www-authenticate"] == "Bearer"

        get_resp = unauth_client.get(f"/api/v1/reports/{REPORT_ID}")
        assert get_resp.status_code == 401
        assert get_resp.json()["code"] == "AUTH_REQUIRED"
        assert get_resp.headers["www-authenticate"] == "Bearer"
