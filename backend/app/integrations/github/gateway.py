"""Strict, commit-pinned access to the small GitHub REST surface SkillProof needs."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

_API_ORIGIN = "https://api.github.com"
_MAX_METADATA_RESPONSE_BYTES = 1_048_576
_MAX_TREE_RESPONSE_BYTES = 16_777_216
_JSON_ENVELOPE_BYTES = 65_536
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
_TREE_MODES_BY_TYPE = {
    "blob": frozenset({"100644", "100755", "120000"}),
    "tree": frozenset({"040000"}),
    "commit": frozenset({"160000"}),
}
_API_PATHS = (
    re.compile(r"^/repos/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$"),
    re.compile(r"^/repos/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/commits/[A-Za-z0-9._%~-]+$"),
    re.compile(r"^/repos/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/git/trees/[0-9a-f]{40}$"),
    re.compile(r"^/repos/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/git/blobs/[0-9a-f]{40}$"),
)


@dataclass(frozen=True, slots=True)
class ResolvedGitHubRepository:
    provider_repository_id: int
    default_branch: str
    canonical_owner: str
    canonical_repository: str
    commit_sha: str
    tree_sha: str


@dataclass(frozen=True, slots=True)
class _GitHubRepositoryMetadata:
    provider_repository_id: int
    default_branch: str
    canonical_owner: str
    canonical_repository: str


@dataclass(frozen=True, slots=True)
class GitHubTreeEntry:
    path: str
    blob_sha: str
    size_bytes: int
    mode: str


@dataclass(frozen=True, slots=True)
class GitHubTree:
    entries: tuple[GitHubTreeEntry, ...]
    truncated: bool
    tree_entry_paths: tuple[str, ...] | None = None


class GitHubGatewayError(RuntimeError):
    """A safe, classified GitHub failure with no upstream response content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


class GitHubRequestLimitReached(GitHubGatewayError):
    def __init__(self) -> None:
        super().__init__(
            "SCAN_LIMIT_PREVENTED_RESULT",
            "The configured GitHub request limit prevented the scan from continuing.",
        )


def _validated_segment(value: str, pattern: re.Pattern[str], label: str) -> str:
    if not pattern.fullmatch(value):
        raise GitHubGatewayError("GITHUB_UNAVAILABLE", f"The GitHub {label} is invalid.")
    return value


def validate_github_api_url(url: httpx.URL | str) -> httpx.URL:
    """Reject every URL outside the approved HTTPS API host and endpoint set."""

    parsed = httpx.URL(url)
    if (
        parsed.scheme != "https"
        or parsed.host != "api.github.com"
        or parsed.port not in {None, 443}
        or parsed.userinfo
        or parsed.fragment
    ):
        raise GitHubGatewayError(
            "GITHUB_UNAVAILABLE", "GitHub returned an unsupported endpoint."
        )
    raw_path = parsed.raw_path.split(b"?", 1)[0].decode("ascii")
    if not any(pattern.fullmatch(raw_path) for pattern in _API_PATHS):
        raise GitHubGatewayError(
            "GITHUB_UNAVAILABLE", "GitHub returned an unsupported endpoint."
        )
    query = parsed.query.decode("ascii")
    is_tree = "/git/trees/" in raw_path
    if query and (not is_tree or query != "recursive=1"):
        raise GitHubGatewayError(
            "GITHUB_UNAVAILABLE", "GitHub returned an unsupported endpoint."
        )
    return parsed


def _parse_repository_metadata(
    metadata: Mapping[str, Any],
) -> _GitHubRepositoryMetadata:
    if metadata.get("private") is not False:
        raise GitHubGatewayError(
            "REPOSITORY_NOT_PUBLIC", "Only public GitHub repositories are supported."
        )

    repository_id = metadata.get("id")
    default_branch = metadata.get("default_branch")
    canonical_repository = metadata.get("name")
    owner = metadata.get("owner")
    canonical_owner = owner.get("login") if isinstance(owner, Mapping) else None
    full_name = metadata.get("full_name")
    if (
        not isinstance(repository_id, int)
        or isinstance(repository_id, bool)
        or not 0 < repository_id <= (1 << 63) - 1
        or not isinstance(default_branch, str)
        or not default_branch
        or len(default_branch) > 255
        or any(ord(character) < 32 or ord(character) == 127 for character in default_branch)
        or not isinstance(canonical_owner, str)
        or not _OWNER.fullmatch(canonical_owner)
        or not isinstance(canonical_repository, str)
        or not _REPOSITORY.fullmatch(canonical_repository)
        or full_name != f"{canonical_owner}/{canonical_repository}"
    ):
        raise GitHubGatewayError(
            "GITHUB_UNAVAILABLE", "GitHub returned invalid repository metadata."
        )
    return _GitHubRepositoryMetadata(
        provider_repository_id=repository_id,
        default_branch=default_branch,
        canonical_owner=canonical_owner,
        canonical_repository=canonical_repository,
    )


class GitHubScanClient:
    """One bounded client and request budget owned by one repository scan."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        request_limit: int,
        concurrency: int,
    ) -> None:
        if request_limit < 1 or concurrency < 1:
            raise ValueError("GitHub request and concurrency limits must be positive")
        self._client = client
        self._request_limit = request_limit
        self._semaphore = asyncio.Semaphore(concurrency)
        self._counter_lock = asyncio.Lock()
        self.requests_made = 0
        self.maximum_concurrency = 0
        self._in_flight = 0
        self._repository_verification_state = "unreserved"

    @property
    def remaining_requests(self) -> int:
        reserved = int(self._repository_verification_state == "reserved")
        return max(self._request_limit - self.requests_made - reserved, 0)

    async def reserve_repository_verification(self) -> None:
        """Reserve one hard-budget request that ingestion cannot consume."""

        async with self._counter_lock:
            if self._repository_verification_state != "unreserved":
                raise RuntimeError("repository verification can only be reserved once")
            if self.requests_made >= self._request_limit:
                raise GitHubRequestLimitReached()
            self._repository_verification_state = "reserved"

    async def resolve_repository(self, owner: str, repository: str) -> ResolvedGitHubRepository:
        owner = _validated_segment(owner, _OWNER, "owner")
        repository = _validated_segment(repository, _REPOSITORY, "repository name")
        root_path = f"/repos/{owner}/{repository}"
        metadata = await self._request_json(root_path, endpoint="repository")
        identity = _parse_repository_metadata(metadata)

        encoded_branch = quote(identity.default_branch, safe="")
        canonical_root_path = (
            f"/repos/{identity.canonical_owner}/{identity.canonical_repository}"
        )
        commit = await self._request_json(
            f"{canonical_root_path}/commits/{encoded_branch}", endpoint="commit"
        )
        commit_sha = commit.get("sha")
        commit_details = commit.get("commit")
        commit_tree = (
            commit_details.get("tree")
            if isinstance(commit_details, Mapping)
            else None
        )
        tree_sha = commit_tree.get("sha") if isinstance(commit_tree, Mapping) else None
        if (
            not isinstance(commit_sha, str)
            or not _FULL_SHA.fullmatch(commit_sha)
            or not isinstance(tree_sha, str)
            or not _FULL_SHA.fullmatch(tree_sha)
        ):
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned an invalid commit identifier."
            )
        return ResolvedGitHubRepository(
            provider_repository_id=identity.provider_repository_id,
            default_branch=identity.default_branch,
            canonical_owner=identity.canonical_owner,
            canonical_repository=identity.canonical_repository,
            commit_sha=commit_sha,
            tree_sha=tree_sha,
        )

    async def verify_repository_identity(
        self,
        owner: str,
        repository: str,
        expected: ResolvedGitHubRepository,
    ) -> None:
        """Fail if the originally requested alias no longer names the same public repo."""

        owner = _validated_segment(owner, _OWNER, "owner")
        repository = _validated_segment(repository, _REPOSITORY, "repository name")
        metadata = await self._request_json(
            f"/repos/{owner}/{repository}",
            endpoint="repository_verification",
            use_reserved_request=True,
        )
        observed = _parse_repository_metadata(metadata)
        if (
            observed.provider_repository_id != expected.provider_repository_id
            or observed.default_branch != expected.default_branch
            or observed.canonical_owner != expected.canonical_owner
            or observed.canonical_repository != expected.canonical_repository
        ):
            raise GitHubGatewayError(
                "REPOSITORY_CHANGED_DURING_SCAN",
                "The GitHub repository identity changed while the scan was running.",
            )

    async def get_tree(self, owner: str, repository: str, tree_sha: str) -> GitHubTree:
        owner = _validated_segment(owner, _OWNER, "owner")
        repository = _validated_segment(repository, _REPOSITORY, "repository name")
        tree_sha = _validated_segment(tree_sha, _FULL_SHA, "tree identifier")
        payload = await self._request_json(
            f"/repos/{owner}/{repository}/git/trees/{tree_sha}?recursive=1",
            endpoint="tree",
            maximum_response_bytes=_MAX_TREE_RESPONSE_BYTES,
        )
        if payload.get("sha") != tree_sha:
            raise GitHubGatewayError(
                "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
            )
        raw_tree = payload.get("tree")
        truncated = payload.get("truncated", False)
        if not isinstance(raw_tree, list) or not isinstance(truncated, bool):
            raise GitHubGatewayError(
                "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
            )

        entries: list[GitHubTreeEntry] = []
        tree_entry_paths: list[str] = []
        for item in raw_tree:
            if not isinstance(item, dict):
                raise GitHubGatewayError(
                    "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
                )
            path = item.get("path")
            if not isinstance(path, str) or not path:
                raise GitHubGatewayError(
                    "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
                )
            entry_type = item.get("type")
            mode = item.get("mode")
            allowed_modes = (
                _TREE_MODES_BY_TYPE.get(entry_type)
                if isinstance(entry_type, str)
                else None
            )
            if (
                allowed_modes is None
                or not isinstance(mode, str)
                or mode not in allowed_modes
            ):
                raise GitHubGatewayError(
                    "GITHUB_TREE_UNREADABLE",
                    "The GitHub repository tree could not be read.",
                )
            tree_entry_paths.append(path)
            if entry_type != "blob":
                continue
            blob_sha = item.get("sha")
            size = item.get("size")
            if (
                not isinstance(blob_sha, str)
                or not _FULL_SHA.fullmatch(blob_sha)
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size < 0
            ):
                raise GitHubGatewayError(
                    "GITHUB_TREE_UNREADABLE", "The GitHub repository tree could not be read."
                )
            entries.append(
                GitHubTreeEntry(
                    path=path,
                    blob_sha=blob_sha,
                    size_bytes=size,
                    mode=mode,
                )
            )
        return GitHubTree(
            entries=tuple(entries),
            truncated=truncated,
            tree_entry_paths=tuple(tree_entry_paths),
        )

    async def get_blob(
        self, owner: str, repository: str, blob_sha: str, *, maximum_bytes: int
    ) -> bytes:
        owner = _validated_segment(owner, _OWNER, "owner")
        repository = _validated_segment(repository, _REPOSITORY, "repository name")
        blob_sha = _validated_segment(blob_sha, _FULL_SHA, "blob identifier")
        payload = await self._request_json(
            f"/repos/{owner}/{repository}/git/blobs/{blob_sha}",
            endpoint="blob",
            maximum_response_bytes=((maximum_bytes + 2) // 3 * 4) + _JSON_ENVELOPE_BYTES,
        )
        if payload.get("encoding") != "base64" or payload.get("sha") != blob_sha:
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned invalid file content."
            )
        encoded = payload.get("content")
        declared_size = payload.get("size")
        if (
            not isinstance(encoded, str)
            or not isinstance(declared_size, int)
            or isinstance(declared_size, bool)
            or declared_size < 0
            or declared_size > maximum_bytes
        ):
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned invalid file content."
            )
        try:
            compact = re.sub(r"\s+", "", encoded)
            content = base64.b64decode(compact, validate=True)
        except (ValueError, binascii.Error) as error:
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned invalid file content."
            ) from error
        if len(content) != declared_size or len(content) > maximum_bytes:
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned invalid file content."
            )
        return content

    async def _request_json(
        self,
        path: str,
        *,
        endpoint: str,
        maximum_response_bytes: int = _MAX_METADATA_RESPONSE_BYTES,
        use_reserved_request: bool = False,
    ) -> Mapping[str, Any]:
        url = validate_github_api_url(f"{_API_ORIGIN}{path}")
        async with self._counter_lock:
            if use_reserved_request:
                if self._repository_verification_state != "reserved":
                    raise RuntimeError("repository verification request was not reserved")
                self._repository_verification_state = "consumed"
            else:
                reserved = int(self._repository_verification_state == "reserved")
                if self.requests_made >= self._request_limit - reserved:
                    raise GitHubRequestLimitReached()
            if self.requests_made >= self._request_limit:
                raise GitHubRequestLimitReached()
            self.requests_made += 1

        async with self._semaphore:
            self._in_flight += 1
            self.maximum_concurrency = max(self.maximum_concurrency, self._in_flight)
            try:
                try:
                    async with self._client.stream(
                        "GET", url, follow_redirects=False
                    ) as response:
                        self._raise_for_status(response, endpoint=endpoint)
                        if response.history or validate_github_api_url(response.url) != url:
                            raise GitHubGatewayError(
                                "GITHUB_UNAVAILABLE",
                                "GitHub returned an unsupported redirect.",
                            )
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > maximum_response_bytes:
                                code = (
                                    "GITHUB_TREE_UNREADABLE"
                                    if endpoint == "tree"
                                    else "GITHUB_UNAVAILABLE"
                                )
                                message = (
                                    "The GitHub repository tree could not be read."
                                    if endpoint == "tree"
                                    else "GitHub returned an invalid response."
                                )
                                raise GitHubGatewayError(code, message)
                            body.extend(chunk)
                except httpx.TimeoutException as error:
                    raise GitHubGatewayError(
                        "GITHUB_TIMEOUT",
                        "GitHub did not respond within the configured timeout.",
                    ) from error
                except httpx.HTTPError as error:
                    raise GitHubGatewayError(
                        "GITHUB_UNAVAILABLE", "GitHub is currently unavailable."
                    ) from error
            finally:
                self._in_flight -= 1

        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, ValueError) as error:
            code = "GITHUB_TREE_UNREADABLE" if endpoint == "tree" else "GITHUB_UNAVAILABLE"
            message = (
                "The GitHub repository tree could not be read."
                if endpoint == "tree"
                else "GitHub returned an invalid response."
            )
            raise GitHubGatewayError(code, message) from error
        if not isinstance(payload, dict):
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned an invalid response."
            )
        return payload

    @staticmethod
    def _raise_for_status(response: httpx.Response, *, endpoint: str) -> None:
        if 300 <= response.status_code < 400:
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub returned an unsupported redirect."
            )
        if response.status_code == 404:
            code = (
                "REPOSITORY_CHANGED_DURING_SCAN"
                if endpoint == "repository_verification"
                else "REPOSITORY_NOT_FOUND"
                if endpoint in {"repository", "commit"}
                else "GITHUB_TREE_UNREADABLE"
                if endpoint == "tree"
                else "GITHUB_UNAVAILABLE"
            )
            message = (
                "The GitHub repository identity changed while the scan was running."
                if code == "REPOSITORY_CHANGED_DURING_SCAN"
                else "The public repository could not be found."
                if code == "REPOSITORY_NOT_FOUND"
                else "The GitHub repository tree could not be read."
                if code == "GITHUB_TREE_UNREADABLE"
                else "GitHub is currently unavailable."
            )
            raise GitHubGatewayError(code, message)
        rate_limited = response.status_code == 429 or (
            response.status_code == 403
            and response.headers.get("x-ratelimit-remaining") == "0"
        )
        if rate_limited:
            raise GitHubGatewayError(
                "GITHUB_RATE_LIMITED", "GitHub rate limiting prevented the request."
            )
        if response.status_code == 403 and endpoint == "repository_verification":
            raise GitHubGatewayError(
                "REPOSITORY_CHANGED_DURING_SCAN",
                "The GitHub repository identity changed while the scan was running.",
            )
        if response.status_code == 403 and endpoint == "repository":
            raise GitHubGatewayError(
                "REPOSITORY_NOT_PUBLIC", "Only public GitHub repositories are supported."
            )
        if response.status_code != 200:
            raise GitHubGatewayError(
                "GITHUB_UNAVAILABLE", "GitHub is currently unavailable."
            )


class GitHubGateway:
    """Factory for scan-scoped clients with no persistent repository state."""

    def __init__(
        self,
        *,
        token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token if token is not None else os.getenv("GITHUB_TOKEN")
        self._transport = transport

    @asynccontextmanager
    async def open_scan(
        self,
        *,
        request_limit: int,
        concurrency: int,
        timeout_seconds: float,
    ) -> AsyncIterator[GitHubScanClient]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SkillProof/0.1",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        timeout = httpx.Timeout(timeout_seconds)
        async with httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
            transport=self._transport,
            trust_env=False,
        ) as client:
            yield GitHubScanClient(
                client,
                request_limit=request_limit,
                concurrency=concurrency,
            )
