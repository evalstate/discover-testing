# MCP 2026-07-28 `subscriptions/listen` live integration

This directory contains a minimal native Node Streamable HTTP server and a
one-line JSON client probe for the MCP `2026-07-28` listen baseline.

It is intentionally pinned to the local TypeScript SDK checkout at
`/home/evalstate/reference/typescript-sdk`, commit `cc4b416`. The package uses
`link:` dependencies so it executes the checkout's already-built packages; it
does not modify that checkout.

## Setup

```bash
cd /home/evalstate/source/discover-testing/integration/typescript
pnpm install --ignore-scripts
pnpm run typecheck
```

`node >= 20` is required by the SDK. The supplied environment has the required
local packages and `tsx`.

## Run the server

```bash
pnpm run server
```

The default bind address is `127.0.0.1:3000`; the MCP endpoint is
`http://127.0.0.1:3000/mcp`. Configure it with:

```bash
HOST=127.0.0.1 PORT=3100 SSE_KEEPALIVE_MS=1000 pnpm run server
```

`PORT=0` is supported for an OS-assigned port. `GET /healthz` is a small host
readiness endpoint; all MCP traffic is on `/mcp`.

The server factory constructs `McpServer` with
`{ capabilities: { tools: { listChanged: false } } }` and is served through
the SDK's native `createMcpHandler` plus
`toNodeHandler`. In this SDK, `subscriptions/listen` remains supported as
2026-07-28 entry-level machinery: the probe requests all baseline change
notifications, the server acknowledges their empty supported subset, and
keeps its SSE response open. The `tools` parent keeps `tools/list` available
for a follow-up session-health check without enabling tool-list change
notifications. The report treats this as the TypeScript SDK's
interpretation, not as an unambiguous conformance requirement for an empty
subset.

## Run the client probe

In another shell:

```bash
pnpm run probe
# or
pnpm run probe -- http://127.0.0.1:3100/mcp
```

The probe writes **one JSON line to stdout**. It pins protocol version
`2026-07-28`, uses `StreamableHTTPClientTransport`, and explicitly requests all
three list-change selectors with `Client.listen(...)`. It reports connect/ack
state, the honored filter, a bounded open-stream observation, and errors. A successful baseline
result has `ack: true`, `honoredFilterIsEmpty: true`, and
`streamLiveness.remainedOpen: true`.

The timers are bounded and configurable:

```bash
PROBE_TIMEOUT_MS=1500 PROBE_LIVENESS_MS=350 PROBE_CLEANUP_TIMEOUT_MS=1000 pnpm run probe
```

Each accepts an integer in `100..10000` except `PROBE_LIVENESS_MS`, which
accepts `50..10000`.
