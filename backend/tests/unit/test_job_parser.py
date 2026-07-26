"""Deterministic job-parser regression tests."""

from app.services.job_parser import parse_job_skills


def test_parser_classifies_required_and_preferred_skills_with_source_sentences() -> None:
    parsed = parse_job_skills(
        "We require Python and FastAPI experience for backend APIs. "
        "React and TypeScript are preferred."
    )

    assert [
        (item.canonical_skill_id, item.requirement, item.source_sentence)
        for item in parsed
    ] == [
        (
            "python",
            "required",
            "We require Python and FastAPI experience for backend APIs.",
        ),
        (
            "fastapi",
            "required",
            "We require Python and FastAPI experience for backend APIs.",
        ),
        ("typescript", "preferred", "React and TypeScript are preferred."),
        ("react", "preferred", "React and TypeScript are preferred."),
    ]


def test_parser_uses_first_appearance_and_does_not_match_substrings() -> None:
    parsed = parse_job_skills(
        "Our reaction service is written in Python. Python is preferred for tooling."
    )

    assert [(item.canonical_skill_id, item.requirement) for item in parsed] == [
        ("python", "required")
    ]
