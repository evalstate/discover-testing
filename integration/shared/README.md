# Discovery / subscription HTTP fixture and probe

This directory is a **stdlib-only** interoperability harness for the MCP
`2026-07-28` Streamable HTTP revision.  It focuses on a subtle but important
modern-server signal: an unsupported `subscriptions/listen` request is not a
missing endpoint.  It is `HTTP 404` with a JSON-RPC `-32601` body.

## Components

* `modern_fixture.py` serves one local `/mcp` endpoint.  It validates modern
  request metadata and mirrored HTTP headers, answers `server/discover` with
  exactly `capabilities: {}`, and has these listen variants:

  | Variant | `subscriptions/listen` behavior |
  | --- | --- |
  | `canonical` (default) | `404 application/json`, JSON-RPC `-32601` |
  | `http-200-in-band` | `200 application/json`, JSON-RPC `-32601` |
  | `ack-without-close` | `200 text/event-stream`, first SSE message is an acknowledgement, then the stream stays open |

* `raw_http_sse_probe.py` is a raw-socket HTTP/1.1 client.  Its request has the
  required `Accept`, `Content-Type`, `MCP-Protocol-Version`, and `Mcp-Method`
  headers and a complete `2026-07-28` metadata envelope.  It records response
  status/content type, the first SSE acknowledgement and honored filter, the
  terminal JSON-RPC response/result/error, physical EOF, HTTP response-body
  completion, and whether an SSE response body was still incomplete when the
  1.5-second observation window elapsed.

  `eof` is set **only** after `recv()` returns `b""`; the intentional elapsed
  window is recorded separately as `observation_window_expired`.  An idle
  timeout is therefore never misreported as EOF.

* `../run_live_matrix.py` starts commands on automatically selected loopback
  ports, probes them, writes per-case JSON evidence, and stops the process
  group even when a case fails.

## Quick smoke test

Terminal 1:

```bash
python integration/shared/modern_fixture.py --port 8765 --variant canonical
```

Terminal 2:

```bash
python integration/shared/raw_http_sse_probe.py http://127.0.0.1:8765/mcp \
  --method server/discover
python integration/shared/raw_http_sse_probe.py http://127.0.0.1:8765/mcp \
  --method subscriptions/listen --window 1.5
```

The second record has `status: 404`, `terminal_error.code: -32601`, and a
complete response body. Physical TCP EOF is not required because the
connection may be reusable. Repeat with `--variant ack-without-close`; the listen record instead
has an acknowledgement, `terminal_response: null`, `eof: false`, and
`remains_open: true` after roughly 1.5 seconds.

## Matrix commands and profiles

Run the built-in canonical smoke case (and save evidence):

```bash
python integration/run_live_matrix.py
```

Supply server commands by config or repeat `--adapter NAME=COMMAND`. Commands
receive `MATRIX_HOST`, `MATRIX_PORT`, `PORT`, and `MCP_URL`; placeholders
`{host}`, `{port}`, `{endpoint}`, and `{url}` are substituted in command
arguments. Array commands in config are preferred because they avoid shell
quoting ambiguity.

```json
{
  "adapters": [
    {
      "name": "typescript",
      "command": ["node", "dist/server.js", "--port", "{port}"],
      "profile": "ts-empty-open",
      "endpoint": "/mcp",
      "cwd": "/absolute/path/to/server"
    }
  ]
}
```

```bash
python integration/run_live_matrix.py --config matrix.json
python integration/run_live_matrix.py \
  --adapter 'go-server=./server --port {port}'
```

Evidence defaults to `integration/evidence/<UTC timestamp>/`; choose a stable
location with `--evidence-dir artifacts/live-matrix` for CI collection.

The profiles deliberately state the expected wire behavior, rather than trying
to infer SDK intent:

| Profile | Assertion |
| --- | --- |
| `canonical-404` | empty discovery capabilities; listen is HTTP 404 plus `-32601` |
| `python-no-listen` | empty discovery capabilities; listen is unsupported (`404` plus `-32601`) and emits no acknowledgement |
| `ts-empty-open` | no requested notification capability is advertised true (`tools.listChanged` is false); listen is `200 text/event-stream`, first message is an ack with `{}`, no terminal response, and it remains open through the window |
| `go-empty-immediate` | empty discovery capabilities; listen is acknowledged with `{}` then returns HTTP 200 and an immediate `resultType: "complete"` terminal response |

`python-no-listen` names the server behavior: it has no registered
`subscriptions/listen` handler. The raw runner deliberately sends that request
to demonstrate the observable modern rejection rather than attempting to infer
intent from a process's internal state.
