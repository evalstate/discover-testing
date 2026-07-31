"""A native high-level MCPServer with its default listen support enabled.

Unlike low-level ``Server``, ``MCPServer`` installs ``ListenHandler``
unconditionally. With no user tools, prompts, or resources registered, this
fixture demonstrates the high-level default routing/lifetime behavior.
"""

from __future__ import annotations

import os

import uvicorn
from mcp.server.mcpserver import MCPServer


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

server = MCPServer(
    "native-highlevel-default-listen",
    version="2026-07-28-test",
    instructions="High-level default fixture with no user features registered.",
)
app = server.streamable_http_app(streamable_http_path=PATH, host=HOST)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level=os.environ.get("MCP_LOG_LEVEL", "info"))
