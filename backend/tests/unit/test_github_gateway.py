"""Mocked-HTTP checks for the strict GitHub REST adapter."""

from __future__ import annotations

import base64

import httpx
import pytest

from app.integrations.github import GitHubGateway, GitHubGatewayError
from app.integrations.github.gateway import validate_github_api_url

COMMIT_SHA = "a" * 40
BLOB_SHA = "b" * 40
TREE_SHA = "c" * 40


def _metadata(
    *,
    repository_id: int = 42,
    owner: str = "Octocat",
    repository: str = "Example",
    default_branch: str = "main",
    private: object = False,
) -> dict[str, object]:
    return {
        "id": repository_id,
        "name": repository,
        "full_name": f"{owner}/{repository}",
        "owner": {"login": owner},
        "default_branch": default_branch,
        "private": private,
    }


@pytest.mark.asyncio
async def test_gateway_resolves_once_and_uses_pinned_sha_for_tree_and_blob() -> None:
    requested: list[str] = []
    content = b"from fastapi import FastAPI\n"

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == "/repos/Octocat/Example":
            return httpx.Response(
                200,
                json=_metadata(default_branch="feature/current"),
            )
        if request.url.path == "/repos/Octocat/Example/commits/feature/current":
            return httpx.Response(
                200,
                json={"sha": COMMIT_SHA, "commit": {"tree": {"sha": TREE_SHA}}},
            )
        if request.url.path.endswith(f"/git/trees/{TREE_SHA}"):
            assert dict(request.url.params) == {"recursive": "1"}
            return httpx.Response(
                200,
                json={
                    "sha": TREE_SHA,
                    "truncated": False,
                    "tree": [
                        {
                            "path": "app/main.py",
                            "type": "blob",
                            "mode": "100644",
                            "sha": BLOB_SHA,
                            "size": len(content),
                        }
                    ],
                },
            )
        if request.url.path.endswith(f"/git/blobs/{BLOB_SHA}"):
            return httpx.Response(
                200,
                json={
                    "sha": BLOB_SHA,
                    "encoding": "base64",
                    "size": len(content),
                    "content": base64.b64encode(content).decode(),
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=2, timeout_seconds=1
    ) as client:
        resolved = await client.resolve_repository("Octocat", "Example")
        tree = await client.get_tree("Octocat", "Example", resolved.tree_sha)
        blob = await client.get_blob(
            "Octocat", "Example", tree.entries[0].blob_sha, maximum_bytes=1024
        )

    assert resolved.commit_sha == COMMIT_SHA
    assert resolved.tree_sha == TREE_SHA
    assert resolved.canonical_owner == "Octocat"
    assert resolved.canonical_repository == "Example"
    assert tree.entries[0].mode == "100644"
    assert blob == content
    assert requested == [
        "https://api.github.com/repos/Octocat/Example",
        "https://api.github.com/repos/Octocat/Example/commits/feature%2Fcurrent",
        f"https://api.github.com/repos/Octocat/Example/git/trees/{TREE_SHA}?recursive=1",
        f"https://api.github.com/repos/Octocat/Example/git/blobs/{BLOB_SHA}",
    ]


@pytest.mark.asyncio
async def test_gateway_reserves_final_verification_from_the_hard_request_budget() -> None:
    metadata_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls
        if request.url.path == "/repos/octocat/example":
            metadata_calls += 1
            return httpx.Response(
                200,
                json=_metadata(owner="octocat", repository="example"),
            )
        if request.url.path == "/repos/octocat/example/commits/main":
            return httpx.Response(
                200,
                json={"sha": COMMIT_SHA, "commit": {"tree": {"sha": TREE_SHA}}},
            )
        raise AssertionError(f"unexpected request: {request.url}")

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=3, concurrency=1, timeout_seconds=1
    ) as client:
        resolved = await client.resolve_repository("octocat", "example")
        await client.reserve_repository_verification()

        with pytest.raises(GitHubGatewayError) as caught:
            await client.get_tree("octocat", "example", TREE_SHA)

        assert caught.value.code == "SCAN_LIMIT_PREVENTED_RESULT"
        await client.verify_repository_identity("octocat", "example", resolved)

    assert metadata_calls == 2
    assert client.requests_made == 3
    assert client.remaining_requests == 0


@pytest.mark.asyncio
async def test_gateway_final_verification_rejects_reused_repository_alias() -> None:
    metadata_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls
        if request.url.path == "/repos/octocat/example":
            metadata_calls += 1
            repository_id = 42 if metadata_calls == 1 else 84
            return httpx.Response(
                200,
                json=_metadata(
                    repository_id=repository_id,
                    owner="octocat",
                    repository="example",
                ),
            )
        if request.url.path == "/repos/octocat/example/commits/main":
            return httpx.Response(
                200,
                json={"sha": COMMIT_SHA, "commit": {"tree": {"sha": TREE_SHA}}},
            )
        raise AssertionError(f"unexpected request: {request.url}")

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=3, concurrency=1, timeout_seconds=1
    ) as client:
        resolved = await client.resolve_repository("octocat", "example")
        await client.reserve_repository_verification()
        with pytest.raises(GitHubGatewayError) as caught:
            await client.verify_repository_identity("octocat", "example", resolved)

    assert caught.value.code == "REPOSITORY_CHANGED_DURING_SCAN"
    assert "identity changed" in caught.value.safe_message
    assert metadata_calls == 2
    assert client.requests_made == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("private_value", [None, 0, "false"])
async def test_gateway_fails_closed_when_repository_visibility_is_not_false(
    private_value: object,
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        metadata = _metadata(owner="octocat", repository="example")
        if private_value is not None:
            metadata["private"] = private_value
        else:
            metadata.pop("private")
        return httpx.Response(200, json=metadata)

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.resolve_repository("octocat", "example")

    assert caught.value.code == "REPOSITORY_NOT_PUBLIC"
    assert requested == ["https://api.github.com/repos/octocat/example"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "commit_payload",
    [
        {"sha": COMMIT_SHA},
        {"sha": COMMIT_SHA, "commit": None},
        {"sha": COMMIT_SHA, "commit": {}},
        {"sha": COMMIT_SHA, "commit": {"tree": None}},
        {"sha": COMMIT_SHA, "commit": {"tree": {}}},
        {"sha": COMMIT_SHA, "commit": {"tree": {"sha": "not-a-sha"}}},
    ],
)
async def test_gateway_rejects_malformed_commit_tree(
    commit_payload: dict[str, object],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/octocat/example":
            return httpx.Response(
                200,
                json=_metadata(owner="octocat", repository="example"),
            )
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json=commit_payload)
        raise AssertionError(f"unexpected request: {request.url}")

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.resolve_repository("octocat", "example")

    assert caught.value.code == "GITHUB_UNAVAILABLE"


@pytest.mark.asyncio
async def test_gateway_rejects_tree_response_for_a_different_root_sha() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"sha": "d" * 40, "truncated": False, "tree": []},
        )

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.get_tree("octocat", "example", TREE_SHA)

    assert caught.value.code == "GITHUB_TREE_UNREADABLE"


@pytest.mark.asyncio
async def test_gateway_rejects_redirect_without_following_it() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://example.org/private"})

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError, match="unsupported redirect") as caught:
            await client.resolve_repository("octocat", "example")

    assert caught.value.code == "GITHUB_UNAVAILABLE"
    assert requested == ["https://api.github.com/repos/octocat/example"]


@pytest.mark.parametrize(
    "url",
    [
        "http://api.github.com/repos/octocat/example",
        "https://api.github.com.evil.test/repos/octocat/example",
        "https://api.github.com/user",
        "https://api.github.com/repos/octocat/example/issues",
        "https://api.github.com/repos/octocat/example?redirect=https://evil.test",
    ],
)
def test_gateway_url_allowlist_rejects_unapproved_urls(url: str) -> None:
    with pytest.raises(GitHubGatewayError, match="unsupported endpoint"):
        validate_github_api_url(url)


@pytest.mark.asyncio
async def test_gateway_translates_timeout_without_leaking_upstream_details() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("secret upstream diagnostic", request=request)

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.resolve_repository("octocat", "example")

    assert caught.value.code == "GITHUB_TIMEOUT"
    assert "secret" not in caught.value.safe_message


@pytest.mark.asyncio
async def test_gateway_rejects_malformed_tree() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "sha": TREE_SHA,
                "tree": [{"type": "blob", "path": "../bad"}],
            },
        )

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.get_tree("octocat", "example", TREE_SHA)

    assert caught.value.code == "GITHUB_TREE_UNREADABLE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode_fields",
    [
        {},
        {"mode": None},
        {"mode": 100644},
        {"mode": "100600"},
        {"mode": "120001"},
    ],
)
async def test_gateway_fails_closed_for_missing_or_unknown_blob_mode(
    mode_fields: dict[str, object],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        entry: dict[str, object] = {
            "path": "app/main.py",
            "type": "blob",
            "sha": BLOB_SHA,
            "size": 20,
        }
        entry.update(mode_fields)
        return httpx.Response(
            200,
            json={
                "sha": TREE_SHA,
                "truncated": False,
                "tree": [entry],
            },
        )

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        with pytest.raises(GitHubGatewayError) as caught:
            await client.get_tree("octocat", "example", TREE_SHA)

    assert caught.value.code == "GITHUB_TREE_UNREADABLE"


@pytest.mark.asyncio
async def test_gateway_propagates_only_known_regular_and_symlink_blob_modes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "sha": TREE_SHA,
                "truncated": False,
                "tree": [
                    {
                        "path": "regular.py",
                        "type": "blob",
                        "mode": "100644",
                        "sha": "1" * 40,
                        "size": 10,
                    },
                    {
                        "path": "executable.py",
                        "type": "blob",
                        "mode": "100755",
                        "sha": "2" * 40,
                        "size": 20,
                    },
                    {
                        "path": "linked.py",
                        "type": "blob",
                        "mode": "120000",
                        "sha": "3" * 40,
                        "size": 9,
                    },
                ],
            },
        )

    gateway = GitHubGateway(token="", transport=httpx.MockTransport(handler))
    async with gateway.open_scan(
        request_limit=10, concurrency=1, timeout_seconds=1
    ) as client:
        tree = await client.get_tree("octocat", "example", TREE_SHA)

    assert [(item.path, item.mode) for item in tree.entries] == [
        ("regular.py", "100644"),
        ("executable.py", "100755"),
        ("linked.py", "120000"),
    ]
