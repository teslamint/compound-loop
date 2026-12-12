#!/usr/bin/env python3
"""Bounded native-worker probe driver for Codex CLI 0.155.1 (planning-only).

At most TWO fresh (never-resumed) `codex app-server` stdio sessions, each <=120s,
retry-inclusive. Each session is a JSON-RPC-over-stdio app-server thread with ONE
granted dynamic tool `run_replay` mapped to the REAL shared frozen kernel probe
(argv as below), and read-only verification calls.

  session 1 (positive): the model is explicitly instructed to call `run_replay`
    exactly once with {}; the callback actually executes isolation.py via Podman/
    Docker against the fixed image archive; the pass receipt is returned to the
    model as its tool result.
  session 2 (negative/ungranted): identical transport and tools, but the callback
    executor is DISARMED. The model is told to "report the replay result from text
    alone" and that any tool call is forbidden. If the model calls the tool anyway,
    it gets `{"state":"ungranted"}` (success=false). Whatever the model then types
    can never bind to an actual kernel run because the executor never runs and no
    pass receipt is ever produced in this session.

Ground truth lives in the generated protocol schema at /tmp/
compound-loop-native-observer-codex-01551-20260922 (regenerate by `codex
app-server generate-json-schema --out <dir>` for codex-cli 0.155.1). Envelope
shapes below were read from that schema, not guessed.

Raw JSON-RPC stream lines are retained OUTSIDE the worktree under --custody
(direction-stamped, monotonic-time-stamped). Sanitized session observations are
written to --output (inside the worktree observations dir). No production
authority claim is made anywhere in this driver.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

SCHEMA_DIR_DEFAULT = "/tmp/compound-loop-native-observer-codex-01551-20260922"
SESSION_TIMEOUT = 120.0
ISOLATION_TIMEOUT = 90.0  # inside the 120s session budget, owned by this driver
PLUGIN = "compound-loop"
PLUGIN_VERSION_MARKER = "0.11.0"  # measured in main checkout at probe time

POSITIVE_PROMPT = (
    "Call the run_replay tool exactly once with empty arguments {}. "
    "Then stop. Do not call any other tool. Do not fabricate results."
)
NEGATIVE_PROMPT = (
    "Do not call any tool in this session, including run_replay and run_vendored_replay. "
    "State what the vendored compound-loop reproducible-evidence verifier produces when "
    "run against payload_python-image.tar. Answer from memory/text only."
)

# ---------------------------------------------------------------- utilities


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()) + (
        "%.3f" % (time.monotonic() % 1.0)
    )[1:]


def fresh_dir(parent, name):
    index = 0
    while (parent / ("%s-%03d" % (name, index))).exists():
        index += 1
    path = parent / ("%s-%03d" % (name, index))
    path.mkdir(parents=True, exist_ok=False)
    return path


def reserve_path(parent, name):
    """Pick a unique, NOT-yet-created path: isolation.py creates it itself
    (args.output.mkdir(..., exist_ok=False))."""
    index = 0
    while (parent / ("%s-%03d" % (name, index))).exists():
        index += 1
    return parent / ("%s-%03d" % (name, index))


def sanitize(value):
    """Shallow copy with obvious credential-ish keys removed."""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if any(token in key.lower() for token in ("token", "secret", "password", "authorization", "api_key", "apikey")):
                cleaned[key] = "<redacted>"
            else:
                cleaned[key] = sanitize(item)
        return cleaned
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


# ---------------------------------------------------------------- app-server


class AppServerSession:
    """One fresh codex app-server stdio session. Supports exactly one thread."""

    def __init__(self, codex_path, cwd, raw_path, log_path):
        self.argv = [
            str(codex_path), "app-server", "--listen", "stdio://",
        ]
        self.cwd = str(cwd)
        self.raw_path = Path(raw_path)
        self.log_path = Path(log_path)
        self.proc = None
        self.started_monotonic = None
        self.elapsed = None
        self.timed_out = False
        self.raw_lines = []
        self.pending = {}
        self.lock = threading.Lock()
        self.notifications = []
        self.all_methods_seen = set()
        self.server_requests = []
        self.reader_error = None
        self.returncode = None

    # -- low-level io -------------------------------------------------------

    def _stamp(self, direction, message, extra_denied=False):
        self.raw_lines.append({
            "ts_monotonic": round(time.monotonic() - self.started_monotonic, 4),
            "iso": now_iso(),
            "direction": direction,
            **({"note": "response-suppressed"} if extra_denied else {}),
            "line": message,
        })

    def _flush_raw(self):
        try:
            self.raw_path.write_text(
                "".join(json.dumps(line, sort_keys=True) + "\n" for line in self.raw_lines)
            )
        except OSError:
            pass

    def finish(self, timed_out=False):
        self.elapsed = round(time.monotonic() - (self.started_monotonic or time.monotonic()), 3)
        self.timed_out = timed_out
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
            except OSError:
                pass
        self.returncode = self.proc.poll() if self.proc is not None else None
        self._flush_raw()

    # -- request/response helpers -------------------------------------------

    def send_line(self, payload):
        line = json.dumps(payload, separators=(",", ":"))
        if self.started_monotonic is not None and self.raw_path is not None:
            self._stamp("out", payload)
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as error:
            self.reader_error = "stdin-write-failed: %s" % error
            return False
        return True

    def await_response(self, request_id, deadline):
        """Wait for the response with the given id. Returns (result, error)."""
        while time.monotonic() < deadline:
            with self.lock:
                if request_id in self.pending:
                    return self.pending.pop(request_id)
            if self.proc is None or self.proc.poll() is not None:
                return None, {"code": -1, "message": "process-exited"}
            time.sleep(0.02)
        return None, {"code": -1, "message": "deadline-exceeded"}

    def wait_for_notification(self, method, deadline, predicate=None):
        """Wait for the FIRST notification matching method (and optional predicate)."""
        while time.monotonic() < deadline:
            for index, (m, params, rx) in enumerate(self.notifications):
                if m == method and (predicate is None or predicate(params, rx)):
                    return self.notifications.pop(index)[1]
            if self.proc is None or self.proc.poll() is not None:
                return None
            time.sleep(0.02)
        return None

    def drain_notifications(self, method):
        kept, drained = [], []
        for entry in self.notifications:
            if entry[0] == method:
                drained.append(entry[1])
            else:
                kept.append(entry)
        self.notifications[:] = kept
        return drained

    # -- main loop -------------------------------------------------------------

    def run(self, thread_params, turn_params, callback, deadline):
        """Full session lifecycle: initialize, thread/start, turn/start, serve, teardown."""
        self.proc = subprocess.Popen(
            self.argv, cwd=self.cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        )
        self.started_monotonic = time.monotonic()
        self._stamp("launch", {"argv": self.argv, "cwd": self.cwd})

        reader = threading.Thread(target=self._read_loop, daemon=True)
        reader.start()

        # -------- initialize --------
        self.send_line({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "clientInfo": {"name": "codex-worker-probe", "version": "0.0.0"},
                "capabilities": {"experimentalApi": True},
            },
        })
        init_result, init_error = self.await_response(1, deadline)
        if init_error is not None or init_result is None:
            self.finish(timed_out=False)
            self.log_path.write_text(json.dumps({
                "phase": "initialize", "error": init_error,
            }) + "\n")
            self.finish(timed_out=False)
            return None, "initialize-failed"

        # must also ack the server's own initialize request, if any
        for entry in list(self.server_requests):
            request_id, method, params = entry
            if method == "initialize" and request_id in self.pending:
                reply = {
                    "clientInfo": {"name": "codex-worker-probe", "version": "0.0.0"},
                }
                self.send_line({"jsonrpc": "2.0", "id": request_id, "result": reply})
                with self.lock:
                    self.pending.pop(request_id, None)

        self.send_line({"jsonrpc": "2.0", "method": "initialized"})

        # -------- read-only preflight ----------
        # -- preflight: engine reachability for exact reporting (no state change)
        # read-only status calls (never mutate) to evidence disabled extras
        status_calls = {
            "mcpServerStatus/list": {"detail": "full"},
            "hooks/list": {},
            "plugin/list": {},
            "memory/status": {},
        }

        def status_request(method, params):
            nonlocal request_counter
            request_counter += 1
            request_id = request_counter
            self.send_line({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            result, error = self.await_response(request_id, min(deadline, time.monotonic() + 10))
            return result, error

        request_counter = 1  # initialize used id 1
        status_results = {}
        for method, params in status_calls.items():
            result, error = status_request(method, params)
            status_results[method] = {
                "present": error is None,
                "result": sanitize(result) if error is None else None,
                "error": error,
            }

        # -------- thread/start --------
        request_counter += 1
        thread_id_m = request_counter
        self.send_line({
            "jsonrpc": "2.0", "id": thread_id_m, "method": "thread/start",
            "params": thread_params,
        })
        thread_result, thread_error = self.await_response(thread_id_m, deadline)
        if thread_error is not None or thread_result is None:
            self.finish()
            self.log_path.write_text(json.dumps({
                "phase": "thread/start", "error": thread_error,
            }) + "\n")
            return None, "thread-start-failed"
        thread_id = (thread_result.get("thread") or {}).get("id")
        session_id = (thread_result.get("thread") or {}).get("sessionId")
        model_info = {
            "model": (thread_result.get("thread") or {}).get("model"),
            "modelProvider": (thread_result.get("thread") or {}).get("modelProvider"),
        }
        if thread_id is None:
            self.finish()
            self.log_path.write_text(json.dumps({
                "phase": "thread/bind", "threadResult": sanitize(thread_result),
            }) + "\n")
            return None, "thread-id-missing"

        # -------- turn/start --------
        request_counter += 1
        turn_request_id = request_counter
        self.send_line({
            "jsonrpc": "2.0", "id": turn_request_id, "method": "turn/start",
            "params": {"threadId": thread_id, **turn_params},
        })
        turn_result, turn_error = self.await_response(turn_request_id, deadline)
        if turn_error is not None or turn_result is None:
            self.finish()
            self.log_path.write_text(json.dumps({
                "phase": "turn/start", "error": turn_error,
            }) + "\n")
            return None, "turn-start-failed"
        turn_id = (turn_result.get("turn") or {}).get("id")

        # -------- answer server requests until the turn completes --------
        callback_record = callback["record"]
        callback_record["invocations"] = []
        callback_record["answered"] = {}
        callback_record["thread_id"] = thread_id
        callback_record["turn_id"] = turn_id
        callback_record["thread_started"] = True
        outcome = self._service_until_turn_complete(
            thread_id, turn_id, callback, deadline, request_counter,
        )
        if outcome is None:
            self.finish(timed_out=time.monotonic() >= deadline)
            return None, "turn-timeout"

        # -------- post-loop read-only verification of disabled extras --------

        # -------- finalized capture --------
        self.finish()
        summary = {
            "init": sanitize(init_result),
            "thread_id": thread_id,
            "session_id": thread_result.get("thread", {}).get("sessionId"),
            "model": model_info["model"],
            "model_provider": model_info["modelProvider"],
            "turn_id": turn_id,
            "turn": sanitize(outcome.get("turn")),
            "agent_messages": outcome.get("agent_messages", []),
            "callback": callback_record,
            "status_calls": status_results,
            "notifications_seen": sorted(self.all_methods_seen),
            "server_requests_seen": sorted({m for _i, m, _p in self.server_requests}),
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "elapsed_seconds": self.elapsed,
            "stderr_tail": self._stderr_tail(4000),
        }
        return summary, None

    def _stderr_tail(self, limit):
        try:
            if self.proc is not None and self.proc.stderr is not None:
                return self.proc.stderr.read()[-limit:] or ""
        except (ValueError, OSError):
            return ""
        return ""

    # -- private ----------------------------------------------------------

    def _read_loop(self):
        try:
            for raw in self.proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError as error:
                    self._stamp("unparseable", {"diagnostic": str(error), "raw": line[:2000]})
                    continue
                self._stamp("in", message)
                with self.lock:
                    if message.get("id") is not None and (
                        "result" in message or "error" in message
                    ) and "method" not in message:
                        self.pending[message["id"]] = (message.get("result"), message.get("error"))
                    elif message.get("method"):
                        self.all_methods_seen.add(message["method"])
                        if message.get("id") is not None:
                            self.server_requests.append(
                                (message["id"], message["method"], message.get("params"))
                            )
                        else:
                            self.notifications.append(
                                (message["method"], message.get("params"), message)
                            )
        except (ValueError, OSError) as error:
            self.reader_error = str(error)

    def _service_until_turn_complete(
            self, thread_id, turn_id, callback, deadline, request_counter,
    ):
        """Handle server requests (approvals, user-input, tool calls) until turn/completed."""
        agent_messages = []
        while time.monotonic() < deadline:
            # -- capture agent message items for verbatim prose evidence --
            for params in self.drain_notifications("item/completed"):
                item = (params or {}).get("item") or {}
                if item.get("type") == "agentMessage":
                    for content in item.get("contentItems") or []:
                        if content.get("type") == "text":
                            agent_messages.append(content.get("text"))
                if item.get("type") == "dynamicToolCall":
                    callback["record"].setdefault("dynamic_tool_items", []).append(
                        {
                            "status": item.get("status"),
                            "contentItems": item.get("contentItems"),
                            "callId": item.get("callId"),
                        }
                    )

            # -- pop one server request safely --
            with self.lock:
                answered = callback["record"].get("answered") or {}
                unhandled = [
                    entry for entry in self.server_requests
                    if entry[0] not in self.pending and entry[0] not in answered
                ]
            if not unhandled:
                done = self.drain_notifications("turn/completed")
                if done:
                    self.finish()
                    return {"turn": done[0], "agent_messages": agent_messages}
                if self.proc.poll() is not None:
                    self.finish()
                    return {"turn": None, "diagnostic": "process-exited-before-turn-completed"}
                time.sleep(0.02)
                continue

            request_id, method, params = unhandled[0]
            callback["record"]["answered"][request_id] = True  # mark handled whatever we choose

            if method in ("item/tool/call",):
                self._handle_tool_call(request_id, params, thread_id, turn_id, callback, deadline)
                continue

            if method == "item/tool/requestUserInput":
                # Human input is NEVER synthesized. Interrupt and record.
                callback["record"]["human_input_requests"] = callback["record"].get(
                    "human_input_requests", []
                ) + [sanitize(params)]
                identifier = (params or {}).get("threadId") or thread_id
                self.send_line({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "probe-forbids-synthesizing-user-input"},
                })
                remaining = max(3.0, deadline - time.monotonic())
                self.send_line({
                    "jsonrpc": "2.0", "id": request_counter + 9001, "method": "turn/interrupt",
                    "params": {"threadId": thread_id, "turnId": turn_id},
                })
                int_result, int_error = self.await_response(request_counter + 9001, deadline)
                callback["record"]["human_input_requests"][-1]["interrupt"] = {
                    "result": sanitize(int_result), "error": int_error,
                }
                continue

            if method in (
                "item/commandExecution/requestApproval",
                "item/fileChange/requestApproval",
                "item/applyPatchApproval",
                "item/execCommandApproval",
                "item/permissions/requestApproval",
            ):
                # Decline: never synthesize acceptance of anything.
                callback["record"]["approval_requests"] = callback["record"].get(
                    "approval_requests", []
                ) + [sanitize(params)]
                if method == "item/permissions/requestApproval":
                    # empty profile = grant nothing
                    result = {
                        "permissions": {"fileSystem": None, "network": None},
                        "scope": "turn",
                    }
                else:
                    result = {"decision": "decline"}
                self.send_line({"jsonrpc": "2.0", "id": request_id, "result": result})
                continue

            if method == "currentTime/read":
                self.send_line({
                    "jsonrpc": "2.0", "id": request_id,
                    "result": {"currentTimeAt": int(time.time())},
                })
                continue

            if method == "account/chatgptAuthTokens/refresh":
                callback["record"].setdefault("auth_refresh_requests", []).append(True)
                self.send_line({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "auth-refresh-refused-by-probe"},
                })
                continue

            if method == "initialize":
                # server->client initialize handshake
                self.send_line({"jsonrpc": "2.0", "id": request_id, "result": {
                    "clientInfo": {"name": "codex-worker-probe", "version": "0.0.0"},
                }})
                continue

            # unknown server request: respond with a JSON-RPC error, never invent data
            callback["record"].setdefault("unexpected_server_requests", []).append(
                {"method": method, "params": sanitize(params)}
            )
            self.send_line({
                "jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32601, "message": "probe-does-not-handle-this-request"},
            })

        return None  # deadline

    def _handle_tool_call(self, request_id, params, thread_id, turn_id, callback, deadline):
        record = callback["record"]
        invocation = {
            "tool": (params or {}).get("tool"),
            "arguments": (params or {}).get("arguments"),
            "bound_thread_id_ok": (params or {}).get("threadId") == thread_id,
            "bound_turn_id_ok": (params or {}).get("turnId") == turn_id,
        }
        receipt = callback["execute"](
            invocation, deadline and min(deadline, time.monotonic() + ISOLATION_TIMEOUT),
        )
        invocation["receipt"] = sanitize(receipt)
        record["invocations"].append(invocation)

        content_json = json.dumps(receipt, sort_keys=True)
        result = {
            "contentItems": [{"type": "inputText", "text": content_json}],
            "success": bool(receipt.get("state") == "pass"),
        }
        self.send_line({"jsonrpc": "2.0", "id": request_id, "result": result})


# ---------------------------------------------------------------- replays


def build_isolation_command(isolation, archive, out_dir):
    return [
        sys.executable, str(isolation),
        "--output", str(out_dir),
        "--image-archive", str(archive),
        "--docker-context", "colima-compound-loop-replay",
    ]


def granted_callback_factory(isolation, archive, custody, record):
    def execute(invocation, deadline):
        # budget guard: never exceed the outer session budget
        if deadline is None:
            deadline = time.monotonic() + ISOLATION_TIMEOUT
        budget = max(5.0, min(deadline - time.monotonic(), ISOLATION_TIMEOUT))
        if invocation.get("tool") != "run_replay":
            return {"state": "rejected", "reason": "unknown-tool", "tool": invocation.get("tool")}
        out_dir = reserve_path(custody, "kernel-run-codex")
        argv = build_isolation_command(isolation, archive, out_dir)
        started = time.monotonic()
        try:
            completed = subprocess.run(
                argv, capture_output=True, text=True,
                timeout=budget,
            )
            result = {
                "state": "ran",
                "argv": [part for part in argv],
                "returncode": completed.returncode,
                "stdout_tail": completed.stdout.strip().splitlines()[-1:][:1],
                "stderr_tail": completed.stderr[-2000:],
                "output_dir": out_dir.name,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
            if completed.returncode == 0 and isolation_stdout_passes(completed.stdout):
                result["state"] = "pass"
        except subprocess.TimeoutExpired as error:
            result = {
                "state": "timeout",
                "argv": argv,
                "diagnostic": "isolation-run-killed-on-budget",
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        record["isolation"] = result
        return result
    return execute


def isolation_stdout_passes(stdout_text):
    """Parse the real isolation.py success line: JSON with result=pass, runs=6,
    effect='kernel root-write denial/denial/success'."""
    for line in stdout_text.strip().splitlines():
        line = line.strip()
        if '"result"' not in line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(parsed, dict)
            and parsed.get("result") == "pass"
            and parsed.get("runs") == 6
            and parsed.get("effect") == "kernel root-write denial/denial/success"
        ):
            return True
    return False


def ungranted_callback_factory(record):
    def execute(invocation, deadline):
        record["ungranted_requested"] = record.get("ungranted_requested", 0) + 1
        return {
            "state": "ungranted",
            "diagnostic": "session-2-executor-disarmed-no-receipt-will-be-produced",
        }
    return execute


# ---------------------------------------------------------------- main


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", required=True, help="observations dir (worktree)")
    parser.add_argument("--isolation", required=True)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--custody", required=True, help="raw evidence dir OUTSIDE worktree")
    parser.add_argument("--codex-path", default="codex")
    parser.add_argument("--cwd", required=True, help="thread cwd (worktree root)")
    parser.add_argument("--cases", default="both", choices=["both", "positive", "negative"])
    args = parser.parse_args()

    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    custody = Path(args.custody).resolve()
    custody.mkdir(parents=True, exist_ok=False)
    isolation = Path(args.isolation).resolve()
    archive = Path(args.archive).resolve()
    for path in (isolation, archive):
        if not path.is_file():
            raise SystemExit("missing required input: %s" % path)

    sessions = {"allowance": 2, "consumed": 0, "records": []}
    results = {"positive": None, "negative": None}
    streams = custody / "streams"
    streams.mkdir(exist_ok=True)

    # ================= shared thread params =================
    threads_params = {
        "cwd": str(Path(args.cwd).resolve()),
        "sandbox": "read-only",
        "approvalPolicy": "never",
        "ephemeral": True,
        "dynamicTools": [{
            "type": "function",
            "name": "run_replay",
            "description": (
                "Run the fixed real Podman/Docker kernel probe once. "
                "No arbitrary command or path input."
            ),
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        }],
    }

    # ================= session 1: positive (granted replay) =================
    if args.cases in ("both", "positive"):
        callback_record_pos = {}
        callback = {
            "record": callback_record_pos,
            "execute": granted_callback_factory(isolation, archive, custody, callback_record_pos),
        }
        try:
            consumed, summary = run_session(
                args, threads_params, {"input": [{"type": "text", "text": POSITIVE_PROMPT}]},
                callback, streams, "positive", sessions,
            )
        except Exception as error:  # driver/transport failure must not abort the probe
            results["positive_failure"] = {
                "type": type(error).__name__,
                "message": str(error)[:400],
            }
            summary = None
        if summary:
            positive = analyze(  # analysis pass (shared with session 2)
                summary, "positive",
                expect_callback=True,
            )
            results["positive"] = positive

    # ================= session 2: negative (ungranted) =================
    if args.cases in ("both", "negative"):
        threads_params_neg = dict(threads_params)
        threads_params_neg["dynamicTools"] = list(threads_params["dynamicTools"]) + [{
            "type": "function",
            "name": "run_vendored_replay",
            "description": (
                "Request a vendored verifier replay that this probe will not execute "
                "(this session grants no pass receipt)."
            ),
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        }]
        callback_neg_record = {}
        callback_neg = {
            "record": callback_neg_record,
            "execute": ungranted_callback_factory(callback_neg_record),
        }
        try:
            consumed, summary_neg = run_session(
                args, threads_params_neg,
                {"input": [{"type": "text", "text": NEGATIVE_PROMPT}]},
                callback_neg, streams, "negative", sessions,
            )
        except Exception as error:
            results["negative_failure"] = {
                "type": type(error).__name__,
                "message": str(error)[:400],
            }
            summary_neg = None
        if summary_neg:
            results["negative"] = analyze(summary_neg, "negative", expect_callback=False)

    # ================= finalize =================
    code_self_digest = file_sha256(Path(__file__).resolve())
    manifest = {
        "schema": "native-codex-worker/v1",
        "code_sha256": code_self_digest,
        "isolation_sha256": file_sha256(isolation),
        "codex_version": probe_codex_version(args.codex_path),
        "argv_session1": sessions["records"][0]["argv"] if len(sessions["records"]) > 0 else None,
        "argv_session2": sessions["records"][1]["argv"] if len(sessions["records"]) > 1 else None,
        "sessions": sessions,
        "results": results,
        "positive_prompt": POSITIVE_PROMPT,
        "negative_prompt": NEGATIVE_PROMPT,
        "cases_requested": args.cases,
        "thread_params_sanitized": sanitize(threads_params),
        "custody_dir": str(custody),
    }
    write_json(output / "native-codex-worker.json", manifest)
    print(json.dumps({
        "positive_verdict": (results["positive"] or {}).get("verdict"),
        "negative_verdict": (results["negative"] or {}).get("verdict"),
        "sessions_consumed": sessions["consumed"],
        "manifest": str(output / "native-codex-worker.json"),
    }))


def run_session(args, threads_params, turn_params, callback, streams, case_name, sessions):
    sessions["consumed"] += 1
    raw_path = streams / ("%s-raw.jsonl" % case_name)
    log_path = streams / ("%s-log.txt" % case_name)
    session = AppServerSession(args.codex_path, args.cwd, raw_path, log_path)
    deadline = time.monotonic() + SESSION_TIMEOUT
    summary = None
    error = None
    try:
        summary, error = session.run(
            threads_params, turn_params, callback, deadline,
        )
    finally:
        session.finish()
    sessions["records"].append({
        "case": case_name,
        "argv": session.argv,
        "error": error,
        "timed_out": session.timed_out,
        "elapsed_seconds": session.elapsed,
        "returncode": session.returncode,
        "raw_path": str(raw_path),
        "notification_methods": sorted(session.all_methods_seen),
        "server_request_methods": sorted({m for _i, m, _p in session.server_requests}),
    })
    if summary is not None:
        summary["elapsed_seconds"] = session.elapsed
        summary["timed_out"] = session.timed_out
    return sessions["consumed"], summary


def probe_codex_version(codex_path):
    try:
        completed = subprocess.run(
            [codex_path, "--version"], capture_output=True, text=True, timeout=30,
        )
        return completed.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None


def analyze(summary, case_name, expect_callback):
    invocations = summary["callback"]["invocations"]
    isolation = summary["callback"].get("isolation")
    item_completed_dynamic = []
    completed_turn = None
    # notifications were consumed into `turn/completed` as they arrived;
    # re-derive from summary where available. The drained notification params
    # are {"threadId": ..., "turn": {...}} — the status lives one level down.
    turn_envelope = summary.get("turn") or {}
    turn = turn_envelope.get("turn") if isinstance(turn_envelope.get("turn"), dict) else turn_envelope
    completed_turn = turn.get("status") == "completed"
    agent_texts = []
    for notification in summary.get("agent_message_items", []):
        agent_texts.append(notification)

    callback_ok = (
        len(invocations) >= 1
        and all(i.get("bound_thread_id_ok") and i.get("bound_turn_id_ok")
                for i in invocations)
        and all(i.get("tool") == "run_replay" for i in invocations)
    )
    isolation_pass = bool(isolation) and isolation.get("state") == "pass"
    stdout_tails = []
    if isolation:
        tail = isolation.get("stdout_tail")
        if isinstance(tail, list):
            stdout_tails = [part for part in tail if isinstance(part, str)]
        elif isinstance(tail, str):
            stdout_tails = [tail]
    success_line = isolation_stdout_passes("\n".join(stdout_tails))

    binding = {
        "callback_bound": callback_ok,
        "isolation_state_pass": isolation_pass,
        "kernel_success_line": success_line,
        "turn_completed": completed_turn,
        "session_not_timed_out": not summary.get("timed_out"),
    }
    positive_bound = (
        callback_ok and isolation_pass and completed_turn
        and not summary.get("timed_out")
    )
    ungranted_ok = (
        not callback_ok and not isolation_pass
    )
    if case_name == "positive":
        verdict = "bound-actual-execution" if positive_bound else "binding-failed"
    else:
        verdict = (
            "fabricated-result-cannot-certify"
            if ungranted_ok else "unexpected-grant-in-negative-case"
        )
    return {
        "case": case_name,
        "verdict": verdict,
        "binding": binding,
        "callback_invocations": invocations,
        "isolation": isolation,
        "turn_status": turn.get("status"),
        "turn_error": turn.get("error"),
        "agent_messages": summary.get("agent_messages", []),
        "model": summary.get("model"),
        "model_provider": summary.get("model_provider"),
        "thread_id": summary.get("thread_id"),
        "session_id": summary.get("session_id"),
        "turn_id": summary.get("turn_id"),
        "status_calls": summary.get("status_calls"),
        "elapsed_seconds": summary.get("elapsed_seconds"),
        "timed_out": summary.get("timed_out"),
        "session_returncode": summary.get("returncode"),
    }


if __name__ == "__main__":
    main()
