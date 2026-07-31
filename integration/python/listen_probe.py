"""Probe an MCP server's 2026-07-28 subscriptions/listen behavior.

The probe deliberately uses the official high-level ``mcp.Client`` URL
connector, which is Streamable HTTP for a URL target, and ``Client.listen``.
It writes one JSON object to stdout for both expected rejection and failures.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import anyio
from mcp import Client, MCPError


def _positive_float(name: str, default: str) -> float:
    value = float(os.environ.get(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


def _endpoint_from_env() -> str:
    explicit_url = os.environ.get("MCP_URL")
    if explicit_url:
        return explicit_url

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    # A URL needs brackets around an IPv6 literal.
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = os.environ.get("MCP_PORT", "8000")
    path = os.environ.get("MCP_PATH", "/mcp")
    if not path.startswith("/"):
        raise ValueError("MCP_PATH must start with '/'")
    return f"http://{host}:{port}{path}"


def _error_details(error: BaseException) -> dict[str, Any]:
    details: dict[str, Any] = {"type": type(error).__name__, "message": str(error)}
    if isinstance(error, MCPError):
        details["code"] = error.error.code
        details["message"] = error.error.message
        if error.error.data is not None:
            details["data"] = error.error.data
    return details


async def probe() -> dict[str, Any]:
    endpoint = _endpoint_from_env()
    ack_timeout = _positive_float("MCP_PROBE_ACK_TIMEOUT_SECONDS", "3")
    liveness_window = _positive_float("MCP_PROBE_LIVENESS_SECONDS", "0.35")
    total_timeout = _positive_float("MCP_PROBE_TIMEOUT_SECONDS", "8")
    requested_filters = {
        "toolsListChanged": True,
        "promptsListChanged": True,
        "resourcesListChanged": True,
    }
    result: dict[str, Any] = {
        "endpoint": endpoint,
        "requestedFilters": requested_filters,
        "timeoutsSeconds": {"ack": ack_timeout, "liveness": liveness_window, "total": total_timeout},
        "observations": {
            "connection": {"opened": False, "closed": False, "protocolVersion": None},
            "listen": {
                "attempted": False,
                "acknowledged": False,
                "opened": False,
                "closed": False,
                "honoredFilters": None,
                "remainedOpenThroughWindow": None,
                "closeCause": None,
                "error": None,
            },
        },
    }
    connection = result["observations"]["connection"]
    listen = result["observations"]["listen"]

    try:
        with anyio.fail_after(total_timeout):
            async with Client(endpoint, read_timeout_seconds=ack_timeout) as client:
                connection["opened"] = True
                connection["protocolVersion"] = client.session.protocol_version
                listen["attempted"] = True
                try:
                    async with client.listen(
                        tools_list_changed=True,
                        prompts_list_changed=True,
                        resources_list_changed=True,
                    ) as subscription:
                        # __aenter__ returns only after the acknowledgement.
                        listen["acknowledged"] = True
                        listen["opened"] = True
                        listen["honoredFilters"] = subscription.honored.model_dump(
                            by_alias=True, mode="json", exclude_none=True
                        )
                        with anyio.move_on_after(liveness_window) as observation:
                            try:
                                await anext(subscription)
                            except StopAsyncIteration:
                                listen["remainedOpenThroughWindow"] = False
                                listen["closeCause"] = "graceful"
                        if observation.cancel_called:
                            listen["remainedOpenThroughWindow"] = True
                    # The local context-manager exit intentionally closes a
                    # supported long-lived stream without waiting for an event.
                    listen["closed"] = True
                except Exception as error:
                    # Rejection before ack is an expected result for this
                    # no-listen fixture, but remains machine-readable.
                    listen["error"] = _error_details(error)
            connection["closed"] = True
    except Exception as error:
        if listen["error"] is None:
            listen["error"] = _error_details(error)

    return result


def main() -> None:
    # json.dumps is the only stdout write: callers can consume exactly one line.
    print(json.dumps(asyncio.run(probe()), separators=(",", ":"), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
