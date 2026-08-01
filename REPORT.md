# `subscriptions/listen` when subscriptions are unavailable

**Protocol release:** MCP `2026-07-28` only  
**Investigation date:** 2026-07-31  
**Method:** code inspection plus live Streamable HTTP integration tests

For the short, question-by-question client and server defaults, see
[SDK defaults: client behavior and server-author controls](MCP_SUBSCRIPTIONS_LISTEN_INTEROPERABILITY.md#sdk-defaults-client-behavior-and-server-author-controls).

## Executive answer

There are two different conditions that are easy to call “subscriptions are
not supported,” and the SDKs do not treat them the same:

1. **The server does not implement the `subscriptions/listen` RPC.**
   The 2026-07-28 Streamable HTTP specification is explicit: return HTTP `404`
   with JSON-RPC `-32601 Method not found`. In both tested absent-method
   fixtures the response was complete JSON, no acknowledgment was sent, and no
   SSE response body remained open. Python's low-level `Server` can represent
   this state and produced that result. The specification fixes the
   status/error pair but does not expressly require JSON rather than SSE.

2. **The RPC exists, but none of the requested notification kinds are
   supported.**
   The server acknowledges the supported subset, which can be `{}`. The core
   schema defines no standardized top-level `subscriptions` server capability.
   TypeScript and Go always install the RPC in their standard server entries,
   so this is their closest native representation of “unsupported.”

The decisive server difference is what follows an empty acknowledgment:

| Native server case | Wire result | SSE body incomplete after 1.5 s? |
| --- | --- | --- |
| Python low-level `Server`, no listen handler | HTTP `404`, JSON `-32601`, no ack | **No** |
| Python high-level `MCPServer` default | HTTP `200` SSE, acknowledges every requested known kind | **Yes, through the observation window** |
| TypeScript `createMcpHandler`, no notification capability true | HTTP `200` SSE, ack `{}` | **Yes, through the observation window** |
| Go `NewServer`, capabilities `{}` | HTTP `200` SSE, ack `{}`, immediate graceful result | **No** |

Therefore, the undesired retained-SSE case occurs in the standard TypeScript
handler when the accepted subset is empty: no subscription event or terminal
response was delivered during the 1.5-second test window (SSE keepalive
comments were enabled). Python's high-level server similarly retained the SSE
response through the window, although it describes itself as supporting all
four subscription categories and acknowledges them rather than returning an
empty subset. Go avoids retention by immediately completing an empty
subscription. The tested truly absent-method fixtures did not open SSE.

## Scope and revisions

All upstream references were fetched before testing. The three SDK checkouts
matched their recorded `origin/main` revisions. Specification conclusions are
pinned to release tag commit `5f5440bb…`, while the manifest separately records
the newer protocol repository `origin/main`.

| Component | Revision tested |
| --- | --- |
| MCP specification | tag `2026-07-28`, `5f5440bb26a62e2cf3440b92da5a667efa03b267` |
| Python SDK | `a4f4ccd091138771535e17191123f20b30fda68e` (`v2.0.0-4-ga4f4ccd0`) |
| TypeScript SDK | `cc4b41617ce3601b1290d67216ea0b194a3cd9ac` (`2.0.0`) |
| Go SDK | `0c004ee48a11d6752eed40b1b7a5cdee58a55acd` (`v1.7.0-2-g0c004ee`) |

The machine-readable revision and toolchain record is
[`integration/evidence/2026-07-31-final/manifest.json`](integration/evidence/2026-07-31-final/manifest.json).

## What the 2026-07-28 specification says

### Normative points

1. Subscribe-and-notify is a base message pattern, and all implementations
   **MUST** support the base protocol, versioning, and message patterns
   ([basic protocol lines 17-19](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/index.mdx#L17-L19),
   [message patterns lines 174-180](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/index.mdx#L174-L180)).

2. `subscriptions/listen` opens a long-lived stream that “stays open and
   delivers notifications until the client cancels it”
   ([subscriptions lines 7-10](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L7-L10)).

3. The acknowledgment must be the first subscription message. Its
   `notifications` field is the subset the server agreed to honor; unsupported
   requested types are omitted. Clients should handle omissions gracefully
   ([subscriptions lines 52-81](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L52-L81)).

4. A server may tear down a subscription. It should then send the final empty
   result before closing; an abrupt transport close carries no result
   ([subscriptions lines 116-157](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L116-L157)).

5. Over Streamable HTTP, a listen response is an SSE response stream that
   stays open for opted-in change notifications
   ([transport lines 107-134](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/transports/streamable-http.mdx#L107-L134)).
   The message-flow diagram likewise shows ack, then “Stream stays open,” until
   client or server closure
   ([transport lines 215-231](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/transports/streamable-http.mdx#L215-L231)).

6. If a requested RPC method is not implemented, the server **MUST** return
   HTTP `404` and JSON-RPC `-32601`
   ([transport lines 271-275](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/transports/streamable-http.mdx#L271-L275)).

7. The standardized `ServerCapabilities` fields include per-notification feature bits:
   `tools.listChanged`, `prompts.listChanged`, `resources.listChanged`, and
   `resources.subscribe`, but no standardized `subscriptions` or `listen`
   capability
   ([schema lines 788-882](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/schema/2026-07-28/schema.ts#L788-L882)).

### Ambiguities and internal tension

#### 1. Is an implementation allowed not to implement `subscriptions/listen`?

The base-protocol text says every implementation must support the message
patterns, which strongly suggests that a conforming 2026-07-28 server should
implement the listen mechanism. At the same time, the HTTP transport explicitly
defines the `404/-32601` behavior for any unimplemented RPC method.

There is no standardized core capability with which a server can advertise “I
do not implement listen.” A private capability can be added because the schema
is extensible, but generic clients cannot interpret it portably. Consequently:

- a generic client cannot preflight true method availability from the
  standardized `server/discover` fields;
- a partial or non-conforming server is discovered only by trying the method;
- the normative status/error pair from that partial implementation is
  nevertheless clear: `404/-32601`. The release does not specify whether that
  error uses JSON or SSE framing.

#### 2. What should happen when the acknowledged subset is empty?

The release says unsupported types are omitted, so `{}` is a valid-looking
acknowledgment. It expressly permits server-initiated teardown and recommends a
final empty result, but does **not** explicitly say whether an empty
subscription:

- must remain open until ordinary cancellation,
- may be immediately torn down gracefully, or
- should instead be rejected before acknowledgment.

Go's immediate graceful completion is therefore not prohibited, and neither is
TypeScript's retained subscription. The unresolved policy question is whether
servers should retain an empty subscription and, if so, for how long. This is
the main specification ambiguity exposed by the tests.

#### 3. How tightly must discovery flags constrain the acknowledgment?

The schema describes the acknowledgment as including only notification types
the server “actually supports”
([schema lines 1366-1378](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/schema/2026-07-28/schema.ts#L1366-L1378)),
but does not state a complete consistency rule between discovery flags and
each acknowledgment. This leaves room for authorization, URI-specific
availability, temporary refusal, and divergent SDK policies.

## Server code inspection

### Python

Python exposes both semantic states.

- Low-level `Server` defaults `on_subscriptions_listen` to `None` and only
  registers non-`None` handlers
  ([constructor lines 181-185](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/lowlevel/server.py#L181-L185),
  [registry lines 446-462](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/lowlevel/server.py#L446-L462)).
  Missing handler lookup raises `METHOD_NOT_FOUND`
  ([runner lines 189-210](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/runner.py#L189-L210)).

- The HTTP layer maps `-32601` to `404`
  ([inbound lines 305-322](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/shared/inbound.py#L305-L322)).
  It defers committing SSE. If the handler completes without emitting, as the
  missing-handler path does, it returns ordinary JSON instead
  ([modern HTTP lines 413-462](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/_streamable_http_modern.py#L413-L462)).

- High-level `MCPServer` unconditionally installs `ListenHandler`
  ([server lines 195-215](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/mcpserver/server.py#L195-L215)).
  That handler currently honors every requested known kind, subscribes to its
  bus, sends the ack, and waits for events
  ([subscriptions lines 141-153](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/subscriptions.py#L141-L153),
  [lines 219-241](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/subscriptions.py#L219-L241)).

One Python-specific edge is content negotiation: a listen POST that does not
accept SSE receives HTTP `406` before method dispatch, even if no listen
handler exists
([modern HTTP lines 336-372](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/_streamable_http_modern.py#L336-L372)).

### TypeScript

The standard TypeScript HTTP entry does not expose a “disable listen” option.

- `createMcpHandler` always constructs a listen router
  ([createMcpHandler lines 604-636](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L604-L636)).
  It intercepts `subscriptions/listen` at the entry and consults the generated
  server only for capabilities
  ([lines 724-740](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L724-L740)).

- The requested filter is intersected with the advertised feature bits
  ([serverEventBus lines 144-175](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/serverEventBus.ts#L144-L175)).

- The router sends the ack, subscribes to the bus, arms keepalive, records the
  stream as open, and returns HTTP `200 text/event-stream`, even when the
  honored filter is `{}`
  ([listenRouter lines 204-253](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/listenRouter.ts#L204-L253)).
  `responseMode: "json"` explicitly does not change listen streams to JSON
  ([createMcpHandler lines 637-642](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L637-L642)).

This is the clearest source of an undesired semantically inactive SSE stream.
The test shortened comment keepalives to 250 ms; the retained subscription
lifetime behavior is independent of that test-only interval.

### Go

The standard Go server also always implements the route, but gives an empty
subscription a different lifetime.

- `subscriptions/listen` is always in `serverMethodInfos`
  ([server lines 1776-1801](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1776-L1801)).

- It intersects requested types with server capabilities, sends the
  acknowledgment, blocks only if at least one type was accepted, and otherwise
  immediately returns the final result
  ([server lines 1187-1269](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1187-L1269)).

- Streamable HTTP forces listen onto SSE even in JSON-response mode
  ([streamable lines 1638-1659](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/streamable.go#L1638-L1659)).
  Thus the observable sequence is SSE ack `{}`, SSE final result, terminating
  response body—not a JSON rejection.

## Client behavior

### Against a truly unsupported Python low-level server

The same endpoint first completed modern `server/discover` with capabilities
`{}`, then returned `404/-32601` for listen.

| Client | Live observation |
| --- | --- |
| Python | Connection negotiated `2026-07-28`; entering `Client.listen` raised `MCPError` code `-32601` before acknowledgment. |
| TypeScript | `connect()` succeeded; explicit `listen()` rejected with `SdkHttpError`, code `CLIENT_HTTP_NOT_IMPLEMENTED`, carrying status `404` and the `-32601` response text. |
| Go | `Connect` returned success; auto-listen received no ack. The captured listen response was `404 application/json`; the next `tools/list` failed because the connection had been failed asynchronously. |

Evidence:

- [Python client → no-listen](integration/evidence/2026-07-31-final/clients/python-client-to-python-no-listen.json)
- [TypeScript client → no-listen](integration/evidence/2026-07-31-final/clients/typescript-client-to-python-no-listen.json)
- [Go client → no-listen](integration/evidence/2026-07-31-final/clients/go-client-to-python-no-listen.json)

The source explains each result:

- Python checks only the negotiated era, sends the request, and re-raises an
  `MCPError` received before ack
  ([subscriptions lines 200-277](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/client/subscriptions.py#L200-L277)).

- TypeScript explicit `listen()` likewise checks the era, not server
  capabilities
  ([client lines 1949-1967](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/client.ts#L1949-L1967)).
  Its HTTP transport parses modern HTTP `400` JSON-RPC errors into the protocol
  path, but not `404`; other non-2xx statuses become `SdkHttpError`
  ([streamableHttp lines 1071-1105](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/streamableHttp.ts#L1071-L1105)).

- Go opens listen with an unawaited JSON-RPC call
  ([shared lines 119-147](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/shared.go#L119-L147),
  [transport lines 251-267](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/transport.go#L251-L267)).
  A non-discovery non-2xx response fails the connection
  ([streamable lines 2306-2317](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/streamable.go#L2306-L2317)).
  This combination permits `Connect` to return before the unsupported endpoint
  is observed.

### Capability preflight and automatic behavior

- **Python:** explicit `listen()` does not inspect discovered server
  capabilities. A legacy-era connection fails locally with
  `ListenNotSupportedError`; a modern connection tries the RPC.

- **TypeScript:** explicit `listen()` does not preflight capabilities.
  However, the automatic `ClientOptions.listChanged` path intersects configured
  handlers with advertised capabilities and skips auto-listen when the
  intersection is empty
  ([client lines 1187-1231](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/client.ts#L1187-L1231)).

- **Go:** automatic listen is opened when local list-change handlers are
  configured, without first intersecting them with the discovered server
  capabilities
  ([client lines 318-355](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/client.go#L318-L355)).
  With no handlers, no automatic listen is sent. `ClientSession.Subscribe` in
  the modern era also starts `subscriptions/listen`
  ([client lines 1373-1405](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/client.go#L1373-L1405)).

### Cross-SDK successful-empty controls

- Python client accepted TypeScript's empty ack and locally closed the stream:
  [evidence](integration/evidence/2026-07-31-final/clients/python-client-to-typescript-empty-open.json).
- Python client accepted Go's empty ack and immediate result:
  [evidence](integration/evidence/2026-07-31-final/clients/python-client-to-go-empty-immediate.json).
- TypeScript client observed its own empty subscription still open after
  350 ms:
  [evidence](integration/evidence/2026-07-31-final/clients/typescript-client-to-typescript-empty-open.json).
- TypeScript client interpreted Go's immediate result as
  `closeCause: "graceful"`:
  [evidence](integration/evidence/2026-07-31-final/clients/typescript-client-to-go-empty-immediate.json).
- Go's native control observed ack `{}`, final result, and a successful
  follow-up `tools/list`:
  [evidence](integration/evidence/2026-07-31-final/clients/go-client-to-go-empty-immediate.json).
- Go client against the TypeScript retained-empty server observed ack `{}`,
  remained open through 350 ms, completed a subsequent `tools/list` before
  local close, and closed locally:
  [evidence](integration/evidence/2026-07-31-final/clients/go-client-to-typescript-empty-open.json).

## Live raw-wire results

Every raw listen request asked for all four defined categories, including a
resource URI unsupported by the empty servers. The observer separately records:

- physical socket EOF;
- complete HTTP response body (Content-Length or terminating chunk);
- SSE acknowledgment and final JSON-RPC result;
- whether an SSE body was still incomplete after 1.5 seconds.

This avoids incorrectly calling a reusable HTTP keep-alive socket an open SSE
subscription.

| Server fixture | Advertised capabilities | Status/type | Ack | Final result/body | SSE body incomplete after 1.5 s |
| --- | --- | --- | --- | --- | --- |
| Canonical absent method | `{}` | `404 application/json` | none | `-32601`, complete | No |
| Python low-level default | `{}` | `404 application/json` | none | `-32601`, complete | No |
| Python high-level default | tools/prompts/resources notification flags all true | `200 text/event-stream` | all requested kinds | none | **Yes — observed through 1.5 s** |
| TypeScript empty-notification server | `tools.listChanged: false` | `200 text/event-stream` | `{}` | none | **Yes — observed through 1.5 s** |
| Go empty server | `{}` | `200 text/event-stream` | `{}` | `resultType: complete`, complete | No |

Raw records and the passing matrix summary are under
[`integration/evidence/2026-07-31-final/raw/`](integration/evidence/2026-07-31-final/raw/).

## Operational conclusions

### If a server genuinely does not support subscriptions

The tested Python behavior, and the recommended operational behavior, is:

1. validate the modern request envelope and required headers;
2. reject `subscriptions/listen` with HTTP `404`;
3. return the matching JSON-RPC error `-32601`;
4. do not send an acknowledgment;
5. return a complete non-streaming error response rather than retain an SSE
   body.

The specification normatively requires items 2 and 3. Items 4 and 5 describe
the tested implementations and the recommended clarification; the release
does not expressly prohibit carrying the JSON-RPC error in SSE framing.
Python low-level `Server` demonstrates the complete JSON behavior. A lingering
TCP connection used for HTTP keep-alive is not a lingering SSE subscription.

### If the method exists but the accepted subset is empty

For servers where semantically inactive SSE is undesirable, Go's
ack-then-immediate-graceful completion is operationally safer than
TypeScript's ack-and-retain behavior.
Because the release does not explicitly settle empty-subset lifetime, this
should be documented as an SDK policy rather than claimed as unequivocal
conformance.

### Recommended SDK/spec changes

1. **Clarify empty-subset lifetime in the specification.** State explicitly
   whether `{}` must remain open, should complete immediately, or is
   implementation-defined.

2. **Clarify baseline support.** Reconcile the “all implementations MUST
   support message patterns” language with the defined `404/-32601` behavior
   and explain whether a 2026-07-28 server may omit `subscriptions/listen`.

3. **Add an explicit standardized server disable policy or capability.** TypeScript and Go
   currently do not let a standard server entry represent true method absence.
   A top-level capability or documented opt-out would make discovery and
   deployment intent unambiguous.

4. **Avoid opening empty automatic subscriptions.** TypeScript already does
   this for its automatic list-change path. Go should intersect local handlers
   with discovered capabilities before auto-listen. Explicit calls may still
   probe the method.

5. **Normalize client error surfacing.**
   - TypeScript should parse a well-formed modern `404/-32601` response into a
     protocol error, just as it does for modern `400` responses.
   - Go should await enough of listen establishment to surface pre-ack
     rejection from `Connect` or an explicit public listen handle, rather than
     returning success and failing the session asynchronously.

6. **Add focused conformance tests.** Each SDK should test:
   - true method absence (`404/-32601`) and the chosen response framing/lifetime;
   - non-empty request narrowed to empty ack;
   - empty-ack stream lifetime;
   - client handling of both immediate graceful completion and retained stream;
   - no-ack HTTP error propagation.

## Reproduction

From the workspace root:

```bash
# Raw native-server matrix
python integration/run_live_matrix.py \
  --config integration/live-matrix.json \
  --window 1.5 \
  --evidence-dir integration/evidence/2026-07-31-final/raw

# Adapter validation
PYTHONPATH="$HOME/reference/python-sdk/src:$HOME/reference/python-sdk/src/mcp-types" \
  python -m py_compile integration/python/*.py integration/shared/*.py integration/run_live_matrix.py

pnpm --dir integration/typescript install --ignore-scripts
pnpm --dir integration/typescript run typecheck

(cd integration/go && go build ./... && go test ./... -count=1)
```

The harness source is in [`integration/`](integration/), and the checked-in
final evidence occupies approximately 160 KiB.
