#!/usr/bin/env python3
"""Planning-only UI probe. An elicitation result is not production authority."""

import argparse
import json
from pathlib import Path
import secrets
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output) / ("connection-" + secrets.token_hex(16))
    output.mkdir(parents=True, exist_ok=False)
    pending = None
    used = False
    capabilities = {}

    def record(name, value):
        (output / name).write_text(json.dumps(value, indent=2) + "\n")

    def send(value):
        print(json.dumps(value, separators=(",", ":")), flush=True)

    def result(request_id, value):
        send({"jsonrpc": "2.0", "id": request_id, "result": value})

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
            if pending[2] == "prompts/get":
                result(pending[1], {"messages": []})
            else:
                result(pending[1], {"content": [{"type": "text", "text": json.dumps({"scope": "UI probe only, not production approval", "native_response": message.get("result", message.get("error"))})}]})
            pending = None
            continue
        if method == "initialize":
            params = message["params"]
            capabilities = params.get("capabilities", {})
            record("initialize.json", params)
            result(request_id, {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}, "prompts": {}}, "serverInfo": {"name": "compound-loop-native-ui-probe", "version": "0.0.2"}})
        elif method == "tools/list":
            tools = {"tools": [{"name": "request_approval", "description": "Ask the actual USER to approve or reject only this native UI connection test. Never supply an answer as an argument.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}]}
            record("tools-list-response.json", tools)
            result(request_id, tools)
        elif method == "prompts/list":
            result(request_id, {"prompts": [{"name": "approval", "description": "Native USER observation probe; returns no model prompt."}]})
        elif method in ("tools/call", "prompts/get"):
            params = message.get("params", {})
            expected = "request_approval" if method == "tools/call" else "approval"
            if used or params.get("name") != expected or params.get("arguments", {}) != {}:
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Unexpected or reused probe request"}})
                continue
            used = True
            if "elicitation" not in capabilities:
                record("blocked.json", {"diagnostic": "native-elicitation-unavailable"})
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Native user UI unavailable"}})
                continue
            challenge = secrets.token_hex(16)
            question = {"mode": "form", "message": "Prototype-only USER observation. Approve only this native UI connection test. This does not approve a plan, implementation, publication, credentials, or biometrics. Challenge: " + challenge, "requestedSchema": {"type": "object", "properties": {"approval": {"type": "string", "enum": ["approve", "reject"]}}, "required": ["approval"]}}
            pending = ("native-user-" + challenge, request_id, method)
            record("elicitation-request.json", {"request_id": pending[0], "trigger": message, "params": question})
            send({"jsonrpc": "2.0", "id": pending[0], "method": "elicitation/create", "params": question})
        elif method == "ping":
            result(request_id, {})
        elif method and not method.startswith("notifications/"):
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Unsupported probe method"}})
    if pending:
        record("blocked.json", {"diagnostic": "native-user-response-missing"})


if __name__ == "__main__":
    main()
