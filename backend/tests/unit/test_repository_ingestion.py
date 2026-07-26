"""Bounded-ingestion, redaction, and detector regression checks."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from app.detectors import DetectorFile, PythonEvidenceDetector
from app.integrations.github import (
    GitHubGateway,
    GitHubTree,
    GitHubTreeEntry,
    ResolvedGitHubRepository,
)
from app.services.redaction import redact_text
from app.services.repository_ingestion import (
    RepositoryIngestionError,
    RepositoryIngestionService,
    classify_repository_file,
)

COMMIT_SHA = "c" * 40
FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "golden"


def _limits(**overrides: int) -> dict[str, int | float]:
    limits: dict[str, int | float] = {
        "github_requests": 50,
        "tree_entries": 10_000,
        "file_blobs": 40,
        "per_file_bytes": 262_144,
        "total_file_bytes": 5_242_880,
        "evidence_items": 1_000,
        "concurrency": 5,
        "request_timeout_seconds": 10,
    }
    limits.update(overrides)
    return limits


def _blob_transport(contents: dict[str, bytes]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        blob_sha = request.url.path.rsplit("/", 1)[-1]
        content = contents[blob_sha]
        return httpx.Response(
            200,
            json={
                "sha": blob_sha,
                "encoding": "base64",
                "size": len(content),
                "content": base64.b64encode(content).decode(),
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    ("path", "purpose", "eligible", "skip_reason"),
    [
        ("app/main.py", "source", True, None),
        ("tests/test_main.py", "test", True, None),
        ("pyproject.toml", "manifest", True, None),
        ("requirements-dev.txt", "manifest", True, None),
        ("README.md", "documentation", True, None),
        ("Pipfile", "other", False, "unsupported_manifest_type"),
        ("poetry.lock", "other", False, "unsupported_manifest_type"),
        ("pdm.lock", "other", False, "unsupported_manifest_type"),
        ("setup.cfg", "other", False, "unsupported_manifest_type"),
        ("setup.py", "other", False, "unsupported_manifest_type"),
        ("node_modules/lib/index.py", "other", False, "dependency_file"),
        ("dist/app.py", "other", False, "generated_file"),
        ("assets/logo.png", "other", False, "binary_file"),
        ("web/app.min.js", "other", False, "minified_file"),
    ],
)
def test_file_classification_is_deterministic(
    path: str, purpose: str, eligible: bool, skip_reason: str | None
) -> None:
    result = classify_repository_file(path)

    assert (result.purpose, result.eligible, result.skip_reason) == (
        purpose,
        eligible,
        skip_reason,
    )


def test_redaction_is_typed_and_preserves_line_coordinates() -> None:
    source = (
        'API_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"\n'
        'DATABASE_URL = "postgresql://demo:super-secret-password@db/app"\n'
        "AWS_ACCESS_KEY_ID=AKIA1234567890ABCDEF\n"
        '"client_secret": "browser-secret",\n'
        "Authorization: Bearer sk-live-plain-secret\n"
        "session = "
        '"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturevalue"\n'
        "MODEL_KEY = sk-proj-abcdefghijklmnopqrst\n"
        "-----BEGIN PRIVATE KEY-----\nsecret-key-material\n-----END PRIVATE KEY-----\n"
    )

    redacted = redact_text(source)

    assert redacted.count("\n") == source.count("\n")
    assert "[REDACTED:GITHUB_TOKEN]" in redacted
    assert "[REDACTED:PASSWORD]" in redacted
    assert "[REDACTED:AWS_ACCESS_KEY]" in redacted
    assert "[REDACTED:CLIENT_SECRET]" in redacted
    assert "[REDACTED:BEARER_TOKEN]" in redacted
    assert "[REDACTED:JWT]" in redacted
    assert "[REDACTED:PROVIDER_TOKEN]" in redacted
    assert "[REDACTED:PRIVATE_KEY]" in redacted
    for secret in (
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        "super-secret-password",
        "AKIA1234567890ABCDEF",
        "browser-secret",
        "sk-live-plain-secret",
        "eyJhbGciOiJIUzI1NiJ9",
        "sk-proj-abcdefghijklmnopqrst",
        "secret-key-material",
    ):
        assert secret not in redacted
    assert redact_text(redacted) == redacted


def test_redaction_does_not_treat_benign_token_identifiers_as_secrets() -> None:
    source = "token_count = 5\ntokenizer_name = 'standard'\nAPI_TOKEN = 'secret'\n"

    redacted = redact_text(source)

    assert "token_count = 5" in redacted
    assert "tokenizer_name = 'standard'" in redacted
    assert "API_TOKEN = '[REDACTED:TOKEN]'" in redacted


def test_detector_uses_original_syntax_but_returns_only_redacted_excerpts() -> None:
    source = (
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "token_count = 5\n"
        "API_TOKEN = 'super-secret'\n\n"
        "@app.get('/health')\n"
        "def health() -> dict[str, str]:\n"
        "    return {'status': 'ok'}\n"
    )
    evidence = PythonEvidenceDetector().detect(
        [
            DetectorFile(
                path="app.py",
                purpose="source",
                content_hash=hashlib.sha256(source.encode()).hexdigest(),
                text=source,
                redacted_text=redact_text(source),
            )
        ]
    )

    assert any(item.rule_id == "fastapi.route_decorator" for item in evidence)
    assert any("[REDACTED:TOKEN]" in item.redacted_excerpt for item in evidence)
    assert all("super-secret" not in item.redacted_excerpt for item in evidence)


def test_fastapi_routes_require_a_receiver_created_by_a_known_constructor() -> None:
    source = (
        "from fastapi import FastAPI\n\n"
        "class HttpClient:\n"
        "    def get(self, path):\n"
        "        return lambda function: function\n\n"
        "client = HttpClient()\n"
        "unused = FastAPI\n"
        "@client.get('/not-a-route')\n"
        "def ordinary_function():\n"
        "    return None\n"
        "@unused.get('/also-not-a-route')\n"
        "def another_function():\n"
        "    return None\n"
    )

    evidence = PythonEvidenceDetector().detect(
        [
            DetectorFile(
                path="app.py",
                purpose="source",
                content_hash=hashlib.sha256(source.encode()).hexdigest(),
                text=source,
                redacted_text=source,
            )
        ]
    )

    assert not any(item.rule_id == "fastapi.route_decorator" for item in evidence)


def test_fastapi_route_detection_tracks_direct_and_module_import_aliases() -> None:
    source = (
        "from fastapi import FastAPI as Application, APIRouter as Router\n"
        "import fastapi as framework\n"
        "import fastapi.routing as routing\n\n"
        "app = Application()\n"
        "router = Router()\n"
        "secondary = framework.FastAPI()\n"
        "nested_router = routing.APIRouter()\n\n"
        "@app.get('/one')\n"
        "def one():\n"
        "    return 1\n\n"
        "@router.post('/two')\n"
        "def two():\n"
        "    return 2\n\n"
        "@secondary.patch('/three')\n"
        "def three():\n"
        "    return 3\n\n"
        "@nested_router.delete('/four')\n"
        "def four():\n"
        "    return 4\n"
    )

    evidence = PythonEvidenceDetector().detect(
        [
            DetectorFile(
                path="routes.py",
                purpose="source",
                content_hash=hashlib.sha256(source.encode()).hexdigest(),
                text=source,
                redacted_text=source,
            )
        ]
    )

    route_evidence = [
        item for item in evidence if item.rule_id == "fastapi.route_decorator"
    ]
    assert len(route_evidence) == 4
    assert [item.start_line for item in route_evidence] == [10, 14, 18, 22]


def test_reassigned_fastapi_receiver_is_not_route_evidence() -> None:
    source = (
        "from fastapi import FastAPI as Application\n"
        "Application = object\n"
        "false_app = Application()\n"
        "@false_app.get('/not-a-constructor')\n"
        "def false_handler():\n"
        "    return None\n\n"
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "app = object()\n"
        "@app.get('/not-fastapi')\n"
        "def handler():\n"
        "    return None\n"
    )

    evidence = PythonEvidenceDetector().detect(
        [
            DetectorFile(
                path="app.py",
                purpose="source",
                content_hash=hashlib.sha256(source.encode()).hexdigest(),
                text=source,
                redacted_text=source,
            )
        ]
    )

    assert not any(item.rule_id == "fastapi.route_decorator" for item in evidence)


def test_detector_caps_repeated_rule_matches_and_documentation_is_representative() -> None:
    route_source = "from fastapi import FastAPI\napp = FastAPI()\n" + "\n".join(
        f"@app.get('/route-{index}')\ndef route_{index}():\n    return {index}\n"
        for index in range(30)
    )
    documentation = "\n".join("Python FastAPI Pytest" for _ in range(1_000))
    detector = PythonEvidenceDetector()

    evidence = detector.detect(
        [
            DetectorFile(
                path="app.py",
                purpose="source",
                content_hash=hashlib.sha256(route_source.encode()).hexdigest(),
                text=route_source,
                redacted_text=route_source,
            ),
            DetectorFile(
                path="README.md",
                purpose="documentation",
                content_hash=hashlib.sha256(documentation.encode()).hexdigest(),
                text=documentation,
                redacted_text=documentation,
            ),
        ]
    )

    assert (
        sum(item.rule_id == "fastapi.route_decorator" for item in evidence) == 20
    )
    assert (
        sum(item.evidence_kind == "documentation_reference" for item in evidence)
        == 3
    )


@pytest.mark.parametrize(
    ("path", "source", "expected_line"),
    [
        (
            "requirements.txt",
            (
                "# FastAPI appears only in this preceding comment\n"
                "pytest>=8.4\n"
                "fastapi>=0.115\n"
            ),
            3,
        ),
        (
            "pyproject.toml",
            (
                "[project]\n"
                "dependencies = [\n"
                "  # FastAPI appears only in this preceding comment\n"
                '  "pytest>=8.4",\n'
                '  "fastapi>=0.115",\n'
                "]\n"
            ),
            5,
        ),
    ],
)
def test_manifest_evidence_uses_the_exact_parsed_dependency_line(
    path: str,
    source: str,
    expected_line: int,
) -> None:
    result = PythonEvidenceDetector().detect_with_diagnostics(
        [
            DetectorFile(
                path=path,
                purpose="manifest",
                content_hash=hashlib.sha256(source.encode()).hexdigest(),
                text=source,
                redacted_text=source,
            )
        ]
    )

    fastapi = next(
        item
        for item in result.evidence
        if item.rule_id == "fastapi.manifest_dependency"
    )
    assert fastapi.start_line == expected_line
    assert fastapi.end_line == expected_line
    assert "fastapi>=" in fastapi.redacted_excerpt.casefold()
    assert result.manifest_parse_failure_paths == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("requirements.txt", b"fastapi is not used\n"),
        ("requirements.txt", b"fastapi???\n"),
        (
            "pyproject.toml",
            b'[project]\ndependencies = ["fastapi is not used"]\n',
        ),
        (
            "pyproject.toml",
            b'[project]\ndependencies = ["fastapi???"]\n',
        ),
        (
            "pyproject.toml",
            b'[tool.poetry.dependencies]\nfastapi = "^0.115"\n',
        ),
    ],
)
async def test_invalid_pep508_dependency_is_partial_and_never_high_evidence(
    path: str,
    source: bytes,
) -> None:
    blob_sha = hashlib.sha1(source, usedforsecurity=False).hexdigest()
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(
                entries=(
                    GitHubTreeEntry(
                        path,
                        blob_sha,
                        len(source),
                        "100644",
                    ),
                ),
                truncated=False,
            ),
            limits=_limits(),
        )

    assert ledger.coverage_state == "partial"
    assert ledger.coverage_reasons == ["eligible_manifest_parse_failed"]
    assert ledger.scan_policy_observations["manifest_parse_failures"] == 1
    assert not any(
        item.confidence == "high"
        and item.canonical_skill_id in {"fastapi", "pytest"}
        for item in ledger.evidence
    )


@pytest.mark.asyncio
async def test_ingestion_hashes_original_bytes_and_persists_only_redacted_excerpt() -> None:
    source = (
        b"from fastapi import FastAPI\n\n"
        b'API_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"\n'
        b'DATABASE_URL = "postgresql://demo:super-secret-password@db/app"\n'
    )
    blob_sha = "d" * 40
    tree = GitHubTree(
        entries=(
            GitHubTreeEntry("config.py", blob_sha, len(source), "100644"),
            GitHubTreeEntry(
                "node_modules/ignored.py",
                "e" * 40,
                50,
                "100644",
            ),
        ),
        truncated=False,
    )
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=tree,
            limits=_limits(),
        )

    config = next(item for item in ledger.files if item.path == "config.py")
    ignored = next(item for item in ledger.files if item.path.startswith("node_modules"))
    serialized_evidence = json.dumps(
        [item.redacted_excerpt for item in ledger.evidence], sort_keys=True
    )
    assert config.content_hash == hashlib.sha256(source).hexdigest()
    assert config.inspected is True
    assert ignored.skip_reason == "dependency_file"
    assert ledger.coverage_state == "complete"
    assert "[REDACTED:GITHUB_TOKEN]" in serialized_evidence
    assert "[REDACTED:PASSWORD]" in serialized_evidence
    assert "super-secret-password" not in serialized_evidence
    assert "ghp_1234567890abcdefghijklmnopqrstuvwxyz" not in serialized_evidence


@pytest.mark.asyncio
async def test_parser_unsupported_manifests_are_policy_skipped_without_blob_reads() -> None:
    paths = ("Pipfile", "poetry.lock", "pdm.lock", "setup.cfg", "setup.py")
    tree = GitHubTree(
        entries=tuple(
            GitHubTreeEntry(path, f"{index:040x}", 100, "100644")
            for index, path in enumerate(paths, start=1)
        ),
        truncated=False,
    )
    gateway = GitHubGateway(token="", transport=_blob_transport({}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=tree,
            limits=_limits(),
        )

    assert ledger.coverage_state == "complete"
    assert ledger.scan_policy_observations["file_blobs"] == 0
    assert [item.path for item in ledger.files] == sorted(paths)
    assert all(item.purpose == "other" for item in ledger.files)
    assert all(
        item.skip_reason == "unsupported_manifest_type"
        for item in ledger.files
    )
    assert ledger.evidence == []


@pytest.mark.asyncio
async def test_symlink_blob_cannot_forge_evidence_and_is_never_fetched() -> None:
    tree = GitHubTree(
        entries=(
            GitHubTreeEntry(
                "app/main.py",
                "a" * 40,
                48,
                "120000",
            ),
        ),
        truncated=False,
    )
    gateway = GitHubGateway(token="", transport=_blob_transport({}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=tree,
            limits=_limits(),
        )

    assert ledger.coverage_state == "complete"
    assert ledger.scan_policy_observations["file_blobs"] == 0
    assert ledger.evidence == []
    assert len(ledger.files) == 1
    assert ledger.files[0].inspected is False
    assert ledger.files[0].purpose == "other"
    assert ledger.files[0].skip_reason == "symlink_file"


@pytest.mark.asyncio
async def test_ingestion_fails_closed_for_unknown_tree_entry_mode() -> None:
    tree = GitHubTree(
        entries=(
            GitHubTreeEntry(
                "app/main.py",
                "a" * 40,
                48,
                "100600",
            ),
        ),
        truncated=False,
    )
    gateway = GitHubGateway(token="", transport=_blob_transport({}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        with pytest.raises(RepositoryIngestionError) as caught:
            await RepositoryIngestionService().build_ledger(
                client=client,
                owner="octocat",
                repository="example",
                commit_sha=COMMIT_SHA,
                tree=tree,
                limits=_limits(),
            )

    assert caught.value.code == "GITHUB_TREE_UNREADABLE"
    assert client.requests_made == 0


@pytest.mark.asyncio
async def test_evidence_limit_is_observed_and_marks_partial_coverage() -> None:
    source = (
        b"from fastapi import FastAPI\n"
        b"app = FastAPI()\n\n"
        b"@app.get('/health')\n"
        b"def health():\n"
        b"    return {'status': 'ok'}\n"
    )
    blob_sha = "9" * 40
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(
                entries=(
                    GitHubTreeEntry(
                        "app.py",
                        blob_sha,
                        len(source),
                        "100644",
                    ),
                ),
                truncated=False,
            ),
            limits=_limits(evidence_items=1),
        )

    assert ledger.coverage_state == "partial"
    assert ledger.coverage_reasons == ["evidence_item_limit_reached"]
    assert ledger.scan_policy_observations["evidence_items"] == 1
    assert len(ledger.evidence) == 1


@pytest.mark.asyncio
async def test_python_ast_parse_failure_marks_coverage_partial_and_is_observed() -> None:
    source = b"from fastapi import FastAPI\napp = FastAPI(\n"
    blob_sha = "8" * 40
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(
                entries=(
                    GitHubTreeEntry(
                        "broken.py",
                        blob_sha,
                        len(source),
                        "100644",
                    ),
                ),
                truncated=False,
            ),
            limits=_limits(),
        )

    assert ledger.coverage_state == "partial"
    assert ledger.coverage_reasons == ["eligible_python_ast_parse_failed"]
    assert ledger.scan_policy_observations["python_ast_parse_failures"] == 1
    assert ledger.files[0].inspected is True
    assert ledger.evidence == []


@pytest.mark.asyncio
async def test_manifest_parse_failure_marks_coverage_partial_and_is_observed() -> None:
    source = b"[project\nname = 'broken'\n"
    blob_sha = "7" * 40
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(
                entries=(
                    GitHubTreeEntry(
                        "pyproject.toml",
                        blob_sha,
                        len(source),
                        "100644",
                    ),
                ),
                truncated=False,
            ),
            limits=_limits(),
        )

    assert ledger.coverage_reasons == ["eligible_manifest_parse_failed"]
    assert ledger.scan_policy_observations["manifest_parse_failures"] == 1


@pytest.mark.asyncio
async def test_eligible_non_text_file_marks_coverage_partial() -> None:
    source = b"\xff\xfe"
    blob_sha = "6" * 40
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: source}))

    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(
                entries=(
                    GitHubTreeEntry(
                        "main.py",
                        blob_sha,
                        len(source),
                        "100644",
                    ),
                ),
                truncated=False,
            ),
            limits=_limits(),
        )

    assert ledger.coverage_reasons == ["eligible_file_not_text"]
    assert ledger.files[0].inspected is False
    assert ledger.files[0].skip_reason == "eligible_file_not_text"


@pytest.mark.asyncio
async def test_file_count_limit_completes_with_deterministic_partial_coverage() -> None:
    contents = {
        "a" * 40: b"x = 1\n",
        "b" * 40: b"y = 2\n",
        "c" * 40: b"z = 3\n",
    }
    entries = tuple(
        GitHubTreeEntry(path, sha, len(contents[sha]), "100644")
        for path, sha in (
            ("c.py", "c" * 40),
            ("a.py", "a" * 40),
            ("b.py", "b" * 40),
        )
    )
    gateway = GitHubGateway(token="", transport=_blob_transport(contents))
    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(entries=entries, truncated=False),
            limits=_limits(file_blobs=1),
        )

    assert ledger.coverage_state == "partial"
    assert ledger.coverage_reasons == ["file_count_limit_reached"]
    assert [item.path for item in ledger.files if item.inspected] == ["a.py"]
    assert all(
        item.skip_reason == "file_count_limit_reached"
        for item in ledger.files
        if not item.inspected
    )
    assert ledger.scan_policy_observations["file_blobs"] == 1


@pytest.mark.asyncio
async def test_ingestion_cannot_consume_reserved_identity_verification_request() -> None:
    contents = {
        "a" * 40: b"x = 1\n",
        "b" * 40: b"y = 2\n",
        "c" * 40: b"z = 3\n",
    }
    metadata_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls
        if request.url.path == "/repos/octocat/example":
            metadata_calls += 1
            return httpx.Response(
                200,
                json={
                    "id": 42,
                    "name": "example",
                    "full_name": "octocat/example",
                    "owner": {"login": "octocat"},
                    "default_branch": "main",
                    "private": False,
                },
            )
        blob_sha = request.url.path.rsplit("/", 1)[-1]
        content = contents[blob_sha]
        return httpx.Response(
            200,
            json={
                "sha": blob_sha,
                "encoding": "base64",
                "size": len(content),
                "content": base64.b64encode(content).decode(),
            },
        )

    entries = tuple(
        GitHubTreeEntry(f"{index}.py", sha, len(content), "100644")
        for index, (sha, content) in enumerate(sorted(contents.items()), start=1)
    )
    resolved = ResolvedGitHubRepository(
        provider_repository_id=42,
        default_branch="main",
        canonical_owner="octocat",
        canonical_repository="example",
        commit_sha=COMMIT_SHA,
        tree_sha="d" * 40,
    )
    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=3, concurrency=3, timeout_seconds=1
    ) as client:
        await client.reserve_repository_verification()
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=GitHubTree(entries=entries, truncated=False),
            limits=_limits(file_blobs=3),
        )
        await client.verify_repository_identity("octocat", "example", resolved)

    assert ledger.coverage_reasons == ["request_limit_reached"]
    assert [item.path for item in ledger.files if item.inspected] == ["1.py", "2.py"]
    assert ledger.files[2].skip_reason == "request_limit_reached"
    assert ledger.scan_policy_observations["file_blobs"] == 2
    assert metadata_calls == 1
    assert client.requests_made == 3


@pytest.mark.asyncio
async def test_tree_entry_limit_counts_directories_before_blobs() -> None:
    content = b"x = 1\n"
    blob_sha = "f" * 40
    tree = GitHubTree(
        entries=(
            GitHubTreeEntry(
                "src/main.py",
                blob_sha,
                len(content),
                "100644",
            ),
        ),
        truncated=False,
        tree_entry_paths=("src", "src/main.py"),
    )
    gateway = GitHubGateway(token="", transport=_blob_transport({blob_sha: content}))
    async with gateway.open_scan(
        request_limit=50, concurrency=5, timeout_seconds=1
    ) as client:
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner="octocat",
            repository="example",
            commit_sha=COMMIT_SHA,
            tree=tree,
            limits=_limits(tree_entries=1),
        )

    assert ledger.coverage_reasons == ["tree_entry_limit_reached"]
    assert ledger.files == []
    assert ledger.scan_policy_observations["tree_entries"] == 1
    assert ledger.scan_policy_observations["file_blobs"] == 0


def _fixture_detector_files(fixture_id: str) -> list[DetectorFile]:
    repository_root = FIXTURE_ROOT / fixture_id / "repo"
    files: list[DetectorFile] = []
    for path in sorted(item for item in repository_root.rglob("*") if item.is_file()):
        relative = path.relative_to(repository_root).as_posix()
        classification = classify_repository_file(relative)
        if not classification.eligible:
            continue
        content = path.read_bytes()
        text = content.decode("utf-8")
        files.append(
            DetectorFile(
                path=relative,
                purpose=classification.purpose,
                content_hash=hashlib.sha256(content).hexdigest(),
                text=text,
                redacted_text=redact_text(text),
            )
        )
    return files


@pytest.mark.parametrize(
    "fixture_id",
    [
        "positive_fastapi",
        "negative_readme_only",
        "partial_scan",
        "secret_redaction",
    ],
)
def test_python_detector_contains_golden_expectations_without_forbidden_evidence(
    fixture_id: str,
) -> None:
    manifest = json.loads((FIXTURE_ROOT / fixture_id / "manifest.json").read_text())
    files = _fixture_detector_files(fixture_id)
    detector = PythonEvidenceDetector()

    run_a = detector.detect(files)
    run_b = detector.detect(list(reversed(files)))
    semantic_a = {
        (
            item.canonical_skill_id,
            item.rule_id,
            item.file_path,
            item.start_line,
            item.end_line,
            item.redacted_excerpt,
        )
        for item in run_a
    }
    semantic_b = {
        (
            item.canonical_skill_id,
            item.rule_id,
            item.file_path,
            item.start_line,
            item.end_line,
            item.redacted_excerpt,
        )
        for item in run_b
    }
    expected = {
        (
            item["canonical_skill_id"],
            item["rule_id"],
            item["path"],
            item["start_line"],
            item["end_line"],
            item["redacted_excerpt"],
        )
        for item in manifest["expected_evidence"]
    }
    forbidden = {
        (
            item["canonical_skill_id"],
            item["rule_id"],
            item["path"],
            item["start_line"],
            item["end_line"],
            item["excerpt"],
        )
        for item in manifest["forbidden_evidence"]
    }

    assert run_a == run_b
    assert semantic_a == semantic_b
    assert expected <= semantic_a
    assert forbidden.isdisjoint(semantic_a)
