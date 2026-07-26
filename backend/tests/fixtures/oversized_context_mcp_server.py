"""Raw MCP fixture that sends an adversarially large JSON-RPC response."""

from __future__ import annotations

import json
import sys
from typing import Any

RESPONSE_NAME_BYTES = int(sys.argv[1])

print("oversized-fixture-secret-must-not-reach-parent-stderr", file=sys.stderr)


def _write_response(payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, separators=(",", ":"))
    sys.stdout.buffer.write(serialized.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


for line in sys.stdin.buffer:
    request = json.loads(line)
    method = request.get("method")
    request_id = request.get("id")
    if method == "initialize":
        _write_response(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": request["params"]["protocolVersion"],
                    "capabilities": {"resources": {}},
                    "serverInfo": {
                        "name": "oversized-context-fixture",
                        "version": "0.1.0",
                    },
                },
            }
        )
    elif method == "resources/list":
        _write_response(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "resources": [
                        {
                            "uri": "docs://approved/adversarial",
                            "name": "x" * RESPONSE_NAME_BYTES,
                            "mimeType": "text/plain",
                        }
                    ]
                },
            }
        )
