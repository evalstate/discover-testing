import { createServer } from 'node:http';

import { toNodeHandler } from '@modelcontextprotocol/node';
import { createMcpHandler, McpServer } from '@modelcontextprotocol/server';

const MODERN_PROTOCOL_VERSION = '2026-07-28';

function positivePort(value: string | undefined, fallback: number): number {
    if (value === undefined) return fallback;
    const parsed = Number(value);
    if (!Number.isInteger(parsed) || parsed < 0 || parsed > 65_535) {
        throw new Error(`PORT must be an integer from 0 through 65535; got ${value}`);
    }
    return parsed;
}

function nonNegativeMs(value: string | undefined, fallback: number): number {
    if (value === undefined) return fallback;
    const parsed = Number(value);
    if (!Number.isInteger(parsed) || parsed < 0 || parsed > 60_000) {
        throw new Error(`SSE_KEEPALIVE_MS must be an integer from 0 through 60000; got ${value}`);
    }
    return parsed;
}

const host = process.env.HOST ?? '127.0.0.1';
const port = positivePort(process.env.PORT, 3000);
const keepAliveMs = nonNegativeMs(process.env.SSE_KEEPALIVE_MS, 1_000);

/**
 * This fixture deliberately advertises no notification capability as true.
 * The tools parent capability keeps tools/list available as a session-health
 * probe, while listChanged:false ensures a listen request for change events is
 * still acknowledged with an empty honored filter.
 */
function makeEmptyCapabilityServer(): McpServer {
    return new McpServer(
        { name: 'empty-notification-capabilities-listen-server', version: '0.1.0' },
        { capabilities: { tools: { listChanged: false } } }
    );
}

const mcp = createMcpHandler(makeEmptyCapabilityServer, {
    // Keep this endpoint focused on the modern request envelope used by the
    // probe, rather than silently serving the legacy stateless fallback.
    legacy: 'reject',
    keepAliveMs,
    onerror(error) {
        console.error(`[mcp] ${error.message}`);
    }
});
const nodeMcp = toNodeHandler(mcp, {
    onerror(error) {
        console.error(`[node-adapter] ${error.message}`);
    }
});

const server = createServer((request, response) => {
    if (request.method === 'GET' && request.url === '/healthz') {
        response.writeHead(200, { 'content-type': 'application/json; charset=utf-8' });
        response.end(JSON.stringify({ ok: true, protocolVersion: MODERN_PROTOCOL_VERSION }));
        return;
    }

    if (request.url !== '/mcp') {
        response.writeHead(404, { 'content-type': 'application/json; charset=utf-8' });
        response.end(JSON.stringify({ error: 'Not found. Use /mcp.' }));
        return;
    }

    void nodeMcp(request, response);
});

server.on('error', error => {
    console.error(`[server] ${error.message}`);
    process.exitCode = 1;
});

server.listen(port, host, () => {
    const address = server.address();
    const actualPort = typeof address === 'object' && address !== null ? address.port : port;
    console.error(`[server] MCP ${MODERN_PROTOCOL_VERSION} listening at http://${host}:${actualPort}/mcp`);
});

async function shutdown(signal: string): Promise<void> {
    console.error(`[server] received ${signal}; closing`);
    await mcp.close();
    await new Promise<void>((resolve, reject) => server.close(error => (error === undefined ? resolve() : reject(error))));
}

for (const signal of ['SIGINT', 'SIGTERM'] as const) {
    process.once(signal, () => {
        void shutdown(signal).catch(error => {
            console.error(`[server] shutdown failed: ${error instanceof Error ? error.message : String(error)}`);
            process.exitCode = 1;
        });
    });
}
