#!/usr/bin/env python3
"""A deliberately small MCP 2026-07-28 Streamable HTTP fixture.

It is a test peer, not a general MCP implementation.  Its canonical behavior
makes the important distinction between a modern unknown method (404 + a
JSON-RPC Method not found error) and a missing legacy endpoint.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROTOCOL_VERSION = "2026-07-28"
SERVER_INFO = {"name": "discover-testing-fixture", "version": "2026-07-28"}
VARIANTS = ("canonical", "http-200-in-band", "ack-without-close")


def rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def request_meta_is_modern(params: Any) -> bool:
    """Check the required per-request metadata sufficiently for this fixture."""
    if not isinstance(params, dict) or not isinstance(params.get("_meta"), dict):
        return False
    meta = params["_meta"]
    return (
        meta.get("io.modelcontextprotocol/protocolVersion") == PROTOCOL_VERSION
        and isinstance(meta.get("io.modelcontextprotocol/clientInfo"), dict)
        and isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict)
    )


class FixtureServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], variant: str, endpoint: str) -> None:
        super().__init__(address, FixtureHandler)
        self.variant = variant
        self.endpoint = endpoint
        self.stop_event = threading.Event()


class FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: FixtureServer

    def log_message(self, format: str, *args: Any) -> None:
        # Keep stdout machine-readable for callers which use --print-url.
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _json(self, status: int, message: dict[str, Any]) -> None:
        data = json.dumps(message, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _bad_request(self, request_id: Any, message: str) -> None:
        self._json(HTTPStatus.BAD_REQUEST, rpc_error(request_id, -32600, message))

    def do_POST(self) -> None:  # noqa: N802 -- BaseHTTPRequestHandler API
        if self.path != self.server.endpoint:
            self._json(HTTPStatus.NOT_FOUND, rpc_error(None, -32601, "Method not found"))
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
            if length < 0 or length > 1_000_000:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._bad_request(None, "Invalid JSON-RPC request")
            return

        request_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or "id" not in payload:
            self._bad_request(request_id, "Invalid JSON-RPC request")
            return
        method = payload.get("method")
        params = payload.get("params")
        accept = self.headers.get("Accept", "").lower()
        if "application/json" not in accept or "text/event-stream" not in accept:
            self._bad_request(request_id, "Accept must include application/json and text/event-stream")
            return
        if self.headers.get_content_type() != "application/json":
            self._bad_request(request_id, "Content-Type must be application/json")
            return
        if self.headers.get("MCP-Protocol-Version") != PROTOCOL_VERSION:
            self._bad_request(request_id, "MCP-Protocol-Version does not match request metadata")
            return
        if self.headers.get("Mcp-Method") != method:
            self._bad_request(request_id, "Mcp-Method does not match JSON-RPC method")
            return
        if not request_meta_is_modern(params):
            self._bad_request(request_id, "Missing or invalid 2026-07-28 request metadata")
            return

        if method == "server/discover":
            self._json(
                HTTPStatus.OK,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "resultType": "complete",
                        "supportedVersions": [PROTOCOL_VERSION],
                        "capabilities": {},
                        "ttlMs": 0,
                        "cacheScope": "public",
                        "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO},
                    },
                },
            )
            return
        if method == "subscriptions/listen":
            if not isinstance(params.get("notifications"), dict):
                self._bad_request(request_id, "subscriptions/listen requires a notifications object")
                return
            self._listen(request_id, params["notifications"])
            return
        self._json(HTTPStatus.NOT_FOUND, rpc_error(request_id, -32601, "Method not found"))

    def _listen(self, request_id: Any, requested_filter: dict[str, Any]) -> None:
        error = rpc_error(request_id, -32601, "Method not found")
        if self.server.variant == "canonical":
            self._json(HTTPStatus.NOT_FOUND, error)
            return
        if self.server.variant == "http-200-in-band":
            self._json(HTTPStatus.OK, error)
            return

        # This intentionally non-closing stream is useful for identifying code
        # that assumes an acknowledgement is a terminal response.
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        acknowledged = {
            "jsonrpc": "2.0",
            "method": "notifications/subscriptions/acknowledged",
            "params": {
                "_meta": {"io.modelcontextprotocol/subscriptionId": request_id},
                "notifications": requested_filter,
            },
        }
        try:
            self.wfile.write(b"data: " + json.dumps(acknowledged, separators=(",", ":")).encode() + b"\r\n\r\n")
            self.wfile.flush()
            while not self.server.stop_event.wait(0.25):
                # A legal SSE comment keeps quiet streams visible through proxies.
                self.wfile.write(b": keep-alive\r\n\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--endpoint", default="/mcp")
    parser.add_argument("--variant", choices=VARIANTS, default="canonical")
    parser.add_argument("--print-url", action="store_true", help="print endpoint URL once listening")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    if not args.endpoint.startswith("/"):
        raise SystemExit("--endpoint must start with /")
    server = FixtureServer((args.host, args.port), args.variant, args.endpoint)
    server.verbose = args.verbose

    def stop(_signum: int, _frame: Any) -> None:
        server.stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if args.print_url:
        host, port = server.server_address[:2]
        print(f"http://{host}:{port}{args.endpoint}", flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    finally:
        server.stop_event.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
