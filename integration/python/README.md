# Python live `subscriptions/listen` fixture

These scripts target MCP **2026-07-28** and the Python SDK reference checkout
at commit `a4f4ccd`.  They intentionally exercise the official high-level
`mcp.Client` over its URL-based Streamable HTTP transport.

## Fixture

`no_listen_server.py` is a native low-level `mcp.server.lowlevel.Server`.  It
does **not** register `on_subscriptions_listen`, so `subscriptions/listen` is
truly unsupported and returns JSON-RPC `METHOD_NOT_FOUND` (`-32601`).  This is
different from an `MCPServer`, which installs a listen handler and can
acknowledge an empty honored-filter subset.

`highlevel_default_server.py` is the contrasting high-level `MCPServer`
default. It installs the SDK's `ListenHandler` automatically, acknowledges all
requested known notification kinds, and retains the request's SSE stream even
when this minimal fixture never publishes an event.

The server reads:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MCP_HOST` | `127.0.0.1` | Bind address |
| `MCP_PORT` | `8000` | Bind port |
| `MCP_PATH` | `/mcp` | Streamable HTTP path |
| `MCP_LOG_LEVEL` | `info` | Uvicorn log level |

Run it with the pinned SDK source first on `PYTHONPATH`:

```bash
export PYTHONPATH=/home/evalstate/reference/python-sdk/src:/home/evalstate/reference/python-sdk/src/mcp-types
MCP_HOST=127.0.0.1 MCP_PORT=8000 python integration/python/no_listen_server.py
```

## Probe

`listen_probe.py` connects using `Client(endpoint)` (the official URL /
Streamable HTTP connector), then calls `Client.listen` with all three list
change filters.  It emits exactly one JSON line on stdout.  Its observation
fields distinguish connection open/close, listen acknowledgement/open/close,
and an error received before acknowledgement.

```bash
export PYTHONPATH=/home/evalstate/reference/python-sdk/src:/home/evalstate/reference/python-sdk/src/mcp-types
MCP_HOST=127.0.0.1 MCP_PORT=8000 python integration/python/listen_probe.py
```

Set `MCP_URL` to probe another endpoint.  Otherwise the probe constructs the
URL from `MCP_HOST`, `MCP_PORT`, and `MCP_PATH`. Bounds are
`MCP_PROBE_ACK_TIMEOUT_SECONDS` (default `3`),
`MCP_PROBE_LIVENESS_SECONDS` (default `0.35`), and
`MCP_PROBE_TIMEOUT_SECONDS` (default `8`).

For this fixture, the expected JSON has
`observations.listen.acknowledged == false`, `opened == false`, and an error
with `code == -32601`; the process still exits successfully because rejection
is the scenario being observed.
