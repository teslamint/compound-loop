#!/usr/bin/env python3
"""Record Codex message shapes from one native attempt.

The committed Codex recording comes from the accepted U5 live chain. This
extractor stores only key paths, JSON types, normalized option names, and run
metadata. It never stores argv values or private path-bearing map keys.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import native_recording as contract


class _AppServerMessage(dict):
    """JSON message with response matching metadata kept outside its keys."""

    def __init__(self, message, response_method=None):
        super().__init__(message)
        self.response_method = response_method


def app_server_kind(message):
    """Classify a Codex message without recording JSON-RPC ids as paths."""
    method = message.get("method")
    if method is not None:
        if method in ("item/started", "item/completed"):
            item = (message.get("params") or {}).get("item") or {}
            return method + ":" + str(item.get("type"))
        return method
    return "response-to:" + str(getattr(message, "response_method", None) or "unknown")


def form_client_kind(message):
    """Classify the two form-client records retained from a Codex attempt."""
    return message["kind"]


STREAMS = {
    "app-server-in": app_server_kind,
    "form-mcp-client": form_client_kind,
}


def _private_key(key):
    return key.startswith("/") or "/Users/" in key or "/home/" in key or any(
        part.startswith("/") for part in key.split("."))


def _safe_shape(value):
    """Drop path-bearing map keys and canonicalize server-name maps."""
    if isinstance(value, dict):
        safe = {}
        for key, item in value.items():
            if _private_key(key):
                continue
            if key == "mcp_servers" and isinstance(item, dict):
                safe[key] = [_safe_shape(entry) for entry in item.values()]
            else:
                safe[key] = _safe_shape(item)
        return safe
    if isinstance(value, list):
        return [_safe_shape(item) for item in value]
    return value


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _worker_messages(attempt_dir):
    workers = sorted(attempt_dir.glob("worker-*/app-server.jsonl"))
    messages = []
    for stream_path in workers:
        entries = [json.loads(line) for line in stream_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        request_methods = {}
        for entry in entries:
            if entry.get("direction") == "out":
                message = entry.get("message") or {}
                if "id" in message and message.get("method") is not None:
                    request_methods[message["id"]] = message["method"]
        for entry in entries:
            if entry.get("direction") != "in":
                continue
            message = entry.get("message") or {}
            response_method = request_methods.get(message.get("id")) if "method" not in message else None
            messages.append(_AppServerMessage(_safe_shape(message), response_method))
    return messages


def _form_messages(attempt_dir):
    messages = []
    for initialize in sorted(attempt_dir.glob("user-*/mcp/connection-*/initialize.json")):
        messages.append({"kind": "initialize", "params": _safe_shape(_read_json(initialize))})
    for response in sorted(attempt_dir.glob("user-*/mcp/connection-*/elicitation-response.json")):
        messages.append({"kind": "elicitation-response", "response": _safe_shape(_read_json(response))})
    return messages


def _override_key(key):
    if key.startswith("projects.") and key.endswith(".trust_level"):
        return "projects.<P>.trust_level"
    if key.startswith("mcp_servers."):
        _, separator, option = key[len("mcp_servers."):].partition(".")
        return "mcp_servers.<S>." + option if separator else "mcp_servers.<S>"
    return key


def _normalized_argv_flags(argv):
    """Keep option order, normalize values, and preserve project-trust counts."""
    result = []
    seen = set()
    trust_index = None
    trust_count = 0
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "-c" and index + 1 < len(argv):
            key = _override_key(argv[index + 1].partition("=")[0])
            if key == "projects.<P>.trust_level":
                trust_count += 1
                if trust_index is None:
                    trust_index = len(result)
                    result.append(key)
            elif key not in seen:
                seen.add(key)
                result.append(key)
            index += 2
            continue
        if token.startswith("-") and token not in seen:
            seen.add(token)
            result.append(token)
        index += 1
    if trust_index is not None:
        result[trust_index] += ":" + str(trust_count)
    return result


def _argv_flags(attempt_dir, role):
    launch_files = sorted(attempt_dir.glob(role + "-*/launch.json"))
    if not launch_files:
        return []
    return _normalized_argv_flags(_read_json(launch_files[0]).get("argv", []))


def extract(attempt_dir, client_version, recorded_at, chain):
    """Build a privacy-safe shape recording from one live or fake attempt."""
    attempt_dir = Path(attempt_dir)
    messages = {
        "app-server-in": _worker_messages(attempt_dir),
        "form-mcp-client": _form_messages(attempt_dir),
    }
    streams = {}
    for stream_name, kind_of in STREAMS.items():
        streams[stream_name] = contract.to_json(contract.shape(messages[stream_name], kind_of))
    recording = {
        "schema": contract.SCHEMA,
        "harness": "codex",
        "client_version": client_version,
        "source": {"recorded_at": recorded_at, "chain": chain},
        "streams": streams,
        "argv_flags": {
            "worker": _argv_flags(attempt_dir, "worker"),
            "form": _argv_flags(attempt_dir, "user"),
        },
    }
    contract.check_private(recording)
    return recording


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attempt_dir", type=Path)
    parser.add_argument("--version", required=True, dest="client_version")
    parser.add_argument("--recorded-at", required=True)
    parser.add_argument("--chain", required=True)
    parser.add_argument("--out", type=Path, default=contract.RECORDINGS / "codex.json")
    args = parser.parse_args()
    recording = extract(args.attempt_dir, args.client_version, args.recorded_at, args.chain)
    contract.check_private(recording)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(recording, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("recorded Codex native traffic shapes: " + str(args.out))


if __name__ == "__main__":
    main()
