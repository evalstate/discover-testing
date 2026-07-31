#!/usr/bin/env python3
"""Raw HTTP/1.1 + SSE probe for modern MCP discovery and subscriptions.

No HTTP client library is used: EOF is recorded only when ``recv()`` returns
an empty byte string.  The elapsed observation window is separately recorded,
so an idle/open socket can never be reported as EOF.
"""
from __future__ import annotations

import argparse
import json
import select
import socket
import ssl
import time
from typing import Any
from urllib.parse import urlsplit

PROTOCOL_VERSION = "2026-07-28"
CLIENT_INFO = {"name": "discover-testing-raw-probe", "version": "1.0.0"}


class ProbeError(RuntimeError):
    pass


def modern_request(method: str, request_id: str, notifications: dict[str, Any] | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    }
    if method == "subscriptions/listen":
        params["notifications"] = notifications if notifications is not None else {}
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def _parse_headers(raw: bytes) -> tuple[int, str, dict[str, str]]:
    try:
        lines = raw.decode("iso-8859-1").split("\r\n")
        _http, code, reason = lines[0].split(" ", 2)
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            name, value = line.split(":", 1)
            headers[name.lower()] = value.strip()
        return int(code), reason, headers
    except (UnicodeDecodeError, ValueError, IndexError) as exc:
        raise ProbeError(f"malformed HTTP response headers: {raw[:200]!r}") from exc


class SSEParser:
    def __init__(self) -> None:
        self._pending = b""
        self._data_lines: list[str] = []

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        self._pending += chunk
        messages: list[dict[str, Any]] = []
        while b"\n" in self._pending:
            raw_line, self._pending = self._pending.split(b"\n", 1)
            line = raw_line.rstrip(b"\r").decode("utf-8", "replace")
            if not line:
                if self._data_lines:
                    text = "\n".join(self._data_lines)
                    self._data_lines.clear()
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        messages.append(parsed)
            elif line.startswith("data:"):
                self._data_lines.append(line[5:].lstrip(" "))
            # event, id, retry, and colon-prefixed comment lines do not alter data.
        return messages


class ChunkedDecoder:
    """Incrementally remove HTTP/1.1 chunk framing without touching EOF state."""

    def __init__(self) -> None:
        self._pending = b""
        self._remaining: int | None = None
        self._trailers = False
        self.complete = False

    def feed(self, chunk: bytes) -> list[bytes]:
        self._pending += chunk
        decoded: list[bytes] = []
        while not self.complete:
            if self._trailers:
                # `0\r\n\r\n` has one empty trailer line; nonempty trailers
                # end at the same blank line.
                if self._pending.startswith(b"\r\n"):
                    self._pending = self._pending[2:]
                    self.complete = True
                elif b"\r\n\r\n" in self._pending:
                    _trailers, self._pending = self._pending.split(b"\r\n\r\n", 1)
                    self.complete = True
                break
            if self._remaining is None:
                if b"\r\n" not in self._pending:
                    break
                line, self._pending = self._pending.split(b"\r\n", 1)
                try:
                    self._remaining = int(line.split(b";", 1)[0], 16)
                except ValueError as exc:
                    raise ProbeError(f"invalid HTTP chunk size: {line!r}") from exc
                if self._remaining < 0:
                    raise ProbeError("negative HTTP chunk size")
                if self._remaining == 0:
                    self._trailers = True
                    self._remaining = None
                continue
            if len(self._pending) < self._remaining + 2:
                break
            decoded.append(self._pending[: self._remaining])
            if self._pending[self._remaining : self._remaining + 2] != b"\r\n":
                raise ProbeError("HTTP chunk is missing its CRLF terminator")
            self._pending = self._pending[self._remaining + 2 :]
            self._remaining = None
        return decoded


def _record_message(evidence: dict[str, Any], message: dict[str, Any], request_id: str, elapsed_ms: int) -> None:
    evidence["messages"].append(message)
    if message.get("method") == "notifications/subscriptions/acknowledged" and evidence["first_ack"] is None:
        evidence["first_ack"] = message
        params = message.get("params")
        evidence["acknowledged_filter"] = params.get("notifications") if isinstance(params, dict) else None
        evidence["first_ack_elapsed_ms"] = elapsed_ms
    if message.get("id") == request_id and ("result" in message or "error" in message):
        if evidence["terminal_response"] is None:
            evidence["terminal_response"] = message
            evidence["terminal_result"] = message.get("result")
            evidence["terminal_error"] = message.get("error")
            evidence["terminal_elapsed_ms"] = elapsed_ms


def probe(
    url: str,
    method: str = "subscriptions/listen",
    *,
    notifications: dict[str, Any] | None = None,
    observation_seconds: float = 1.5,
    connect_timeout: float = 5.0,
    insecure_tls: bool = False,
) -> dict[str, Any]:
    """POST one valid modern MCP request and return JSON-serializable evidence."""
    if method not in {"server/discover", "subscriptions/listen"}:
        raise ValueError("method must be server/discover or subscriptions/listen")
    if observation_seconds <= 0:
        raise ValueError("observation_seconds must be positive")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("url must be an absolute http:// or https:// URL")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    target = (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "")
    request_id = "probe-discover-1" if method == "server/discover" else "probe-listen-1"
    body_object = modern_request(method, request_id, notifications)
    body = json.dumps(body_object, separators=(",", ":")).encode("utf-8")
    host_header = parsed.hostname if parsed.port is None else f"{parsed.hostname}:{port}"
    headers = {
        "Host": host_header,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": method,
        "User-Agent": "discover-testing-raw-probe/1",
    }
    wire = (f"POST {target} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n").encode() + body
    started = time.monotonic()
    evidence: dict[str, Any] = {
        "url": url,
        "method": method,
        "request": body_object,
        "request_headers": headers,
        "status": None,
        "reason": None,
        "content_type": None,
        "response_headers": {},
        "first_ack": None,
        "acknowledged_filter": None,
        "terminal_response": None,
        "terminal_result": None,
        "terminal_error": None,
        "response_body_complete": False,
        "eof": False,
        "observation_window_expired": False,
        "remains_open": False,
        "messages": [],
    }
    sock = socket.create_connection((parsed.hostname, port), timeout=connect_timeout)
    try:
        if parsed.scheme == "https":
            context = ssl._create_unverified_context() if insecure_tls else ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
        sock.setblocking(False)
        sock.sendall(wire)
        received = b""
        header_deadline = time.monotonic() + connect_timeout
        while b"\r\n\r\n" not in received:
            remaining = header_deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeError("timed out waiting for HTTP response headers")
            readable, _, _ = select.select([sock], [], [], remaining)
            if not readable:
                continue
            chunk = sock.recv(65536)
            if not chunk:
                raise ProbeError("EOF before HTTP response headers")
            received += chunk
            if len(received) > 65536:
                raise ProbeError("HTTP response headers exceed 64 KiB")
        raw_headers, pending = received.split(b"\r\n\r\n", 1)
        status, reason, response_headers = _parse_headers(raw_headers)
        evidence.update(status=status, reason=reason, content_type=response_headers.get("content-type"), response_headers=response_headers)
        is_sse = (response_headers.get("content-type") or "").lower().split(";", 1)[0].strip() == "text/event-stream"
        content_length: int | None = None
        if response_headers.get("content-length"):
            try:
                content_length = int(response_headers["content-length"])
            except ValueError:
                pass
        chunked = "chunked" in response_headers.get("transfer-encoding", "").lower()
        chunk_decoder = ChunkedDecoder() if chunked else None
        parser = SSEParser()
        body_bytes = bytearray()

        def maybe_record_json_response(elapsed_ms: int, *, complete_at_eof: bool = False) -> None:
            if evidence["terminal_response"] is not None:
                return
            complete = (
                content_length is not None
                and len(body_bytes) >= content_length
                or chunk_decoder is not None
                and chunk_decoder.complete
                or complete_at_eof
            )
            if not complete:
                return
            try:
                limit = content_length if content_length is not None else len(body_bytes)
                message = json.loads(bytes(body_bytes[:limit]))
            except json.JSONDecodeError:
                return
            if isinstance(message, dict):
                _record_message(evidence, message, request_id, elapsed_ms)

        def consume_payload(chunk: bytes) -> None:
            elapsed_ms = round((time.monotonic() - started) * 1000)
            if is_sse:
                for message in parser.feed(chunk):
                    _record_message(evidence, message, request_id, elapsed_ms)
            else:
                body_bytes.extend(chunk)
                maybe_record_json_response(elapsed_ms)

        def consume(chunk: bytes) -> None:
            if chunk_decoder is None:
                consume_payload(chunk)
            else:
                for payload in chunk_decoder.feed(chunk):
                    consume_payload(payload)
                if not is_sse:
                    maybe_record_json_response(round((time.monotonic() - started) * 1000))

        def response_body_complete() -> bool:
            if chunk_decoder is not None:
                return chunk_decoder.complete
            if content_length is not None:
                return len(body_bytes) >= content_length
            return evidence["eof"]

        if pending:
            consume(pending)
        deadline = started + observation_seconds
        while not response_body_complete():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                evidence["observation_window_expired"] = True
                break
            readable, _, _ = select.select([sock], [], [], remaining)
            if not readable:
                evidence["observation_window_expired"] = True
                break
            chunk = sock.recv(65536)
            if not chunk:
                evidence["eof"] = True
                if not is_sse:
                    # HTTP/1.1 permits a close-delimited response when neither
                    # Content-Length nor chunked transfer coding was supplied.
                    maybe_record_json_response(round((time.monotonic() - started) * 1000), complete_at_eof=True)
                break
            consume(chunk)
        evidence["response_body_complete"] = response_body_complete()
        # A persistent HTTP/1.1 socket after a complete Content-Length or
        # terminating chunk is connection reuse, not an open SSE response.
        evidence["remains_open"] = (
            is_sse
            and not evidence["response_body_complete"]
            and not evidence["eof"]
            and evidence["observation_window_expired"]
        )
        evidence["observed_ms"] = round((time.monotonic() - started) * 1000)
        return evidence
    finally:
        sock.close()


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--method", choices=("server/discover", "subscriptions/listen"), default="subscriptions/listen")
    parser.add_argument("--notifications", default="{}", help="JSON SubscriptionFilter (listen only)")
    parser.add_argument("--window", type=float, default=1.5, help="seconds to observe; default: 1.5")
    parser.add_argument("--connect-timeout", type=float, default=5.0)
    parser.add_argument("--insecure-tls", action="store_true")
    parser.add_argument("--output", help="write evidence JSON here as well as stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    try:
        notifications = json.loads(args.notifications)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"--notifications must be JSON: {exc}") from exc
    if not isinstance(notifications, dict):
        raise SystemExit("--notifications must decode to an object")
    evidence = probe(args.url, args.method, notifications=notifications, observation_seconds=args.window, connect_timeout=args.connect_timeout, insecure_tls=args.insecure_tls)
    text = json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    print(text, end="")
    if args.output:
        with open(args.output, "w", encoding="utf-8") as output:
            output.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
