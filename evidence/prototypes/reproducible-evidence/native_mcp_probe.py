#!/usr/bin/env python3
"""Planning-only stdio MCP probe. No production approval is issued here."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("replay", "elicitation"), required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--command-file")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    pending = None
    used = False
    capabilities = {}

    def record(name, value):
        (output / name).write_text(json.dumps(value, indent=2) + "\n")

    def send(value):
        sys.stdout.write(json.dumps(value, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    def result(request_id, value):
        send({"jsonrpc": "2.0", "id": request_id, "result": value})

    record("process.json", {"pid": os.getpid(), "parent_pid": os.getppid(), "mode": args.mode})
    while True:
        raw = sys.stdin.buffer.readline(1048577)
        if not raw:
            break
        if len(raw) > 1048576:
            raise ValueError("oversized-native-message")
        message = json.loads(raw)
        method = message.get("method")
        request_id = message.get("id")
        if pending and request_id == pending[0] and method is None:
            record("elicitation-response.json", message)
            result(pending[1], {"tools": []})
            pending = None
            continue
        if method == "initialize":
            params = message["params"]
            capabilities = params.get("capabilities", {})
            record("initialize.json", params)
            requested = params.get("protocolVersion")
            version = requested if requested in ("2025-06-18", "2025-11-25") else "2025-11-25"
            result(request_id, {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "compound-loop-native-probe", "version": "0.0.1"}})
        elif method == "tools/list":
            if args.mode == "elicitation":
                if used:
                    result(request_id, {"tools": []})
                    continue
                used = True
                if "elicitation" not in capabilities:
                    record("blocked.json", {"diagnostic": "native-elicitation-unavailable"})
                    result(request_id, {"tools": []})
                    continue
                challenge = secrets.token_hex(16)
                question = {
                    "mode": "form",
                    "message": "Prototype-only USER observation. Approve only this native UI connection test. This does not approve a plan, implementation, publication, credentials, or biometrics. Challenge: " + challenge,
                    "requestedSchema": {
                        "type": "object",
                        "properties": {"approval": {"type": "string", "enum": ["approve", "reject"]}},
                        "required": ["approval"],
                    },
                }
                pending = ("native-user-" + challenge, request_id)
                record("elicitation-request.json", {"request_id": pending[0], "params": question})
                send({"jsonrpc": "2.0", "id": pending[0], "method": "elicitation/create", "params": question})
            else:
                result(request_id, {"tools": [{"name": "run_replay", "description": "Run the fixed real Podman/Docker kernel probe once. No arbitrary command or path input.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}}]})
        elif method == "tools/call":
            params = message.get("params", {})
            if args.mode != "replay" or used or params.get("name") != "run_replay" or params.get("arguments", {}) != {}:
                result(request_id, {"content": [{"type": "text", "text": "ungranted-or-reused-capability"}], "isError": True})
                continue
            used = True
            command = json.loads(Path(args.command_file).read_text())
            record("tool-call.json", message)
            try:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=90)
                execution = {"command": command, "returncode": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr}
            except subprocess.TimeoutExpired:
                execution = {"command": command, "returncode": None, "diagnostic": "replay-timeout"}
            record("execution.json", execution)
            receipt = {"schema": "native-replay-probe/v1", "state": "pass" if execution.get("returncode") == 0 else "blocked", "execution_sha256": digest(execution)}
            record("tool-result.json", receipt)
            result(request_id, {"content": [{"type": "text", "text": json.dumps(receipt, sort_keys=True)}], "isError": receipt["state"] != "pass"})
        elif method == "ping":
            result(request_id, {})
        elif method and not method.startswith("notifications/"):
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Unsupported probe method"}})
    if pending:
        record("blocked.json", {"diagnostic": "native-user-response-missing"})


if __name__ == "__main__":
    main()
