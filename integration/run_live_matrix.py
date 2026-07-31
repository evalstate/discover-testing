#!/usr/bin/env python3
"""Run the 2026 discovery/subscription live matrix against configured servers.

The runner owns server lifetimes, selects an available loopback port for each
command, records raw wire evidence, and checks one of the documented profiles.
It has no third-party dependencies.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from shared.raw_http_sse_probe import ProbeError, probe

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "shared" / "modern_fixture.py"


@dataclass
class ServerSpec:
    name: str
    command: list[str]
    profile: str
    endpoint: str = "/mcp"
    host: str = "127.0.0.1"
    url: str | None = None
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)


def allocate_port(host: str = "127.0.0.1") -> int:
    """Ask the OS for an available local TCP port.

    The reservation must be released before a separately launched server can
    bind it, so commands should bind promptly; readiness is checked afterward.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind((host, 0))
        return int(reservation.getsockname()[1])


def _command(value: Any) -> list[str]:
    if isinstance(value, str):
        return shlex.split(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value[:]
    raise ValueError("command must be a shell-like string or an array of strings")


def infer_profile(name: str) -> str:
    normalized = name.lower()
    if "python" in normalized or normalized in {"py"}:
        return "python-no-listen"
    if "typescript" in normalized or normalized in {"ts", "node"}:
        return "ts-empty-open"
    if normalized.startswith("go"):
        return "go-empty-immediate"
    return "canonical-404"


def load_specs(config_path: str | None, adapter_args: list[str]) -> list[ServerSpec]:
    raw_entries: list[dict[str, Any]] = []
    if config_path:
        with open(config_path, encoding="utf-8") as source:
            document = json.load(source)
        raw_entries = document.get("adapters", []) if isinstance(document, dict) else document
        if not isinstance(raw_entries, list):
            raise ValueError("config must be an array or an object with an adapters array")
    for argument in adapter_args:
        if "=" not in argument:
            raise ValueError("--adapter must be NAME=COMMAND")
        name, command = argument.split("=", 1)
        raw_entries.append({"name": name, "command": command})

    specs: list[ServerSpec] = []
    for entry in raw_entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ValueError("each adapter needs a string name")
        endpoint = entry.get("endpoint", "/mcp")
        if not isinstance(endpoint, str) or not endpoint.startswith("/"):
            raise ValueError(f"{entry['name']}: endpoint must start with /")
        env = entry.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, (str, int, float)) for k, v in env.items()):
            raise ValueError(f"{entry['name']}: env must map strings to scalar values")
        specs.append(
            ServerSpec(
                name=entry["name"], command=_command(entry["command"]), profile=entry.get("profile", infer_profile(entry["name"])),
                endpoint=endpoint, host=entry.get("host", "127.0.0.1"), url=entry.get("url"), cwd=entry.get("cwd"),
                env={key: str(value) for key, value in env.items()},
            )
        )
    known = {
        "canonical-404",
        "python-no-listen",
        "python-highlevel-open",
        "ts-empty-open",
        "go-empty-immediate",
    }
    for spec in specs:
        if spec.profile not in known:
            raise ValueError(f"{spec.name}: unknown profile {spec.profile!r}; choose {sorted(known)}")
    return specs


def expand_spec(spec: ServerSpec, port: int) -> tuple[list[str], str, dict[str, str]]:
    endpoint_url = spec.url or f"http://{spec.host}:{port}{spec.endpoint}"
    values = {"host": spec.host, "port": str(port), "endpoint": spec.endpoint, "url": endpoint_url}
    command = [part.format(**values) for part in spec.command]
    environment = os.environ.copy()
    environment.update(spec.env)
    environment.update(
        {
            "MATRIX_HOST": spec.host,
            "MATRIX_PORT": str(port),
            "PORT": str(port),
            "MCP_HOST": spec.host,
            "MCP_PORT": str(port),
            "MCP_PATH": spec.endpoint,
            "MCP_URL": endpoint_url,
        }
    )
    return command, endpoint_url, environment


def wait_for_port(host: str, port: int, process: subprocess.Popen[str], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"server exited before ready (exit {process.returncode})")
        try:
            with socket.create_connection((host, port), timeout=0.15):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"server did not listen on {host}:{port} within {timeout:.1f}s")


def stop_process(process: subprocess.Popen[str]) -> dict[str, Any]:
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
    stdout, stderr = process.communicate()
    return {"exit_code": process.returncode, "stdout": stdout[-20_000:], "stderr": stderr[-20_000:]}


def assert_profile(profile: str, discover: dict[str, Any], listen: dict[str, Any] | None) -> list[str]:
    failures: list[str] = []
    discover_result = discover.get("terminal_result")
    if not isinstance(discover_result, dict):
        failures.append("server/discover did not return a result")
    elif profile not in {"python-highlevel-open", "ts-empty-open"} and discover_result.get("capabilities") != {}:
        failures.append("server/discover did not return exactly empty capabilities ({})")
    elif profile == "ts-empty-open":
        capabilities = discover_result.get("capabilities")
        if not isinstance(capabilities, dict) or capabilities.get("tools", {}).get("listChanged") is not False:
            failures.append("TypeScript fixture did not advertise tools.listChanged=false")
    if listen is None:
        failures.append("profile requires a subscriptions/listen probe")
        return failures
    error = listen.get("terminal_error")
    if profile in {"canonical-404", "python-no-listen"}:
        if listen.get("status") != 404:
            failures.append(f"expected HTTP 404, got {listen.get('status')}")
        if not isinstance(error, dict) or error.get("code") != -32601:
            failures.append("expected JSON-RPC Method not found (-32601)")
        if profile == "python-no-listen" and listen.get("first_ack") is not None:
            failures.append("unsupported listen must not send a subscription acknowledgement")
    elif profile in {"python-highlevel-open", "ts-empty-open"}:
        if listen.get("status") != 200 or not str(listen.get("content_type") or "").lower().startswith("text/event-stream"):
            failures.append("expected HTTP 200 text/event-stream")
        expected_filter = listen.get("request", {}).get("params", {}).get("notifications")
        expected_ack = expected_filter if profile == "python-highlevel-open" else {}
        if listen.get("first_ack") is None or listen.get("acknowledged_filter") != expected_ack:
            failures.append(f"expected first subscription acknowledgement with honored filter {expected_ack!r}")
        if listen.get("terminal_response") is not None:
            failures.append("stream unexpectedly produced a terminal response")
        if not listen.get("remains_open"):
            failures.append("stream was not still open after the observation window")
    elif profile == "go-empty-immediate":
        result = listen.get("terminal_result")
        if listen.get("status") != 200:
            failures.append(f"expected HTTP 200, got {listen.get('status')}")
        if listen.get("first_ack") is None or listen.get("acknowledged_filter") != {}:
            failures.append("expected first subscription acknowledgement with empty honored filter")
        if not isinstance(result, dict) or result.get("resultType") != "complete":
            failures.append("expected an immediate subscriptions/listen complete result")
    return failures


def run_one(spec: ServerSpec, ready_timeout: float, observation_seconds: float) -> dict[str, Any]:
    port = allocate_port(spec.host)
    command, url, environment = expand_spec(spec, port)
    evidence: dict[str, Any] = {"name": spec.name, "profile": spec.profile, "port": port, "url": url, "command": command, "passed": False}
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(command, cwd=spec.cwd, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        wait_for_port(spec.host, port, process, ready_timeout)
        evidence["discover"] = probe(url, "server/discover", observation_seconds=min(0.35, observation_seconds))
        evidence["listen_attempted"] = True
        listen = probe(
            url,
            "subscriptions/listen",
            notifications={
                "toolsListChanged": True,
                "promptsListChanged": True,
                "resourcesListChanged": True,
                "resourceSubscriptions": ["file:///not-supported-by-empty-server"],
            },
            observation_seconds=observation_seconds,
        )
        evidence["listen"] = listen
        evidence["failures"] = assert_profile(spec.profile, evidence["discover"], listen)
        evidence["passed"] = not evidence["failures"]
    except (OSError, RuntimeError, ProbeError, ValueError) as exc:
        evidence["failures"] = [str(exc)]
    finally:
        if process is not None:
            evidence["process"] = stop_process(process)
    return evidence


def builtin_fixture_spec() -> ServerSpec:
    return ServerSpec(
        name="canonical-fixture",
        command=[sys.executable, str(FIXTURE), "--host", "{host}", "--port", "{port}", "--endpoint", "{endpoint}"],
        profile="canonical-404",
    )


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="JSON config (object with adapters array, or an array)")
    parser.add_argument("--adapter", action="append", default=[], metavar="NAME=COMMAND", help="server command; {host}, {port}, {endpoint}, and {url} are substituted")
    parser.add_argument("--evidence-dir", help="directory for JSON records (default: integration/evidence/<UTC timestamp>)")
    parser.add_argument("--ready-timeout", type=float, default=10.0)
    parser.add_argument("--window", type=float, default=1.5, help="listen observation window in seconds")
    parser.add_argument("--no-canonical-fixture", action="store_true", help="do not run the built-in canonical fixture case")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    try:
        specs = load_specs(args.config, args.adapter)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"configuration error: {exc}") from exc
    if not args.no_canonical_fixture:
        specs.insert(0, builtin_fixture_spec())
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    evidence_dir = Path(args.evidence_dir) if args.evidence_dir else HERE / "evidence" / stamp
    evidence_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "window_seconds": args.window, "cases": []}
    for spec in specs:
        case = run_one(spec, args.ready_timeout, args.window)
        summary["cases"].append(case)
        with open(evidence_dir / f"{spec.name}.json", "w", encoding="utf-8") as output:
            json.dump(case, output, indent=2, sort_keys=True)
            output.write("\n")
        print(f"{'PASS' if case['passed'] else 'FAIL'} {spec.name}: {evidence_dir / (spec.name + '.json')}")
    summary["passed"] = all(case["passed"] for case in summary["cases"])
    with open(evidence_dir / "summary.json", "w", encoding="utf-8") as output:
        json.dump(summary, output, indent=2, sort_keys=True)
        output.write("\n")
    print(f"Evidence: {evidence_dir / 'summary.json'}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
