# MCP 2026-07-28 `subscriptions/listen` interoperability

## Three wire states, divergent empty-subscription lifetimes, and client failure modes

> **Investigation date:** 31 July 2026  
> **Protocol scope:** MCP release `2026-07-28` only  
> **SDKs:** Python, TypeScript, and Go  
> **Evidence:** pinned source inspection plus live Streamable HTTP tests  
> **Detailed evidence ledger:** [`REPORT.md`](REPORT.md)

---

## Executive summary

The phrase **“subscriptions are not supported”** hides three materially
different protocol states:

1. **Method unavailable** — the server has no `subscriptions/listen` handler.
   No subscription is established.
2. **Empty admitted subscription** — the method exists, but the server agrees
   to honor none of the requested notification kinds. The acknowledgment is
   `{}`.
3. **Quiet non-empty subscription** — the server acknowledges one or more
   kinds, but no event happens during the observation period.

The SDKs do not model or surface these states consistently.

## SDK defaults: client behavior and server-author controls

**Evidence basis.** Empty-ack and method-absence outcomes below are linked to
the live matrix. Capacity, HTTP `403`/`405`, and some control-surface details
are source-inspected because the final live matrix did not inject those cases.

### `subscriptions/listen` response signals

Each signal is an HTTP, JSON-RPC, or SSE response—or terminal outcome—from one
`subscriptions/listen` attempt. Client-local cancellation is listed only to
distinguish termination and is not a server response.

| Response signal | Meaning | Was a subscription established? |
| --- | --- | --- |
| `ACK {}` | Method reached; zero notification selectors admitted | **Yes**, but the accepted filter is empty |
| JSON-RPC `-32603` “Subscription limit reached” | Stock Python/TypeScript pre-ack capacity rejection *(source-inspected; not injected)* | **No** |
| HTTP `429` or `503` | Endpoint, server, or intermediary overload *(source-inspected; not injected)* | **No ack; do not infer admission** |
| HTTP `403` | Authorization/origin/policy rejection *(source-inspected; not injected)* | **No ack** |
| HTTP `404` + JSON-RPC `-32601` | Method unavailable | **No** |
| HTTP `405` on the listen POST | Endpoint or HTTP routing does not allow the POST *(source-inspected; not injected)* | **No** |
| Final `SubscriptionsListenResult` | Server ended an admitted subscription gracefully | Subscription is now complete |
| Response ends without final result | Transport loss or client-local cancellation, depending on who closed it | Not a remote graceful completion |

### Python SDK

#### Python client

| Question | Default behavior |
| --- | --- |
| Does it automatically attempt `subscriptions/listen`? | **No automatic path was found.** The application explicitly enters `Client.listen(...)`. The client checks protocol era, not advertised notification capabilities or route availability. |
| What happens on stock subscription-limit `-32603`? | `Client.listen().__aenter__()` raises `MCPError` before ack. Only that listen route is settled; source does not close the whole client. A post-error follow-up RPC was not live-tested. |
| What happens on `ACK {}`? | The client opens a `Subscription` whose honored filter is empty. It does **not** drop the connection. It handled both [TypeScript retained-empty](integration/evidence/2026-07-31-final/clients/python-client-to-typescript-empty-open.json) and [Go immediate graceful completion](integration/evidence/2026-07-31-final/clients/python-client-to-go-empty-immediate.json). |
| What happens on HTTP `403`, `404`, or `405`? | If the body is a valid JSON-RPC error, Python forwards that error to the pending listen. A matching `404/-32601` becomes [`MCPError -32601`](integration/evidence/2026-07-31-final/clients/python-client-to-python-no-listen.json). This transport branch fails the request; it does not explicitly close the whole client. |
| Other relevant defaults | Ack wait uses the session read timeout. The long-lived result has no normal request timeout. Exiting the context cancels the listen and unregisters its route. |

Sources:
[Python client facade](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/client/client.py#L688-L719),
[listen driver](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/client/subscriptions.py#L200-L281),
and
[HTTP non-2xx handling](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/client/streamable_http.py#L342-L373).

#### Python server

| Question | Server-author control |
| --- | --- |
| Does it automatically switch off listen when nothing is subscribable? | **Low-level:** yes in the sense that no handler is the default, so the route is absent. **High-level `MCPServer`: no**; it always installs `ListenHandler` and the tested fixture acknowledged every requested known selector. |
| Is there an easy way to reject or discourage traffic? | **Low-level:** omit `on_subscriptions_listen` for `404/-32601`, or supply a custom handler. **High-level:** there is no first-class “disable listen” option; use lower-level composition or outer policy/middleware. |
| Capacity control | `ListenHandler` defaults to `max_subscriptions=1024` and `max_buffered_events=1024`. At capacity it rejects before ack with JSON-RPC `-32603`. High-level `MCPServer` does not expose those limits directly in its constructor. |
| Empty acknowledged filter | The stock handler is request-driven and honors every requested known selector, so the live high-level case was non-empty. A true-empty stock Python server case was not live-tested. |
| Graceful behavior | `ListenHandler.close()` releases streams and lets handlers return final listen results. Client-side response-stream closure is cancellation, not remote graceful completion. |
| Keepalive | After modern Streamable HTTP commits SSE, Python emits an SSE comment ping every **15 seconds**. This is transport behavior, not a configurable `ListenHandler` option, and it does not apply to stdio. |

Sources:
[optional low-level handler](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/lowlevel/server.py#L181-L185),
[high-level installation](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/mcpserver/server.py#L195-L215),
[modern HTTP SSE keepalive](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/_streamable_http_modern.py#L437-L462),
and
[handler limits and lifecycle](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/subscriptions.py#L157-L249).

### TypeScript SDK

#### TypeScript client

| Question | Default behavior |
| --- | --- |
| Does it automatically attempt `subscriptions/listen`? | **Not unconditionally.** Explicit `Client.listen(filter)` always tries on a modern connection without capability preflight. Automatic `ClientOptions.listChanged` computes configured handlers ∩ advertised bits and skips the request when that intersection is empty. |
| What happens on stock subscription-limit `-32603`? | **Explicit:** `listen()` rejects with `ProtocolError(-32603)` before ack. **Automatic:** failure is reported through `onerror`; `connect()` remains successful and no subscription is installed. |
| What happens on `ACK {}`? | It is accepted and does **not** drop the connection. The client handled [TypeScript retained-empty](integration/evidence/2026-07-31-final/clients/typescript-client-to-typescript-empty-open.json) and [Go immediate graceful completion](integration/evidence/2026-07-31-final/clients/typescript-client-to-go-empty-immediate.json). |
| What happens on HTTP `403`, `404`, or `405`? | `403` may trigger OAuth scope step-up; otherwise these non-2xx responses become `SdkHttpError`. A valid matching [`404/-32601` was exposed as HTTP-shaped error](integration/evidence/2026-07-31-final/clients/typescript-client-to-python-no-listen.json), not `ProtocolError`. The failed listen does not itself close the transport in this branch. |
| Other relevant defaults | Ack timeout defaults to 60 seconds unless overridden. Local `close()` aborts the request-scoped stream and also sends `notifications/cancelled`. |

Sources:
[automatic-listen intersection](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/client.ts#L1187-L1270),
[explicit listen](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/client.ts#L1949-L2078),
and
[HTTP error handling](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/streamableHttp.ts#L1015-L1105).

#### TypeScript server

| Question | Server-author control |
| --- | --- |
| Does it automatically switch off listen when nothing is subscribable? | **No.** `createMcpHandler` always installs the listen router. Unsupported selectors narrow to `ACK {}`, but the router still retains the SSE response. |
| Is there an easy way to reject or discourage traffic? | No first-class route-disable option. Set `maxSubscriptions: 0` to reject all listen admissions with in-band `-32603`, or reject in outer middleware. Advertised notification bits discourage selectors by narrowing the ack; they do not remove the route. |
| Capacity control | `maxSubscriptions`, default **1024**. Capacity rejection occurs before ack as JSON-RPC `-32603` in an HTTP 200 JSON response. |
| Empty acknowledged filter | Ack and retained SSE were observed for all three clients. Source inspection additionally shows that bus subscription, keepalive, and open-stream tracking are installed even for `{}`. |
| Graceful behavior | `handler.close()` / router `closeAll()` sends the final complete result and releases timer, bus subscription, and slot. Default empty admission does not automatically invoke that path. |
| Keepalive / response mode | Keepalive defaults to **15 seconds**; zero disables it. `responseMode: "json"` does not suppress listen SSE. |

Sources:
[server options](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L191-L202),
[capacity and empty-filter route](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/listenRouter.ts#L122-L253),
and
[graceful close](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/listenRouter.ts#L169-L202).

### Go SDK

#### Go client

| Question | Default behavior |
| --- | --- |
| Does it automatically attempt `subscriptions/listen`? | **Conditionally.** `Connect()` auto-listens when local tool/prompt/resource list-change handlers exist, but does not intersect them with discovered server capabilities. With no such handlers, it does not auto-listen. Modern `ClientSession.Subscribe(uri)` also starts a URI-specific listen. There is no public generic listen handle. |
| What happens on stock subscription-limit `-32603`? | The Go server has no stock listen-capacity error. Against a remote HTTP 200 JSON-RPC `-32603`, the internal listen call is not awaited, so the failure is not surfaced through `Connect()` or a public subscription handle; source indicates the connection can remain usable. This exact case was not live-tested. |
| What happens on `ACK {}`? | It does **not** drop the connection. Go handled [TypeScript retained-empty](integration/evidence/2026-07-31-final/clients/go-client-to-typescript-empty-open.json) and [Go immediate completion](integration/evidence/2026-07-31-final/clients/go-client-to-go-empty-immediate.json); a subsequent `tools/list` succeeded in both tests. Ack is observable through middleware, not a public subscription object. |
| What happens on HTTP `403`, `404`, or `405`? | For a non-discovery listen POST, non-transient non-2xx errors fail the logical connection. `404` is special-cased as `ErrSessionMissing` before JSON-RPC body parsing. In the live 404 case, [`Connect()` returned and the next RPC failed](integration/evidence/2026-07-31-final/clients/go-client-to-python-no-listen.json). `403`/`405` follow the same non-transient connection-failure path unless auth handling intercepts first. |
| What about HTTP overload? | `429`, `502`, `503`, and `504` are treated as transient `ErrRejected` errors and do not fail the whole connection; however, the listen call is still unawaited, so admission failure is not exposed cleanly. |
| Other relevant defaults | Session close cancels automatic and URI listens. The SDK has no public ack-wait timeout or generic subscription lifecycle handle. |

Sources:
[automatic listen](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/client.go#L318-L355),
[URI subscribe](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/client.go#L1373-L1405),
[unawaited call](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/transport.go#L251-L267),
and
[HTTP connection-failure policy](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/streamable.go#L2306-L2317).

#### Go server

| Question | Server-author control |
| --- | --- |
| Does it automatically switch off listen when nothing is subscribable? | **No route switch-off.** The method is always registered. However, when capability filtering yields `ACK {}`, the stock handler automatically returns a graceful final result instead of retaining the stream. |
| Is there an easy way to reject or discourage traffic? | No first-class route-disable option. Set `ServerOptions.Capabilities` so unsupported selectors are omitted. Use `AddReceivingMiddleware` for authorization, policy rejection, or a custom capacity guard. |
| Capacity control | No built-in listen subscription limit was found. Authors must enforce one in middleware or deployment infrastructure. |
| Empty acknowledged filter | Ack `{}` followed immediately by final `SubscriptionsListenResult`; no retained empty stream. |
| Non-empty filter | The handler blocks until request cancellation, then returns its final result and removes subscription state. |
| Graceful behavior / keepalive | Empty completion is explicitly graceful. Whole-server shutdown may race transport closure; there is no TypeScript-style `closeAll()` primitive evidenced here. The listen handler has no listen-specific SSE heartbeat. Separately, optional `ServerOptions.KeepAlive` JSON-RPC pings are off by default and operate at connected-session level rather than as SSE comments. |

Sources:
[always-registered method](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1776-L1801),
[filtering and lifetime](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1187-L1269),
[optional session keepalive](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1393-L1397),
and
[receiving middleware](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1761-L1774).

### Primary interoperability matrix

The three server columns represent distinct behaviors, not three equivalent
ways of saying “unsupported.”

| Observer / client | Python low-level: method unavailable | TypeScript: empty admitted, retained | Go: empty admitted, immediate completion |
| --- | --- | --- | --- |
| **Raw Streamable HTTP** | [`ERR -32601`](integration/evidence/2026-07-31-final/raw/python-no-listen.json): HTTP 404, no ack, body complete | [`ACK {} / OPEN`](integration/evidence/2026-07-31-final/raw/typescript-empty-open.json): SSE body incomplete at 1.5 s bound | [`ACK {} / COMPLETE`](integration/evidence/2026-07-31-final/raw/go-empty-immediate.json): final result, body complete |
| **Python client** | [`MCPError -32601`](integration/evidence/2026-07-31-final/clients/python-client-to-python-no-listen.json), before ack | [`ACK {} / OPEN`](integration/evidence/2026-07-31-final/clients/python-client-to-typescript-empty-open.json), open at 350 ms; test then closed | [`ACK {} / COMPLETE`](integration/evidence/2026-07-31-final/clients/python-client-to-go-empty-immediate.json), graceful remote close |
| **TypeScript client** | [`SdkHttpError` 404](integration/evidence/2026-07-31-final/clients/typescript-client-to-python-no-listen.json); body contains `-32601` | [`ACK {} / OPEN`](integration/evidence/2026-07-31-final/clients/typescript-client-to-typescript-empty-open.json), open at 350 ms | [`ACK {} / COMPLETE`](integration/evidence/2026-07-31-final/clients/typescript-client-to-go-empty-immediate.json), `closeCause: graceful` |
| **Go client** | [`Connect()` succeeds, then session fails](integration/evidence/2026-07-31-final/clients/go-client-to-python-no-listen.json); next `tools/list` fails | [`ACK {} / OPEN`](integration/evidence/2026-07-31-final/clients/go-client-to-typescript-empty-open.json); open through 350 ms and follow-up `tools/list` succeeds | [`ACK {} / COMPLETE`](integration/evidence/2026-07-31-final/clients/go-client-to-go-empty-immediate.json); follow-up `tools/list` succeeds |

> **Measurement note:** “open” means the SSE response body was incomplete at
> the stated observation bound. It does not mean the stream remains open
> indefinitely. A complete HTTP response body may still use a reusable TCP
> connection.

### Direct answer: did the stream remain open, and was closure graceful?

“Default” here is scoped to the named SDK entry point and pinned revision.

| SDK server path | Was an SSE listen response opened? | Did it remain open by default? | Was graceful completion observed? |
| --- | --- | --- | --- |
| Python low-level `Server`, no listen handler | **No.** The request completed as `404/-32601` before subscription admission | Not applicable | Not applicable; no subscription existed |
| TypeScript `createMcpHandler`, empty honored filter | **Yes.** First subscription frame was `ack {}` | **Yes, through the 1.5 s raw bound.** Python, TypeScript, and Go clients each also observed it open through 350 ms | **No remote graceful result during the observation window.** Each client ended its test with local cancellation/close |
| Go `NewServer`, empty honored filter | **Yes.** Ack and final result used SSE | **No.** It completed immediately after `ack {}` | **Yes.** A terminal `SubscriptionsListenResult` with `resultType: "complete"` was observed and the response body completed |
| Python high-level `MCPServer`, non-empty honored filter | **Yes.** All requested selectors were acknowledged | **Yes, through the 1.5 s raw bound** | No terminal result during the window; this was an ordinary quiet non-empty subscription |

The important lifecycle distinction is:

```text
Python low-level: no admission → error response, no listen stream
TypeScript empty: admission → ack {} → retained until client/server closes
Go empty:        admission → ack {} → graceful complete result → body complete
Python high-level control: non-empty admission → retained quiet stream
```

Both TypeScript and Python server implementations have server-side graceful
teardown paths when their handlers are explicitly closed. The divergence
observed here is what happens **without an explicit teardown immediately after
an empty acknowledgment**: TypeScript retains the stream; Go completes it.

### Native server implementation summary

| State tested | Python server | TypeScript server | Go server |
| --- | --- | --- | --- |
| Method unavailable | Low-level `Server` can omit the route; observed `404/-32601` with a complete JSON body | Standard `createMcpHandler` always installs listen | Standard `NewServer` always installs listen |
| Empty admitted subset | No equivalent high-level default fixture was observed | Ack `{}` and retain SSE through 1.5 s | Ack `{}`, immediately send graceful result, complete SSE body |
| Quiet non-empty | High-level `MCPServer` acknowledged all requested kinds and retained SSE through 1.5 s | Not the empty-capability case | Not the empty-capability case |

### The most important interoperability concerns

| Concern | Evidence | Consequence |
| --- | --- | --- |
| Empty-subscription lifetime is unspecified | TypeScript retained `ack {}`; Go immediately completed `ack {}` | Servers consume different resources for the same request; clients must handle both |
| True method availability is not portably discoverable | No standardized `subscriptions.listen` capability | A generic client must try the method to learn that it is absent |
| TypeScript loses the protocol-level error type on HTTP 404 | Live TypeScript client received `SdkHttpError`, although the body contained `-32601` | Applications cannot handle method absence uniformly by JSON-RPC code |
| Go does not await listen admission | `Connect()` succeeded, then the rejected background listen failed the connection; the next RPC failed | A client can appear connected before becoming unusable |
| Discovery and acknowledgment are not tied together tightly enough | TypeScript/Go use capabilities as an upper bound; Python high-level acknowledges every requested known selector | Cross-SDK expectations differ about what “supported” means |

### Recommended direction

The report recommends that MCP make four behaviors explicit:

1. A server claiming MCP `2026-07-28` either **must implement**
   `subscriptions/listen`, or the protocol must add a standardized capability
   that says whether it is available.
2. Discovery notification bits are an **upper bound**; an acknowledgment may
   narrow them per request but must not expand them.
3. An empty acknowledged filter should have a **finite lifecycle**:
   acknowledgment first, then a graceful final result, then response-body
   completion.
4. A pre-ack method error should be surfaced consistently to clients as the
   matching JSON-RPC error, even when HTTP status is `404`.

Items 1–4 are **proposed remedies**, not rules already settled by the
2026-07-28 release.

---

## 1. How to read this report

The report uses five evidence labels:

| Label | Meaning |
| --- | --- |
| **Normative** | The 2026-07-28 specification uses `MUST`, `SHOULD`, or `MAY` |
| **Protocol fact** | A schema or lifecycle statement in the release, without claiming more force than its wording |
| **SDK interpretation** | Behavior established by reading a pinned SDK implementation |
| **Observed** | Behavior recorded in the checked-in live run, bounded by its observation window |
| **Recommended** | A proposed specification, SDK, or operational remedy |

> **Important:** `raw_matrix_passed: true` means every fixture matched its
> predeclared expected SDK profile. It is **not** a conformance verdict and does
> not mean the SDKs chose the same policy.

---

## 2. Mental model: three states, not one

```mermaid
stateDiagram-v2
    [*] --> RequestSent: POST subscriptions/listen

    RequestSent --> MethodUnavailable: HTTP 404 + JSON-RPC -32601
    RequestSent --> Admitted: First subscription message is acknowledged(S)

    Admitted --> EmptyAdmitted: S = {}
    Admitted --> Active: S is non-empty

    EmptyAdmitted --> EmptyRetained: Server keeps response open
    EmptyAdmitted --> GracefulComplete: Server sends final result

    Active --> Quiet: No matching event yet
    Active --> Delivering: Matching notifications arrive

    Quiet --> GracefulComplete: Server teardown
    Delivering --> GracefulComplete: Server teardown
    Quiet --> Cancelled: Client closes SSE
    Delivering --> Cancelled: Client closes SSE

    MethodUnavailable --> [*]
    EmptyRetained --> Cancelled
    EmptyRetained --> GracefulComplete: Server teardown
    GracefulComplete --> [*]
    Cancelled --> [*]
```

`S` is the **acknowledged filter**, not the requested filter.

### Why this distinction matters

- `404/-32601` means **no subscription was established**.
- `ack {}` means the method was reached and the request crossed the
  subscription admission boundary, but no notification selector was accepted.
- A non-empty acknowledgment followed by silence is an ordinary quiet
  subscription, not evidence that subscription support is absent.

The Python high-level fixture belongs to the third category: it acknowledged
all requested selectors. It is useful as a retained-stream control, but it is
not evidence about the lifetime of an empty acknowledged subset.

---

## 3. The protocol lifecycle

### 3.1 Successful listen

```mermaid
sequenceDiagram
    participant C as Client
    participant S as MCP Server

    C->>S: POST subscriptions/listen<br/>requested filter R
    S-->>C: HTTP 200 text/event-stream
    S-->>C: notifications/subscriptions/acknowledged<br/>honored subset S ⊆ R

    alt S is non-empty
        Note over C,S: Subscription is active
        S-->>C: Matching change notifications
    else S is empty
        Note over C,S: 2026-07-28 does not specify<br/>a special empty-filter lifetime
        alt TypeScript policy observed
            Note over C,S: SSE body retained through 1.5 s
        else Go policy observed
            S-->>C: subscriptions/listen resultType=complete
            Note over C,S: HTTP response body completes
        end
    end
```

### 3.2 Method unavailable

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server without listen handler

    C->>S: POST subscriptions/listen
    S-->>C: HTTP 404
    S-->>C: JSON-RPC error -32601
    Note over C,S: No acknowledgment observed;<br/>no subscription established
```

The release normatively fixes the `404/-32601` pair for an unimplemented RPC
method. In the two live absent-method fixtures, the body was complete JSON. The
release does not expressly say that this error must use JSON rather than SSE
framing.

---

## 4. What MCP 2026-07-28 actually specifies

### 4.1 Explicit requirements

| Requirement | Source | Interoperability meaning |
| --- | --- | --- |
| All implementations must support the base protocol, versioning, and message patterns | [Basic protocol, lines 17–19](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/index.mdx#L17-L19) | Suggests subscribe-and-notify is baseline, but does not explicitly say every server must route `subscriptions/listen` |
| A listen request contains a `notifications` filter | [Subscriptions, lines 12–50](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L12-L50) | The request expresses the notification types sought; the acknowledgment reports the subset the server agrees to honor |
| The acknowledgment is first; no subscription notification may precede it | [Subscriptions, lines 52–59](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L52-L59) | Ack is the subscription admission boundary |
| Ack contains the subset the server agrees to honor; unsupported kinds are omitted | [Subscriptions, lines 61–81](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L61-L81) | A non-empty request may legally produce `ack {}` |
| Server-initiated teardown should send a final empty result | [Subscriptions, lines 116–157](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/patterns/subscriptions.mdx#L116-L157) | Clients can distinguish graceful completion from transport loss |
| An unimplemented RPC method must return HTTP 404 and JSON-RPC `-32601` | [Streamable HTTP, lines 271–275](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/docs/specification/2026-07-28/basic/transports/streamable-http.mdx#L271-L275) | True method absence has a defined status and protocol code |

### 4.2 Protocol and schema facts

- The listen pattern is described as a long-lived stream that stays open until
  client cancellation, while the cancellation section also permits
  server-initiated teardown.
- `ServerCapabilities` defines:
  - `tools.listChanged`
  - `prompts.listChanged`
  - `resources.listChanged`
  - `resources.subscribe`
- The standardized schema defines **no** top-level `subscriptions` or
  `listen` availability bit.
- The capability object is extensible, but a private capability cannot be
  interpreted portably by a generic client.

Source:
[ServerCapabilities, lines 788–882](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/5f5440bb26a62e2cf3440b92da5a667efa03b267/schema/2026-07-28/schema.ts#L788-L882).

### 4.3 What is ambiguous

#### Ambiguity A — Is listen mandatory for a 2026-07-28 server?

The release says all implementations must support the message patterns, but
also defines behavior for an unimplemented RPC method. It never plainly says:

> A server that supports MCP `2026-07-28` MUST implement
> `subscriptions/listen`.

That leaves Python's low-level no-handler state useful as a robustness case,
but its strict conformance status unresolved.

#### Ambiguity B — What is the lifetime of `ack {}`?

The release does not say whether a server should:

- retain the empty subscription;
- immediately tear it down gracefully; or
- reject before acknowledgment.

TypeScript and Go therefore implement different policies without either being
plainly prohibited by the release.

#### Ambiguity C — Are discovery bits an upper bound?

The acknowledgment is described as containing only notification types the
server “actually supports,” but the release does not define a complete
consistency rule between discovery and admission.

A portable rule would be:

```text
acknowledged filter ⊆ requested filter ∩ advertised capability ceiling
```

The server could still narrow the result for authorization, URI visibility,
quota, or temporary availability.

---

## 5. Test design and evidence boundary

### 5.1 Pinned inputs

| Component | Revision |
| --- | --- |
| MCP release | `2026-07-28` tag, `5f5440bb26a62e2cf3440b92da5a667efa03b267` |
| Python SDK | `a4f4ccd091138771535e17191123f20b30fda68e` |
| TypeScript SDK | `cc4b41617ce3601b1290d67216ea0b194a3cd9ac` |
| Go SDK | `0c004ee48a11d6752eed40b1b7a5cdee58a55acd` |

Full provenance:
[`integration/evidence/2026-07-31-final/manifest.json`](integration/evidence/2026-07-31-final/manifest.json).

### 5.2 Request used by the raw matrix

Every native-server case received a non-empty filter requesting all four
defined categories:

```jsonc
{
  "jsonrpc": "2.0",
  "id": "probe-listen-1",
  "method": "subscriptions/listen",
  "params": {
    "_meta": {
      "io.modelcontextprotocol/protocolVersion": "2026-07-28",
      "io.modelcontextprotocol/clientCapabilities": {}
    },
    "notifications": {
      "toolsListChanged": true,
      "promptsListChanged": true,
      "resourcesListChanged": true,
      "resourceSubscriptions": [
        "file:///not-supported-by-empty-server"
      ]
    }
  }
}
```

The actual request also included `clientInfo` and all required HTTP routing
headers.

### 5.3 What “open” means in this report

The raw observer separately recorded:

- physical socket EOF;
- HTTP response-body completion through `Content-Length` or a terminating
  chunk;
- acknowledgment;
- terminal JSON-RPC result or error;
- whether the SSE body was incomplete when the 1.5-second window elapsed.

Therefore:

```text
reusable HTTP socket ≠ open subscription response body
```

A complete response may have `eof: false` because HTTP/1.1 keeps the TCP socket
available for reuse.

### 5.4 Evidence limitations

> **Evidence boundary**
>
> - Raw retention was observed for 1.5 seconds; native client retention was
>   observed for 350 ms.
> - “Remained open” means the SSE response body was incomplete at the end of
>   that window. It does not mean infinite lifetime.
> - Tests used direct loopback Streamable HTTP.
> - No reverse proxy, HTTP/2, authorization-dependent filter, network loss,
>   capacity exhaustion, or production event source was tested.
> - Stdio behavior was inspected but not live-tested in this matrix.
> - The client matrix is complete for the three main server behaviors, but does
>   not use Python high-level as a fourth client target because that fixture is
>   a quiet non-empty control.
> - Python high-level is a quiet non-empty control, not an empty-capability
>   server.

---

## 6. Server behavior: source and live evidence

> **About the excerpts:** Source snippets below are abridged for readability.
> Explanatory comments beginning with “High-level,” “Operational concern,”
> “Only,” or “Empty” are editorial annotations, not necessarily comments
> present in the upstream source. Each excerpt links to the pinned source.

### 6.1 Summary

| Fixture | Discovery | Ack | Terminal response | Response body after observation |
| --- | --- | --- | --- | --- |
| Synthetic absent-method control | `{}` | none | `404/-32601` | Complete |
| Python low-level, no handler | `{}` | none | `404/-32601` | Complete |
| TypeScript, no notification bit true | `tools.listChanged: false` | `{}` | none during 1.5 s | Incomplete |
| Go empty capabilities | `{}` | `{}` | `resultType: "complete"` | Complete |
| Python high-level control | All four category bits effectively advertised | All requested selectors | none during 1.5 s | Incomplete |

Raw evidence:
[`integration/evidence/2026-07-31-final/raw/`](integration/evidence/2026-07-31-final/raw/).

### 6.2 Python: low-level route absence is explicit

The low-level constructor accepts an optional listen handler:

```python
# python-sdk/src/mcp/server/lowlevel/server.py
on_subscriptions_listen: Callable[
    [ServerRequestContext[LifespanResultT],
     types.SubscriptionsListenRequestParams],
    Awaitable[types.SubscriptionsListenResult],
] | None = None
#          ^^^^
# No handler is the low-level default.
```

Registration drops entries whose handler is `None`:

```python
_spec_requests = [
    # ...
    ("subscriptions/listen",
     types.SubscriptionsListenRequestParams,
     on_subscriptions_listen),
]

self._request_handlers.update(
    {method: HandlerEntry(params_type, handler)
     for method, params_type, handler in _spec_requests
     if handler is not None}
    # ^^^^^^^^^^^^^^^^^^^^^^
    # The listen route is absent when no handler was supplied.
)
```

Sources:
[Python low-level constructor, lines 181–185](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/lowlevel/server.py#L181-L185)
and
[handler registry, lines 446–462](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/lowlevel/server.py#L446-L462).

Missing lookup becomes `METHOD_NOT_FOUND`:

```python
entry = self.server.get_request_handler(method)
if entry is None:
    raise MCPError(
        code=METHOD_NOT_FOUND,
        message="Method not found",
        data=method,
    )
```

Source:
[Python runner, lines 203–210](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/runner.py#L203-L210).

#### Why no SSE response body was retained

Python delays committing SSE. If the handler finishes without emitting a
notification, it writes an ordinary response:

```python
if done:
    # Missing-handler errors resolve here before SSE is committed.
    await _write(result[0], scope, receive, send)
else:
    # Only this branch commits HTTP 200 text/event-stream.
    await send({
        "type": "http.response.start",
        "status": 200,
        "headers": _SSE_HEADERS,
    })
```

Source:
[Python modern HTTP, lines 431–462](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/_streamable_http_modern.py#L431-L462).

**Observed:** HTTP `404 application/json`, JSON-RPC `-32601`, no ack, complete
body:
[`python-no-listen.json`](integration/evidence/2026-07-31-final/raw/python-no-listen.json).

### 6.3 Python high-level: supported, non-empty, and quiet

High-level `MCPServer` always installs `ListenHandler`:

```python
self._lowlevel_server = Server(
    # ...
    on_subscriptions_listen=ListenHandler(self._subscriptions),
    #                       ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    # High-level listen support is installed unconditionally.
)
```

Source:
[Python high-level server, lines 195–215](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/mcpserver/server.py#L195-L215).

The current handler treats every requested known selector as honored:

```python
return SubscriptionFilter(
    tools_list_changed=True
        if requested.tools_list_changed else None,
    prompts_list_changed=True
        if requested.prompts_list_changed else None,
    resources_list_changed=True
        if requested.resources_list_changed else None,
    resource_subscriptions=list(requested.resource_subscriptions)
        if requested.resource_subscriptions else None,
)
```

Source:
[Python subscriptions, lines 141–154](https://github.com/modelcontextprotocol/python-sdk/blob/a4f4ccd091138771535e17191123f20b30fda68e/src/mcp/server/subscriptions.py#L141-L154).

**Observed:** all requested selectors were acknowledged and the SSE body
remained incomplete through 1.5 seconds. This is a quiet non-empty subscription,
not an empty-subset leak:
[`python-highlevel-default-open.json`](integration/evidence/2026-07-31-final/raw/python-highlevel-default-open.json).

### 6.4 TypeScript: empty subset is retained

The standard handler always creates a listen router:

```ts
const listenRouter = createListenRouter({
    bus,
    maxSubscriptions:
        options.maxSubscriptions ?? DEFAULT_MAX_SUBSCRIPTIONS,
    keepAliveMs:
        options.keepAliveMs ?? DEFAULT_SSE_KEEP_ALIVE_MS
});
```

It intercepts listen before ordinary method dispatch:

```ts
if (
    route.messageKind === 'request' &&
    route.message.method === 'subscriptions/listen'
) {
    const capabilities = server.getCapabilities();
    return listenRouter.serve(
        route.message,
        request.signal,
        capabilities,
        serverInfo
    );
}
```

Sources:
[TypeScript listen-router construction, lines 629–636](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L629-L636)
and
[entry-level listen routing, lines 724–740](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/createMcpHandler.ts#L724-L740).

The filter is correctly intersected with advertised feature bits:

```ts
const honored: SubscriptionFilter = {};

if (
    requested.toolsListChanged === true &&
    capabilities?.tools?.listChanged === true
) {
    honored.toolsListChanged = true;
}

// The same policy is applied to prompts and resources.
```

Source:
[TypeScript serverEventBus, lines 144–175](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/serverEventBus.ts#L144-L175).

The lifecycle divergence appears after computing `{}`:

```ts
start(streamController) {
    controller = streamController;

    // Correct: acknowledgment is the first frame.
    writeNotification(ack.method, ack.params);

    // Operational concern: these happen even when honored is {}.
    unsubscribe = bus.subscribe(/* ... */);
    keepAliveTimer = armSseKeepAlive(/* ... */);
    open.add(teardown);
}
```

Source:
[TypeScript listenRouter, lines 204–225](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/server/src/server/listenRouter.ts#L204-L225).

**Observed:** `ack {}`, no terminal result, and an incomplete SSE body through
1.5 seconds:
[`typescript-empty-open.json`](integration/evidence/2026-07-31-final/raw/typescript-empty-open.json).

The test shortened SSE comment keepalives to 250 ms. That changes how often
comment frames are written, not the retained subscription policy.

### 6.5 Go: empty subset completes immediately

Go always registers the method:

```go
var serverMethodInfos = map[string]methodInfo{
    // ...
    methodSubscriptionsListen:
        newServerMethodInfo(
            serverMethod((*Server).subscriptionsListen), 0),
}
```

Source:
[Go server method map, lines 1776–1801](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1776-L1801).

The handler sends the ack and only blocks for a non-empty accepted subset:

```go
ackParams := &SubscriptionsAcknowledgedParams{
    Notifications: allowed,
    Meta: Meta{MetaKeySubscriptionID: requestID.Raw()},
}
if err := req.Session.notifySubscriptionAcked(ctx, ackParams); err != nil {
    return nil, err
}

if len(allowed.ResourceSubscriptions) > 0 ||
    allowed.ToolsListChanged ||
    allowed.PromptsListChanged ||
    allowed.ResourcesListChanged {
    <-ctx.Done()
    // ^^^^^^^^^^
    // Only a non-empty admitted filter becomes long-lived.
}

return &SubscriptionsListenResult{
    Meta: Meta{MetaKeySubscriptionID: requestID.Raw()},
}, nil
// Empty accepted filter reaches this result immediately.
```

Source:
[Go server, lines 1237–1251](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/server.go#L1237-L1251).

**Observed:** `ack {}`, then `resultType: "complete"`, then response-body
completion:
[`go-empty-immediate.json`](integration/evidence/2026-07-31-final/raw/go-empty-immediate.json).

---

## 7. Client interoperability

### 7.1 Tested coverage

Every cell below now has a checked-in native-client observation.

| Client \ Server | Python no-listen | TypeScript empty-retained | Go empty-immediate |
| --- | ---: | ---: | ---: |
| Python client | [✓ evidence](integration/evidence/2026-07-31-final/clients/python-client-to-python-no-listen.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/python-client-to-typescript-empty-open.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/python-client-to-go-empty-immediate.json) |
| TypeScript client | [✓ evidence](integration/evidence/2026-07-31-final/clients/typescript-client-to-python-no-listen.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/typescript-client-to-typescript-empty-open.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/typescript-client-to-go-empty-immediate.json) |
| Go client | [✓ evidence](integration/evidence/2026-07-31-final/clients/go-client-to-python-no-listen.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/go-client-to-typescript-empty-open.json) | [✓ evidence](integration/evidence/2026-07-31-final/clients/go-client-to-go-empty-immediate.json) |

The matrix does not include Python high-level as a client target because it is
a quiet non-empty control rather than one of the two main unsupported cases.

### 7.2 Against true method absence

```mermaid
sequenceDiagram
    participant P as Python client
    participant T as TypeScript client
    participant G as Go client
    participant S as Python no-listen server

    P->>S: listen
    S-->>P: 404 / -32601
    Note over P: MCPError(-32601)<br/>before ack

    T->>S: listen
    S-->>T: 404 / -32601
    Note over T: SdkHttpError<br/>status 404; body contains -32601

    G->>S: auto-listen after discover
    Note over G: Connect returns success
    S-->>G: 404 / -32601
    Note over G: Background request fails connection
    G->>S: tools/list
    Note over G: Follow-up fails
```

| Client | Observed public behavior | Evidence |
| --- | --- | --- |
| Python | Modern connection succeeded; entering `Client.listen()` raised `MCPError` code `-32601` before ack | [`python-client-to-python-no-listen.json`](integration/evidence/2026-07-31-final/clients/python-client-to-python-no-listen.json) |
| TypeScript | `connect()` succeeded; explicit `listen()` rejected with `SdkHttpError`, code `CLIENT_HTTP_NOT_IMPLEMENTED`, status `404`; the body text contained the matching `-32601` | [`typescript-client-to-python-no-listen.json`](integration/evidence/2026-07-31-final/clients/typescript-client-to-python-no-listen.json) |
| Go | `Connect()` succeeded; no ack arrived; the captured listen response was `404`; a follow-up `tools/list` failed because the connection had failed | [`go-client-to-python-no-listen.json`](integration/evidence/2026-07-31-final/clients/go-client-to-python-no-listen.json) |

The Go negative probe exits with status `1` intentionally because its own
success criterion requires an acknowledged, gracefully completed subscription.
The JSON and stderr are expected negative evidence, not a missing test result.

### 7.3 Why TypeScript returns an HTTP-layer error

TypeScript parses matching modern JSON-RPC errors into the protocol path only
for HTTP `400`:

```ts
if (
    response.status === 400 &&
    typeof text === 'string' &&
    this._isModernEnvelopedRequest(message)
) {
    // Parse matching JSON-RPC error and route it to ProtocolError.
}

throw new SdkHttpError(
    SdkErrorCode.ClientHttpNotImplemented,
    `Error POSTing to endpoint: ${text}`,
    { status: response.status, statusText: response.statusText, text }
);
// A normative 404/-32601 reaches this generic path.
```

Source:
[TypeScript streamableHttp, lines 1071–1105](https://github.com/modelcontextprotocol/typescript-sdk/blob/cc4b41617ce3601b1290d67216ea0b194a3cd9ac/packages/client/src/client/streamableHttp.ts#L1071-L1105).

### 7.4 Why Go can connect successfully before failing

Go starts listen without awaiting its JSON-RPC result:

```go
func callSubscriptionsListen(
    ctx context.Context,
    conn *jsonrpc2.Connection,
    method string,
    params Params,
) {
    call := conn.Call(ctx, method, params)
    //     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    // The AsyncCall is created, but the result is not awaited.

    go func() {
        <-ctx.Done()
        _ = cancelCall(ctx, conn, call)
    }()
}
```

Source:
[Go transport, lines 251–267](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/transport.go#L251-L267).

Automatic listen is decided from locally configured handlers, not by
intersecting them with discovered server capabilities:

```go
if c.opts.ResourceListChangedHandler != nil {
    subscribeParams.Notifications.ResourcesListChanged = true
}

if subscribeParams.Notifications.ResourcesListChanged {
    // Opens listen even though resources.listChanged was not advertised.
    _ = cs.subscriptionsListen(listenCtx, subscribeParams)
}
```

Source:
[Go client, lines 333–355](https://github.com/modelcontextprotocol/go-sdk/blob/0c004ee48a11d6752eed40b1b7a5cdee58a55acd/mcp/client.go#L333-L355).

### 7.5 Successful empty-subset controls

| Client/server pair | Observed outcome |
| --- | --- |
| [Python → TypeScript](integration/evidence/2026-07-31-final/clients/python-client-to-typescript-empty-open.json) | Ack `{}`; stream remained open through 350 ms; Python then closed locally |
| [Python → Go](integration/evidence/2026-07-31-final/clients/python-client-to-go-empty-immediate.json) | Ack `{}`; Python observed graceful remote close |
| [TypeScript → TypeScript](integration/evidence/2026-07-31-final/clients/typescript-client-to-typescript-empty-open.json) | Ack `{}`; stream remained open through 350 ms |
| [TypeScript → Go](integration/evidence/2026-07-31-final/clients/typescript-client-to-go-empty-immediate.json) | Ack `{}`; TypeScript reported `closeCause: "graceful"` |
| [Go → TypeScript](integration/evidence/2026-07-31-final/clients/go-client-to-typescript-empty-open.json) | Ack `{}`; listen remained open through 350 ms; a subsequent `tools/list` succeeded before local close; local close succeeded |
| [Go → Go](integration/evidence/2026-07-31-final/clients/go-client-to-go-empty-immediate.json) | Ack `{}`, completion observed, follow-up `tools/list` succeeded |

This demonstrates that Python, TypeScript, and Go clients can handle both
retained and immediate empty-subset policies in the tested combinations. For
Go it also demonstrates a limited but useful session-health result: after the
retained-window observation, a real `tools/list` completed before local
session close.

---

## 8. Interoperability concerns and proposed remedies

Unless explicitly labeled **Normative**, sections 8–13 describe recommended
future behavior rather than requirements already imposed by MCP 2026-07-28.

### 8.1 Concern register

| Concern | Evidence | Operational effect | Proposed remedy |
| --- | --- | --- | --- |
| Route availability is not standardized in discovery | No standardized listen bit; Python can omit route while TS/Go standard entries cannot | Clients cannot portably preflight true method absence | Clarify that listen is mandatory for 2026-07-28, or add a standardized availability capability |
| Empty admitted lifetime differs | TS retained `ack {}`; Go completed it | Different connection, task, keepalive, and subscription-slot usage | Specify a finite empty-subset lifecycle |
| TS does not preserve `-32601` as a protocol error on 404 | Live `SdkHttpError`; source special-cases only 400 | Application error handling differs by transport status | Parse a valid matching modern `404/-32601` into `ProtocolError` |
| Go listen admission is asynchronous and unobserved | `Connect()` succeeded; next RPC failed | Apparently healthy session becomes unusable | Await ack/pre-ack failure or expose a public subscription handle/error hook |
| Go auto-listen ignores discovery intersection | Local handler triggers request despite `{}` capabilities | Avoidable rejected/empty subscriptions | Intersect requested automatic filters with discovery |
| Python high-level acknowledgment is request-driven | Handler echoes every requested known selector | Different interpretation of discovery/ack consistency | Define capabilities as upper bound and apply it consistently |
| Retained empty streams are hard to observe | TCP reuse can look like an open subscription | Operators may misdiagnose sockets or miss slot leaks | Instrument response-body lifecycle and empty-filter subscriptions separately |

### 8.2 Resource impact of retained empty subscriptions

An empty retained stream can consume:

- one in-flight HTTP response;
- one subscription slot;
- a task/goroutine/promise chain;
- a bus subscription;
- periodic keepalive work;
- proxy and load-balancer connection state;
- client-side request and demultiplexing state.

The live tests did not benchmark resource cost. The list above follows from the
retained lifecycle structures visible in the implementations; actual cost
depends on deployment and configuration.

---

## 9. Proposed specification remedy

The cleanest model is to make subscription admission a testable state
transition.

### 9.1 Baseline availability

**Recommended wording:**

> A server that supports MCP protocol version `2026-07-28` MUST implement
> `subscriptions/listen`.

If the working group intends listen to remain optional instead, add an explicit
standardized capability such as:

```jsonc
{
  "capabilities": {
    "subscriptions": {
      "listen": true
    }
  }
}
```

The protocol should choose one model rather than leaving baseline support and
optional availability simultaneously implied.

### 9.2 Discovery is the ceiling; ack is the per-request authority

**Recommended invariant:**

```text
acknowledged ⊆ requested ∩ advertised
```

The server may narrow an advertised capability because of:

- authorization;
- URI visibility;
- quota;
- temporary availability;
- request-specific policy.

It should not acknowledge a category whose corresponding standardized
discovery bit was absent or false for the same authenticated view.

### 9.3 Empty admission has a finite lifecycle

**Recommended wording:**

> If the acknowledged `notifications` filter is empty, the server MUST send
> `notifications/subscriptions/acknowledged` first, MUST then send the empty
> `SubscriptionsListenResult`, and MUST complete the response stream. It MUST
> NOT retain an active subscription solely for an empty filter.

This preserves:

- mandatory ack-first ordering;
- the existing graceful result type;
- client compatibility with normal graceful closure;
- a deterministic server resource lifecycle.

### 9.4 Pre-admission errors

**Recommended clarification:**

- A method-unavailable response occurs before subscription admission.
- It must not be accompanied by a subscription acknowledgment.
- The response should be one complete JSON-RPC error body.
- Clients should parse a valid matching modern error body before reducing it to
  a generic HTTP transport error.

The final JSON-framing requirement would be new clarification; current
2026-07-28 text normatively fixes only `404/-32601`.

---

## 10. Proposed SDK-specific remedy plan

### 10.1 TypeScript server

**Goal:** do not allocate a retained stream for `honored = {}`.

Conceptual change:

```ts
writeNotification(ack.method, ack.params);

if (isEmptySubscriptionFilter(honored)) {
    // Proposed policy: ack first, then graceful final result and close.
    teardown(true);
    return;
}

// Allocate long-lived resources only for a non-empty admitted subset.
unsubscribe = bus.subscribe(/* existing filtered delivery */);
keepAliveTimer = armSseKeepAlive(/* existing */);
open.add(teardown);
```

**Verification:**

- non-empty request + no advertised notification capability true;
- first frame is ack `{}`;
- second frame is `resultType: "complete"`;
- HTTP body completes;
- `openCount` returns to zero;
- no bus subscriber or keepalive timer remains.

### 10.2 TypeScript client

**Goal:** preserve a normative method-not-found error as a protocol error.

Conceptual change:

```ts
const carriesModernProtocolError =
    (response.status === 400 || response.status === 404) &&
    this._isModernEnvelopedRequest(message) &&
    isMatchingJsonRpcError(text, message);

if (carriesModernProtocolError) {
    this.onmessage?.(parsed);
    return;
}
```

Keep `SdkHttpError` for:

- HTML or plain-text 404;
- malformed JSON;
- mismatched request ID;
- legacy endpoint 404;
- proxy-generated response.

**Verification:** explicit `Client.listen()` against a matching
`404/-32601` rejects with `ProtocolError.code === -32601`.

### 10.3 Go server

The Go server already implements the recommended empty lifecycle:

```text
ack {} → final complete result → response body complete
```

No lifecycle change is required if the specification adopts that policy.

Add focused regression tests that assert:

- acknowledgment is first;
- empty filter does not enter the blocking branch;
- the final result carries the subscription ID;
- Streamable HTTP terminates the response body.

### 10.4 Go client

**Goal:** make subscription admission observable and avoid poisoning an
apparently successful connection.

Recommended API shape:

```go
type Subscription struct {
    Honored NotificationSubscriptions
}

func (s *Subscription) Done() <-chan SubscriptionEnd
func (s *Subscription) Close() error

func (cs *ClientSession) Listen(
    ctx context.Context,
    params *SubscriptionsListenParams,
) (*Subscription, error)
// Returns only after ack, pre-ack error, timeout, or transport loss.
```

Automatic listen should compute:

```go
wanted := filtersDemandedByLocalHandlers(clientOptions)
eligible := intersectWithServerCapabilities(
    wanted,
    discoverResult.Capabilities,
)

if !eligible.Empty() {
    sub, err := session.Listen(ctx, eligible)
    // Admission failure is now explicit.
}
```

Policy choices for auto-listen failure:

- **Strict:** fail `Connect()`.
- **Soft:** keep the session usable and invoke
  `OnSubscriptionError(error)`.

Either is preferable to returning success and then asynchronously failing the
whole connection without a subscription-specific public result.

### 10.5 Python server

Python already exposes a deliberate low-level choice:

- no handler → method unavailable;
- handler installed → listen supported.

Recommended improvements:

1. Document whether a low-level server that omits listen should claim protocol
   version `2026-07-28`.
2. If discovery bits are standardized as an upper bound, derive the
   acknowledgment from those bits rather than echoing every requested selector
   in high-level `ListenHandler`.
3. Add an empty-subset fixture and policy test separate from the current
   high-level quiet non-empty behavior.

### 10.6 Python client

Python already preserves the server's `MCPError(-32601)` before acknowledgment
and handled both retained and immediate empty-subset servers in the live tests.

Recommended regression coverage:

- matching `404/-32601` over Streamable HTTP;
- `ack {}` retained;
- `ack {}` immediately completed;
- terminal result before ack;
- abrupt stream loss after ack.

---

## 11. Proposed shared conformance and interoperability suite

Every SDK should run the same scenario vocabulary.

| ID | Scenario | Required or proposed expected result |
| --- | --- | --- |
| S1 | Method unavailable | Current normative: HTTP `404`, JSON-RPC `-32601`; proposed: complete pre-ack error body |
| S2 | Non-empty request narrowed to `{}` | Current: ack reports `{}`; proposed: immediate graceful completion |
| S3 | Requested filter is `{}` | Proposed: ack `{}`, immediate graceful completion |
| S4 | Non-empty admitted filter, no events | Response remains active until cancellation or server teardown |
| S5 | Non-empty admitted filter, matching event | Ack first, then correctly stamped event |
| S6 | Server graceful teardown | Final result, then response-body completion |
| S7 | Client cancellation | Server releases subscription state and sends no more messages |
| S8 | Transport loss | Client reports lost/remote closure, not graceful completion |
| S9 | Discovery bit absent | Proposed: corresponding selector omitted from ack |
| S10 | Discovery bit true, per-request denial | Ack may narrow; client handles omission |
| S11 | Matching `404/-32601` client handling | Client preserves JSON-RPC error semantics |
| S12 | Proxy/non-JSON 404 | Client reports transport/endpoint error, not protocol `-32601` |

### Minimum cross-SDK grid

Run Python, TypeScript, and Go clients against Python, TypeScript, and Go
servers for:

- S1 method-unavailable fixture;
- S2 empty-immediate fixture;
- S4 quiet non-empty fixture.

That is a 3 clients × 3 server behaviors grid, not merely a same-SDK test.

---

## 12. Proposed operator guidance

### 12.1 What to monitor

Suggested metrics—not standardized MCP names:

- `mcp_listen_open`
- `mcp_listen_open_empty_filter`
- `mcp_listen_ack_total`
- `mcp_listen_pre_ack_error_total{http_status,jsonrpc_code}`
- `mcp_listen_close_total{cause}`
- `mcp_listen_age_seconds`
- `mcp_listen_rejected_capacity_total`

### 12.2 Diagnostic checklist

- Confirm whether the response content type is `application/json` or
  `text/event-stream`.
- Distinguish an incomplete SSE body from a reusable HTTP socket.
- Record the acknowledged filter, not only the requested filter.
- Treat `ack {}` as an admitted empty subscription, not method absence.
- Look for a terminal `SubscriptionsListenResult`.
- Distinguish:
  - local cancellation;
  - graceful server completion;
  - transport loss;
  - pre-ack protocol error.
- Alert on old retained streams whose acknowledged filter is empty.
- Ensure client logs preserve both HTTP status and JSON-RPC code.

### 12.3 Server policy while the spec is ambiguous

If retained empty streams are undesirable, document and implement:

```text
empty ack → immediate graceful result → complete response body
```

Clients should still tolerate a retained empty subscription until the
specification makes one policy mandatory.

---

## 13. Proposed prioritized implementation roadmap

### Phase 1 — Specification decision

**Entry criteria**

- Working group agrees that method availability and empty lifetime need
  explicit text.

**Work**

- Decide baseline-mandatory versus capability-gated listen.
- Define discovery/ack consistency.
- Define empty-subset lifecycle.
- Define pre-admission error framing.

**Exit criteria**

- Each decision maps to an executable conformance scenario.

### Phase 2 — Client safety

Work can proceed in parallel:

- TypeScript parses matching modern `404/-32601`.
- Go exposes or awaits listen admission.
- Go auto-listen intersects discovery capabilities.

**Exit criteria**

- A rejected optional listen cannot silently invalidate an apparently healthy
  client session.
- Applications can distinguish method absence from endpoint/proxy failure.

### Phase 3 — Server lifecycle convergence

- TypeScript avoids retained empty subscriptions if finite empty lifecycle is
  adopted.
- Python aligns acknowledgment with the standardized capability ceiling.
- Go pins its current immediate-empty behavior with explicit tests.

**Exit criteria**

- Empty subscription state is released deterministically.
- No long-lived resources remain after terminal completion.

### Phase 4 — Shared matrix and observability

- Add the scenario suite to each SDK CI.
- Add the missing cross-SDK cells.
- Add operator metrics and runbook guidance.

**Exit criteria**

- Server behavior, client interpretation, and resource cleanup are all
  independently asserted.

---

## 14. Reproduction

### Raw server matrix

```bash
python integration/run_live_matrix.py \
  --config integration/live-matrix.json \
  --window 1.5 \
  --evidence-dir integration/evidence/2026-07-31-final/raw
```

### Validate adapters

```bash
PYTHONPATH="$HOME/reference/python-sdk/src:$HOME/reference/python-sdk/src/mcp-types" \
  python -m py_compile \
    integration/python/*.py \
    integration/shared/*.py \
    integration/run_live_matrix.py

pnpm --dir integration/typescript install --ignore-scripts
pnpm --dir integration/typescript run typecheck

(cd integration/go && go build ./... && go test ./... -count=1)
```

### Evidence inventory

- Five raw server profiles plus summary
- Nine native-client observations plus exit/stderr records and summary
- One revision/toolchain manifest
- 35 checked-in evidence files

The raw matrix has a single checked-in runner. The native-client observations
were captured with the individual adapter probes documented under
[`integration/python/`](integration/python/),
[`integration/typescript/`](integration/typescript/), and
[`integration/go/`](integration/go/); there is not yet one command that
regenerates all nine client records.

Paths:

- [`integration/evidence/2026-07-31-final/raw/`](integration/evidence/2026-07-31-final/raw/)
- [`integration/evidence/2026-07-31-final/clients/`](integration/evidence/2026-07-31-final/clients/)
- [`integration/evidence/2026-07-31-final/manifest.json`](integration/evidence/2026-07-31-final/manifest.json)

---

## 15. Final conclusion

MCP 2026-07-28 clearly defines the status and JSON-RPC code for an
unimplemented method, but it does not clearly reconcile baseline
subscribe-and-notify support with route omission, and it does not prescribe the
lifetime of an acknowledged empty subset.

Until those points are clarified, implementations and reports should treat
these as separate states:

```text
method unavailable
empty admitted and immediately completed
empty admitted and retained
non-empty active but quiet
non-empty active and delivering
```

The most urgent **client** remedy is to prevent optional listen failure from
asynchronously invalidating an apparently successful connection.

The most urgent **server** remedy is to avoid retaining resources for an empty
admitted filter unless that policy is deliberate and documented.

The most urgent **specification** remedy is to make route availability,
discovery/ack consistency, and empty-subset lifetime explicit and testable.
