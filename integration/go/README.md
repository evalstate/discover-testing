# Go live MCP 2026-07-28 fixture

This directory is a standalone Go integration fixture pinned to the local Go
SDK checkout at commit `0c004ee48a11d6752eed40b1b7a5cdee58a55acd`:

```go
replace github.com/modelcontextprotocol/go-sdk => /home/evalstate/reference/go-sdk
```

It deliberately creates an MCP server with
`Capabilities: &mcp.ServerCapabilities{}`. This is important: a nil
capabilities option would retain the SDK's historical `logging` default,
whereas this fixture advertises the empty JSON object (`{}`).

The fixture uses native SDK `StreamableHTTPHandler` stateless mode. In this
SDK's interpretation, the standard `subscriptions/listen` RPC is still present
without an optional server notification capability. The server therefore:

1. sends the mandatory `notifications/subscriptions/acknowledged` first;
2. agrees to an empty notification set (`"notifications": {}`); and
3. immediately sends the normal `SubscriptionsListenResult` completion.

## Run it

From this directory:

```bash
go run ./cmd/empty-listen-server -addr 127.0.0.1:8080 -path /mcp
```

In another shell:

```bash
go run ./cmd/empty-listen-probe -endpoint http://127.0.0.1:8080/mcp
```

The default probe expects an empty acknowledgment followed by immediate
graceful completion. To test a server that deliberately retains the empty
subscription, use:

```bash
go run ./cmd/empty-listen-probe \
  -endpoint http://127.0.0.1:3000/mcp \
  -listen-lifecycle retained \
  -listen-window 350ms
```

In retained mode the probe requires an empty acknowledgment, verifies that the
SSE response remains active through the bounded window, sends a subsequent
`tools/list` before local close, and then closes the session cleanly.

The probe uses the official public Go SDK APIs:

- `mcp.NewClient` and `Client.Connect`;
- `ResourceListChangedHandler`, which enables the SDK's 2026 auto-listen;
- `Client.AddReceivingMiddleware`, to observe the acknowledgement;
- `ClientSession.ListTools`, to confirm liveness after the completed listen
  (and receive the expected empty tool list).

Because `SubscriptionsListenResult` is consumed by the SDK's asynchronous
auto-listen machinery and has no public completion callback, the probe also
uses a transparent standard-library `http.RoundTripper` wrapper. It copies
the already-consumed HTTP/SSE bytes without changing them and records that the
listen response contains a JSON-RPC `result`. This distinguishes a graceful
immediate completion from a transport close.

Run the local integration smoke test with:

```bash
go test ./...
```
