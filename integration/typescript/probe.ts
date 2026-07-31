import { Client, StreamableHTTPClientTransport, type McpSubscription, type SubscriptionFilter } from '@modelcontextprotocol/client';

const PROTOCOL_VERSION = '2026-07-28';

type ErrorReport = {
    name: string;
    message: string;
    code?: unknown;
    data?: unknown;
    status?: unknown;
};

type ProbeResult = {
    protocolVersion: typeof PROTOCOL_VERSION;
    url: string;
    requestedFilter: SubscriptionFilter;
    connected: boolean;
    ack: boolean;
    honoredFilter: SubscriptionFilter | null;
    honoredFilterIsEmpty: boolean | null;
    streamLiveness: {
        observedForMs: number;
        remainedOpen: boolean | null;
        closeCause: 'local' | 'graceful' | 'remote' | null;
    };
    error: ErrorReport | null;
    cleanupError: ErrorReport | null;
    elapsedMs: number;
};

function boundedInteger(value: string | undefined, fallback: number, minimum: number, maximum: number, name: string): number {
    if (value === undefined) return fallback;
    const parsed = Number(value);
    if (!Number.isInteger(parsed) || parsed < minimum || parsed > maximum) {
        throw new Error(`${name} must be an integer from ${minimum} through ${maximum}; got ${value}`);
    }
    return parsed;
}

function asErrorReport(error: unknown): ErrorReport {
    if (error instanceof Error) {
        const extended = error as Error & {
            code?: unknown;
            data?: unknown;
            status?: unknown;
        };
        const nestedStatus =
            extended.data !== null && typeof extended.data === 'object' && 'status' in extended.data
                ? (extended.data as { status?: unknown }).status
                : undefined;
        return {
            name: error.name,
            message: error.message,
            ...(extended.code !== undefined && { code: extended.code }),
            ...(extended.data !== undefined && { data: extended.data }),
            ...((extended.status ?? nestedStatus) !== undefined && { status: extended.status ?? nestedStatus })
        };
    }
    return { name: typeof error, message: String(error) };
}

function delay(ms: number): Promise<void> {
    return new Promise(resolve => setTimeout(resolve, ms));
}

/**
 * Race an operation against a timer and attach a rejection observer to the
 * original operation. The observer prevents a late rejection from becoming an
 * unhandled rejection after the caller has recorded the bounded timeout.
 */
async function within<T>(operation: Promise<T>, timeoutMs: number, label: string): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error(`${label} exceeded ${timeoutMs}ms`)), timeoutMs);
    });
    try {
        return await Promise.race([operation, timeout]);
    } finally {
        if (timer !== undefined) clearTimeout(timer);
        void operation.catch(() => {});
    }
}

// `pnpm run probe -- URL` forwards the separator through tsx on this runtime,
// so use the first non-separator positional value.
const positionalUrl = process.argv.slice(2).find(argument => argument !== '--');
const urlText = positionalUrl ?? process.env.MCP_URL ?? 'http://127.0.0.1:3000/mcp';
const url = new URL(urlText);
const requestTimeoutMs = boundedInteger(process.env.PROBE_TIMEOUT_MS, 1_500, 100, 10_000, 'PROBE_TIMEOUT_MS');
const livenessWindowMs = boundedInteger(process.env.PROBE_LIVENESS_MS, 350, 50, 10_000, 'PROBE_LIVENESS_MS');
const cleanupTimeoutMs = boundedInteger(process.env.PROBE_CLEANUP_TIMEOUT_MS, 1_000, 100, 10_000, 'PROBE_CLEANUP_TIMEOUT_MS');
// Ask for every capability-gated baseline change notification. The server has
// no optional capabilities, so a conforming entry must acknowledge this as
// the empty subset rather than reject subscriptions/listen itself.
const requestedFilter: SubscriptionFilter = {
    toolsListChanged: true,
    promptsListChanged: true,
    resourcesListChanged: true
};
const startedAt = Date.now();

const result: ProbeResult = {
    protocolVersion: PROTOCOL_VERSION,
    url: url.toString(),
    requestedFilter,
    connected: false,
    ack: false,
    honoredFilter: null,
    honoredFilterIsEmpty: null,
    streamLiveness: { observedForMs: livenessWindowMs, remainedOpen: null, closeCause: null },
    error: null,
    cleanupError: null,
    elapsedMs: 0
};

const transport = new StreamableHTTPClientTransport(url);
const client = new Client(
    { name: 'empty-capabilities-listen-probe', version: '0.1.0' },
    {
        // Explicitly pinning is important: the SDK defaults to legacy
        // negotiation when this option is omitted.
        versionNegotiation: { mode: { pin: PROTOCOL_VERSION }, probe: { timeoutMs: requestTimeoutMs } }
    }
);

let subscription: McpSubscription | undefined;
try {
    await within(client.connect(transport, { timeout: requestTimeoutMs }), requestTimeoutMs + 100, 'connect');
    result.connected = true;

    // Explicit Client.listen is the behavior under test. The server must
    // retain the stream but narrow this requested filter to {}.
    subscription = await within(
        client.listen(requestedFilter, { timeout: requestTimeoutMs }),
        requestTimeoutMs + 100,
        'subscriptions/listen acknowledgement'
    );
    result.ack = true;
    result.honoredFilter = subscription.honoredFilter;
    result.honoredFilterIsEmpty = Object.keys(subscription.honoredFilter).length === 0;

    const observed = await Promise.race([
        subscription.closed.then(closeCause => ({ remainedOpen: false as const, closeCause })),
        delay(livenessWindowMs).then(() => ({ remainedOpen: true as const, closeCause: null }))
    ]);
    result.streamLiveness.remainedOpen = observed.remainedOpen;
    result.streamLiveness.closeCause = observed.closeCause;
} catch (error) {
    result.error = asErrorReport(error);
} finally {
    if (subscription !== undefined) {
        try {
            await within(subscription.close(), cleanupTimeoutMs, 'subscription cleanup');
        } catch (error) {
            result.cleanupError ??= asErrorReport(error);
        }
    }
    try {
        await within(client.close(), cleanupTimeoutMs, 'client cleanup');
    } catch (error) {
        result.cleanupError ??= asErrorReport(error);
    }
    result.elapsedMs = Date.now() - startedAt;
    process.stdout.write(`${JSON.stringify(result)}\n`);
}
