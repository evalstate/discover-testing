# SEP-0000: Empty `subscriptions/listen` Availability and Completion

- **Status**: Draft
- **Type**: Standards Track
- **Created**: 2026-07-31
- **Author(s)**: Shaun Smith
- **Sponsor**: TBC
- **PR**: TBD

## Abstract

This SEP distinguishes unavailable `subscriptions/listen` from an available
method that admits no notification selectors.

A deployment that is globally incapable of listening exposes no effective
`subscriptions/listen` method. It returns JSON-RPC `-32601 Method not found`;
over Streamable HTTP, the status is `404 Not Found`. No subscription
acknowledgment or subscription SSE stream is established.

An automatic client should skip the call when fresh, applicable discovery
capabilities show that none of its requested core selectors is available.

If the method exists but admission is empty, the server acknowledges
`notifications: {}`, sends the successful final result with required matching
subscription metadata, and completes the response body, not the reusable TCP
or TLS connection.

## Motivation

Method absence, caller-specific rejection, and successful empty admission are
different outcomes. Conflating them misdiagnoses authorization, invalid input,
policy, or temporary failures as missing protocol support.

Retaining an empty subscription wastes stream slots, tasks, queues, timers,
and client lifecycle state even though no event can arrive. This SEP proposes
a preflight mapping for the four core selectors and finite empty completion.

## Specification

### Terms and scope

The **effective server surface** is the methods implemented at an MCP endpoint
for the selected protocol version and deployment configuration. It does not
vary merely because a caller is unauthorized or requests an empty subset.

An **automatic client** derives listen requests from discovery rather than an
explicit application instruction.

An **empty admitted filter** selects no notification: every core Boolean
selector is absent or not `true`, and `resourceSubscriptions` has no URI.

This SEP defines core method behavior and a proposed mapping for exactly four
core selectors. Aggregate and extension availability signaling remain open.

### Proposed core capability mapping

For this proposal, the only core mappings are:

| Core selector | Advertised when |
| --- | --- |
| `toolsListChanged` | `capabilities.tools.listChanged === true` |
| `promptsListChanged` | `capabilities.prompts.listChanged === true` |
| `resourcesListChanged` | `capabilities.resources.listChanged === true` |
| `resourceSubscriptions` | `capabilities.resources.subscribe === true` |

An absent object, absent field, `false`, or any value other than `true` does
not advertise its mapped selector.

`resources.subscribe: true` advertises the URI selector family, not the
existence, visibility, authorization, or current availability of any URI.

Tasks is an extension counterexample: it adds a `taskIds` listen selector, but
its general extension capability does not by itself establish whether optional
task push notifications are enabled. The four core mappings therefore cannot
establish extension-inclusive listen availability.

This SEP does not define an aggregate subscriptions capability or how extension
selectors advertise listen availability. If an extension adopts this mapping
approach, it **MUST** define its mapping. No blanket extension rule is imposed.

### Genuine method absence

If the effective server surface implements no core or extension listen
selector, the server **MUST** treat `subscriptions/listen` as unavailable.

For a valid request in that state, the server:

- **MUST** return a valid JSON-RPC `-32601 Method not found` error whose `id`
  matches the request ID;
- over Streamable HTTP, **MUST** use HTTP `404 Not Found`;
- **MUST NOT** send `notifications/subscriptions/acknowledged`; and
- **MUST NOT** establish a subscription SSE stream or subscription state.

This mapping **MUST NOT** represent caller-specific authorization or policy,
an empty request or admission, invalid parameters, rate or capacity limits,
overload, or temporary unavailability.

This SEP does not claim that the current specification mandates non-SSE JSON
framing for this `404`. Exact finite error framing follows existing transport
rules, or remains open where those rules do not decide it.

### Discovery and client behavior

A discovery result is usable for preflight only while fresh and applicable to
the endpoint, protocol version, deployment configuration, authorization
context, and negotiated extensions of the intended request.

An automatic client preparing a core-only request **SHOULD NOT** call
`subscriptions/listen` when none of its locally supported and requested
selectors is advertised by the proposed mapping in fresh, applicable discovery.

For `resourceSubscriptions`, the client also needs at least one URI it elects
to request. Discovery is neither an authorization grant nor a guarantee that a
requested selector value will be admitted.

A client with stale or inapplicable discovery, no discovery, or an explicit
application instruction **MAY** call the method and handle its result.

Over Streamable HTTP, a client recognizes the absence mapping only when the
`404` contains a valid JSON-RPC `-32601` error with the request's ID. A proxy,
router, legacy endpoint, HTML response, or non-JSON-RPC `404` is not a matching
method-absence signal.

Matching method absence is nonfatal to an otherwise usable MCP session. The
client **MUST NOT** wait for an acknowledgment, tight-loop retry the listen
request, or terminate the session solely for this error.

### Value-aware admission

For the four core selectors, admission **MUST** be value-aware:

- a Boolean selector may be admitted as `true` only if requested as `true`
  and its mapped capability was advertised as `true`;
- `false` and absent Boolean selectors select nothing; and
- each admitted `resourceSubscriptions` URI must occur in the requested array,
  with `capabilities.resources.subscribe === true`.

An empty URI array selects nothing. Authorization, visibility, policy, quota,
resource existence, and temporary value availability may narrow admission;
they do not make an available method absent.

If no value remains admitted, the server **MUST** canonicalize the admitted
filter to `{}`.

### Empty admission and completion

When the method is available and admission is empty, the server **MUST**:

1. send `notifications/subscriptions/acknowledged` first, with
   `params.notifications` equal to `{}` and
   `params._meta["io.modelcontextprotocol/subscriptionId"]` equal to the
   listen request ID;
2. send no subscription event after that acknowledgment;
3. send the successful final `SubscriptionsListenResult` for the request with
   `resultType: "complete"`;
4. include required `io.modelcontextprotocol/subscriptionId` final-result
   metadata equal to both the listen request ID and response ID;
5. complete the response body and retain no active subscription state.

The acknowledgment-first rule is scoped per subscription ID. Messages for
other subscriptions may interleave on a shared stdio channel.

The server does not wait for an event before finalizing empty admission.

Over Streamable HTTP, the server **MUST** use a successful
`text/event-stream` response containing, in order for this subscription ID:

1. an SSE message carrying the acknowledgment;
2. an SSE message carrying the final JSON-RPC result; and
3. normal completion of the SSE response body.

Response-body completion ends that request stream but does not require closing
the underlying TCP or TLS connection.

On stdio, the server sends the acknowledgment and final result as
newline-delimited JSON-RPC messages and clears the logical subscription state.
Messages for other subscriptions may interleave.

The client **MUST** treat a valid final result received before SSE body
completion, or on the shared stdio channel, as graceful completion and
**SHOULD NOT** automatically recreate the same empty subscription.

## Rationale

The proposal preserves three observable states:

| State | Outcome |
| --- | --- |
| Method absent | matching `404/-32601`; no acknowledgment or stream |
| Empty admission | acknowledgment `{}`, final result, body completion |
| Non-empty admission | acknowledgment, then active subscription |

Narrow use of `-32601` preserves method-absence semantics. Empty admission uses
the normal lifecycle and an explicit final result rather than transport loss.

Capability preflight avoids useless automatic calls without treating discovery
as authorization or promising admission. The core-only mapping does not assume
that Tasks or future extensions use the same delivery model.

## Backward Compatibility

This proposal changes servers that retain empty subscriptions or expose a
globally unusable listen method, and clients that treat every `404` as method
absence or every listen failure as session-fatal.

Adoption should target a new protocol revision. During migration, clients may
encounter older servers that retain acknowledged empty streams. Clients without
fresh, applicable discovery can continue to call and inspect results.

## Security Implications

Avoiding empty long-lived streams reduces denial-of-service exposure from
streams, queues, timers, and subscription slots.

Discovery can vary across authorization and tenant contexts. Clients must not
reuse it outside its applicability, and servers must authorize the actual
request. Request-specific denial must not be disguised as `-32601`.

Implementations should bound URI counts, filter size, concurrent streams, and
buffered events, and avoid revealing whether an unauthorized URI exists.

## Reference Implementation

Reference implementation: TBD.

The implementation should pin its protocol revision and commit, and demonstrate
preflight, matching absence, canonical empty acknowledgment, final metadata
matching, and response-body completion.

## Testing Plan

Tests should cover genuine absence; matching and proxy-generated `404`
responses; stale discovery; Boolean and URI-array admission; empty and non-empty
admission; per-subscription message ordering; acknowledgment and final-result
metadata matching; `resultType: "complete"`; body completion without connection
closure; and continued session use.

## Open Questions

1. Should discovery add an aggregate listen-availability or supported-selector
   declaration, or should every extension define its own mapping?
2. How should Tasks advertise optional `taskIds` push delivery separately from
   general Tasks support?
3. Should method availability remain deployment-wide, as proposed, or vary by
   authorization or tenant context?
4. Should the specification require one finite JSON error body for matching
   Streamable HTTP `404/-32601` responses?
5. Should the schema specialize acknowledgment parameters so the subscription
   ID required by the normative prose is also structurally required?
