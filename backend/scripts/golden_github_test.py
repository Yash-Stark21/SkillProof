"""Fail-closed GitHub transport for the browser acceptance test.

This module is deliberately test-only. It presents the frozen
``positive_fastapi`` golden repository through the same metadata, commit, tree,
and blob responses used by the production GitHub gateway. No request can leave
the process.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

_EXPECTED_FIXTURE_ID = "positive_fastapi"
_EXPECTED_OWNER = "skillproof-fixtures"
_EXPECTED_REPOSITORY = "positive-fastapi"
_EXPECTED_COMMIT_SHA = "1" * 40
_TREE_SHA = "2" * 40
_PROVIDER_REPOSITORY_ID = 9_001_001


def _git_blob_sha(content: bytes) -> str:
    payload = f"blob {len(content)}\0".encode() + content
    return hashlib.sha1(payload, usedforsecurity=False).hexdigest()


@dataclass(frozen=True, slots=True)
class _GoldenBlob:
    path: str
    sha: str
    content: bytes


class GoldenGitHubFixture:
    """An exact in-memory GitHub REST fixture with no network fallback."""

    def __init__(self, *, manifest_path: Path) -> None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        repository = manifest.get("repository")
        if (
            manifest.get("fixture_id") != _EXPECTED_FIXTURE_ID
            or manifest.get("detector_status") != "live"
            or not isinstance(repository, dict)
            or repository.get("provider") != "github"
            or repository.get("owner") != _EXPECTED_OWNER
            or repository.get("name") != _EXPECTED_REPOSITORY
            or repository.get("commit_sha") != _EXPECTED_COMMIT_SHA
        ):
            raise RuntimeError("The positive_fastapi golden manifest identity is invalid.")

        repo_root = (manifest_path.parent / "repo").resolve()
        raw_files = manifest.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            raise RuntimeError("The positive_fastapi golden manifest has no files.")

        blobs: list[_GoldenBlob] = []
        declared_paths: set[str] = set()
        for item in raw_files:
            if not isinstance(item, dict):
                raise RuntimeError("The positive_fastapi golden file entry is invalid.")
            path = item.get("path")
            expected_hash = item.get("sha256")
            if (
                not isinstance(path, str)
                or not path
                or PurePosixPath(path).is_absolute()
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or not isinstance(expected_hash, str)
            ):
                raise RuntimeError("The positive_fastapi golden file entry is invalid.")
            candidate = repo_root.joinpath(*PurePosixPath(path).parts)
            if candidate.is_symlink():
                raise RuntimeError("The positive_fastapi golden fixture cannot contain symlinks.")
            try:
                candidate.resolve().relative_to(repo_root)
            except ValueError as error:
                raise RuntimeError(
                    "The positive_fastapi golden file escaped its fixture root."
                ) from error
            content = candidate.read_bytes()
            if hashlib.sha256(content).hexdigest() != expected_hash:
                raise RuntimeError(
                    f"The positive_fastapi golden file hash changed: {path}"
                )
            if path in declared_paths:
                raise RuntimeError("The positive_fastapi golden manifest has duplicate paths.")
            declared_paths.add(path)
            blobs.append(_GoldenBlob(path=path, sha=_git_blob_sha(content), content=content))

        actual_paths = {
            candidate.relative_to(repo_root).as_posix()
            for candidate in repo_root.rglob("*")
            if candidate.is_file()
        }
        if actual_paths != declared_paths:
            raise RuntimeError(
                "The positive_fastapi repository and golden manifest file sets differ."
            )

        self._blobs = tuple(sorted(blobs, key=lambda item: item.path))
        self._blobs_by_sha = {item.sha: item for item in self._blobs}
        if len(self._blobs_by_sha) != len(self._blobs):
            raise RuntimeError("The positive_fastapi golden fixture has duplicate Git blobs.")

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Return only the exact allowlisted golden response for one GET."""

        if (
            request.method != "GET"
            or request.url.scheme != "https"
            or request.url.host != "api.github.com"
            or request.url.port not in {None, 443}
        ):
            raise AssertionError("The E2E GitHub fixture rejected an unsupported request.")

        root_path = f"/repos/{_EXPECTED_OWNER}/{_EXPECTED_REPOSITORY}"
        path = request.url.path
        query = request.url.query
        if path == root_path and not query:
            return self._json_response(
                request,
                {
                    "id": _PROVIDER_REPOSITORY_ID,
                    "default_branch": "main",
                    "private": False,
                    "name": _EXPECTED_REPOSITORY,
                    "full_name": f"{_EXPECTED_OWNER}/{_EXPECTED_REPOSITORY}",
                    "owner": {"login": _EXPECTED_OWNER},
                },
            )
        if path == f"{root_path}/commits/main" and not query:
            return self._json_response(
                request,
                {
                    "sha": _EXPECTED_COMMIT_SHA,
                    "commit": {"tree": {"sha": _TREE_SHA}},
                },
            )
        if path == f"{root_path}/git/trees/{_TREE_SHA}" and query == b"recursive=1":
            return self._json_response(
                request,
                {
                    "sha": _TREE_SHA,
                    "truncated": False,
                    "tree": [
                        {
                            "path": blob.path,
                            "mode": "100644",
                            "type": "blob",
                            "sha": blob.sha,
                            "size": len(blob.content),
                        }
                        for blob in self._blobs
                    ],
                },
            )

        blob_prefix = f"{root_path}/git/blobs/"
        if path.startswith(blob_prefix) and not query:
            blob = self._blobs_by_sha.get(path.removeprefix(blob_prefix))
            if blob is not None:
                return self._json_response(
                    request,
                    {
                        "sha": blob.sha,
                        "size": len(blob.content),
                        "encoding": "base64",
                        "content": base64.b64encode(blob.content).decode("ascii"),
                    },
                )

        raise AssertionError("The E2E GitHub fixture rejected an unsupported request.")

    @staticmethod
    def _json_response(
        request: httpx.Request, payload: dict[str, Any]
    ) -> httpx.Response:
        return httpx.Response(status_code=200, json=payload, request=request)


def build_golden_github_transport(manifest_path: Path) -> httpx.MockTransport:
    """Create an in-process transport backed only by the frozen golden corpus."""

    fixture = GoldenGitHubFixture(manifest_path=manifest_path)
    return httpx.MockTransport(fixture.handle_request)
