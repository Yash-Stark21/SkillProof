"""Administrator context-source configuration tests."""

import json

import pytest

from app.context.registry import (
    ContextSourceConfigurationError,
    build_context_source_registry,
)
from app.domain.context import ContextImportPurpose


def test_disabled_registry_ignores_configuration() -> None:
    registry = build_context_source_registry(enabled=False, sources_json="not-json")

    assert registry.list_sources() == []


def test_registry_builds_sorted_read_only_stdio_sources() -> None:
    registry = build_context_source_registry(
        enabled=True,
        sources_json=json.dumps(
            [
                {
                    "id": "resume",
                    "name": "Resume files",
                    "transport": "stdio",
                    "command": "approved-server",
                    "args": ["--read-only"],
                    "allowed_uri_prefixes": [
                        {"prefix": "docs://resume/", "purposes": ["resume"]}
                    ],
                },
                {
                    "id": "jobs",
                    "name": "Job descriptions",
                    "command": "approved-server",
                    "allowed_uri_prefixes": [
                        {"prefix": "docs://jobs/", "purposes": ["job"]}
                    ],
                },
            ]
        ),
    )

    assert [item.id for item in registry.list_sources()] == ["jobs", "resume"]
    jobs = registry.get_source("jobs")
    resume = registry.get_source("resume")
    assert jobs is not None
    assert resume is not None
    assert jobs.summary.purposes == (ContextImportPurpose.JOB,)
    assert resume.summary.purposes == (ContextImportPurpose.RESUME,)
    assert jobs.allows_import("docs://jobs/backend", ContextImportPurpose.JOB)
    assert not jobs.allows_import(
        "docs://jobs/backend", ContextImportPurpose.RESUME
    )
    assert registry.get_source("missing") is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [
            {
                "id": "bad id",
                "name": "Bad",
                "command": "x",
                "allowed_uri_prefixes": [
                    {"prefix": "x://namespace/", "purposes": ["job"]}
                ],
            }
        ],
        [
            {
                "id": "remote",
                "name": "Remote",
                "transport": "http",
                "command": "x",
                "allowed_uri_prefixes": [
                    {"prefix": "https://example.com/", "purposes": ["job"]}
                ],
            }
        ],
        [
            {
                "id": "extra",
                "name": "Extra",
                "command": "x",
                "allowed_uri_prefixes": [
                    {"prefix": "x://namespace/", "purposes": ["job"]}
                ],
                "env": {"SECRET": "no"},
            }
        ],
        [
            {
                "id": "legacy-unscoped",
                "name": "Legacy",
                "command": "x",
                "allowed_uri_prefixes": ["docs://legacy/"],
            }
        ],
        [
            {
                "id": "unknown-purpose",
                "name": "Unknown purpose",
                "command": "x",
                "allowed_uri_prefixes": [
                    {"prefix": "docs://unknown/", "purposes": ["profile"]}
                ],
            }
        ],
        [
            {
                "id": "missing-purpose",
                "name": "Missing purpose",
                "command": "x",
                "allowed_uri_prefixes": [
                    {"prefix": "docs://missing/", "purposes": []}
                ],
            }
        ],
    ],
)
def test_registry_rejects_unbounded_or_unsupported_configuration(payload: object) -> None:
    with pytest.raises(ContextSourceConfigurationError):
        build_context_source_registry(enabled=True, sources_json=json.dumps(payload))
