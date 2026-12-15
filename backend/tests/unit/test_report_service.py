"""Deterministic matching, independent scoring, and claim safety tests."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from app.api.errors import ApiError
from app.domain.auth import AuthPrincipal
from app.domain.reports import (
    ReportEvidenceInput,
    ReportInputs,
    ReportJobInput,
    ReportJobSkillInput,
    ReportRecord,
    ReportScanInput,
)
from app.services.report_service import (
    PORTFOLIO_IMPLEMENTATION_BREADTH_WEIGHT,
    PORTFOLIO_QUALITY_VERSION,
    PORTFOLIO_TESTS_WEIGHT,
    ReportService,
    build_report,
)

SCAN_ID = UUID("9ec0aa44-ebac-471e-bbeb-82f34ef0fecd")
JOB_ID = UUID("d2471f88-2baa-44f9-8e48-3a3f54b66193")
FASTAPI_SKILL_ID = UUID("d6bb8713-5841-42ae-88a8-606a9b20e60a")
REACT_SKILL_ID = UUID("431aeabe-080e-4ae0-b9c0-7bde952bce92")
FASTAPI_EVIDENCE_ID = UUID("4a47e339-b59b-4b4d-ad58-bfc56b4d47d2")
PYTEST_EVIDENCE_ID = UUID("a9043ecf-c2e8-43f8-bfed-d1d714d6f948")
OWNER_A = AuthPrincipal(
    user_id=UUID("11111111-1111-1111-1111-111111111111"),
    email="alice@example.com",
    role="user",
    session_id=uuid4(),
    family_id=uuid4(),
)
OWNER_B = AuthPrincipal(
    user_id=UUID("22222222-2222-2222-2222-222222222222"),
    email="bob@example.com",
    role="user",
    session_id=uuid4(),
    family_id=uuid4(),
)
ADMIN = AuthPrincipal(
    user_id=UUID("33333333-3333-3333-3333-333333333333"),
    email="admin@example.com",
    role="admin",
    session_id=uuid4(),
    family_id=uuid4(),
)


class FakeReportStore:
    def __init__(self, inputs: ReportInputs) -> None:
        self.inputs = inputs
        self.saved: ReportRecord | None = None

    async def load_inputs(
        self, *, scan_id: UUID, job_description_id: UUID
    ) -> ReportInputs:
        assert scan_id == SCAN_ID
        assert job_description_id == JOB_ID
        return self.inputs

    async def save_report(
        self, report: ReportRecord, *, actor_is_admin: bool = False
    ) -> None:
        self.saved = report

    async def get_report(self, report_id: UUID) -> ReportRecord | None:
        if self.saved and self.saved.id == report_id:
            return self.saved
        return None


def _inputs(
    *,
    coverage: str = "complete",
    scan_owner_id: UUID | None = None,
    job_owner_id: UUID | None = OWNER_A.user_id,
) -> ReportInputs:
    return ReportInputs(
        scan=ReportScanInput(
            id=SCAN_ID,
            status="completed",
            commit_sha="0123456789abcdef0123456789abcdef01234567",
            repository_identity="github:octocat/example",
            detector_version="0.1.0",
            coverage_state=coverage,
            coverage_reasons=()
            if coverage == "complete"
            else ("file_count_limit_reached",),
            taxonomy_version="0.1.0",
            owner_user_id=scan_owner_id,
        ),
        job=ReportJobInput(
            id=JOB_ID,
            revision=2,
            confirmed_revision=2,
            taxonomy_version="0.1.0",
            owner_user_id=job_owner_id,
            skills=(
                ReportJobSkillInput(
                    id=FASTAPI_SKILL_ID,
                    canonical_skill_id="fastapi",
                    display_name="FastAPI",
                    requirement="required",
                ),
                ReportJobSkillInput(
                    id=REACT_SKILL_ID,
                    canonical_skill_id="react",
                    display_name="React",
                    requirement="preferred",
                ),
            ),
        ),
        evidence=(
            ReportEvidenceInput(
                id=FASTAPI_EVIDENCE_ID,
                canonical_skill_id="fastapi",
                evidence_kind="route",
                confidence="high",
            ),
            ReportEvidenceInput(
                id=PYTEST_EVIDENCE_ID,
                canonical_skill_id="pytest",
                evidence_kind="test",
                confidence="medium",
            ),
            ReportEvidenceInput(
                id=uuid4(),
                canonical_skill_id="react",
                evidence_kind="documentation_reference",
                confidence="low",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_report_matches_only_qualifying_exact_evidence() -> None:
    store = FakeReportStore(_inputs())
    response = await ReportService(store).create_report(
        scan_id=SCAN_ID,
        job_description_id=JOB_ID,
        principal=OWNER_A,
    )

    assert response.job_fit.score == 80.0
    assert response.job_fit.required_coverage == 100.0
    assert response.job_fit.preferred_coverage == 0.0
    assert response.job_fit.weights.model_dump() == {
        "required": 0.8,
        "preferred": 0.2,
    }
    assert [
        (item.canonical_skill_id, item.match_type, item.awarded)
        for item in response.skill_matches
    ] == [
        ("fastapi", "exact", True),
        ("react", "unverified", False),
    ]
    assert response.skill_matches[0].evidence_ids == [FASTAPI_EVIDENCE_ID]
    assert response.skill_matches[1].evidence_ids == []
    assert sum(item.score_contribution for item in response.skill_matches) == (
        response.job_fit.score
    )
    assert len(response.generated_claims) == 1
    assert response.generated_claims[0].evidence_ids == [FASTAPI_EVIDENCE_ID]
    assert store.saved is not None
    assert store.saved.owner_user_id == OWNER_A.user_id


@pytest.mark.asyncio
async def test_report_service_enforces_owner_isolation_before_readiness_oracles() -> None:
    inputs = _inputs(scan_owner_id=OWNER_A.user_id, job_owner_id=OWNER_A.user_id)
    assert inputs.scan is not None
    unready_inputs = replace(
        inputs,
        scan=replace(inputs.scan, status="running"),
    )
    service = ReportService(FakeReportStore(unready_inputs))

    # Bob probing Alice's unready scan/job sees 404, not 409 SCAN_NOT_COMPLETE.
    with pytest.raises(ApiError) as denied:
        await service.create_report(
            scan_id=SCAN_ID,
            job_description_id=JOB_ID,
            principal=OWNER_B,
        )
    assert denied.value.status_code == 404

    ready_service = ReportService(FakeReportStore(_inputs()))
    created = await ready_service.create_report(
        scan_id=SCAN_ID,
        job_description_id=JOB_ID,
        principal=OWNER_A,
    )
    with pytest.raises(ApiError) as get_denied:
        await ready_service.get_report(created.id, principal=OWNER_B)
    assert get_denied.value.status_code == 404

    admin_view = await ready_service.get_report(created.id, principal=ADMIN)
    assert admin_view.id == created.id


def test_partial_coverage_never_turns_absence_into_missing() -> None:
    inputs = _inputs(coverage="partial")
    assert inputs.job is not None
    python_skill = ReportJobSkillInput(
        id=uuid4(),
        canonical_skill_id="python",
        display_name="Python",
        requirement="preferred",
    )
    report = build_report(
        replace(
            inputs,
            job=replace(inputs.job, skills=(python_skill,)),
            evidence=(),
        )
    )

    python = next(
        item for item in report.skill_matches if item.canonical_skill_id == "python"
    )
    assert python.match_type == "unverified"
    assert python.awarded is False
    assert python.reason == "Python was not observed within partial scan coverage."
    assert report.warnings == ("PARTIAL_SCAN",)


@pytest.mark.parametrize(
    ("canonical_skill_id", "display_name"),
    [
        ("typescript", "TypeScript"),
        ("react", "React"),
        ("vite", "Vite"),
        ("vitest", "Vitest"),
    ],
)
def test_complete_scan_never_marks_detector_unsupported_skill_missing(
    canonical_skill_id: str,
    display_name: str,
) -> None:
    inputs = _inputs()
    assert inputs.job is not None
    skill = ReportJobSkillInput(
        id=uuid4(),
        canonical_skill_id=canonical_skill_id,
        display_name=display_name,
        requirement="required",
    )

    report = build_report(
        replace(
            inputs,
            job=replace(inputs.job, skills=(skill,)),
            evidence=(),
        )
    )

    assert report.coverage_state == "complete"
    assert len(report.skill_matches) == 1
    match = report.skill_matches[0]
    assert match.match_type == "unverified"
    assert match.awarded is False
    assert match.reason == (
        f"{display_name} is outside detector 0.1.0 capability."
    )


def test_complete_scan_can_mark_supported_unobserved_skill_missing() -> None:
    inputs = _inputs()
    assert inputs.job is not None
    skill = ReportJobSkillInput(
        id=uuid4(),
        canonical_skill_id="python",
        display_name="Python",
        requirement="required",
    )

    report = build_report(
        replace(
            inputs,
            job=replace(inputs.job, skills=(skill,)),
            evidence=(),
        )
    )

    assert report.skill_matches[0].match_type == "missing"
    assert report.skill_matches[0].reason == (
        "No qualifying Python evidence was detected."
    )


def test_unknown_detector_version_fails_closed_and_ignores_unexpected_evidence() -> None:
    inputs = _inputs()
    assert inputs.scan is not None
    assert inputs.job is not None
    fastapi_only = replace(inputs.job, skills=(inputs.job.skills[0],))

    report = build_report(
        replace(
            inputs,
            scan=replace(inputs.scan, detector_version="9.9.9"),
            job=fastapi_only,
        )
    )

    assert report.skill_matches[0].match_type == "unverified"
    assert report.skill_matches[0].awarded is False
    assert report.skill_matches[0].evidence_ids == ()
    assert report.job_fit_score == 0.0
    assert report.generated_claims == ()
    assert report.portfolio_quality_score == 0.0


def test_portfolio_quality_v01_is_frozen_and_job_independent() -> None:
    original = build_report(_inputs())
    changed_job = replace(
        _inputs(),
        job=replace(
            _inputs().job,  # type: ignore[arg-type]
            skills=(
                ReportJobSkillInput(
                    id=uuid4(),
                    canonical_skill_id="python",
                    display_name="Python",
                    requirement="required",
                ),
            ),
        ),
    )
    changed = build_report(changed_job)

    assert original.portfolio_quality_version == PORTFOLIO_QUALITY_VERSION
    assert original.portfolio_quality_score == changed.portfolio_quality_score
    assert original.portfolio_quality_components == changed.portfolio_quality_components
    assert [
        (item.id, item.weight)
        for item in original.portfolio_quality_components
    ] == [
        ("tests", PORTFOLIO_TESTS_WEIGHT),
        (
            "implementation_breadth",
            PORTFOLIO_IMPLEMENTATION_BREADTH_WEIGHT,
        ),
    ]
    assert original.portfolio_quality_score == 53.3


def test_job_fit_is_independent_of_unmatched_repository_quality_signals() -> None:
    original_inputs = _inputs()
    additional_quality = ReportEvidenceInput(
        id=uuid4(),
        canonical_skill_id="python",
        evidence_kind="language_syntax",
        confidence="high",
    )
    changed = replace(
        original_inputs,
        evidence=original_inputs.evidence + (additional_quality,),
    )

    original_report = build_report(original_inputs)
    changed_report = build_report(changed)

    assert original_report.job_fit_score == changed_report.job_fit_score == 80.0
    assert (
        original_report.portfolio_quality_score
        < changed_report.portfolio_quality_score
    )


def test_manifest_dependency_does_not_count_as_implementation_breadth() -> None:
    original_inputs = _inputs()
    manifest_only = replace(
        original_inputs,
        evidence=original_inputs.evidence
        + (
            ReportEvidenceInput(
                id=uuid4(),
                canonical_skill_id="python",
                evidence_kind="manifest_dependency",
                confidence="high",
            ),
        ),
    )

    assert (
        build_report(original_inputs).portfolio_quality_score
        == build_report(manifest_only).portfolio_quality_score
    )


def test_single_requirement_class_supplies_all_job_fit_weight() -> None:
    inputs = _inputs()
    assert inputs.job is not None
    required_only = replace(
        inputs,
        job=replace(inputs.job, skills=(inputs.job.skills[0],)),
    )

    report = build_report(required_only)

    assert report.required_coverage == 100.0
    assert report.preferred_coverage is None
    assert report.required_weight == 1.0
    assert report.preferred_weight == 0.0
    assert report.job_fit_score == 100.0


def test_contribution_rounding_remainder_is_allocated_deterministically() -> None:
    inputs = _inputs()
    assert inputs.job is not None
    three_required = (
        inputs.job.skills[0],
        ReportJobSkillInput(
            id=uuid4(),
            canonical_skill_id="python",
            display_name="Python",
            requirement="required",
        ),
        ReportJobSkillInput(
            id=uuid4(),
            canonical_skill_id="pytest",
            display_name="Pytest",
            requirement="required",
        ),
    )
    expanded = replace(
        inputs,
        job=replace(inputs.job, skills=three_required),
        evidence=inputs.evidence
        + (
            ReportEvidenceInput(
                id=uuid4(),
                canonical_skill_id="python",
                evidence_kind="language_syntax",
                confidence="high",
            ),
        ),
    )

    report = build_report(expanded)

    assert report.job_fit_score == 100.0
    assert sum(item.score_contribution for item in report.skill_matches) == 100.0


@pytest.mark.parametrize(
    ("inputs", "code"),
    [
        (
            replace(
                _inputs(),
                scan=replace(_inputs().scan, status="running"),  # type: ignore[arg-type]
            ),
            "SCAN_NOT_COMPLETE",
        ),
        (
            replace(
                _inputs(),
                job=replace(  # type: ignore[arg-type]
                    _inputs().job,  # type: ignore[arg-type]
                    confirmed_revision=None,
                ),
            ),
            "JOB_SKILLS_NOT_CONFIRMED",
        ),
        (
            replace(
                _inputs(),
                job=replace(  # type: ignore[arg-type]
                    _inputs().job,  # type: ignore[arg-type]
                    taxonomy_version="0.2.0",
                ),
            ),
            "RESOURCE_VERSION_CONFLICT",
        ),
    ],
)
def test_report_preconditions_are_explicit(
    inputs: ReportInputs,
    code: str,
) -> None:
    with pytest.raises(ApiError) as error:
        build_report(inputs)

    assert error.value.code == code


def test_report_semantics_are_deterministic_excluding_ids_and_timestamp() -> None:
    first = build_report(_inputs())
    second = build_report(_inputs())

    assert first.job_fit_score == second.job_fit_score
    assert first.portfolio_quality_score == second.portfolio_quality_score
    assert [
        (
            item.canonical_skill_id,
            item.match_type,
            item.score_contribution,
            item.reason,
            item.evidence_ids,
        )
        for item in first.skill_matches
    ] == [
        (
            item.canonical_skill_id,
            item.match_type,
            item.score_contribution,
            item.reason,
            item.evidence_ids,
        )
        for item in second.skill_matches
    ]
