"""Read-only MCP resource fixture for restricted context-client tests."""

import sys

from mcp.server.fastmcp import FastMCP

print("fixture-child-secret-must-not-reach-parent-stderr", file=sys.stderr)

mcp = FastMCP("Context fixture")


@mcp.resource("docs://approved/job", mime_type="text/plain")
def approved_job() -> str:
    return "Python and FastAPI are required. Pytest experience is preferred."


@mcp.resource("docs://approved/oversized", mime_type="text/plain")
def oversized_document() -> str:
    return "x" * 200_001


@mcp.resource("docs://private/hidden", mime_type="text/plain")
def hidden_document() -> str:
    return "This must never appear in the approved resource inventory."


if __name__ == "__main__":
    mcp.run(transport="stdio")
