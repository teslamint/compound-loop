#!/usr/bin/env python3
"""Reduce one live Claude attempt to its client traffic shapes and option names.

This utility records only key paths, JSON types, and CLI option names. Its
committed recording comes from the accepted U5 Claude chain 5 live run.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import native_recording as nr


def _worker_stream_kind(message):
    kind = message.get("type")
    if not isinstance(kind, str):
        return None
    subtype = message.get("subtype")
    return kind + (":" + subtype if isinstance(subtype, str) else "")


def _method_kind(message):
    method = message.get("method")
    return method if isinstance(method, str) else None


def _file_role_kind(message):
    role = message.get("role")
    return role if isinstance(role, str) else None


STREAMS = {
    "worker-stream": _worker_stream_kind,
    "worker-mcp-client": _method_kind,
    "form-mcp-client": _file_role_kind,
}


def _json_file(path):
    return json.loads(path.read_text())


def _json_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _launch_flags(directories, role):
    launches = [directory / "launch.json" for directory in directories]
    launches = [path for path in launches if path.is_file()]
    if not launches:
        raise ValueError("attempt has no " + role + " launch.json")
    values = []
    for path in launches:
        argv = _json_file(path).get("argv")
        if not isinstance(argv, list) or any(not isinstance(item, str) for item in argv):
            raise ValueError(str(path) + " has no argv string list")
        values.append(nr.flags(argv))
    if any(value != values[0] for value in values[1:]):
        raise ValueError("attempt has inconsistent " + role + " option names")
    return values[0]


def _connections(directories):
    for directory in directories:
        root = directory / "mcp"
        if root.is_dir():
            for connection in sorted(root.glob("connection-*")):
                if connection.is_dir():
                    yield connection


def extract(attempt_dir, client_version, recorded_at, chain):
    """Build a private-safe recording from a single native attempt directory."""
    attempt_dir = Path(attempt_dir)
    workers = sorted(path for path in attempt_dir.glob("worker-*") if path.is_dir())
    users = sorted(path for path in attempt_dir.glob("user-*") if path.is_dir())
    if not workers or not users:
        raise ValueError("attempt must contain worker-* and user-* directories")

    messages = {name: [] for name in STREAMS}
    for worker in workers:
        stream = worker / "stream.jsonl"
        if stream.is_file():
            messages["worker-stream"].extend(_json_lines(stream))
    for connection in _connections(workers):
        initialize = connection / "initialize.json"
        if initialize.is_file():
            messages["worker-mcp-client"].append({"method": "initialize", "params": _json_file(initialize)})
        for path in sorted(connection.glob("tool-call-*.json")):
            call = _json_file(path).get("request")
            if isinstance(call, dict):
                messages["worker-mcp-client"].append(call)
    for connection in _connections(users):
        initialize = connection / "initialize.json"
        if initialize.is_file():
            messages["form-mcp-client"].append({"role": "initialize", "data": _json_file(initialize)})
        response = connection / "elicitation-response.json"
        if response.is_file():
            messages["form-mcp-client"].append({"role": "elicitation-response", "data": _json_file(response)})

    recording = {
        "schema": nr.SCHEMA,
        "harness": "claude",
        "client_version": client_version,
        "source": {"recorded_at": recorded_at, "chain": chain},
        "streams": {
            name: nr.to_json(nr.shape(messages[name], kind_of))
            for name, kind_of in STREAMS.items()
        },
        "argv_flags": {
            "worker": _launch_flags(workers, "worker"),
            "form": _launch_flags(users, "form"),
        },
    }
    nr.check_private(recording)
    return recording


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempt_dir", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--recorded-at", required=True)
    parser.add_argument("--chain", required=True)
    parser.add_argument("--out", type=Path, default=nr.RECORDINGS / "claude.json")
    args = parser.parse_args()
    recording = extract(args.attempt_dir, args.version, args.recorded_at, args.chain)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(recording, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
