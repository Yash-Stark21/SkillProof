"""Exercise the complete local SkillProof MCP scan-to-resource workflow."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TERMINAL_SCAN_STATUSES = {"completed", "failed"}


def _structured(result: Any) -> dict[str, Any]:
    if result.isError or not isinstance(result.structuredContent, dict):
        raise RuntimeError("The MCP tool returned an execution error.")
    return result.structuredContent


async def run_smoke(
    repository_url: str | None,
    *,
    existing_scan_id: str | None,
    timeout_seconds: float,
) -> None:
    environment = os.environ.copy()
    environment["SKILLPROOF_API_BASE_URL"] = (
        "http://127.0.0.1:8000/api/v1"
    )
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp"],
        cwd=BACKEND_ROOT,
        env=environment,
    )
    deadline = time.monotonic() + timeout_seconds

    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            health = _structured(await session.call_tool("check_skillproof_health"))
            if health.get("status") != "ready":
                raise RuntimeError("SkillProof is not ready.")

            if existing_scan_id is None:
                if repository_url is None:
                    raise ValueError("A repository URL or existing scan ID is required.")
                scan = _structured(
                    await session.call_tool(
                        "start_repository_scan",
                        arguments={"repository_url": repository_url},
                    )
                )
            else:
                scan = _structured(
                    await session.call_tool(
                        "get_scan_status",
                        arguments={"scan_id": existing_scan_id},
                    )
                )
            scan_id = scan["id"]
            while scan["status"] not in TERMINAL_SCAN_STATUSES:
                if time.monotonic() >= deadline:
                    raise TimeoutError("The MCP smoke scan timed out.")
                retry = scan.get("retry_after_seconds")
                await asyncio.sleep(
                    min(float(retry) if retry is not None else 1.0, 5.0)
                )
                scan = _structured(
                    await session.call_tool(
                        "get_scan_status",
                        arguments={"scan_id": scan_id},
                    )
                )
            if scan["status"] != "completed":
                raise RuntimeError(f"The MCP smoke scan failed: {scan.get('error')}")

            evidence_page = _structured(
                await session.call_tool(
                    "list_scan_evidence",
                    arguments={"scan_id": scan_id, "limit": 1},
                )
            )
            if not evidence_page["data"]:
                raise RuntimeError("The MCP smoke repository produced no evidence.")
            evidence_id = evidence_page["data"][0]["id"]
            evidence = _structured(
                await session.call_tool(
                    "get_evidence_item",
                    arguments={
                        "scan_id": scan_id,
                        "evidence_id": evidence_id,
                    },
                )
            )
            resource_uri = evidence["resource_uri"]
            resource = await session.read_resource(AnyUrl(resource_uri))
            if len(resource.contents) != 1:
                raise RuntimeError("The exact evidence resource is unavailable.")

    print(
        f"MCP smoke passed: scan={scan_id} evidence={evidence_id} "
        f"resource={resource_uri}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("repository_url", nargs="?")
    source.add_argument("--existing-scan-id")
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    arguments = parser.parse_args()
    asyncio.run(
        run_smoke(
            arguments.repository_url,
            existing_scan_id=arguments.existing_scan_id,
            timeout_seconds=arguments.timeout_seconds,
        )
    )


if __name__ == "__main__":
    main()
