"""End-to-end stdio handshake against the packaged SkillProof MCP server."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import TextIO, cast

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from app.mcp.server import SERVER_INSTRUCTIONS

BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
async def test_stdio_subprocess_initializes_without_stdout_contamination() -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp"],
        cwd=BACKEND_ROOT,
    )

    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
        async with stdio_client(parameters, errlog=cast(TextIO, stderr)) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                initialized = await session.initialize()
                tools = await session.list_tools()
                resources = await session.list_resources()
                templates = await session.list_resource_templates()
                contract = await session.read_resource(
                    AnyUrl("skillproof://contracts/evidence/0.1")
                )

    assert initialized.instructions == SERVER_INSTRUCTIONS
    assert {tool.name for tool in tools.tools} == {
        "check_skillproof_health",
        "start_repository_scan",
        "get_scan_status",
        "list_scan_evidence",
        "get_evidence_item",
    }
    assert {str(resource.uri) for resource in resources.resources} == {
        "skillproof://contracts/evidence/0.1"
    }
    assert {template.uriTemplate for template in templates.resourceTemplates} == {
        "skillproof://scans/{scan_id}",
        "skillproof://scans/{scan_id}/evidence/{evidence_id}",
    }
    assert len(contract.contents) == 1
    contract_text = getattr(contract.contents[0], "text", None)
    assert isinstance(contract_text, str)
    assert json.loads(contract_text)["$id"] == "skillproof://contracts/evidence/0.1"
