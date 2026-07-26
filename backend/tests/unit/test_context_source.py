"""Allowlist and subprocess-boundary tests for the restricted MCP context source."""

from __future__ import annotations

import asyncio
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import app.context.mcp_source as mcp_source_module
from app.context.mcp_source import (
    MAX_CONTEXT_RESOURCE_BYTES,
    MAX_CONTEXT_RESOURCE_PAGES,
    MAX_CONTEXT_RESOURCE_PARTS,
    MAX_CONTEXT_STDIO_FRAME_BYTES,
    ContextUriPrefixPolicy,
    McpStdioContextSource,
    McpStdioSourceConfig,
)
from app.domain.context import ContextImportPurpose, ContextSourceError

FIXTURE_SERVER = Path(__file__).parents[1] / "fixtures" / "context_mcp_server.py"
OVERSIZED_WIRE_SERVER = (
    Path(__file__).parents[1] / "fixtures" / "oversized_context_mcp_server.py"
)


def _source(
    *,
    command: str = "approved-mcp",
    args: tuple[str, ...] = (),
    timeout_seconds: float = 10.0,
) -> McpStdioContextSource:
    return McpStdioContextSource(
        McpStdioSourceConfig(
            id="approved",
            name="Approved documents",
            command=command,
            args=args,
            allowed_uri_prefixes=(
                ContextUriPrefixPolicy(
                    prefix="docs://approved/",
                    purposes=frozenset(
                        {ContextImportPurpose.JOB, ContextImportPurpose.RESUME}
                    ),
                ),
            ),
            timeout_seconds=timeout_seconds,
        )
    )


def test_context_source_exposes_only_safe_metadata() -> None:
    source = _source()

    assert source.summary.id == "approved"
    assert source.summary.name == "Approved documents"
    assert source.summary.purposes == (
        ContextImportPurpose.JOB,
        ContextImportPurpose.RESUME,
    )


def test_context_source_enforces_import_purpose_per_prefix() -> None:
    source = McpStdioContextSource(
        McpStdioSourceConfig(
            id="approved",
            name="Approved documents",
            command="approved-mcp",
            args=(),
            allowed_uri_prefixes=(
                ContextUriPrefixPolicy(
                    prefix="docs://approved/jobs/",
                    purposes=frozenset({ContextImportPurpose.JOB}),
                ),
                ContextUriPrefixPolicy(
                    prefix="docs://approved/resumes/",
                    purposes=frozenset({ContextImportPurpose.RESUME}),
                ),
            ),
        )
    )

    assert source.allows_import(
        "docs://approved/jobs/backend", ContextImportPurpose.JOB
    )
    assert not source.allows_import(
        "docs://approved/jobs/backend", ContextImportPurpose.RESUME
    )
    assert source.allows_import(
        "docs://approved/resumes/current", ContextImportPurpose.RESUME
    )
    assert not source.allows_import(
        "docs://approved/resumes/current", ContextImportPurpose.JOB
    )


@pytest.mark.asyncio
async def test_context_source_rejects_uri_outside_admin_allowlist_before_launch() -> None:
    with pytest.raises(ContextSourceError) as error:
        await _source().read_resource("file:///private/resume.txt")

    assert error.value.code == "CONTEXT_RESOURCE_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_context_source_rejects_secret_bearing_cursor_before_launch() -> None:
    with pytest.raises(ContextSourceError) as error:
        await _source().list_resources(
            cursor="ghp_1234567890abcdefghijklmnopqrstuvwxyz"
        )

    assert error.value.code == "CONTEXT_SOURCE_PROTOCOL_ERROR"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "uri",
    [
        "docs://approved/../private",
        "docs://approved/%2e%2e/private",
        "docs://approved/%252e%252e/private",
        "docs://approved\\..\\private",
        "docs://approved.evil/job",
        "docs://user:password@approved/job",
        "docs://approved/job?access_token=secret",
    ],
)
async def test_context_source_rejects_traversal_and_prefix_confusion_before_launch(
    uri: str,
) -> None:
    with pytest.raises(ContextSourceError) as error:
        await _source().read_resource(uri)

    assert error.value.code == "CONTEXT_RESOURCE_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_context_source_lists_and_reads_only_allowlisted_resources() -> None:
    source = _source(command=sys.executable, args=(str(FIXTURE_SERVER),))

    page = await source.list_resources()
    document = await source.read_resource("docs://approved/job")

    assert {item.uri for item in page.data} == {
        "docs://approved/job",
        "docs://approved/oversized",
    }
    assert "private" not in " ".join(item.uri for item in page.data)
    assert document.text.startswith("Python and FastAPI")


@pytest.mark.asyncio
async def test_context_source_reads_only_resources_advertised_by_the_server() -> None:
    source = _source(command=sys.executable, args=(str(FIXTURE_SERVER),))

    with pytest.raises(ContextSourceError) as error:
        await source.read_resource("docs://approved/not-advertised")

    assert error.value.code == "CONTEXT_RESOURCE_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_context_source_discards_child_stderr(capfd: pytest.CaptureFixture[str]) -> None:
    source = _source(command=sys.executable, args=(str(FIXTURE_SERVER),))

    await source.list_resources()

    captured = capfd.readouterr()
    assert "fixture-child-secret" not in captured.err


@pytest.mark.asyncio
async def test_context_source_rejects_oversized_resource_after_read() -> None:
    source = _source(command=sys.executable, args=(str(FIXTURE_SERVER),))

    with pytest.raises(ContextSourceError) as error:
        await source.read_resource("docs://approved/oversized")

    assert error.value.code == "CONTEXT_RESOURCE_TOO_LARGE"
    assert MAX_CONTEXT_RESOURCE_BYTES == 200_000


@pytest.mark.asyncio
async def test_context_source_rejects_oversized_frame_before_sdk_parsing(
    capfd: pytest.CaptureFixture[str],
) -> None:
    response_name_bytes = MAX_CONTEXT_STDIO_FRAME_BYTES + 1_048_576
    source = _source(
        command=sys.executable,
        args=(str(OVERSIZED_WIRE_SERVER), str(response_name_bytes)),
        timeout_seconds=8,
    )

    with pytest.raises(ContextSourceError) as error:
        await source.list_resources()

    captured = capfd.readouterr()
    assert error.value.code == "CONTEXT_SOURCE_PROTOCOL_ERROR"
    assert error.value.message == (
        "The MCP context source violated the bounded stdio protocol."
    )
    assert "oversized-fixture-secret" not in captured.err
    assert MAX_CONTEXT_STDIO_FRAME_BYTES == 4_194_304


@pytest.mark.asyncio
async def test_context_source_maps_server_crash_to_safe_unavailable_error() -> None:
    source = _source(
        command=sys.executable,
        args=("-c", "raise SystemExit(7)"),
        timeout_seconds=2,
    )

    with pytest.raises(ContextSourceError) as error:
        await source.list_resources()

    assert error.value.code == "CONTEXT_SOURCE_UNAVAILABLE"
    assert "SystemExit" not in error.value.message


@pytest.mark.asyncio
async def test_context_source_terminates_child_after_timeout() -> None:
    source = _source(
        command=sys.executable,
        args=("-c", "import time; time.sleep(60)"),
        timeout_seconds=0.2,
    )
    started_at = time.monotonic()

    with pytest.raises(ContextSourceError) as error:
        await source.list_resources()

    assert time.monotonic() - started_at < 4
    assert error.value.code == "CONTEXT_SOURCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_context_source_rejects_repeated_pagination_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    calls: list[str | None] = []

    async def repeating_page(cursor: str | None = None) -> Any:
        calls.append(cursor)
        return SimpleNamespace(data=[], next_cursor="repeated")

    monkeypatch.setattr(source, "list_resources", repeating_page)

    with pytest.raises(ContextSourceError) as error:
        await source._assert_resource_advertised("docs://approved/missing")

    assert calls == [None, "repeated"]
    assert error.value.code == "CONTEXT_SOURCE_PROTOCOL_ERROR"
    assert "repeated" in error.value.message


@pytest.mark.asyncio
async def test_context_source_rejects_excessive_resource_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    calls: list[str | None] = []

    async def endless_pages(cursor: str | None = None) -> Any:
        calls.append(cursor)
        return SimpleNamespace(data=[], next_cursor=f"page-{len(calls)}")

    monkeypatch.setattr(source, "list_resources", endless_pages)

    with pytest.raises(ContextSourceError) as error:
        await source._assert_resource_advertised("docs://approved/missing")

    assert len(calls) == MAX_CONTEXT_RESOURCE_PAGES
    assert error.value.code == "CONTEXT_SOURCE_PROTOCOL_ERROR"
    assert "pagination limit" in error.value.message


class _FakeReadSession:
    result: Any

    def __init__(self, *_: Any) -> None:
        pass

    async def __aenter__(self) -> _FakeReadSession:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def initialize(self) -> None:
        return None

    async def read_resource(self, _: Any) -> Any:
        return self.result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("contents", "expected_code"),
    [
        (
            [
                SimpleNamespace(
                    uri="docs://approved/job",
                    text=f"part-{index}",
                    mimeType="text/plain",
                )
                for index in range(MAX_CONTEXT_RESOURCE_PARTS + 1)
            ],
            "CONTEXT_SOURCE_PROTOCOL_ERROR",
        ),
        (
            [
                SimpleNamespace(
                    uri="docs://approved/job",
                    text="binary-looking content",
                    mimeType="application/octet-stream",
                )
            ],
            "UNSUPPORTED_CONTEXT_RESOURCE",
        ),
        (
            [
                SimpleNamespace(
                    uri="docs://approved/job",
                    text=" \n\t ",
                    mimeType="text/plain",
                )
            ],
            "INVALID_CONTEXT_RESOURCE",
        ),
    ],
)
async def test_context_source_rejects_adversarial_resource_shapes(
    monkeypatch: pytest.MonkeyPatch,
    contents: list[Any],
    expected_code: str,
) -> None:
    from app.context import bounded_stdio

    source = _source()

    async def advertised(_: McpStdioContextSource, __: str) -> None:
        return None

    @asynccontextmanager
    async def fake_transport(*_: Any, **__: Any):
        yield object(), object()

    _FakeReadSession.result = SimpleNamespace(contents=contents)
    monkeypatch.setattr(
        McpStdioContextSource,
        "_assert_resource_advertised",
        advertised,
    )
    monkeypatch.setattr(bounded_stdio, "bounded_stdio_client", fake_transport)
    monkeypatch.setattr("mcp.ClientSession", _FakeReadSession)

    with pytest.raises(ContextSourceError) as error:
        await source.read_resource("docs://approved/job")

    assert error.value.code == expected_code


@pytest.mark.asyncio
async def test_context_source_caps_concurrent_subprocess_transports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.context import bounded_stdio

    source = _source()
    release = asyncio.Event()
    first_four_started = asyncio.Event()
    active = 0
    maximum_active = 0
    starts = 0

    class FakeListSession:
        def __init__(self, *_: Any) -> None:
            pass

        async def __aenter__(self) -> FakeListSession:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def list_resources(self, *, cursor: str | None = None) -> Any:
            return SimpleNamespace(resources=[], nextCursor=None)

    @asynccontextmanager
    async def saturated_transport(*_: Any, **__: Any):
        nonlocal active, maximum_active, starts
        active += 1
        starts += 1
        maximum_active = max(maximum_active, active)
        if starts == mcp_source_module.MAX_CONTEXT_SUBPROCESSES:
            first_four_started.set()
        try:
            await release.wait()
            yield object(), object()
        finally:
            active -= 1

    monkeypatch.setattr(
        mcp_source_module,
        "_CONTEXT_SUBPROCESS_SEMAPHORE",
        asyncio.Semaphore(mcp_source_module.MAX_CONTEXT_SUBPROCESSES),
    )
    monkeypatch.setattr(bounded_stdio, "bounded_stdio_client", saturated_transport)
    monkeypatch.setattr("mcp.ClientSession", FakeListSession)

    tasks = [asyncio.create_task(source.list_resources()) for _ in range(5)]
    await asyncio.wait_for(first_four_started.wait(), timeout=2)
    await asyncio.sleep(0)

    assert starts == mcp_source_module.MAX_CONTEXT_SUBPROCESSES
    assert not tasks[-1].done()

    release.set()
    await asyncio.gather(*tasks)

    assert starts == 5
    assert maximum_active == mcp_source_module.MAX_CONTEXT_SUBPROCESSES
