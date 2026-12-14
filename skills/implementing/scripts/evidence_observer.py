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
    ask_user(request_bytes, review_bytes) -> {"answer_state", "answer", "observation_ref", "session_ref", "observed_at"}
                                             shows the worker's review verbatim, then the request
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
import re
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

HOST_PATH = re.compile(r"(?<![A-Za-z0-9._-])/(?:[^/\s,:=]+/)*[^/\s,:=]*")


def _strip_host_path(value):
    if value.startswith("/"):
        name = os.path.basename(value.rstrip("/"))
        return "<host-path>/" + name if name else "<host-path>"

    def replace(match):
        name = os.path.basename(match.group(0).rstrip("/"))
        return "<host-path>/" + name if name else "<host-path>"

    return HOST_PATH.sub(replace, value)


def _sanitize_stage_value(value):
    if isinstance(value, dict):
        return {
            key: [_strip_host_path(item) if isinstance(item, str) else item for item in item_value]
            if key == "argv" and isinstance(item_value, list)
            else _sanitize_stage_value(item_value)
            for key, item_value in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_stage_value(item) for item in value]
    return value


def sanitize_stage_records(observations):
    """Copy stage observations and remove host paths from every argv value."""
    if not isinstance(observations, dict):
        raise ValueError("stage observations must be a mapping")
    return _sanitize_stage_value(observations)


REQUEST_BINDING_FIELDS = (
    "event_id", "reviewed_head", "manifest_path", "manifest_sha256",
    "source_inventory_sha256", "requirements", "human_requirements", "gate_id", "nonce",
)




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
        try:
            stages = sanitize_stage_records(result.get("observations"))
            stage_digest = sha256_bytes(canonical_bytes(stages))
        except (TypeError, ValueError):
            worker.run = {"state": "invalid"}
            refuse("run-observation-invalid", "the runner returned invalid stage records")
        provenance = result.get("provenance") if isinstance(result.get("provenance"), dict) else {}
        observed_at = self._clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        observed = dict(result, observations=stages)
        worker.run = {
            "state": result["state"],
            "engine_invocation": provenance.get("executable") or "",
            "stage_results_sha256": stage_digest,
            "observations": stages,
            "diagnostic": result.get("diagnostic"),
            "provenance": provenance,
            "verifier": {"native_profile": self._transport.profile(), "engine": provenance},
            "observed_at": observed_at,
            "result": observed,
        }
        return observed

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
        if run is None or run.get("state") not in ("observed", "blocked"):
            return None
        if not isinstance(run.get("stage_results_sha256"), str) or not run.get("observations"):
            return None
        return {
            "engine_invocation": run["engine_invocation"],
            "state": run["state"],
            "stage_results_sha256": run["stage_results_sha256"],
            "observations": run["observations"],
            "diagnostic": run["diagnostic"],
            "provenance": run["provenance"],
            "verifier": run["verifier"],
            "observed_at": run["observed_at"],
        }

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
            if answer is None or answer["answer_state"] != "observed" or answer["answer"] != "approve":
                refuse("authority-unobserved", "no observed USER approval for the bound request")
            if answer["review_sha256"] != binding["returned_body_sha256"]:
                refuse("authority-unobserved", "the USER approved a different review than the one sealed")
            if (answer.get("approval_receipt_sha256") is None
                    or binding["approval_receipt_sha256"] != answer["approval_receipt_sha256"]):
                refuse("authority-unobserved", "the bound receipt differs from the observed reservation")
            if (answer.get("approval_sha256") is None
                    or binding["approval_sha256"] != answer["approval_sha256"]):
                refuse("authority-unobserved", "the bound approval differs from the observed consumption")
        elif binding["approval_receipt_sha256"] is not None or binding["approval_sha256"] is not None:
            refuse("authority-unobserved", "approval digests have no observed request")
        record = dict(binding)
        record.update({
            "schema": AUTHORITY_SCHEMA,
            "native_profile": self._transport.profile(),
            "sealed_at": self._clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        return record

    # USER approval protocol ------------------------------------------------------------

    def _presented_review(self, request):
        """The one live worker body for the request's event; the USER must see what they approve."""
        bodies = [worker.body for worker in self._workers.values()
                  if not worker.revoked and worker.body is not None
                  and worker.binding["event_id"] == request.get("event_id")]
        if len(bodies) != 1:
            refuse("approval-review-unobserved", "no single returned review exists for the approval request")
        return bodies[0]

    async def present_user(self, request):
        self._live()
        payload = canonical_bytes(request)
        request_sha256 = sha256_bytes(payload)
        review = self._presented_review(request)
        answer = await self._transport.ask_user(payload, review)
        state = answer.get("answer_state") if isinstance(answer, dict) else None
        if state not in ANSWER_STATES:
            state = "unknown"
        if state == "observed":
            if request_sha256 in self._answers:
                refuse("answer-duplicate", "the request already has an observed answer")
            self._answers[request_sha256] = {
                "request_sha256": request_sha256,
                "request_bindings": {key: request.get(key) for key in REQUEST_BINDING_FIELDS},
                "approval_receipt_sha256": None,
                "approval_sha256": None,
                "answer_state": "observed",
                "answer": answer.get("answer"),
                "observation_ref": answer.get("observation_ref"),
                "session_ref": answer.get("session_ref"),
                "observed_at": answer.get("observed_at"),
                "review_sha256": sha256_bytes(review),
            }
        return {
            "request_sha256": request_sha256,
            "answer_state": state,
            "observation_ref": answer.get("observation_ref") if isinstance(answer, dict) else None,
        }

    async def observed_answer(self, request_sha256):
        return None if self._closed else self._answers.get(request_sha256)

    async def record_approval_reservation(self, request_sha256, receipt_sha256, receipt):
        self._live()
        answer = self._answers.get(request_sha256)
        if answer is None or answer["answer"] != "approve":
            refuse("authority-unobserved", "the reservation has no observed approve answer")
        expected = {
            "event_id": answer["request_bindings"]["event_id"],
            "request_sha256": request_sha256,
            "nonce": answer["request_bindings"]["nonce"],
            "answer": "approve",
            "observation_ref": answer["observation_ref"],
            "session_ref": answer["session_ref"],
            "observed_at": answer["observed_at"],
        }
        if (not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in expected.items())
                or not isinstance(receipt_sha256, str)
                or sha256_bytes(canonical_bytes(receipt)) != receipt_sha256):
            refuse("authority-unobserved", "the reserved receipt differs from the observed answer")
        prior = answer.get("approval_receipt_sha256")
        if prior is not None and prior != receipt_sha256:
            refuse("authority-unobserved", "the request was reserved with another receipt")
        answer["approval_receipt_sha256"] = receipt_sha256

    async def record_approval_consumption(self, request_sha256, approval_sha256, approval):
        self._live()
        answer = self._answers.get(request_sha256)
        if (answer is None or answer["answer"] != "approve"
                or answer.get("approval_receipt_sha256") is None):
            refuse("authority-unobserved", "the approval has no observed reservation")
        expected = {key: answer["request_bindings"][key] for key in (
            "event_id", "gate_id", "manifest_sha256", "source_inventory_sha256",
            "requirements", "human_requirements",
        )}
        expected.update({
            "request_sha256": request_sha256,
            "receipt_sha256": answer["approval_receipt_sha256"],
            "answer": "approve",
            "observation_ref": answer["observation_ref"],
            "session_ref": answer["session_ref"],
        })
        if (not isinstance(approval, dict) or any(approval.get(key) != value for key, value in expected.items())
                or not isinstance(approval_sha256, str)
                or sha256_bytes(canonical_bytes(approval)) != approval_sha256):
            refuse("authority-unobserved", "the consumed approval differs from the observed reservation")
        prior = answer.get("approval_sha256")
        if prior is not None and prior != approval_sha256:
            refuse("authority-unobserved", "the request was consumed with another approval")
        answer["approval_sha256"] = approval_sha256

    async def current_session(self):
        self._live()
        return self._transport.session_ref()


# Native OMP transport (U5B.2) -------------------------------------------------------

NATIVE_PROFILE_SECTION = "compound-loop-native"
NATIVE_HARNESS_KEYS = {
    "omp": ("ompexecutable", "ompversion"),
    "claude": ("claudeexecutable", "claudeversion", "claudesha256", "formdirectory"),
    "codex": ("codexexecutable", "codexversion", "codexsha256", "formdirectory"),
}
# Harnesses pinned by exact file digest, with the `--version` line each prints.
PINNED_VERSION_LINES = {"claude": "{} (Claude Code)", "codex": "codex-cli {}"}
NATIVE_PROFILE_KEYS = frozenset(key for keys in NATIVE_HARNESS_KEYS.values() for key in keys)
STEP_SCHEMA = "native-session-step/v1"
# The exact body shape review-event-integrity accepts (review-body/v1). The first live
# worker wrote prose and a code fence before the manifest, so the shape is stated exactly.
BODY_FORMAT = (
    "Your final reply is the review body. Its first line must be exactly one compact JSON object with exactly the keys "
    "finding_inventory, outcome, and schema, in that order (keys sorted, no spaces), for example "
    '{"finding_inventory":[],"outcome":"clean","schema":"review-body/v1"}. '
    "outcome is clean, actionable, or blocked. Each finding_inventory row is "
    '{"fingerprint":"<short stable id>","severity":"P0|P1|P2|P3","source":"review-body"}, keys in that sorted order. '
    "Use only ASCII letters, digits, and hyphens in a fingerprint, and never escape a slash. "
    "Write nothing before that line: no prose, no heading, no code fence. Put your review notes on the following lines. "
    "If the event requires a human reviewer, the controller collects that USER approval separately after your review; "
    "review the event on its merits and do not block for the missing human approval.\n"
)
WORKER_RESULT_SCHEMA = {"type": "object", "properties": {"body": {"type": "string"}},
                        "required": ["body"], "additionalProperties": False}
WORKER_PROMPT = (
    "You are a fresh independent reviewer. Your review task is not in this message.\n"
    "1. Call your review assignment tool. While it returns state pending, call it again.\n"
    "2. When it returns the task, review exactly that event: read its manifest_file and the reviewed commit in its repository.\n"
    "3. Call your replay tool exactly once to run the manifest's replay.\n"
    "4. " + BODY_FORMAT
    + "5. Return that whole review body, first line included, as the body field of your result.\n"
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
    if harness in PINNED_VERSION_LINES:
        # Pin the exact file: a symlink could be repointed after the digest check.
        if os.path.realpath(executable) != executable or not Path(executable).is_file():
            refuse("native-profile-invalid", harness + "executable must be a regular file, not a link")
        try:
            digest = _file_sha256(executable)
        except OSError as exc:
            refuse("native-runtime-unavailable", executable + " cannot be read: " + str(exc))
        if digest != values[harness + "sha256"]:
            refuse("native-runtime-unavailable", executable + " does not match the pinned digest")
        profile["sha256"] = digest
        expected_version = PINNED_VERSION_LINES[harness].format(pinned)
    try:
        version = subprocess.run((executable, "--version"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 check=False, timeout=30, env=_client_env()).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        refuse("native-runtime-unavailable", executable + " cannot report its version")
    if version != expected_version:
        refuse("native-runtime-unavailable", harness + " reports " + repr(version) + ", the profile pins " + pinned)
    if "formdirectory" in required:
        profile["form_directory"] = form_directory(values["formdirectory"])
    return profile


def form_directory(value):
    """The operator's empty folder where visible form clients start (they need no repository).

    Measured live: a client started in a fresh repository shows a folder-trust screen
    (Codex 0.157.0 ignores the untrusted-project override there), and a trusted
    repository would let producer-writable client config load. One empty folder,
    trusted once, avoids both. Codex treats the nearest .git ancestor as the project, so
    no Git worktree (the repository included) may contain the folder.
    """
    path = Path(value)
    if not path.is_absolute() or os.path.realpath(value) != value or not path.is_dir():
        refuse("native-profile-invalid", "formdirectory must be an absolute directory, not a link")
    if any((parent / ".git").exists() for parent in [path] + list(path.parents)):
        refuse("native-profile-invalid", "formdirectory must not be inside a Git worktree")
    if any(path.iterdir()):
        refuse("native-profile-invalid", "formdirectory must be empty")
    return value


def resolve_omp_bridge(version, main=None):
    """Resolve the live agent/tool bindings for the pinned omp `version`.

    The pin, never the runner, selects the check. 18.x compares `tool` with the
    runner-owned anchor. 19.x has no anchor: its prelude is an ordinary cell and
    `__omp_tools__` sits in the user namespace, so the registry probe catches a
    mis-bound `tool` but cannot detect a deliberate shadow. Both detect binding
    mistakes, not hostile same-process code (plan: trusted-orchestrator
    assumption). Any other major version is refused. Nothing else is taken from
    the caller.
    """
    main = main if main is not None else sys.modules.get("__main__")
    state = getattr(main, "_STATE", None)
    user_ns = getattr(state, "user_ns", None)
    if not isinstance(user_ns, dict) or user_ns.get("__omp_prelude_loaded__") is not True:
        refuse("native-runtime-unavailable", "no loaded OMP prelude in this kernel")
    tool = user_ns.get("tool")
    # The pinned profile version selects the check; the runner never selects its own.
    major = re.fullmatch(r"omp/(\d+)\.\d+\.\d+", str(version))
    major = int(major.group(1)) if major else None
    if major == 18:
        # omp 18.x runner: it anchors the bridge and reports the binding state itself.
        gate = getattr(main, "_tool_binding_state", None)
        if not callable(gate) or gate(user_ns) != "intact":
            refuse("native-runtime-unavailable", "the runner reports the tool binding is not intact")
        anchor = getattr(main, "_TRUSTED_TOOL_BRIDGE", None)
        if not isinstance(anchor, dict) or anchor.get("bridge") is not tool or getattr(tool, "__omp_tool_bridge__", None) is not True:
            refuse("native-runtime-unavailable", "the tool binding does not match the runner-owned anchor")
    elif major == 19:
        # omp 19.x runner (measured on 19.6.0): no anchor or gate, and the prelude lives in the
        # user namespace. The runner dispatches worker tool calls from __omp_tools__, so a `tool`
        # whose registrations miss that registry is mis-bound. Code in the same namespace can
        # still fake this, which the trusted-orchestrator assumption already excludes.
        _probe_tool_registry(user_ns, tool)
    else:
        refuse("native-runtime-unavailable", "no bridge check is measured for pinned " + str(version))
    agent = user_ns.get("agent")
    if not callable(agent) or not callable(getattr(tool, "ask", None)):
        refuse("native-runtime-unavailable", "agent or ask is unavailable")
    return {"agent": agent, "tool": tool}


def _probe_tool_registry(user_ns, tool):
    """Register one throwaway tool through `tool`; it must land in, then leave, `__omp_tools__`."""
    name = "compound_loop_bridge_probe_" + uuid.uuid4().hex[:12]

    def probe():
        """Bridge resolution probe; removed before resolution returns."""
        return None

    registry = user_ns.get("__omp_tools__")
    if not isinstance(registry, dict):
        # Refuse before registering, so a refused probe never creates or enters a registry.
        refuse("native-runtime-unavailable", "the prelude has no runner-dispatched tool registry")
    try:
        tool(probe, name=name, description="bridge resolution probe")
        landed = getattr(registry.get(name), "fn", None) is probe
        tool.undefine(name)
        left = name in registry
    except Exception as exc:
        registry.pop(name, None)
        refuse("native-runtime-unavailable", "the tool proxy cannot register through the runner registry: " + type(exc).__name__)
    if not landed or left:
        registry.pop(name, None)
        refuse("native-runtime-unavailable", "the tool proxy does not write the runner-dispatched registry")


ASK_LABELS = ("Approve", "Decline")


def approval_text(payload, review):
    """What every native approval surface shows: the reviewer's result first, then the request."""
    request = json.loads(payload.decode("utf-8"))
    return ("Semantic review approval for event " + str(request.get("event_id")) + ".\n"
            "Read the reviewer's result below. Approve only if you accept it for this exact request.\n\n"
            "Review SHA-256: " + sha256_bytes(review) + "\n"
            "--- review (verbatim) ---\n" + review.decode("utf-8", "replace").rstrip("\n") + "\n"
            "--- end of review ---\n\n"
            "Request SHA-256: " + sha256_bytes(payload) + "\n"
            "Request: " + payload.decode("utf-8").strip())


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
        self._returned = set()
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
        # Without a schema the task agent picks its own wrapper key (measured live: "body" once,
        # "review_body" once); strict mode pins the one field poll_worker unwraps.
        native = self._agent(WORKER_PROMPT, agent="task", tools=[assignment_name, replay_name],
                             schema=WORKER_RESULT_SCHEMA, schema_mode="strict")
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
        try:
            if not native.done():
                return None
            output = native.wait(timeout=0)
        except Exception as exc:
            # A delivered agent result expires shortly after delivery (measured live on
            # 18.3.0). Its bytes are then unobservable; a descriptive ref cannot replace them.
            refuse("native-worker-unavailable", "the native handle no longer yields its result: " + str(exc))
        # A task agent returns {"body": "<text>"} (measured live on 18.3.0); take that exact
        # single field. Any other shape is kept whole, so it cannot pass as a review body.
        if isinstance(output, dict) and set(output) == {"body"} and isinstance(output["body"], str):
            output = output["body"]
        text = output if isinstance(output, str) else json.dumps(output, sort_keys=True)
        self._returned.add(handle)
        return text.encode("utf-8")

    async def cancel(self, handle):
        self._cancelled.add(handle)
        native = self._handles.get(handle)
        try:
            if native is not None and not native.done():
                native.cancel()
        except Exception:
            pass  # An expired handle has already finished; its callback is revoked above.

    async def alive(self, handle):
        native = self._handles.get(handle)
        if native is None or handle in self._cancelled:
            return False
        if handle in self._returned:
            # The result was read, so the worker finished; its handle may expire during a
            # long USER form (measured live), which is not a lost worker.
            return True
        try:
            return native.done() or native.status not in ("failed", "cancelled")
        except Exception:
            return False

    async def ask_user(self, payload, review):
        """Ask the USER through the native ask tool and read only its structured selection.

        Per omp://tools/ask.md the result carries `details.selectedOptions`. A
        timeout auto-selects an option, so `timedOut` is never an answer; custom
        input, notes, and chat redirects are never approval evidence.
        """
        question = {
            "id": "semantic_review_" + sha256_bytes(payload)[:16],
            "question": approval_text(payload, review),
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
# A fresh reviewer loads no memory files or auto-memory; a repository CLAUDE.md is producer-writable.
CLAUDE_WORKER_ENV = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                     "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
CLAUDE_APPROVAL_COMMAND = "/mcp__approval__approval"
CLAUDE_WORKER_PROMPT = (
    "You are a fresh independent reviewer. Your review task is the JSON at the end of this message.\n"
    "1. Review exactly that event: read its manifest_file and the reviewed commit in its repository with Read, Grep, and Glob.\n"
    "2. Call " + CLAUDE_REPLAY_TOOL + " exactly once to run the manifest's replay.\n"
    "3. " + BODY_FORMAT + "\nTask:\n"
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


def _only_replay_server(servers):
    """Exactly one connected MCP server named replay; descriptive keys such as source may vary."""
    return (isinstance(servers, list) and len(servers) == 1 and isinstance(servers[0], dict)
            and servers[0].get("name") == "replay" and servers[0].get("status") == "connected")


def _tool_result_text(block):
    content = block.get("content") if isinstance(block, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(part, dict) and part.get("type") == "text" for part in content):
        return "".join(part.get("text", "") for part in content)
    return None


class _NativeCliTransport(object):
    """Shared parts of the Claude and Codex transports: attempt custody and visible USER forms.

    Subclasses set HARNESS and UI_INSTRUCTION and build `_ui_argv(attempt, relay)`.
    """

    HARNESS = None
    UI_INSTRUCTION = None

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
        self._session_ref = self.HARNESS + "-ui:" + self._root.name
        self.session = None

    def _fresh_dir(self, prefix):
        path = self._root / (prefix + "-" + uuid.uuid4().hex)
        path.mkdir(parents=True, exist_ok=False)
        return path

    async def ask_user(self, payload, review):
        """Present one native form in a visible client; never answer it for the USER."""
        if not self._terminal():
            return {"answer_state": "unavailable", "observation_ref": None}
        # Recheck at launch: the folder may have gained files since the profile loaded.
        cwd = form_directory(self._data["form_directory"])
        self._allowance.take("a " + self.HARNESS + " USER form")
        attempt = self._fresh_dir("user")
        form = {"mode": "form", "requestedSchema": APPROVAL_SCHEMA,
                "message": approval_text(payload, review) + "\nChallenge: " + uuid.uuid4().hex}
        answers = []

        def handler(message):
            if message.get("op") == "form":
                return {"form": form}
            if message.get("op") == "answer":
                answers.append({"connection": message.get("connection"), "response": message.get("response")})
                return {"ok": True}
            return {"error": "unsupported"}

        relay = _Relay(handler)
        saved = None
        process = None
        try:
            argv = self._ui_argv(attempt, relay)
            env = _client_env()
            _write_json(attempt / "launch.json", {"argv": argv, "cwd": cwd, "env_keys": sorted(env)})
            sys.stderr.write("\n" + self.UI_INSTRUCTION + "\n")
            sys.stderr.flush()
            if os.isatty(0):
                import termios
                saved = termios.tcgetattr(0)
            try:
                process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=sys.stderr.fileno())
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
        return self.HARNESS + " " + self._data["version"] + " " + self._data["executable"] + " sha256:" + self._data["sha256"]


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


class ClaudeTransport(_NativeCliTransport):
    """Fresh restricted Claude CLI workers and visible native USER forms (measured surfaces)."""

    HARNESS = "claude"
    # A fresh folder opens on Claude's workspace-trust screen, and no MCP server starts
    # until the USER answers it (found live). The form client has no tools.
    UI_INSTRUCTION = ("If Claude asks whether you trust this folder, accept it: it is the empty form folder, and this "
                      "form client has no tools. Then type " + CLAUDE_APPROVAL_COMMAND + " in the Claude client and answer its form.")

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
        env.update(CLAUDE_WORKER_ENV)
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
                or not _only_replay_server(init.get("mcp_servers"))):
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

    def _ui_argv(self, attempt, relay):
        config = attempt / "mcp-config.json"
        _write_json(config, {"mcpServers": {"approval": _server_entry("approval", relay.path, attempt / "mcp")}})
        return [self._data["executable"], "--restricted", "--tools", "", "--strict-mcp-config", "--mcp-config", str(config),
                "--setting-sources", "", "--settings", CLAUDE_UI_SETTINGS, "--permission-mode", "manual",
                "--no-chrome", "--prompt-suggestions", "false", "--max-budget-usd", "1"]


# Native Codex transport (U5B.4) -------------------------------------------------------

CODEX_DISABLED_FEATURES = ("hooks", "plugins", "memories", "multi_agent", "browser_use", "computer_use",
                           "view_image", "image_generation", "skill_search", "apps", "js_repl")
CODEX_FIXED_CONFIG = ("project_doc_max_bytes=0", 'web_search="disabled"', "skills.include_instructions=false")
# The visible form client runs no commands at all (measured UI profile).
CODEX_UI_DISABLED_FEATURES = ("shell_tool", "unified_exec")
CODEX_SERVER_NAME = re.compile(r"[A-Za-z0-9_-]+")
CODEX_READ_ONLY = {"type": "readOnly", "networkAccess": False}
CODEX_REPLAY_TOOL = {
    "type": "function", "name": "run_replay",
    "description": "Run this review event's bound replay once on a real engine. Never fabricate its result.",
    "inputSchema": {"type": "object", "properties": {"engine": {"type": "string", "enum": ["podman", "docker"]}},
                    "additionalProperties": False},
}
CODEX_BASE_INSTRUCTIONS = (
    "You are a fresh independent code reviewer. Read files only with read-only shell commands. "
    "Call run_replay exactly once. " + BODY_FORMAT
)
CODEX_DEVELOPER_INSTRUCTIONS = "No file changes, network access, external services, or tools other than read-only shell and run_replay."
CODEX_UI_INSTRUCTIONS = ("Native review approval. Invoke only the approval server's request_approval tool. "
                         "Do not run commands, read files, or supply a USER answer.")


def _codex_overrides(executable, repo, keep=(), features=CODEX_DISABLED_FEATURES):
    """Launch overrides that disable `features` and every configured MCP server not in `keep`.

    The server list is read with the same feature overrides: plugin-provided
    servers vanish with plugins off, and an override naming one would create a
    table without a transport, which Codex rejects at startup (measured on 0.156.1).
    """
    feature_overrides = []
    for feature in features:
        feature_overrides += ["-c", "features." + feature + "=false"]
    try:
        listed = subprocess.run([executable, "mcp", "list", "--json"] + feature_overrides, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False, timeout=30, env=_client_env())
        servers = json.loads(listed.stdout.decode("utf-8"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        refuse("native-controls-unavailable", "codex cannot list its configured MCP servers")
    if listed.returncode != 0 or not isinstance(servers, list):
        refuse("native-controls-unavailable", "codex cannot list its configured MCP servers")
    overrides = list(feature_overrides)
    for server in servers:
        name = server.get("name") if isinstance(server, dict) else None
        if not isinstance(name, str) or not CODEX_SERVER_NAME.fullmatch(name):
            refuse("native-controls-unavailable", "an MCP server name cannot be disabled by override: " + repr(name))
        if name not in keep:
            overrides += ["-c", "mcp_servers." + name + ".enabled=false"]
    for setting in CODEX_FIXED_CONFIG:
        overrides += ["-c", setting]
    # The repository is producer-writable: never load its project .codex layer. This does
    # not keep a TUI off the folder-trust screen: live on 0.157.0 an untrusted folder still
    # showed it, so visible form clients start in the operator's empty form folder instead.
    overrides += ["-c", "projects." + json.dumps(os.path.realpath(str(repo))) + '.trust_level="untrusted"']
    return overrides


class _AppServer(object):
    """One `codex app-server` stdio JSON-RPC connection with an owned reader thread.

    Server requests are answered on the reader thread by `handler(method, params)`,
    which returns ("result", value) or ("error", message). Every line is kept.
    """

    def __init__(self, argv, cwd, env, attempt, handler):
        self._handler = handler
        self._condition = threading.Condition()
        self._results = {}
        self.notifications = []
        self._next = 0
        self._closed = False
        self._raw = open(str(attempt / "app-server.jsonl"), "wb")
        self._stderr = open(str(attempt / "stderr.txt"), "wb")
        try:
            self.process = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=self._stderr, start_new_session=True)
        except OSError as exc:
            self._raw.close()
            self._stderr.close()
            refuse("native-worker-failed", "codex app-server did not start: " + str(exc))
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _log(self, direction, message):
        with self._condition:
            if not self._raw.closed:
                self._raw.write(canonical_bytes({"direction": direction, "message": message}))

    def _write(self, message):
        self._log("out", message)
        try:
            self.process.stdin.write((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass

    def _read(self):
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                message = {"unparseable": line.decode("utf-8", "replace")}
            self._log("in", message)
            if not isinstance(message, dict):
                continue
            method = message.get("method")
            if method is not None and "id" in message:
                kind, value = self._handler(method, message.get("params") or {})
                reply = {"jsonrpc": "2.0", "id": message["id"]}
                reply.update({"result": value} if kind == "result" else {"error": {"code": -32601, "message": value}})
                self._write(reply)
            elif method is not None:
                with self._condition:
                    self.notifications.append((method, message.get("params") or {}))
                    self._condition.notify_all()
            elif "id" in message:
                with self._condition:
                    self._results[message["id"]] = message
                    self._condition.notify_all()
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def send(self, method, params):
        """Send one request and return its id without waiting."""
        with self._condition:
            self._next += 1
            request_id = self._next
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return request_id

    def response(self, request_id):
        with self._condition:
            return self._results.get(request_id)

    def request(self, method, params, seconds):
        request_id = self.send(method, params)
        deadline = time.monotonic() + seconds
        with self._condition:
            while request_id not in self._results and not self._closed and time.monotonic() < deadline:
                self._condition.wait(0.1)
            message = self._results.get(request_id)
        if message is None or "result" not in message or not isinstance(message["result"], dict):
            refuse("native-worker-failed", "codex app-server gave no " + method + " result")
        return message["result"]

    def notify(self, method):
        self._write({"jsonrpc": "2.0", "method": method})

    def close(self):
        _stop(self.process, group=True)
        self._reader.join()
        with self._condition:
            self._raw.close()
        self._stderr.close()
        for stream in (self.process.stdin, self.process.stdout):
            stream.close()


class _CodexWorker(object):
    def __init__(self, attempt, server):
        self.attempt = attempt
        self.server = server
        self.thread_id = None
        self.turn_request = None
        self.calls = []
        self.unexpected = []
        self.submitted = False
        self.cancelled = False
        self.finished = False
        self.started_at = None

    def turn_id(self):
        reply = self.server.response(self.turn_request) if self.turn_request is not None else None
        turn = ((reply or {}).get("result") or {}).get("turn") or {}
        return turn.get("id")


class CodexTransport(_NativeCliTransport):
    """Fresh ephemeral Codex app-server threads with one dynamic replay tool, and visible USER forms."""

    HARNESS = "codex"
    UI_INSTRUCTION = ("If Codex asks whether to trust this folder, choose Trust and continue: it is the empty form folder. "
                      "Then ask Codex to call the approval server's request_approval tool once, and answer its form.")

    async def create_worker(self, binding):
        """Start a fresh ephemeral thread; the task is released later by submit_task."""
        overrides = _codex_overrides(self._data["executable"], self._repo)
        self._allowance.take("a Codex worker")
        attempt = self._fresh_dir("worker")
        box = {}
        argv = [self._data["executable"], "app-server", "--listen", "stdio://"] + overrides
        _write_json(attempt / "launch.json", {"argv": argv, "cwd": str(self._repo), "env_keys": sorted(_client_env())})
        server = _AppServer(argv, self._repo, _client_env(), attempt, lambda method, params: self._serve(box, method, params))
        worker = _CodexWorker(attempt, server)
        box["worker"] = worker
        try:
            initialized = server.request("initialize", {"clientInfo": {"name": "compound-loop-evidence", "version": "1"},
                                                        "capabilities": {"experimentalApi": True}}, 30)
            server.notify("initialized")
            read = server.request("config/read", {"includeLayers": True, "cwd": str(self._repo)}, 30)
            config = read.get("config") or {}
            active_project = [layer for layer in read.get("layers") or []
                              if isinstance(layer, dict) and (layer.get("name") or {}).get("type") == "project"
                              and not layer.get("disabledReason")]
            _write_json(attempt / "effective-config.json", {
                "features": {name: (config.get("features") or {}).get(name) for name in CODEX_DISABLED_FEATURES},
                "mcp_servers": {name: (entry or {}).get("enabled") for name, entry in (config.get("mcp_servers") or {}).items()},
                "web_search": config.get("web_search"), "project_doc_max_bytes": config.get("project_doc_max_bytes"),
                "skills": config.get("skills"), "active_project_layers": len(active_project)})
            servers = config.get("mcp_servers") or {}
            if (any((config.get("features") or {}).get(name) is not False for name in CODEX_DISABLED_FEATURES)
                    or (config.get("skills") or {}).get("include_instructions") is not False
                    or any(not isinstance(entry, dict) or entry.get("enabled") is not False for entry in servers.values())
                    or config.get("web_search") != "disabled" or config.get("project_doc_max_bytes") != 0
                    or active_project or not isinstance(read.get("layers"), list)):
                refuse("native-controls-unavailable", "the effective Codex configuration keeps extra tools or context")
            started = server.request("thread/start", {
                "cwd": str(self._repo), "sandbox": "read-only", "approvalPolicy": "never", "ephemeral": True,
                "baseInstructions": CODEX_BASE_INSTRUCTIONS, "developerInstructions": CODEX_DEVELOPER_INSTRUCTIONS,
                "dynamicTools": [CODEX_REPLAY_TOOL]}, 60)
            thread = started.get("thread") or {}
            # Only the operator's own global instruction file may shape the reviewer; a
            # repository AGENTS.md is producer-writable context and blocks.
            home = initialized.get("codexHome")
            sources = started.get("instructionSources")
            allowed = {os.path.join(home, "AGENTS.md")} if isinstance(home, str) else set()
            _write_json(attempt / "instruction-sources.json", {"codex_home": home, "instruction_sources": sources})
            if not isinstance(sources, list) or not set(sources) <= allowed:
                refuse("native-controls-unavailable", "the Codex thread loaded instructions beyond the operator's global file")
            if (not isinstance(thread.get("id"), str) or thread.get("ephemeral") is not True
                    or thread.get("cliVersion") != self._data["version"] or started.get("approvalPolicy") != "never"
                    or started.get("sandbox") != CODEX_READ_ONLY or started.get("cwd") != str(self._repo)):
                refuse("native-controls-unavailable", "the Codex thread did not start ephemeral, read-only, and unattended")
        except BaseException:
            server.close()
            raise
        worker.thread_id = thread["id"]
        handle = "codex:" + worker.thread_id
        self._workers[handle] = worker
        return {"handle": handle, "native_session_ref": "codex-thread:" + worker.thread_id,
                "fresh_context": True, "producer_handles": []}

    def _serve(self, box, method, params):
        """Answer one app-server request on its reader thread; never synthesize USER input."""
        worker = box.get("worker")
        if method == "item/tool/call":
            return self._tool_call(worker, params)
        if method == "currentTime/read":
            return "result", {"currentTimeAt": int(time.time())}
        if worker is not None:
            worker.unexpected.append(method)
        return "error", "not handled by the review controller"

    def _tool_call(self, worker, params):
        if (worker is None or worker.cancelled or self.session is None or worker.thread_id is None
                or params.get("threadId") != worker.thread_id or params.get("turnId") != worker.turn_id()
                or params.get("tool") != CODEX_REPLAY_TOOL["name"] or not isinstance(params.get("callId"), str)
                or params["callId"] in [call for call, _ in worker.calls]):
            return "error", "replay-not-granted"
        arguments = params.get("arguments")
        if not isinstance(arguments, dict) or set(arguments) - {"engine"} or arguments.get("engine", "podman") not in ("podman", "docker"):
            result = {"state": "blocked", "diagnostic": "replay-arguments-invalid"}
        else:
            try:
                result = self.session.run_replay_now("codex:" + worker.thread_id, {"engine": arguments.get("engine", "podman")})
            except ObserverRefused as exc:
                result = {"state": "blocked", "diagnostic": exc.diagnostic}
        text = canonical_bytes(result).decode("utf-8").rstrip("\n")
        worker.calls.append((params["callId"], text))
        return "result", {"contentItems": [{"type": "inputText", "text": text}], "success": result.get("state") == "observed"}

    async def submit_task(self, handle, payload):
        worker = self._workers[handle]
        if worker.submitted or worker.cancelled:
            raise RuntimeError("the task cannot be released twice")
        worker.submitted = True
        worker.turn_request = worker.server.send("turn/start", {
            "threadId": worker.thread_id, "input": [{"type": "text", "text": payload.decode("utf-8")}]})
        worker.started_at = time.monotonic()

    async def poll_worker(self, handle):
        worker = self._workers[handle]
        if worker.started_at is None:
            return None
        turn_id = worker.turn_id()
        reply = worker.server.response(worker.turn_request)
        if reply is not None and not turn_id:
            worker.finished = True
            worker.server.close()
            refuse("native-worker-failed", "codex rejected turn/start: " + json.dumps(reply.get("error"), sort_keys=True))
        completed = [params for method, params in list(worker.server.notifications)
                     if method == "turn/completed" and ((params.get("turn") or {}).get("id")) == turn_id and turn_id]
        if not completed:
            if worker.server.process.poll() is not None:
                worker.finished = True
                worker.server.close()
                refuse("native-worker-failed", "codex app-server exited before the turn completed")
            if time.monotonic() - worker.started_at > self._worker_seconds:
                await self.cancel(handle)
                refuse("native-worker-timeout", handle + " exceeded " + str(self._worker_seconds) + " s")
            return None
        worker.finished = True
        worker.server.close()
        return self._verified_body(worker, turn_id, completed[0])

    def _verified_body(self, worker, turn_id, completed):
        if (completed.get("turn") or {}).get("status") != "completed":
            refuse("native-worker-failed", "the Codex turn did not complete")
        tool_items, messages = [], []
        for method, params in worker.server.notifications:
            if params.get("threadId") not in (None, worker.thread_id):
                refuse("native-output-uncorrelated", "the stream carries another thread")
            if method != "item/completed" or params.get("turnId") != turn_id:
                continue
            item = params.get("item") or {}
            if item.get("type") == "dynamicToolCall":
                tool_items.append(item)
            elif item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                messages.append(item["text"])
        if len(tool_items) != len(worker.calls):
            refuse("native-output-uncorrelated", "dynamic tool items differ from observed replay calls")
        for item, (call_id, text) in zip(tool_items, worker.calls):
            if (item.get("id") != call_id or item.get("tool") != CODEX_REPLAY_TOOL["name"]
                    or item.get("contentItems") != [{"type": "inputText", "text": text}]):
                refuse("native-output-uncorrelated", "a dynamic tool item differs from the observed return")
        if not messages:
            refuse("native-worker-failed", "the Codex turn returned no agent message")
        body = messages[-1].encode("utf-8")
        _write_json(worker.attempt / "observation.json", {
            "thread_id": worker.thread_id, "turn_id": turn_id, "replay_call_ids": [call for call, _ in worker.calls],
            "replay_returns_sha256": [sha256_bytes(text.encode("utf-8")) for _, text in worker.calls],
            "unexpected_requests": worker.unexpected, "body_sha256": sha256_bytes(body)})
        return body

    async def cancel(self, handle):
        worker = self._workers.get(handle)
        if worker is None or worker.cancelled:
            return
        worker.cancelled = True
        if not worker.finished:
            worker.finished = True
            worker.server.close()

    async def alive(self, handle):
        worker = self._workers.get(handle)
        if worker is None or worker.cancelled:
            return False
        return worker.finished or worker.server.process.poll() is None

    def _ui_argv(self, attempt, relay):
        entry = _server_entry("approval", relay.path, attempt / "mcp")
        features = CODEX_DISABLED_FEATURES + CODEX_UI_DISABLED_FEATURES
        return ([self._data["executable"]] + _codex_overrides(self._data["executable"], self._repo, keep=("approval",), features=features) + [
            "-c", 'approvals_reviewer="user"',
            "-c", "mcp_servers.approval.enabled=true",
            "-c", "mcp_servers.approval.command=" + json.dumps(entry["command"]),
            "-c", "mcp_servers.approval.args=" + json.dumps(entry["args"]),
            "-c", "developer_instructions=" + json.dumps(CODEX_UI_INSTRUCTIONS),
            "--sandbox", "read-only", "--ask-for-approval", "on-request", "--no-alt-screen"])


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
    """The bound runner for one event; U5A's evidence_runner runs the real engines.

    Event rows store the manifest relative to the ledger scope; the runner takes
    it relative to the repository (found in the first live run).
    """
    import evidence_runner
    from pathlib import PurePosixPath
    root = PurePosixPath(str(progress_path)).parent.as_posix()
    manifest = str(manifest_path)
    if not manifest.startswith(root + "/"):
        manifest = root + "/" + manifest
    return lambda challenge: evidence_runner.run_replay(repo, progress_path, manifest, challenge.get("engine", "podman"))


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


def _blocked_by(envelope):
    return {"state": "blocked", "diagnostic": envelope["diagnostic"], "detail": envelope["detail"]}


def _blocked_exc(exc):
    return {"state": "blocked", "diagnostic": getattr(exc, "diagnostic", None) or str(exc).partition(": ")[0],
            "detail": str(exc)}


def _custody_profile(repo):
    """Invalid or temporary custody destinations block before any client or replay."""
    import evidence_store
    return evidence_store.load_profile(repo)


def required_class(events, repo, progress_path, event_id):
    root, _, rows = events._load(repo, progress_path)
    event = events._event(rows, event_id)
    return events._manifest_checked(repo, progress_path, root, event)["required_reviewer_class"]


async def finish_event(events, repo, progress_path, event_id, session, body):
    """Approve (when required), complete, keep custody, and gate one observed body.

    Order: issue/present/reserve/consume approval -> complete -> archive -> anchor
    (live observer) -> export -> fresh restore -> set-gate for a clean final or
    standalone event, otherwise custody verification. Returns the decision.
    """
    import evidence_store
    base = ["--repo", str(repo), "--progress-path", progress_path, "--event", event_id]
    try:
        root, _, rows = events._load(repo, progress_path)
        event = events._event(rows, event_id)
        if required_class(events, repo, progress_path, event_id) == "human":
            code, envelope = await events.invoke(["issue-approval"] + base + ["--manifest", event["manifest_path"]])
            if code:
                return _blocked_by(envelope)
            code, envelope = await events.invoke(["present-approval"] + base, observer=session)
            if code:
                return _blocked_by(envelope)
            answer_state = envelope["result"]["answer_state"]
            if answer_state != "observed":
                return {"state": "blocked", "diagnostic": "approval-" + answer_state,
                        "detail": "the USER answer was " + answer_state + "; no approval exists"}
            for operation in ("reserve-answer", "consume-answer"):
                code, envelope = await events.invoke([operation] + base, observer=session)
                if code:
                    return _blocked_by(envelope)
        code, envelope = await _complete_body(events, repo, progress_path, event_id, session, body)
        if code:
            return _blocked_by(envelope)
        outcome = envelope["result"]["outcome"]
        _, _, rows = events._load(repo, progress_path)
        event = events._event(rows, event_id)
        generation = evidence_store.archive_generation(repo, progress_path, event["manifest_path"])["generation_sha256"]
        await evidence_store.anchor_generation(repo, progress_path, generation, session)
        evidence_store.export_generation(repo, generation)
        restored = "verification/native-" + uuid.uuid4().hex
        (repo / root / "verification").mkdir(parents=True, exist_ok=True)
        evidence_store.restore_generation(repo, generation, repo / root / restored)
        decision = {"state": "completed", "outcome": outcome, "generation_sha256": generation, "restored": restored}
        if event.get("kind") in ("final", "standalone") and outcome == "clean":
            code, envelope = await events.invoke(["set-gate"] + base + ["--restored", restored])
            if code:
                return _blocked_by(envelope)
            decision.update(state="accepted", gate={"event_id": event_id, "head": envelope["result"]["head"]})
        else:
            evidence_store.verify_custody(repo, event, repo / root / restored)
        return decision
    except (ArtifactBlocked, events.Blocked) as exc:
        return _blocked_exc(exc)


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
            profile = load_native_profile(repo)
            bridge = resolve_omp_bridge(profile["version"])
            _custody_profile(repo)
        except ArtifactBlocked as exc:
            return _step(event_id, "finished", None, _blocked_exc(exc), clock)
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
        await session.start_worker(handle, events.review_task(events._event(rows, event_id), repo, root))
        return _step(event_id, "pending", entry, None, clock)
    if cancel_reason is not None or clock() >= entry["deadline"]:
        reason = cancel_reason if cancel_reason is not None else "watchdog-expired"
        decision = {"state": "blocked", "diagnostic": "cancelled" if cancel_reason is not None else "native-step-expired", "detail": reason}
        return _step(event_id, "finished", entry, await _finish(key, entry, decision), clock)
    try:
        returned = await entry["session"].wait_worker(entry["handle"])
    except ArtifactBlocked as exc:
        return _step(event_id, "finished", entry, await _finish(key, entry, _blocked_exc(exc)), clock)
    if returned is None:
        return _step(event_id, "pending", entry, None, clock)
    try:
        decision = await finish_event(events, repo, progress_path, event_id, entry["session"], returned["body"])
    except BaseException:
        await _finish(key, entry, None)  # Never leave a live worker behind an escaped error.
        raise
    return _step(event_id, "finished", entry, await _finish(key, entry, decision), clock)
