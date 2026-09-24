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
from datetime import datetime, timezone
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
