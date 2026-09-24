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

import hashlib
import json
import sys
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
NATIVE_PROFILE_KEYS = frozenset(("ompexecutable", "ompversion"))
STEP_SCHEMA = "native-session-step/v1"
WORKER_PROMPT = (
    "You are a fresh independent reviewer. Your review task is not in this message.\n"
    "1. Call your review assignment tool. While it returns state pending, call it again.\n"
    "2. When it returns the task, review exactly that event: read its replay manifest and the reviewed commit.\n"
    "3. Call your replay tool exactly once to run the manifest's replay.\n"
    "4. Return only the review body. Its first line is the review-body/v1 manifest.\n"
)


def load_native_profile(repo):
    """The closed operator-owned native profile from local Git config only."""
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
    if set(values) != NATIVE_PROFILE_KEYS:
        refuse("native-runtime-unavailable", "no complete " + NATIVE_PROFILE_SECTION + " profile in local Git config")
    executable = values["ompexecutable"]
    if not Path(executable).is_absolute():
        refuse("native-profile-invalid", "ompexecutable must be absolute")
    try:
        version = subprocess.run((executable, "--version"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 check=False, timeout=30).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        refuse("native-runtime-unavailable", executable + " cannot report its version")
    if version != values["ompversion"]:
        refuse("native-runtime-unavailable", "omp reports " + repr(version) + ", the profile pins " + values["ompversion"])
    return {"executable": executable, "version": version}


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
    root, _, _ = events._load(repo, progress_path)
    source_key = ".tmp/review-bodies/" + events.event_slug(event_id) + ".md"
    source = repo / root / source_key
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(returned["body"])
    code, envelope = await events.invoke(
        ["complete", "--repo", str(repo), "--progress-path", progress_path, "--event", event_id, "--body-source", source_key],
        observer=entry["session"],
    )
    if code:
        decision = {"state": "blocked", "diagnostic": envelope["diagnostic"], "detail": envelope["detail"]}
        return _step(event_id, "finished", entry, await _finish(key, entry, decision), clock)
    entry["completed"] = envelope["result"]
    return _step(event_id, "finished", entry, {"state": "completed", "outcome": envelope["result"]["outcome"]}, clock)
