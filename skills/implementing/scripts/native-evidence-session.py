#!/usr/bin/env python3
"""Bounded native review controller for Claude/Codex, and its stdio MCP relay server.

Controller:
    native-evidence-session.py --repo R --progress-path P --event E --harness claude|codex --client-allowance N

It advances one explicit ordered chain for event E with one live observer:
dispatch (dispatch, bind, activate_replay) -> start_worker once -> wait_worker ->
USER approval when required -> complete -> archive -> anchor -> export -> fresh
restore -> set-gate (clean final/standalone) or custody verification.
It prints one `native-controller/v1` JSON line. N is the orchestrator's first-hand
grant of native client launches; every launch consumes one, including failed starts.

MCP relay server (launched by the native client from the controller's MCP config):
    native-evidence-session.py serve-mcp --mode replay|approval --socket S --connection-root D

It relays tool calls and form responses to the controller over a private socket.
It holds no authority: the controller accepts only its own client's descendants
and binds every relayed return to the client's observed stream.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import socket
import sys
import signal
import uuid
from pathlib import Path

CONTROLLER_SCHEMA = "native-controller/v1"
POLL_SECONDS = 0.5
LINE_LIMIT = 1 << 20
PROTOCOL_VERSIONS = ("2025-06-18", "2025-11-25")
REPLAY_TOOL = {
    "name": "run_replay",
    "description": "Run this review event's bound replay once on a real engine and return its candidate observation.",
    "inputSchema": {"type": "object", "properties": {"engine": {"type": "string", "enum": ["podman", "docker"]}},
                    "additionalProperties": False},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}
APPROVAL_PROMPT = {"name": "approval", "description": "Show the bound semantic review approval form. Returns no model prompt."}
# Codex reaches the same single-use form through a tool call (measured on 0.155.1).
APPROVAL_TOOL = {
    "name": "request_approval",
    "description": "Ask the actual USER to approve or reject the bound review request. Never supply an answer as an argument.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}
APPROVAL_RECORDED = "The USER response went to the review controller."


# MCP relay server -------------------------------------------------------------------


def serve_mcp(mode, socket_path, connection_root):
    connection = "connection-" + secrets.token_hex(16)
    connection_root = Path(connection_root).resolve()
    directory = connection_root / connection
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve(strict=True)
    if connection_root not in directory.parents:
        raise ValueError("connection directory escaped its root")
    relay = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    relay.connect(socket_path)
    replies = relay.makefile("rb")

    def ask(message):
        message["connection"] = connection
        relay.sendall((json.dumps(message, sort_keys=True) + "\n").encode("utf-8"))
        line = replies.readline(LINE_LIMIT + 1)
        try:
            reply = json.loads(line) if line else None
        except ValueError:
            reply = None
        return reply if isinstance(reply, dict) else {"error": "relay-closed"}

    def record(name, value):
        if not isinstance(name, str) or Path(name).name != name or name in ("", ".", ".."):
            raise ValueError("unsafe connection record name")
        target = directory / name
        if target.parent.resolve(strict=True) != directory:
            raise ValueError("connection record escaped its directory")
        fd = os.open(
            str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600,
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(value, indent=2, sort_keys=True) + "\n")

    def send(value):
        sys.stdout.write(json.dumps(value, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    def result(request_id, value):
        send({"jsonrpc": "2.0", "id": request_id, "result": value})

    def error(request_id, code, text):
        send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": text}})

    capabilities = {}
    pending = None
    used = False
    tool_call_sequence = 0
    while True:
        raw = sys.stdin.buffer.readline(LINE_LIMIT + 1)
        if not raw:
            break
        if len(raw) > LINE_LIMIT:
            record("blocked.json", {"diagnostic": "oversized-native-message"})
            break
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        method = message.get("method")
        request_id = message.get("id")
        if pending is not None and method is None and request_id == pending[0]:
            record("elicitation-response.json", message)
            ask({"op": "answer", "response": message})
            if pending[2] == "tools/call":
                result(pending[1], {"content": [{"type": "text", "text": APPROVAL_RECORDED}], "isError": False})
            else:
                result(pending[1], {"messages": []})
            pending = None
        elif method == "initialize":
            params = message.get("params") or {}
            capabilities = params.get("capabilities") or {}
            record("initialize.json", params)
            requested = params.get("protocolVersion")
            served = {"tools": {}, "prompts": {}} if mode == "approval" else {"tools": {}}
            result(request_id, {"protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1],
                                "capabilities": served, "serverInfo": {"name": "compound-loop-evidence", "version": "1"}})
        elif method == "tools/list":
            result(request_id, {"tools": [REPLAY_TOOL] if mode == "replay" else [APPROVAL_TOOL]})
        elif method == "prompts/list":
            result(request_id, {"prompts": [APPROVAL_PROMPT] if mode == "approval" else []})
        elif method == "tools/call" and mode == "replay":
            params = message.get("params") or {}
            if params.get("name") != REPLAY_TOOL["name"]:
                error(request_id, -32602, "unknown tool")
                continue
            reply = ask({"op": "replay", "arguments": params.get("arguments") if params.get("arguments") is not None else {}})
            tool_call_sequence += 1
            record("tool-call-" + format(tool_call_sequence, "06d") + ".json",
                   {"request": message, "reply": reply})
            if "text" in reply:
                result(request_id, {"content": [{"type": "text", "text": reply["text"]}], "isError": False})
            else:
                result(request_id, {"content": [{"type": "text", "text": json.dumps(reply, sort_keys=True)}], "isError": True})
        elif method in ("prompts/get", "tools/call") and mode == "approval":
            params = message.get("params") or {}
            expected = APPROVAL_PROMPT["name"] if method == "prompts/get" else APPROVAL_TOOL["name"]
            if used or params.get("name") != expected or (params.get("arguments") or {}) != {}:
                error(request_id, -32602, "unexpected or repeated approval request")
                continue
            used = True
            if "elicitation" not in capabilities:
                record("blocked.json", {"diagnostic": "native-elicitation-unavailable"})
                error(request_id, -32601, "native USER form unavailable")
                continue
            reply = ask({"op": "form"})
            if "form" not in reply:
                record("blocked.json", {"diagnostic": reply.get("error", "relay-closed")})
                error(request_id, -32603, "no bound approval form")
                continue
            pending = ("evidence-user-" + secrets.token_hex(16), request_id, method)
            record("elicitation-request.json", {"request_id": pending[0], "trigger": message, "params": reply["form"]})
            send({"jsonrpc": "2.0", "id": pending[0], "method": "elicitation/create", "params": reply["form"]})
        elif method == "ping":
            result(request_id, {})
        elif method is not None and request_id is not None and not method.startswith("notifications/"):
            error(request_id, -32601, "unsupported method")
    if pending is not None:
        record("blocked.json", {"diagnostic": "native-user-response-missing"})


# Controller ---------------------------------------------------------------------


def _observer():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import evidence_observer
    return evidence_observer


def _blocked(diagnostic, detail):
    return {"state": "blocked", "diagnostic": diagnostic, "detail": detail}


async def run_controller(repo, progress_path, event_id, harness, client_allowance, terminal=None):
    """Advance one event through the ordered native chain; return its decision."""
    observer = _observer()
    repo = Path(repo).resolve(strict=True)
    transports = {"claude": observer.ClaudeTransport, "codex": observer.CodexTransport}
    if harness not in transports:
        return _blocked("native-runtime-unavailable", str(harness) + " has no native transport")
    events = observer._events_module()
    visible = terminal or observer._visible_terminal
    try:
        allowance = observer.ClientAllowance(client_allowance)
        profile = observer.load_native_profile(repo, harness)
        observer._custody_profile(repo)
        human = observer.required_class(events, repo, progress_path, event_id) == "human"
    except (observer.ArtifactBlocked, events.Blocked) as exc:
        return observer._blocked_exc(exc)
    if human and not visible():
        return _blocked("native-ui-unavailable", "the event needs a USER approval and no visible terminal is attached")
    session = None
    try:
        root, _, rows = events._load(repo, progress_path)
        event = events._event(rows, event_id)
        attempt = repo / root / ".tmp" / "native" / events.event_slug(event_id) / ("attempt-" + uuid.uuid4().hex)
        attempt.mkdir(parents=True, exist_ok=False)
        transport = transports[harness](profile, repo, attempt, allowance, terminal=terminal)
        session = observer.ObserverSession(transport, observer._replay_runner(repo, progress_path, event.get("manifest_path")))
        transport.session = session
        code, envelope = await events.invoke(
            ["dispatch", "--repo", str(repo), "--progress-path", progress_path, "--event", event_id], observer=session)
        if code:
            return _blocked(envelope["diagnostic"], envelope["detail"])
        handle = list(session._workers)[-1]
        _, _, rows = events._load(repo, progress_path)
        await session.start_worker(handle, events.review_task(events._event(rows, event_id), repo, root))
        returned = await session.wait_worker(handle)
        while returned is None:
            await asyncio.sleep(POLL_SECONDS)
            returned = await session.wait_worker(handle)
        return await observer.finish_event(events, repo, progress_path, event_id, session, returned["body"])
    except observer.ArtifactBlocked as exc:
        return _blocked(getattr(exc, "diagnostic", None) or str(exc).partition(": ")[0], str(exc))
    except Exception as exc:  # A client may already have launched; still name the outcome.
        return _blocked("native-controller-failed", type(exc).__name__ + ": " + str(exc))
    finally:
        if session is not None:
            await session.close()

async def _run_controller_with_sigterm(repo, progress_path, event_id, harness, client_allowance, terminal=None):
    """Cancel the controller task on SIGTERM so run_controller closes its live session."""
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    try:
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    except (NotImplementedError, RuntimeError):
        return _blocked("native-signal-handler-unavailable", "the event loop cannot handle SIGTERM")
    try:
        return await run_controller(repo, progress_path, event_id, harness, client_allowance, terminal)
    except asyncio.CancelledError:
        return _blocked("native-controller-interrupted", "SIGTERM requested graceful controller shutdown")
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def main(argv=None):

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["serve-mcp"]:
        parser = argparse.ArgumentParser(prog="native-evidence-session.py serve-mcp")
        parser.add_argument("--mode", choices=("replay", "approval"), required=True)
        parser.add_argument("--socket", required=True)
        parser.add_argument("--connection-root", required=True)
        args = parser.parse_args(argv[1:])
        serve_mcp(args.mode, args.socket, args.connection_root)
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--progress-path", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--harness", choices=("claude", "codex"), required=True)
    parser.add_argument("--client-allowance", type=int, default=0)
    args = parser.parse_args(argv)
    decision = asyncio.run(_run_controller_with_sigterm(
        args.repo, args.progress_path, args.event, args.harness, args.client_allowance,
    ))
    print(json.dumps({"schema": CONTROLLER_SCHEMA, "event_id": args.event, "harness": args.harness, "decision": decision},
                     sort_keys=True, separators=(",", ":")))
    return 0 if decision["state"] in ("completed", "accepted") else 1


if __name__ == "__main__":
    sys.exit(main())
