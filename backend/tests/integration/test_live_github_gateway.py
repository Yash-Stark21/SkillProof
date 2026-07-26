"""Opt-in live acceptance check for the public GitHub scan boundary."""

from __future__ import annotations

import os

import pytest

from app.domain.policy import SCAN_POLICY_LIMITS
from app.integrations.github import GitHubGateway
from app.services.repository_ingestion import RepositoryIngestionService

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_GITHUB_TESTS") != "1",
    reason="Set RUN_LIVE_GITHUB_TESTS=1 for the public GitHub acceptance check.",
)


@pytest.mark.asyncio
async def test_public_repository_resolves_and_ingests_at_one_commit() -> None:
    gateway = GitHubGateway(token="")
    async with gateway.open_scan(
        request_limit=SCAN_POLICY_LIMITS["github_requests"],
        concurrency=SCAN_POLICY_LIMITS["concurrency"],
        timeout_seconds=SCAN_POLICY_LIMITS["request_timeout_seconds"],
    ) as client:
        resolved = await client.resolve_repository("octocat", "Hello-World")
        await client.reserve_repository_verification()
        tree = await client.get_tree(
            resolved.canonical_owner,
            resolved.canonical_repository,
            resolved.tree_sha,
        )
        ledger = await RepositoryIngestionService().build_ledger(
            client=client,
            owner=resolved.canonical_owner,
            repository=resolved.canonical_repository,
            commit_sha=resolved.commit_sha,
            tree=tree,
            limits=dict(SCAN_POLICY_LIMITS),
        )
        await client.verify_repository_identity("octocat", "Hello-World", resolved)

    assert ledger.commit_sha == resolved.commit_sha
    assert len(resolved.commit_sha) == 40
    assert len(resolved.tree_sha) == 40
    assert resolved.tree_sha != resolved.commit_sha
    assert ledger.files
    assert ledger.coverage_state in {"complete", "partial"}
    assert client.requests_made <= SCAN_POLICY_LIMITS["github_requests"]
