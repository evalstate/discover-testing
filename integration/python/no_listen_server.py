"""A native low-level MCP server that intentionally does not support listen.

The absence of ``on_subscriptions_listen`` is deliberate.  With the 2026-07-28
protocol this makes ``subscriptions/listen`` a JSON-RPC METHOD_NOT_FOUND request,
rather than a supported request that acknowledges an empty filter subset.
"""

from __future__ import annotations

import os

import uvicorn
from mcp.server.lowlevel import Server


def _port_from_env() -> int:
    value = int(os.environ.get("MCP_PORT", "8000"))
    if not 1 <= value <= 65535:
        raise ValueError("MCP_PORT must be between 1 and 65535")
    return value


HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = _port_from_env()
PATH = os.environ.get("MCP_PATH", "/mcp")

if not PATH.startswith("/"):
    raise ValueError("MCP_PATH must start with '/'")

# This is intentionally the SDK's low-level Server, not MCPServer.  Do not add
# on_subscriptions_listen= here: its omission is the behavior under test.
server = Server(
    "native-lowlevel-no-listen",
    version="2026-07-28-test",
    instructions="This test server intentionally does not implement subscriptions/listen.",
)
assert server.get_request_handler("subscriptions/listen") is None

# Pass the bind host to the SDK app as well, so its transport-security defaults
# correctly recognize localhost bindings.
app = server.streamable_http_app(streamable_http_path=PATH, host=HOST)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level=os.environ.get("MCP_LOG_LEVEL", "info"))
