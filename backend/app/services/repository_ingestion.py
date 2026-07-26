"""Bounded repository inventory, text normalization, hashing, and detection."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.detectors import DetectorFile, PythonEvidenceDetector
from app.domain.ledger import CompletedScanLedger, FileInventoryRecord
from app.domain.policy import EMPTY_SCAN_OBSERVATIONS
from app.domain.scan import FilePurpose
from app.integrations.github import (
    GitHubGatewayError,
    GitHubRequestLimitReached,
    GitHubScanClient,
    GitHubTree,
    GitHubTreeEntry,
)
from app.services.redaction import redact_text

_BINARY_EXTENSIONS = frozenset(
    {
        ".7z",
        ".a",
        ".avi",
        ".bin",
        ".bmp",
        ".class",
        ".dll",
        ".dylib",
        ".eot",
        ".exe",
        ".gif",
        ".gz",
        ".ico",
        ".jar",
        ".jpeg",
        ".jpg",
        ".lockb",
        ".mov",
        ".mp3",
        ".mp4",
        ".o",
        ".otf",
        ".pdf",
        ".png",
        ".pyc",
        ".so",
        ".tar",
        ".tgz",
        ".ttf",
        ".wav",
        ".webm",
        ".webp",
        ".woff",
        ".woff2",
        ".xz",
        ".zip",
    }
)
_DEPENDENCY_SEGMENTS = frozenset(
    {
        ".tox",
        ".venv",
        "bower_components",
        "node_modules",
        "site-packages",
        "vendor",
        "venv",
    }
)
_GENERATED_SEGMENTS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".next",
        ".nuxt",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "build",
        "coverage",
        "dist",
        "htmlcov",
        "out",
        "target",
    }
)
_MANIFEST_NAMES = frozenset(
    {
        "pyproject.toml",
        "requirements.txt",
    }
)
_UNSUPPORTED_MANIFEST_NAMES = frozenset(
    {
        "pipfile",
        "pdm.lock",
        "poetry.lock",
        "setup.cfg",
        "setup.py",
    }
)
_CONFIG_NAMES = frozenset(
    {
        ".env",
        ".env.example",
        ".gitignore",
        "pytest.ini",
        "tox.ini",
    }
)
_CONFIG_EXTENSIONS = frozenset({".cfg", ".ini", ".json", ".toml", ".yaml", ".yml"})
_DOCUMENTATION_EXTENSIONS = frozenset({".md", ".markdown", ".rst"})
_REGULAR_FILE_MODES = frozenset({"100644", "100755"})
_SYMLINK_MODE = "120000"
_COVERAGE_REASON_ORDER = (
    "github_tree_truncated",
    "request_limit_reached",
    "tree_entry_limit_reached",
    "file_count_limit_reached",
    "total_byte_limit_reached",
    "eligible_file_too_large",
    "eligible_file_fetch_failed",
    "eligible_file_not_text",
    "eligible_manifest_parse_failed",
    "eligible_python_ast_parse_failed",
    "evidence_item_limit_reached",
    "github_rate_limit_reached",
    "upstream_timeout_after_partial_result",
)


class RepositoryIngestionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


@dataclass(frozen=True, slots=True)
class FileClassification:
    purpose: str
    eligible: bool
    skip_reason: str | None


@dataclass(frozen=True, slots=True)
class _FetchPlan:
    entry: GitHubTreeEntry
    purpose: str


@dataclass(frozen=True, slots=True)
class _FetchResult:
    record: FileInventoryRecord
    detector_file: DetectorFile | None
    downloaded_bytes: int
    coverage_reason: str | None


def normalize_repository_path(path: str) -> str:
    """Validate a Git path without interpreting it as a local filesystem path."""

    if (
        not path
        or path.startswith(("/", "\\"))
        or "\\" in path
        or "\x00" in path
        or "//" in path
        or any(ord(character) < 32 for character in path)
    ):
        raise RepositoryIngestionError(
            "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
        )
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise RepositoryIngestionError(
            "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
        )
    normalized = PurePosixPath(*parts).as_posix()
    if normalized != path:
        raise RepositoryIngestionError(
            "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
        )
    return normalized


def classify_repository_file(path: str) -> FileClassification:
    """Classify one normalized Git path before any blob is downloaded."""

    normalized = normalize_repository_path(path)
    path_object = PurePosixPath(normalized)
    name = path_object.name.casefold()
    suffix = path_object.suffix.casefold()
    segments = {part.casefold() for part in path_object.parts[:-1]}

    if segments & _DEPENDENCY_SEGMENTS:
        return FileClassification(FilePurpose.OTHER.value, False, "dependency_file")
    if segments & _GENERATED_SEGMENTS:
        return FileClassification(FilePurpose.OTHER.value, False, "generated_file")
    if suffix in _BINARY_EXTENSIONS:
        return FileClassification(FilePurpose.OTHER.value, False, "binary_file")
    if name.endswith((".min.js", ".min.css", ".bundle.js", ".bundle.css")):
        return FileClassification(FilePurpose.OTHER.value, False, "minified_file")

    if name in _UNSUPPORTED_MANIFEST_NAMES:
        return FileClassification(
            FilePurpose.OTHER.value,
            False,
            "unsupported_manifest_type",
        )
    if (
        name in _MANIFEST_NAMES
        or (name.startswith("requirements") and name.endswith(".txt"))
    ):
        return FileClassification(FilePurpose.MANIFEST.value, True, None)
    is_test = (
        "tests" in segments
        or "test" in segments
        or name.startswith("test_")
        or name.endswith("_test.py")
    )
    if suffix == ".py":
        purpose = FilePurpose.TEST.value if is_test else FilePurpose.SOURCE.value
        return FileClassification(purpose, True, None)
    if (
        name.startswith("readme")
        or suffix in _DOCUMENTATION_EXTENSIONS
        or (suffix == ".txt" and "requirements" not in name)
    ):
        return FileClassification(FilePurpose.DOCUMENTATION.value, True, None)
    if name in _CONFIG_NAMES or suffix in _CONFIG_EXTENSIONS:
        return FileClassification(FilePurpose.CONFIGURATION.value, True, None)
    return FileClassification(FilePurpose.OTHER.value, False, "unsupported_file_type")


def _validated_limit(limits: dict[str, int | float], name: str) -> int:
    value = limits.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise RepositoryIngestionError(
            "SCAN_INTERNAL_ERROR", "The stored scan policy is invalid."
        )
    return value


def _ordered_reasons(reasons: set[str]) -> list[str]:
    known = [reason for reason in _COVERAGE_REASON_ORDER if reason in reasons]
    return known + sorted(reasons.difference(_COVERAGE_REASON_ORDER))


def _looks_binary(content: bytes) -> bool:
    return b"\x00" in content


def _decode_text(content: bytes) -> str | None:
    if _looks_binary(content):
        return None
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


class RepositoryIngestionService:
    def __init__(self, detector: PythonEvidenceDetector | None = None) -> None:
        self.detector = detector or PythonEvidenceDetector()

    async def build_ledger(
        self,
        *,
        client: GitHubScanClient,
        owner: str,
        repository: str,
        commit_sha: str,
        tree: GitHubTree,
        limits: dict[str, int | float],
    ) -> CompletedScanLedger:
        tree_limit = _validated_limit(limits, "tree_entries")
        file_limit = _validated_limit(limits, "file_blobs")
        per_file_limit = _validated_limit(limits, "per_file_bytes")
        total_byte_limit = _validated_limit(limits, "total_file_bytes")
        evidence_limit = _validated_limit(limits, "evidence_items")

        reasons: set[str] = set()
        if tree.truncated:
            reasons.add("github_tree_truncated")

        raw_tree_paths = (
            tree.tree_entry_paths
            if tree.tree_entry_paths is not None
            else tuple(item.path for item in sorted(tree.entries, key=lambda item: item.path))
        )
        if len(raw_tree_paths) > tree_limit:
            reasons.add("tree_entry_limit_reached")
        evaluated_paths = tuple(
            normalize_repository_path(path) for path in raw_tree_paths[:tree_limit]
        )
        if len(set(evaluated_paths)) != len(evaluated_paths):
            raise RepositoryIngestionError(
                "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
            )
        evaluated_path_set = set(evaluated_paths)
        evaluated_entries = sorted(
            (item for item in tree.entries if item.path in evaluated_path_set),
            key=lambda item: item.path,
        )

        seen_paths: set[str] = set()
        inventory: dict[str, FileInventoryRecord] = {}
        eligible: list[_FetchPlan] = []
        for entry in evaluated_entries:
            path = normalize_repository_path(entry.path)
            if path in seen_paths:
                raise RepositoryIngestionError(
                    "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
                )
            seen_paths.add(path)
            if entry.mode == _SYMLINK_MODE:
                inventory[path] = FileInventoryRecord(
                    path=path,
                    git_blob_sha=entry.blob_sha,
                    size_bytes=entry.size_bytes,
                    purpose=FilePurpose.OTHER.value,
                    inspected=False,
                    skip_reason="symlink_file",
                    content_hash=None,
                )
                continue
            if entry.mode not in _REGULAR_FILE_MODES:
                raise RepositoryIngestionError(
                    "GITHUB_TREE_UNREADABLE",
                    "The GitHub repository tree could not be read.",
                )
            classification = classify_repository_file(path)
            if not classification.eligible:
                inventory[path] = FileInventoryRecord(
                    path=path,
                    git_blob_sha=entry.blob_sha,
                    size_bytes=entry.size_bytes,
                    purpose=classification.purpose,
                    inspected=False,
                    skip_reason=classification.skip_reason,
                    content_hash=None,
                )
                continue
            if entry.size_bytes > per_file_limit:
                reasons.add("eligible_file_too_large")
                inventory[path] = FileInventoryRecord(
                    path=path,
                    git_blob_sha=entry.blob_sha,
                    size_bytes=entry.size_bytes,
                    purpose=classification.purpose,
                    inspected=False,
                    skip_reason="eligible_file_too_large",
                    content_hash=None,
                )
                continue
            eligible.append(_FetchPlan(entry=entry, purpose=classification.purpose))

        selected: list[_FetchPlan] = []
        planned_bytes = 0
        available_requests = max(client.remaining_requests, 0)
        stop_reason: str | None = None
        for plan in eligible:
            if stop_reason is not None:
                inventory[plan.entry.path] = self._skipped_plan(plan, stop_reason)
                continue
            if len(selected) >= file_limit:
                stop_reason = "file_count_limit_reached"
            elif len(selected) >= available_requests:
                stop_reason = "request_limit_reached"
            elif planned_bytes + plan.entry.size_bytes > total_byte_limit:
                stop_reason = "total_byte_limit_reached"
            if stop_reason is not None:
                reasons.add(stop_reason)
                inventory[plan.entry.path] = self._skipped_plan(plan, stop_reason)
                continue
            selected.append(plan)
            planned_bytes += plan.entry.size_bytes

        blob_requests_before = client.requests_made
        fetch_results = await asyncio.gather(
            *(
                self._fetch_file(
                    client=client,
                    owner=owner,
                    repository=repository,
                    plan=plan,
                    maximum_bytes=per_file_limit,
                )
                for plan in selected
            )
        )
        detector_files: list[DetectorFile] = []
        downloaded_sizes: list[int] = []
        for result in fetch_results:
            inventory[result.record.path] = result.record
            if result.detector_file is not None:
                detector_files.append(result.detector_file)
            if result.downloaded_bytes:
                downloaded_sizes.append(result.downloaded_bytes)
            if result.coverage_reason:
                reasons.add(result.coverage_reason)

        observations: dict[str, Any] = dict(EMPTY_SCAN_OBSERVATIONS)
        observations.update(
            {
                "github_requests": client.requests_made,
                "tree_entries": len(evaluated_paths),
                "file_blobs": client.requests_made - blob_requests_before,
                "largest_file_bytes": max(downloaded_sizes, default=0),
                "total_file_bytes": sum(downloaded_sizes),
                "maximum_concurrency": client.maximum_concurrency,
            }
        )
        ordered_files = [inventory[path] for path in sorted(inventory)]
        detection = self.detector.detect_with_diagnostics(detector_files)
        if detection.python_ast_parse_failure_paths:
            reasons.add("eligible_python_ast_parse_failed")
        if detection.manifest_parse_failure_paths:
            reasons.add("eligible_manifest_parse_failed")
        observations["python_ast_parse_failures"] = len(
            detection.python_ast_parse_failure_paths
        )
        observations["manifest_parse_failures"] = len(
            detection.manifest_parse_failure_paths
        )
        detected_evidence = list(detection.evidence)
        if len(detected_evidence) > evidence_limit:
            reasons.add("evidence_item_limit_reached")
        evidence = detected_evidence[:evidence_limit]
        observations["evidence_items"] = len(evidence)
        coverage_reasons = _ordered_reasons(reasons)
        return CompletedScanLedger(
            commit_sha=commit_sha,
            coverage_state="partial" if coverage_reasons else "complete",
            coverage_reasons=coverage_reasons,
            scan_policy_observations=observations,
            files=ordered_files,
            evidence=evidence,
        )

    @staticmethod
    def _skipped_plan(plan: _FetchPlan, reason: str) -> FileInventoryRecord:
        return FileInventoryRecord(
            path=plan.entry.path,
            git_blob_sha=plan.entry.blob_sha,
            size_bytes=plan.entry.size_bytes,
            purpose=plan.purpose,
            inspected=False,
            skip_reason=reason,
            content_hash=None,
        )

    async def _fetch_file(
        self,
        *,
        client: GitHubScanClient,
        owner: str,
        repository: str,
        plan: _FetchPlan,
        maximum_bytes: int,
    ) -> _FetchResult:
        try:
            content = await client.get_blob(
                owner,
                repository,
                plan.entry.blob_sha,
                maximum_bytes=min(maximum_bytes, plan.entry.size_bytes),
            )
        except GitHubRequestLimitReached:
            return _FetchResult(
                record=self._skipped_plan(plan, "request_limit_reached"),
                detector_file=None,
                downloaded_bytes=0,
                coverage_reason="request_limit_reached",
            )
        except GitHubGatewayError as error:
            reason = {
                "GITHUB_RATE_LIMITED": "github_rate_limit_reached",
                "GITHUB_TIMEOUT": "upstream_timeout_after_partial_result",
            }.get(error.code, "eligible_file_fetch_failed")
            return _FetchResult(
                record=self._skipped_plan(plan, reason),
                detector_file=None,
                downloaded_bytes=0,
                coverage_reason=reason,
            )

        if len(content) != plan.entry.size_bytes:
            return _FetchResult(
                record=self._skipped_plan(plan, "eligible_file_fetch_failed"),
                detector_file=None,
                downloaded_bytes=len(content),
                coverage_reason="eligible_file_fetch_failed",
            )
        text = _decode_text(content)
        if text is None:
            return _FetchResult(
                record=self._skipped_plan(plan, "eligible_file_not_text"),
                detector_file=None,
                downloaded_bytes=len(content),
                coverage_reason="eligible_file_not_text",
            )
        content_hash = hashlib.sha256(content).hexdigest()
        redacted_text = redact_text(text)
        record = FileInventoryRecord(
            path=plan.entry.path,
            git_blob_sha=plan.entry.blob_sha,
            size_bytes=len(content),
            purpose=plan.purpose,
            inspected=True,
            skip_reason=None,
            content_hash=content_hash,
        )
        return _FetchResult(
            record=record,
            detector_file=DetectorFile(
                path=plan.entry.path,
                purpose=plan.purpose,
                content_hash=content_hash,
                text=text,
                redacted_text=redacted_text,
            ),
            downloaded_bytes=len(content),
            coverage_reason=None,
        )
