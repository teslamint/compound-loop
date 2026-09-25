"""Common in-memory observer session for native review workers (U5B.1).

`ObserverSession` implements the observer protocol that review-event-integrity.py
and evidence_store.anchor_generation await. It holds every live capability in
memory: nothing here is loaded from a file, environment value, or caller bytes,
and nothing survives the process. A native transport (OMP, Claude, Codex; U5B.2-4)
supplies the actual worker and USER channels; the session enforces the order:

    dispatch -> activate_replay (receipt binding) -> start_worker (once)
    -> run_replay (once, only from the bound worker) -> wait_worker
    -> seal_authority (only over what was actually observed)

Transport interface (all coroutines unless noted):
    create_worker(binding) -> {"handle", "native_session_ref", "fresh_context", "producer_handles"}
    submit_task(handle, task_bytes)          release the event-derived task once
    poll_worker(handle) -> bytes | None       returned bytes, or None while pending
    cancel(handle)                            disable the worker's callback and stop it
    ask_user(request_bytes) -> {"answer_state", "answer", "observation_ref", "session_ref", "observed_at"}
    alive(handle) -> bool
    session_ref() -> str                      (plain function) current native USER session
    profile() -> str                          (plain function) pinned native profile identity
The runner is `run(challenge) -> dict` with U5A's run_replay result shape.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from phase_artifact_core import ArtifactBlocked  # noqa: E402

AUTHORITY_SCHEMA = "observer-authority/v1"
BINDING_FIELDS = ("event_id", "reviewed_head", "manifest_path", "manifest_sha256", "source_inventory_sha256", "task_sha256")
SEALED_FIELDS = (
    "event_id", "reviewed_head", "manifest_sha256", "source_inventory_sha256", "required_reviewer_class",
    "worker_handle", "native_session_ref", "dispatch_receipt_sha256", "returned_body_sha256", "stage_results_sha256",
    "approval_request_sha256", "approval_receipt_sha256", "approval_sha256",
)
ANSWER_STATES = ("observed", "declined", "unavailable")


class ObserverRefused(ArtifactBlocked):
    """The session refused an operation; `diagnostic` names why.

    It is an ArtifactBlocked so event operations report it as a named block.
    """

    def __init__(self, diagnostic, detail):
        super().__init__(diagnostic + ": " + detail)
        self.diagnostic = diagnostic


def refuse(diagnostic, detail):
    raise ObserverRefused(diagnostic, detail)


def canonical_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


class _Worker(object):
    __slots__ = ("handle", "binding", "session_ref", "armed", "started", "run", "body", "revoked", "receipt_sha256")

    def __init__(self, handle, binding, session_ref):
        self.handle = handle
        self.binding = dict(binding)
        self.session_ref = session_ref
        self.armed = False
        self.started = False
        self.run = None
        self.body = None
        self.revoked = False
        self.receipt_sha256 = None


class ObserverSession(object):
    """One live observer. Close it to revoke every capability it granted."""

    def __init__(self, transport, runner, clock=None):
        self._transport = transport
        self._runner = runner
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._workers = {}
        self._answers = {}
        self._closed = False

    # Lifecycle ---------------------------------------------------------------

    def _live(self):
        if self._closed:
            refuse("observer-unavailable", "the observer session is closed")

    def _worker(self, handle):
        self._live()
        worker = self._workers.get(handle)
        if worker is None:
            refuse("worker-unknown", str(handle) + " was not dispatched by this observer")
        if worker.revoked:
            refuse("worker-revoked", handle + " was revoked")
        return worker

    async def close(self):
        """Revoke every live worker; later operations and seals are refused."""
        for worker in list(self._workers.values()):
            if not worker.revoked:
                await self.revoke(worker.handle)
        self._closed = True

    # Dispatch protocol (review-event-integrity dispatch) ------------------------

    async def dispatch(self, binding):
        self._live()
        if set(binding) != set(BINDING_FIELDS):
            refuse("dispatch-binding-invalid", "binding fields differ from the event binding")
        created = await self._transport.create_worker(dict(binding))
        handle = created.get("handle")
        if not isinstance(handle, str) or not handle or handle in self._workers:
            refuse("dispatch-observation-invalid", "the transport returned no new worker handle")
        self._workers[handle] = _Worker(handle, binding, created.get("native_session_ref"))
        return {
            "worker_handle": handle,
            "native_session_ref": created.get("native_session_ref"),
            "fresh_context": created.get("fresh_context") is True,
            "excluded_producer_handles": list(created.get("producer_handles") or []),
        }

    async def is_live(self, worker_handle):
        worker = self._workers.get(worker_handle)
        if self._closed or worker is None or worker.revoked:
            return False
        return bool(await self._transport.alive(worker_handle))

    async def owns(self, worker_handle, task_sha256):
        worker = self._workers.get(worker_handle)
        return not self._closed and worker is not None and worker.binding["task_sha256"] == task_sha256

    async def activate_replay(self, worker_handle, receipt):
        """Arm the worker's scoped replay capability once its published receipt binds it."""
        worker = self._worker(worker_handle)
        if not isinstance(receipt, dict):
            refuse("receipt-unbound", "the dispatch receipt is not a record")
        for field in BINDING_FIELDS:
            if receipt.get(field) != worker.binding[field]:
                refuse("receipt-unbound", "the dispatch receipt does not bind " + field)
        if receipt.get("worker_handle") != worker_handle or receipt.get("native_session_ref") != worker.session_ref:
            refuse("receipt-unbound", "the dispatch receipt names another worker or session")
        worker.receipt_sha256 = sha256_bytes(canonical_bytes(receipt))
        worker.armed = True

    async def revoke(self, worker_handle):
        worker = self._workers.get(worker_handle)
        if worker is None or worker.revoked:
            return
        worker.revoked = True
        worker.armed = False
        await self._transport.cancel(worker_handle)

    # Worker lifecycle (controller) -------------------------------------------------

    async def start_worker(self, worker_handle, task):
        """Release the event-derived task exactly once, only after receipt binding."""
        worker = self._worker(worker_handle)
        if not worker.armed:
            refuse("worker-not-armed", worker_handle + " has no bound dispatch receipt")
        if worker.started:
            refuse("worker-already-started", worker_handle + " was already given its task")
        payload = canonical_bytes(task)
        if sha256_bytes(payload) != worker.binding["task_sha256"]:
            refuse("task-mismatch", "the task differs from the bound task digest")
        worker.started = True
        try:
            await self._transport.submit_task(worker_handle, payload)
        except BaseException:
            # Delivery is uncertain: never assume it did not happen; revoke instead.
            await self.revoke(worker_handle)
            raise

    async def run_replay(self, worker_handle, challenge):
        """Native callback: only the bound, started worker may run replay, once."""
        return self.run_replay_now(worker_handle, challenge)

    def run_replay_now(self, worker_handle, challenge):
        """Synchronous core of run_replay for native tool callbacks inside a running loop."""
        worker = self._worker(worker_handle)
        if not worker.armed or not worker.started:
            refuse("replay-not-granted", worker_handle + " holds no armed, started replay capability")
        if worker.run is not None:
            refuse("replay-already-used", worker_handle + " already ran its replay")
        worker.run = {"state": "running"}
        result = self._runner(challenge)
        if not isinstance(result, dict) or result.get("state") not in ("observed", "blocked") or "accepted" in result:
            worker.run = {"state": "invalid"}
            refuse("run-observation-invalid", "the runner returned no candidate observation")
        stages = result.get("observations")
        worker.run = {
            "state": result["state"],
            "engine_invocation": (result.get("provenance") or {}).get("executable") or "",
            "stage_results_sha256": sha256_bytes(canonical_bytes(stages)),
            "result": result,
        }
        return result

    async def wait_worker(self, worker_handle):
        """Return the worker's actual bytes, or None while it is still pending."""
        worker = self._worker(worker_handle)
        if not worker.started:
            refuse("worker-not-started", worker_handle)
        if worker.body is None:
            body = await self._transport.poll_worker(worker_handle)
            if body is None:
                return None
            if not isinstance(body, (bytes, bytearray)):
                refuse("body-unobserved", "the transport returned no bytes")
            worker.body = bytes(body)
        return {"body": worker.body, "run": self._public_run(worker)}

    # Completion protocol (review-event-integrity complete) ---------------------------

    @staticmethod
    def _public_run(worker):
        run = worker.run
        if run is None or run.get("state") != "observed" or not run.get("engine_invocation"):
            return None
        return {"engine_invocation": run["engine_invocation"], "stage_results_sha256": run["stage_results_sha256"]}

    async def returned_body(self, worker_handle):
        worker = self._workers.get(worker_handle)
        return None if worker is None or self._closed else worker.body

    async def run_observation(self, worker_handle):
        worker = self._workers.get(worker_handle)
        return None if worker is None or self._closed else self._public_run(worker)

    async def seal_authority(self, binding):
        """Seal only what this live session observed for the bound worker."""
        self._live()
        if not isinstance(binding, dict) or set(binding) != set(SEALED_FIELDS):
            refuse("authority-binding-invalid", "binding fields differ from observer-authority/v1")
        worker = self._workers.get(binding.get("worker_handle"))
        if worker is None:
            refuse("worker-unknown", "the binding names a worker this observer did not dispatch")
        if not await self.is_live(worker.handle):
            refuse("observer-unavailable", worker.handle + " is no longer live")
        run = self._public_run(worker)
        checks = (
            ("event_id", worker.binding["event_id"]),
            ("reviewed_head", worker.binding["reviewed_head"]),
            ("manifest_sha256", worker.binding["manifest_sha256"]),
            ("source_inventory_sha256", worker.binding["source_inventory_sha256"]),
            ("native_session_ref", worker.session_ref),
            ("returned_body_sha256", sha256_bytes(worker.body) if worker.body is not None else None),
            ("stage_results_sha256", run["stage_results_sha256"] if run else None),
        )
        for field, observed in checks:
            if observed is None or binding[field] != observed:
                refuse("authority-unobserved", field + " was not observed by this session")
        request = binding["approval_request_sha256"]
        if request is not None:
            answer = self._answers.get(request)
            if answer is None or answer["answer_state"] != "observed":
                refuse("authority-unobserved", "no observed USER answer for the bound approval request")
        record = dict(binding)
        record.update({
            "schema": AUTHORITY_SCHEMA,
            "native_profile": self._transport.profile(),
            "sealed_at": self._clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        return record

    # USER approval protocol ------------------------------------------------------------

    async def present_user(self, request):
        self._live()
        payload = canonical_bytes(request)
        request_sha256 = sha256_bytes(payload)
        answer = await self._transport.ask_user(payload)
        state = answer.get("answer_state") if isinstance(answer, dict) else None
        if state not in ANSWER_STATES:
            state = "unknown"
        if state == "observed":
            if request_sha256 in self._answers:
                refuse("answer-duplicate", "the request already has an observed answer")
            self._answers[request_sha256] = {
                "request_sha256": request_sha256,
                "answer_state": "observed",
                "answer": answer.get("answer"),
                "observation_ref": answer.get("observation_ref"),
                "session_ref": answer.get("session_ref"),
                "observed_at": answer.get("observed_at"),
            }
        return {
            "request_sha256": request_sha256,
            "answer_state": state,
            "observation_ref": answer.get("observation_ref") if isinstance(answer, dict) else None,
        }

    async def observed_answer(self, request_sha256):
        return None if self._closed else self._answers.get(request_sha256)

    async def current_session(self):
        self._live()
        return self._transport.session_ref()


# Native OMP transport (U5B.2) -------------------------------------------------------

NATIVE_PROFILE_SECTION = "compound-loop-native"
NATIVE_HARNESS_KEYS = {
    "omp": ("ompexecutable", "ompversion"),
    "claude": ("claudeexecutable", "claudeversion", "claudesha256"),
}
NATIVE_PROFILE_KEYS = frozenset(key for keys in NATIVE_HARNESS_KEYS.values() for key in keys)
STEP_SCHEMA = "native-session-step/v1"
WORKER_PROMPT = (
    "You are a fresh independent reviewer. Your review task is not in this message.\n"
    "1. Call your review assignment tool. While it returns state pending, call it again.\n"
    "2. When it returns the task, review exactly that event: read its replay manifest and the reviewed commit.\n"
    "3. Call your replay tool exactly once to run the manifest's replay.\n"
    "4. Return only the review body. Its first line is the review-body/v1 manifest.\n"
)


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_native_profile(repo, harness="omp"):
    """The closed operator-owned native profile for one harness, from local Git config only."""
    import subprocess
    result = subprocess.run(
        ("git", "config", "--local", "--null", "--get-regexp", "^" + NATIVE_PROFILE_SECTION + r"\."),
        cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    values = {}
    for item in result.stdout.split(b"\0"):
        if item:
            key, _, value = item.decode("utf-8").partition("\n")
            name = key[len(NATIVE_PROFILE_SECTION) + 1:]
            if name not in NATIVE_PROFILE_KEYS or name in values:
                refuse("native-profile-invalid", "unexpected or repeated key " + key)
            values[name] = value
    required = NATIVE_HARNESS_KEYS.get(harness)
    if required is None:
        refuse("native-runtime-unavailable", "no supported native profile for " + str(harness))
    if not set(required) <= set(values):
        refuse("native-runtime-unavailable", "no complete " + harness + " profile in " + NATIVE_PROFILE_SECTION)
    executable = values[harness + "executable"]
    pinned = values[harness + "version"]
    if not Path(executable).is_absolute():
        refuse("native-profile-invalid", harness + "executable must be absolute")
    profile = {"harness": harness, "executable": executable, "version": pinned}
    expected_version = pinned
    if harness == "claude":
        # Pin the exact file: a symlink could be repointed after the digest check.
        if os.path.realpath(executable) != executable or not Path(executable).is_file():
            refuse("native-profile-invalid", "claudeexecutable must be a regular file, not a link")
        try:
            digest = _file_sha256(executable)
        except OSError as exc:
            refuse("native-runtime-unavailable", executable + " cannot be read: " + str(exc))
        if digest != values["claudesha256"]:
            refuse("native-runtime-unavailable", executable + " does not match the pinned digest")
        profile["sha256"] = values["claudesha256"]
        expected_version = pinned + " (Claude Code)"
    try:
        version = subprocess.run((executable, "--version"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 check=False, timeout=30, env=_client_env()).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        refuse("native-runtime-unavailable", executable + " cannot report its version")
    if version != expected_version:
        refuse("native-runtime-unavailable", harness + " reports " + repr(version) + ", the profile pins " + pinned)
    return profile


def resolve_omp_bridge(main=None):
    """Resolve the live agent/tool bindings from the pinned runner-owned kernel state.

    These private names detect binding mistakes, not hostile same-process code
    (plan: trusted-orchestrator assumption). Nothing is taken from the caller.
    """
    main = main if main is not None else sys.modules.get("__main__")
    state = getattr(main, "_STATE", None)
    user_ns = getattr(state, "user_ns", None)
    if not isinstance(user_ns, dict) or user_ns.get("__omp_prelude_loaded__") is not True:
        refuse("native-runtime-unavailable", "no loaded OMP prelude in this kernel")
    gate = getattr(main, "_tool_binding_state", None)
    if not callable(gate) or gate(user_ns) != "intact":
        refuse("native-runtime-unavailable", "the runner reports the tool binding is not intact")
    anchor = getattr(main, "_TRUSTED_TOOL_BRIDGE", None)
    tool = user_ns.get("tool")
    if not isinstance(anchor, dict) or anchor.get("bridge") is not tool or getattr(tool, "__omp_tool_bridge__", None) is not True:
        refuse("native-runtime-unavailable", "the tool binding does not match the runner-owned anchor")
    agent = user_ns.get("agent")
    if not callable(agent) or not callable(getattr(tool, "ask", None)):
        refuse("native-runtime-unavailable", "agent or ask is unavailable")
    return {"agent": agent, "tool": tool}


ASK_LABELS = ("Approve", "Decline")


def _ask_selection(response):
    """Map one ask result to (answer_state, answer) using only details.selectedOptions."""
    details = response.get("details") if isinstance(response, dict) else None
    if not isinstance(details, dict):
        return "unknown", None
    if details.get("timedOut") is True:
        return "unavailable", None
    if (details.get("chatRedirect") or details.get("multi") is not False
            or details.get("options") != list(ASK_LABELS) or details.get("customInput")):
        return "unknown", None
    selected = details.get("selectedOptions")
    if selected == ["Approve"]:
        return "observed", "approve"
    if selected == ["Decline"]:
        return "declined", "decline"
    return "unknown", None


class OmpTransport(object):
    """Fresh OMP agent() workers with worker-scoped eval-defined tools."""

    def __init__(self, bridge, profile, session_ref):
        self._agent = bridge["agent"]
        self._tool = bridge["tool"]
        self._profile = "omp " + profile["version"] + " " + profile["executable"]
        self._session_ref = session_ref
        self._handles = {}
        self._tasks = {}
        self._cancelled = set()
        self._callbacks = {}
        self.session = None

    def _register(self, name, function, description):
        return self._tool(function, name=name, description=description)

    async def create_worker(self, binding):
        index = len(self._handles) + 1
        suffix = binding["task_sha256"][:12] + "_" + str(index)
        assignment_name = "review_assignment_" + suffix
        replay_name = "review_replay_" + suffix
        slot = {"handle": None}

        def assignment():
            handle = slot["handle"]
            if handle is None or handle in self._cancelled or handle not in self._tasks:
                return {"state": "pending", "assignment": None}
            return {"state": "assigned", "task": json.loads(self._tasks[handle].decode("utf-8"))}

        def replay(challenge=None):
            handle = slot["handle"]
            if handle is None or handle in self._cancelled or self.session is None:
                return {"state": "blocked", "diagnostic": "replay-not-granted"}
            try:
                return self.session.run_replay_now(handle, challenge or {})
            except ObserverRefused as exc:
                return {"state": "blocked", "diagnostic": exc.diagnostic}

        self._register(assignment_name, assignment, "Return your review assignment, or pending while it is not released.")
        self._register(replay_name, replay, "Run the bound replay once and return its candidate observation.")
        native = self._agent(WORKER_PROMPT, agent="task", tools=[assignment_name, replay_name])
        handle = "omp:" + str(native.id)
        slot["handle"] = handle
        self._handles[handle] = native
        return {"handle": handle, "native_session_ref": "omp-agent:" + str(native.id), "fresh_context": True,
                "producer_handles": ["omp-parent:" + self._session_ref]}

    async def submit_task(self, handle, payload):
        if handle in self._cancelled or handle in self._tasks:
            raise RuntimeError("the task cannot be released twice")
        self._tasks[handle] = payload

    async def poll_worker(self, handle):
        native = self._handles[handle]
        if not native.done():
            return None
        output = native.wait(timeout=0)
        text = output if isinstance(output, str) else json.dumps(output, sort_keys=True)
        return text.encode("utf-8")

    async def cancel(self, handle):
        self._cancelled.add(handle)
        native = self._handles.get(handle)
        if native is not None and not native.done():
            native.cancel()

    async def alive(self, handle):
        native = self._handles.get(handle)
        return native is not None and handle not in self._cancelled and (native.done() or native.status not in ("failed", "cancelled"))

    async def ask_user(self, payload):
        """Ask the USER through the native ask tool and read only its structured selection.

        Per omp://tools/ask.md the result carries `details.selectedOptions`. A
        timeout auto-selects an option, so `timedOut` is never an answer; custom
        input, notes, and chat redirects are never approval evidence.
        """
        request = json.loads(payload.decode("utf-8"))
        question = {
            "id": "semantic_review_" + sha256_bytes(payload)[:16],
            "question": "Approve review event " + str(request.get("event_id")) + " for manifest " + str(request.get("manifest_sha256")) + "?",
            "options": [{"label": label} for label in ASK_LABELS],
        }
        try:
            response = await self._tool.ask({"questions": [question]})
        except Exception:
            return {"answer_state": "unavailable", "observation_ref": question["id"]}
        state, answer = _ask_selection(response)
        result = {"answer_state": state, "observation_ref": question["id"]}
        if state in ("observed", "declined"):
            details = canonical_bytes(response["details"])
            result.update({
                "answer": answer,
                "observation_ref": question["id"] + ":" + sha256_bytes(details)[:16],
                "session_ref": self._session_ref,
                "observed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
        return result

    def session_ref(self):
        return self._session_ref

    def profile(self):
        return self._profile


# Native Claude transport (U5B.3) ------------------------------------------------------

CLIENT_ENV_KEYS = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "COLORTERM", "TMPDIR", "SHELL")
CLIENT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SESSION_SCRIPT = Path(__file__).resolve().parent / "native-evidence-session.py"
RELAY_LINE_LIMIT = 1 << 20
CLAUDE_REPLAY_TOOL = "mcp__replay__run_replay"
CLAUDE_WORKER_TOOLS = ("Read", "Grep", "Glob")
# ToolSearch is the client's loader for deferred MCP tool schemas (measured on 2.1.269).
CLAUDE_ALLOWED_TOOLS = frozenset(CLAUDE_WORKER_TOOLS + ("ToolSearch", CLAUDE_REPLAY_TOOL))
CLAUDE_WORKER_FLAGS = (
    "--print", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--restricted",
    "--strict-mcp-config", "--setting-sources", "", "--max-budget-usd", "1", "--permission-prompts", "none",
    "--no-chrome",
)
CLAUDE_UI_SETTINGS = '{"disableAllHooks": true}'
CLAUDE_APPROVAL_COMMAND = "/mcp__approval__approval"
CLAUDE_WORKER_PROMPT = (
    "You are a fresh independent reviewer. Your review task is the JSON at the end of this message.\n"
    "1. Review exactly that event: read its replay manifest and the reviewed commit with Read, Grep, and Glob.\n"
    "2. Call " + CLAUDE_REPLAY_TOOL + " exactly once to run the manifest's replay.\n"
    "3. Return only the review body. Its first line is the review-body/v1 manifest.\n\nTask:\n"
)
APPROVAL_SCHEMA = {"type": "object", "properties": {"approval": {"type": "string", "enum": ["approve", "reject"]}},
                   "required": ["approval"]}
WORKER_SECONDS = 900
ASK_SECONDS = 300


def _client_env():
    """A fixed environment: allowlisted identity and locale values, a fixed PATH, no updater."""
    env = {key: os.environ[key] for key in CLIENT_ENV_KEYS if key in os.environ}
    env.update(PATH=CLIENT_PATH, DISABLE_AUTOUPDATER="1", DISABLE_UPDATES="1")
    return env


def _write_json(path, value):
    Path(path).write_bytes(canonical_bytes(value))


class ClientAllowance(object):
    """The orchestrator's first-hand grant: each native client launch consumes one unit."""

    def __init__(self, count):
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            refuse("native-grant-missing", "no native client launch was granted")
        self.remaining = count

    def take(self, purpose):
        if self.remaining < 1:
            refuse("native-grant-exhausted", "no granted launch is left for " + purpose)
        self.remaining -= 1


def _peer_pid(connection):
    try:
        if sys.platform == "darwin":
            return connection.getsockopt(0, 0x002)  # SOL_LOCAL, LOCAL_PEERPID
        if hasattr(socket, "SO_PEERCRED"):
            import struct
            size = struct.calcsize("3i")
            return struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))[0]
    except OSError:
        return None
    return None


def _descends(pid, ancestor):
    for _ in range(32):
        if pid == ancestor:
            return True
        if pid is None or pid <= 1:
            return False
        result = subprocess.run(("ps", "-o", "ppid=", "-p", str(pid)), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=False, env={"PATH": CLIENT_PATH})
        try:
            pid = int(result.stdout.strip())
        except ValueError:
            return False
    return False


class _Relay(object):
    """Private Unix-socket relay for one client's MCP servers.

    The socket path only routes messages; it grants nothing. A connection is
    served only when its peer process descends from this relay's client.
    close() cuts every connection and joins its threads, so an in-flight replay
    finishes (with its own cleanup) before the caller goes on. The threads stay
    daemons so a missed close() can never hang interpreter exit.
    """

    def __init__(self, handler):
        self._directory = tempfile.mkdtemp(prefix="cl-relay-")
        self.path = os.path.join(self._directory, "s")
        self._handler = handler
        self._lock = threading.Lock()
        self.client_pid = None
        self.rejected = 0
        self._closed = False
        self._connections = []
        self._threads = []
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(self.path)
        self._server.listen(8)
        self._server.settimeout(0.2)
        self._acceptor = threading.Thread(target=self._accept, daemon=True)
        self._acceptor.start()

    def _accept(self):
        while not self._closed:
            try:
                connection, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if self._closed:
                connection.close()
                return
            connection.settimeout(None)
            thread = threading.Thread(target=self._serve, args=(connection,), daemon=True)
            self._connections.append(connection)
            self._threads.append(thread)
            thread.start()

    @staticmethod
    def _send(connection, value):
        connection.sendall(canonical_bytes(value))

    def _serve(self, connection):
        with connection:
            try:
                self._exchange(connection)
            except OSError:
                pass  # The peer went away; nothing it sent after this is observed.

    def _exchange(self, connection):
        peer = _peer_pid(connection)
        if self.client_pid is None or not _descends(peer, self.client_pid):
            self.rejected += 1
            self._send(connection, {"error": "relay-peer-ungranted"})
            return
        reader = connection.makefile("rb")
        while not self._closed:
            line = reader.readline(RELAY_LINE_LIMIT + 1)
            if not line or len(line) > RELAY_LINE_LIMIT:
                return
            try:
                message = json.loads(line)
            except ValueError:
                return
            with self._lock:
                reply = self._handler(message) if isinstance(message, dict) and not self._closed else {"error": "relay-closed"}
            self._send(connection, reply)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._server.close()
        self._acceptor.join()
        for connection in self._connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for thread in self._threads:
            thread.join()
        for remove, target in ((os.unlink, self.path), (os.rmdir, self._directory)):
            try:
                remove(target)
            except OSError:
                pass


def _server_entry(mode, relay_path, connection_root):
    entry = {"type": "stdio", "command": sys.executable, "env": {},
             "args": [str(SESSION_SCRIPT), "serve-mcp", "--mode", mode, "--socket", relay_path,
                      "--connection-root", str(connection_root)]}
    if mode == "approval":
        entry["alwaysLoad"] = True
    return entry


def _stop(process, group):
    if process is None or process.poll() is not None:
        return
    try:
        if group:
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        try:
            if group:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except OSError:
            pass
        process.wait()


def _visible_terminal():
    return os.isatty(0) and os.isatty(2)


def _tool_result_text(block):
    content = block.get("content") if isinstance(block, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(part, dict) and part.get("type") == "text" for part in content):
        return "".join(part.get("text", "") for part in content)
    return None


class _ClaudeWorker(object):
    def __init__(self, attempt, session_uuid):
        self.attempt = attempt
        self.uuid = session_uuid
        self.process = None
        self.relay = None
        self.calls = []
        self.submitted = False
        self.cancelled = False
        self.started_at = None
        self.streams = ()


class ClaudeTransport(object):
    """Fresh restricted Claude CLI workers and visible native USER forms (measured surfaces)."""

    def __init__(self, profile, repo, attempt_root, allowance, terminal=None,
                 worker_seconds=WORKER_SECONDS, ask_seconds=ASK_SECONDS):
        self._data = profile
        self._repo = Path(repo)
        self._root = Path(attempt_root)
        self._allowance = allowance
        self._terminal = terminal or _visible_terminal
        self._worker_seconds = worker_seconds
        self._ask_seconds = ask_seconds
        self._workers = {}
        self._session_ref = "claude-ui:" + self._root.name
        self.session = None

    def _fresh_dir(self, prefix):
        path = self._root / (prefix + "-" + uuid.uuid4().hex)
        path.mkdir(parents=True, exist_ok=False)
        return path

    # Worker ----------------------------------------------------------------------

    async def create_worker(self, binding):
        session_uuid = str(uuid.uuid4())
        handle = "claude:" + session_uuid
        self._workers[handle] = _ClaudeWorker(self._fresh_dir("worker"), session_uuid)
        return {"handle": handle, "native_session_ref": "claude-session:" + session_uuid,
                "fresh_context": True, "producer_handles": []}

    async def submit_task(self, handle, payload):
        worker = self._workers[handle]
        if worker.submitted or worker.cancelled:
            raise RuntimeError("the task cannot be released twice")
        worker.submitted = True
        self._allowance.take("a Claude worker")
        worker.relay = _Relay(lambda message: self._relay_replay(handle, message))
        config = worker.attempt / "mcp-config.json"
        _write_json(config, {"mcpServers": {"replay": _server_entry("replay", worker.relay.path, worker.attempt / "mcp")}})
        settings = {"disableAllHooks": True, "permissions": {"allow": list(CLAUDE_WORKER_TOOLS) + [CLAUDE_REPLAY_TOOL]}}
        # --mcp-config is variadic, so it follows the positional prompt (measured).
        argv = [self._data["executable"]] + list(CLAUDE_WORKER_FLAGS) + [
            "--tools", ",".join(CLAUDE_WORKER_TOOLS), "--session-id", worker.uuid,
            "--settings", json.dumps(settings, sort_keys=True),
            CLAUDE_WORKER_PROMPT + payload.decode("utf-8"), "--mcp-config", str(config)]
        env = _client_env()
        _write_json(worker.attempt / "launch.json", {"argv": argv, "cwd": str(self._repo), "env_keys": sorted(env)})
        stdout = open(str(worker.attempt / "stream.jsonl"), "wb")
        stderr = open(str(worker.attempt / "stderr.txt"), "wb")
        worker.streams = (stdout, stderr)
        try:
            worker.process = subprocess.Popen(argv, cwd=str(self._repo), env=env, stdin=subprocess.DEVNULL,
                                              stdout=stdout, stderr=stderr, start_new_session=True)
        except OSError as exc:
            worker.relay.close()
            refuse("native-worker-failed", "the Claude worker did not start: " + str(exc))
        worker.relay.client_pid = worker.process.pid
        worker.started_at = time.monotonic()

    def _relay_replay(self, handle, message):
        worker = self._workers.get(handle)
        if message.get("op") != "replay" or worker is None or worker.cancelled or self.session is None:
            return {"error": "replay-not-granted"}
        arguments = message.get("arguments")
        if not isinstance(arguments, dict) or set(arguments) - {"engine"} or arguments.get("engine", "podman") not in ("podman", "docker"):
            result = {"state": "blocked", "diagnostic": "replay-arguments-invalid"}
        else:
            try:
                result = self.session.run_replay_now(handle, {"engine": arguments.get("engine", "podman")})
            except ObserverRefused as exc:
                result = {"state": "blocked", "diagnostic": exc.diagnostic}
        text = canonical_bytes(result).decode("utf-8").rstrip("\n")
        worker.calls.append(text)
        return {"text": text}

    async def poll_worker(self, handle):
        worker = self._workers[handle]
        if worker.process is None:
            return None
        if worker.process.poll() is None:
            if time.monotonic() - worker.started_at > self._worker_seconds:
                await self.cancel(handle)
                refuse("native-worker-timeout", handle + " exceeded " + str(self._worker_seconds) + " s")
            return None
        worker.relay.close()
        for stream in worker.streams:
            stream.close()
        return self._verified_body(worker)

    def _verified_body(self, worker):
        """Return the final result only when the stream binds to this worker's observed calls."""
        events = []
        for line in (worker.attempt / "stream.jsonl").read_bytes().splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if not isinstance(event, dict):
                refuse("native-worker-failed", "the worker stream has an unparseable line")
            events.append(event)
        if worker.process.returncode != 0:
            refuse("native-worker-failed", "the worker exited " + str(worker.process.returncode))
        inits = [event for event in events if event.get("type") == "system" and event.get("subtype") == "init"]
        init = inits[0] if len(inits) == 1 else {}
        tools = init.get("tools")
        if (init.get("session_id") != worker.uuid or init.get("claude_code_version") != self._data["version"]
                or not isinstance(tools, list) or CLAUDE_REPLAY_TOOL not in tools or not set(tools) <= CLAUDE_ALLOWED_TOOLS
                or init.get("mcp_servers") != [{"name": "replay", "status": "connected"}]):
            refuse("native-controls-unavailable", "the worker did not start with the pinned restricted controls")
        if any(event.get("session_id", worker.uuid) != worker.uuid for event in events):
            refuse("native-output-uncorrelated", "the stream carries another session")
        uses, results = [], {}
        for event in events:
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("name") == CLAUDE_REPLAY_TOOL:
                    uses.append(block.get("id"))
                elif block.get("type") == "tool_result":
                    if block.get("tool_use_id") in results:
                        refuse("native-output-uncorrelated", "a tool result repeats")
                    results[block.get("tool_use_id")] = block
        if len(uses) != len(worker.calls) or len(set(uses)) != len(uses):
            refuse("native-output-uncorrelated", "replay tool uses differ from observed replay calls")
        for use_id, text in zip(uses, worker.calls):
            if _tool_result_text(results.get(use_id)) != text:
                refuse("native-output-uncorrelated", "a replay tool result differs from the observed return")
        final = events[-1] if events else {}
        if (final.get("type") != "result" or final.get("subtype") != "success" or final.get("is_error") is not False
                or final.get("session_id") != worker.uuid or not isinstance(final.get("result"), str)):
            refuse("native-worker-failed", "the worker returned no successful result")
        body = final["result"].encode("utf-8")
        _write_json(worker.attempt / "observation.json", {
            "session_id": worker.uuid, "replay_tool_use_ids": uses,
            "replay_returns_sha256": [sha256_bytes(text.encode("utf-8")) for text in worker.calls],
            "body_sha256": sha256_bytes(body)})
        return body

    async def cancel(self, handle):
        worker = self._workers.get(handle)
        if worker is None:
            return
        worker.cancelled = True
        _stop(worker.process, group=True)
        if worker.relay is not None:
            worker.relay.close()
        for stream in worker.streams:
            stream.close()

    async def alive(self, handle):
        worker = self._workers.get(handle)
        if worker is None or worker.cancelled:
            return False
        return worker.process is None or worker.process.poll() in (None, 0)

    # USER ------------------------------------------------------------------------

    async def ask_user(self, payload):
        """Present one native form in a visible client; never answer it for the USER."""
        if not self._terminal():
            return {"answer_state": "unavailable", "observation_ref": None}
        self._allowance.take("a Claude USER form")
        attempt = self._fresh_dir("user")
        request = json.loads(payload.decode("utf-8"))
        form = {"mode": "form", "requestedSchema": APPROVAL_SCHEMA, "message": (
            "Semantic review approval. Approve only this exact request.\n"
            "Event: " + str(request.get("event_id")) + "\nRequest SHA-256: " + sha256_bytes(payload) +
            "\nChallenge: " + uuid.uuid4().hex + "\nRequest: " + payload.decode("utf-8").strip())}
        answers = []

        def handler(message):
            if message.get("op") == "form":
                return {"form": form}
            if message.get("op") == "answer":
                answers.append({"connection": message.get("connection"), "response": message.get("response")})
                return {"ok": True}
            return {"error": "unsupported"}

        relay = _Relay(handler)
        config = attempt / "mcp-config.json"
        _write_json(config, {"mcpServers": {"approval": _server_entry("approval", relay.path, attempt / "mcp")}})
        argv = [self._data["executable"], "--restricted", "--tools", "", "--strict-mcp-config", "--mcp-config", str(config),
                "--setting-sources", "", "--settings", CLAUDE_UI_SETTINGS, "--permission-mode", "manual",
                "--no-chrome", "--prompt-suggestions", "false", "--max-budget-usd", "1"]
        env = _client_env()
        _write_json(attempt / "launch.json", {"argv": argv, "cwd": str(self._repo), "env_keys": sorted(env)})
        sys.stderr.write("\nType " + CLAUDE_APPROVAL_COMMAND + " in the Claude client, then answer its form.\n")
        sys.stderr.flush()
        saved = None
        process = None
        try:
            if os.isatty(0):
                import termios
                saved = termios.tcgetattr(0)
            try:
                process = subprocess.Popen(argv, cwd=str(self._repo), env=env, stdout=sys.stderr.fileno())
            except OSError:
                return {"answer_state": "unavailable", "observation_ref": attempt.name}
            relay.client_pid = process.pid
            deadline = time.monotonic() + self._ask_seconds
            while process.poll() is None and not answers and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            if answers:
                await asyncio.sleep(1.0)  # A duplicate connection's answer makes the result ambiguous.
        finally:
            _stop(process, group=False)
            relay.close()
            if saved is not None:
                import termios
                termios.tcsetattr(0, termios.TCSADRAIN, saved)
        _write_json(attempt / "responses.json", answers)
        return self._answer(answers, attempt)

    def _answer(self, answers, attempt):
        if not answers:
            return {"answer_state": "unavailable", "observation_ref": attempt.name}
        response = answers[0]["response"]
        reference = attempt.name + ":" + sha256_bytes(canonical_bytes(answers))[:16]
        result = response.get("result") if isinstance(response, dict) and "error" not in response else None
        state, answer = "unknown", None
        if len(answers) == 1 and isinstance(result, dict) and set(result) <= {"action", "content"}:
            action, content = result.get("action"), result.get("content")
            if action == "accept" and content == {"approval": "approve"}:
                state, answer = "observed", "approve"
            elif (action == "accept" and content == {"approval": "reject"}) or (action == "decline" and not content):
                state, answer = "declined", "decline"
        out = {"answer_state": state, "observation_ref": reference}
        if state in ("observed", "declined"):
            out.update(answer=answer, session_ref=self._session_ref,
                       observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        return out

    def session_ref(self):
        return self._session_ref

    def profile(self):
        return "claude " + self._data["version"] + " " + self._data["executable"] + " sha256:" + self._data["sha256"]



# Resumable OMP step (U5B.2; U5B.5 extends it with approval and custody) ---------------

STEP_DEADLINE_SECONDS = 3600
_OMP_SESSIONS = {}


def _events_module():
    import importlib.util
    path = Path(__file__).resolve().parent / "review-event-integrity.py"
    module = sys.modules.get("review_event_integrity")
    if module is None:
        spec = importlib.util.spec_from_file_location("review_event_integrity", str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules["review_event_integrity"] = module
    return module


def _replay_runner(repo, progress_path, manifest_path):
    """The bound runner for one event; U5A's evidence_runner runs the real engines."""
    import evidence_runner
    return lambda challenge: evidence_runner.run_replay(repo, progress_path, manifest_path, challenge.get("engine", "podman"))


def _step(event_id, state, entry, decision, clock):
    deadline = entry["deadline"].strftime("%Y-%m-%dT%H:%M:%SZ") if entry else None
    return {"schema": STEP_SCHEMA, "event_id": event_id, "state": state,
            "native_session_ref": entry["session_ref"] if entry else None, "deadline_at": deadline, "decision": decision}


async def _finish(key, entry, decision):
    if entry is not None:
        await entry["session"].close()
        _OMP_SESSIONS.pop(key, None)
    return decision


async def _complete_body(events, repo, progress_path, event_id, session, body):
    """Hand the worker's observed bytes to the event completion operation."""
    root, _, _ = events._load(repo, progress_path)
    source_key = ".tmp/review-bodies/" + events.event_slug(event_id) + ".md"
    source = repo / root / source_key
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(body)
    return await events.invoke(
        ["complete", "--repo", str(repo), "--progress-path", progress_path, "--event", event_id, "--body-source", source_key],
        observer=session,
    )


async def step_omp_event(repo, progress_path, event_id, cancel_reason=None, _clock=None):
    """Advance one OMP event by one non-blocking step inside native Eval.

    Pending never advances a gate. The observer lives in this module between
    steps; after kernel loss nothing reconstructs it and a fresh event is needed.
    """
    clock = _clock or (lambda: datetime.now(timezone.utc))
    repo = Path(repo).resolve(strict=True)
    key = (str(repo), progress_path, event_id)
    entry = _OMP_SESSIONS.get(key)
    events = _events_module()
    if entry is None:
        if cancel_reason is not None:
            return _step(event_id, "finished", None, {"state": "blocked", "diagnostic": "cancelled", "detail": cancel_reason}, clock)
        try:
            bridge = resolve_omp_bridge()
            profile = load_native_profile(repo)
        except ObserverRefused as exc:
            return _step(event_id, "finished", None, {"state": "blocked", "diagnostic": exc.diagnostic, "detail": str(exc)}, clock)
        root, _, rows = events._load(repo, progress_path)
        event = events._event(rows, event_id)
        session_ref = "omp:" + profile["version"]
        transport = OmpTransport(bridge, profile, session_ref)
        session = ObserverSession(transport, _replay_runner(repo, progress_path, event.get("manifest_path")), clock)
        transport.session = session
        code, envelope = await events.invoke(["dispatch", "--repo", str(repo), "--progress-path", progress_path, "--event", event_id], observer=session)
        if code:
            await session.close()
            return _step(event_id, "finished", None, {"state": "blocked", "diagnostic": envelope["diagnostic"], "detail": envelope["detail"]}, clock)
        handle = list(session._workers)[-1]
        entry = {"session": session, "handle": handle, "session_ref": envelope["result"]["native_session_ref"],
                 "deadline": clock() + timedelta(seconds=STEP_DEADLINE_SECONDS)}
        _OMP_SESSIONS[key] = entry
        _, _, rows = events._load(repo, progress_path)
        await session.start_worker(handle, events.review_task(events._event(rows, event_id)))
        return _step(event_id, "pending", entry, None, clock)
    if cancel_reason is not None or clock() >= entry["deadline"]:
        reason = cancel_reason if cancel_reason is not None else "watchdog-expired"
        decision = {"state": "blocked", "diagnostic": "cancelled" if cancel_reason is not None else "native-step-expired", "detail": reason}
        return _step(event_id, "finished", entry, await _finish(key, entry, decision), clock)
    returned = await entry["session"].wait_worker(entry["handle"])
    if returned is None:
        return _step(event_id, "pending", entry, None, clock)
    code, envelope = await _complete_body(events, repo, progress_path, event_id, entry["session"], returned["body"])
    if code:
        decision = {"state": "blocked", "diagnostic": envelope["diagnostic"], "detail": envelope["detail"]}
        return _step(event_id, "finished", entry, await _finish(key, entry, decision), clock)
    entry["completed"] = envelope["result"]
    return _step(event_id, "finished", entry, {"state": "completed", "outcome": envelope["result"]["outcome"]}, clock)
