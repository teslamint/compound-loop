#!/usr/bin/env python3
"""U5B.1 common observer session, driven through the real U2 event operations.

`ProtocolTransport` is a labeled protocol fixture: it stands in for a native
worker and USER channel so the session's ordering rules can be tested. It is
never a real native observation; U5B.2-5 prove the live transports.
"""

from __future__ import annotations

import asyncio
import sys
import hashlib
import json
import os
import select
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

observer_module = ef.load("evidence_observer", "evidence_observer.py")
session_module = ef.load("native_evidence_session", "native-evidence-session.py")
ObserverSession = observer_module.ObserverSession
Refused = observer_module.ObserverRefused

def _accept_relay_connection(listener, process, timeout=5.0):
    """Wait for a child relay without letting a dead server strand the test."""
    deadline = time.monotonic() + timeout
    listener.settimeout(min(0.1, timeout))
    while True:
        if process.poll() is not None:
            process.communicate(timeout=1)
            raise RuntimeError("MCP relay exited before connecting")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MCP relay did not connect before the deadline")
        try:
            return listener.accept()
        except socket.timeout:
            pass


def _read_relay_line(stream, process, timeout=5.0):
    """Read one framed line while checking child liveness and a fixed deadline."""
    deadline = time.monotonic() + timeout
    payload = bytearray()
    descriptor = stream.fileno()
    while True:
        if process.poll() is not None:
            raise RuntimeError("MCP relay exited before returning a response")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MCP relay response timed out")
        ready, _, _ = select.select([descriptor], [], [], min(0.1, remaining))
        if not ready:
            continue
        try:
            chunk = os.read(descriptor, 4096)
        except BlockingIOError:
            continue
        if not chunk:
            raise RuntimeError("MCP relay closed before returning a response")
        payload.extend(chunk)
        newline = payload.find(b"\n")
        if newline >= 0:
            return bytes(payload[:newline + 1])


def _stop_process(process):
    if process.poll() is None:
        process.terminate()
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=5)



def stage(exit_code=0, argv=()):
    return {"argv": list(argv), "exit": exit_code, "duration_ms": 1,
            "stdout_sha256": "1" * 64, "stderr_sha256": "2" * 64,
            "truncated": False, "timed_out": False}


STAGES = {
    "setup": stage(),
    "execution": stage(),
    "predicate": stage(argv=("/private/tmp/run/replay", "test", "/Users/owner/project/src")),  # portability-ok: synthetic path
    "cleanup": stage(),
}


def run(coroutine):
    return asyncio.run(coroutine)


class ProtocolTransport(object):
    """Protocol fixture for the transport interface. Not a real native channel."""

    def __init__(self):
        self.created = []
        self.submitted = []
        self.cancelled = []
        self.bodies = {}
        self.answers = []
        self.asked = []
        self.fail_submit = False

    async def create_worker(self, binding):
        handle = "native-" + str(len(self.created) + 1)
        self.created.append((handle, binding))
        return {"handle": handle, "native_session_ref": "native-session-" + handle, "fresh_context": True,
                "producer_handles": ["producer-main"]}

    async def submit_task(self, handle, payload):
        if self.fail_submit:
            raise ConnectionError("delivery uncertain")
        self.submitted.append((handle, payload))

    async def poll_worker(self, handle):
        return self.bodies.get(handle)

    async def cancel(self, handle):
        self.cancelled.append(handle)

    async def ask_user(self, payload, review):
        self.asked.append((payload, review))
        return self.answers.pop(0) if self.answers else {"answer_state": "unavailable"}

    async def alive(self, handle):
        return handle not in self.cancelled

    def session_ref(self):
        return "user-session-1"

    def profile(self):
        return "protocol-fixture-profile"


def observed_run(challenge):
    return {"state": "observed", "generation": "g", "observations": STAGES,
            "provenance": {"executable": "/usr/bin/fixture-engine"}, "exit": 0, "stdout_ref": "0" * 64, "stderr_ref": "0" * 64}


def task_for(fx, event_id):
    return ef.events.review_task(fx.event(event_id), fx.repo, ef.SCOPE)


class SessionCase(unittest.TestCase):
    human = False

    def setUp(self):
        self.custody = cf.CustodyFixture(human=self.human)
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.transport = ProtocolTransport()
        self.runs = []

        def runner(challenge):
            self.runs.append(challenge)
            return observed_run(challenge)

        self.session = ObserverSession(self.transport, runner)
        self.event_id = self.fx.bound_event()

    def dispatch(self):
        code, envelope = self.fx.dispatch(self.event_id, self.session)
        self.assertEqual(code, 0, envelope)
        return self.transport.created[-1][0]

    def started(self):
        handle = self.dispatch()
        run(self.session.start_worker(handle, task_for(self.fx, self.event_id)))
        return handle

    def returned(self, handle, outcome="clean"):
        body = ef.review_body(outcome, [])
        run(self.session.run_replay(handle, {"event_id": self.event_id}))
        self.transport.bodies[handle] = body
        self.assertEqual(run(self.session.wait_worker(handle))["body"], body)
        source = self.fx.write(ef.SCOPE + "/.tmp/body.md", body.decode("utf-8"))
        return source.relative_to(self.fx.repo / ef.SCOPE).as_posix()

    def complete(self, handle, outcome="clean"):
        return self.fx.run("complete", "--event", self.event_id, "--body-source", self.returned(handle, outcome),
                           observer=self.session)

    def refused(self, diagnostic, coroutine):
        with self.assertRaises(Refused) as caught:
            run(coroutine)
        self.assertEqual(caught.exception.diagnostic, diagnostic)
    def sealed_binding(self, handle):
        worker = self.session._workers[handle]
        return {
            "event_id": self.event_id, "reviewed_head": worker.binding["reviewed_head"],
            "manifest_sha256": worker.binding["manifest_sha256"], "source_inventory_sha256": worker.binding["source_inventory_sha256"],
            "required_reviewer_class": "independent-agent", "worker_handle": handle, "native_session_ref": worker.session_ref,
            "dispatch_receipt_sha256": "0" * 64, "returned_body_sha256": ef.sha256(worker.body),
            "stage_results_sha256": worker.run["stage_results_sha256"], "approval_request_sha256": None,
            "approval_receipt_sha256": None, "approval_sha256": None,
        }


class ProcessSafetyTests(SessionCase):
    def test_mcp_request_id_cannot_escape_its_connection_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            connection_root = root / "connections"
            connection_root.mkdir()
            socket_path = root / "relay.sock"
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(socket_path))
            listener.listen(1)
            process = None
            peer = None
            try:
                process = subprocess.Popen(
                    [sys.executable, str(Path(session_module.__file__)), "serve-mcp", "--mode", "replay",
                     "--socket", str(socket_path), "--connection-root", str(connection_root)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                peer, _ = _accept_relay_connection(listener, process)
                peer.settimeout(5)
                directory = next(connection_root.iterdir())
                (directory / "tool-call-").mkdir()
                victim = connection_root / "escape.json"
                victim.write_text("keep\n", encoding="utf-8")
                process.stdin.write((json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25", "capabilities": {}},
                }) + "\n").encode("utf-8"))
                process.stdin.flush()
                self.assertIn(b'"result"', _read_relay_line(process.stdout, process))
                process.stdin.write((json.dumps({
                    "jsonrpc": "2.0", "id": "/../../escape", "method": "tools/call",
                    "params": {"name": "run_replay", "arguments": {}},
                }) + "\n").encode("utf-8"))
                process.stdin.flush()
                relayed = json.loads(_read_relay_line(peer, process))
                self.assertEqual(relayed["op"], "replay")
                peer.sendall(b'{"text":"observed"}\n')
                self.assertIn(b'"observed"', _read_relay_line(process.stdout, process))
                self.assertEqual(victim.read_text(encoding="utf-8"), "keep\n")
                recordings = list(directory.glob("tool-call-*.json"))
                self.assertEqual(len(recordings), 1)
                record = json.loads(recordings[0].read_text(encoding="utf-8"))
                self.assertEqual(record["request"]["id"], "/../../escape")
            finally:
                if process is not None:
                    _stop_process(process)
                if peer is not None:
                    peer.close()
                listener.close()

    def test_mcp_listener_fails_fast_when_child_exits_before_connecting(self):
        with tempfile.TemporaryDirectory() as temporary:
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(Path(temporary) / "relay.sock"))
            listener.listen(1)
            process = subprocess.Popen(
                [sys.executable, "-c", "pass"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            started = time.monotonic()
            try:
                with self.assertRaisesRegex(RuntimeError, "exited before connecting"):
                    _accept_relay_connection(listener, process, timeout=3.0)
                self.assertLess(time.monotonic() - started, 2.0)
                self.assertIsNotNone(process.poll())
            finally:
                _stop_process(process)
                listener.close()
            self.assertEqual(listener.fileno(), -1)

    def test_sigterm_closes_the_native_worker(self):
        client = self.custody.custody / "signal-client"
        client.mkdir()
        executable = client / "fake-claude"
        pid_path = client / "worker.pid"
        stopped_path = client / "worker-stopped"
        version = "9.9.0"
        executable.write_text(
            "#!" + sys.executable + "\n"
            "import pathlib, signal, sys, time\n"
            "if sys.argv[1:] == ['--version']:\n"
            "    print(" + repr(version + " (Claude Code)") + ")\n"
            "    raise SystemExit(0)\n"
            "pathlib.Path(" + repr(str(pid_path)) + ").write_text(str(__import__('os').getpid()))\n"
            "def stop(signum, frame):\n"
            "    pathlib.Path(" + repr(str(stopped_path)) + ").write_text('stopped')\n"
            "    raise SystemExit(0)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "while True:\n"
            "    time.sleep(0.05)\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
        form = self.custody.custody / "form"
        form.mkdir()
        for key, value in (
            ("claudeexecutable", str(executable)),
            ("claudeversion", version),
            ("claudesha256", hashlib.sha256(executable.read_bytes()).hexdigest()),
            ("formdirectory", str(form)),
        ):
            ef.git(self.fx.repo, "config", "--local", "compound-loop-native." + key, value)
        event_id = self.fx.bound_event()
        process = subprocess.Popen(
            [sys.executable, str(Path(session_module.__file__)), "--repo", str(self.fx.repo),
             "--progress-path", ef.PROGRESS, "--event", event_id, "--harness", "claude",
             "--client-allowance", "1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.monotonic() + 10
        while not pid_path.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not pid_path.exists():
            process.terminate()
            stdout, stderr = process.communicate(timeout=10)
            self.fail("native worker was not launched: " + stdout + stderr)
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 1, stdout + stderr)
        self.assertTrue(stopped_path.exists(), stdout + stderr)


class OrderingTests(SessionCase):
    def test_dispatch_arms_only_after_the_published_receipt_binds(self):
        handle = self.dispatch()
        self.assertEqual(self.transport.submitted, [])
        self.assertTrue(self.session._workers[handle].armed)
        self.assertIsNotNone(self.session._workers[handle].receipt_sha256)

    def test_a_receipt_for_another_worker_does_not_arm(self):
        handle = self.dispatch()
        worker = self.session._workers[handle]
        worker.armed = False
        receipt = dict(worker.binding, worker_handle="native-99", native_session_ref=worker.session_ref)
        self.refused("receipt-unbound", self.session.activate_replay(handle, receipt))
        self.assertFalse(worker.armed)

    def test_start_before_binding_is_refused(self):
        observation = run(self.session.dispatch(self.transport_binding()))
        self.refused("worker-not-armed", self.session.start_worker(observation["worker_handle"], {}))
        self.assertEqual(self.transport.submitted, [])

    def transport_binding(self):
        return {"event_id": "x", "reviewed_head": "h", "manifest_path": "m", "manifest_sha256": "s",
                "source_inventory_sha256": "i", "task_sha256": "t"}

    def test_the_task_is_submitted_exactly_once(self):
        handle = self.started()
        self.assertEqual(len(self.transport.submitted), 1)
        self.refused("worker-already-started", self.session.start_worker(handle, task_for(self.fx, self.event_id)))
        self.assertEqual(len(self.transport.submitted), 1)

    def test_a_different_task_is_refused(self):
        handle = self.dispatch()
        task = dict(task_for(self.fx, self.event_id), subject="other")
        self.refused("task-mismatch", self.session.start_worker(handle, task))
        self.assertEqual(self.transport.submitted, [])

    def test_uncertain_delivery_revokes_the_worker(self):
        handle = self.dispatch()
        self.transport.fail_submit = True
        with self.assertRaises(ConnectionError):
            run(self.session.start_worker(handle, task_for(self.fx, self.event_id)))
        self.assertEqual(self.transport.cancelled, [handle])
        self.assertFalse(run(self.session.is_live(handle)))

    def test_replay_needs_a_started_worker_and_runs_once(self):
        handle = self.dispatch()
        self.refused("replay-not-granted", self.session.run_replay(handle, {}))
        run(self.session.start_worker(handle, task_for(self.fx, self.event_id)))
        run(self.session.run_replay(handle, {}))
        self.refused("replay-already-used", self.session.run_replay(handle, {}))
        self.assertEqual(len(self.runs), 1)

    def test_replay_from_an_unknown_or_revoked_worker_is_refused(self):
        handle = self.started()
        self.refused("worker-unknown", self.session.run_replay("native-99", {}))
        run(self.session.revoke(handle))
        self.refused("worker-revoked", self.session.run_replay(handle, {}))
        self.assertEqual(self.runs, [])

    def test_a_runner_claiming_acceptance_is_refused(self):
        self.session._runner = lambda challenge: dict(observed_run(challenge), accepted=True)
        handle = self.started()
        self.refused("run-observation-invalid", self.session.run_replay(handle, {}))
        self.assertIsNone(run(self.session.run_observation(handle)))

    def test_pending_worker_returns_none(self):
        handle = self.started()
        self.assertIsNone(run(self.session.wait_worker(handle)))


class CompletionTests(SessionCase):
    def test_complete_publishes_owned_replay_results_whose_stages_recompute_the_seal(self):
        handle = self.started()
        self.complete(handle)
        row = self.fx.event(self.event_id)
        manifest = ef.contract.validate_contract(self.fx.repo, ef.PROGRESS, ef.SCOPE + "/" + row["manifest_path"])
        journal = self.fx.journal()["owned"]
        scope = self.fx.repo / ef.SCOPE
        records = []
        for claim_id in manifest["requirements"]:
            key = "evidence/replay/" + self.event_id.replace(":", "-") + "/" + claim_id + ".json"
            self.assertTrue((scope / key).is_file(), key)
            payload = (scope / key).read_bytes()
            self.assertEqual(journal[key], ef.sha256(payload), key)
            record = ef.json.loads(payload)
            self.assertEqual(record["schema"], "replay-result/v1")
            self.assertEqual(record["event_id"], self.event_id)
            self.assertEqual(record["claim_id"], claim_id)
            self.assertEqual(record["source_revision"], row["reviewed_head"])
            self.assertEqual(record["stages"]["predicate"]["exit"], 0)
            self.assertFalse(record["stages"]["predicate"]["truncated"])
            self.assertFalse(record["stages"]["predicate"]["timed_out"])
            self.assertNotIn("/Users/owner", ef.json.dumps(record["stages"]))
            records.append(record)
        self.assertTrue(records)
        self.assertEqual(
            records[0]["stages"]["predicate"]["argv"],
            ["<host-path>/replay", "test", "<host-path>/src"],
        )
        authority = ef.json.loads((scope / row["authority_path"]).read_bytes())
        self.assertEqual(
            authority["stage_results_sha256"],
            ef.sha256(observer_module.canonical_bytes(records[0]["stages"])),
        )

    def test_a_blocked_replay_can_seal_only_a_nonclean_review(self):
        self.session._runner = lambda challenge: dict(
            observed_run(challenge), state="blocked", diagnostic="environment-unsupported",
            provenance={},
        )
        handle = self.started()
        code, envelope = self.complete(handle, "blocked")
        self.assertEqual(code, 0, envelope)
        self.assertEqual(self.fx.event(self.event_id)["outcome"], "blocked")
        self.assertEqual(envelope["result"]["outcome"], "blocked")

    def test_a_blocked_replay_cannot_seal_a_clean_review(self):
        self.session._runner = lambda challenge: dict(
            observed_run(challenge), state="blocked", diagnostic="environment-unsupported",
            provenance={},
        )
        handle = self.started()
        code, envelope = self.complete(handle)
        self.assertEqual((code, envelope.get("diagnostic")), (1, "replay-outcome-mismatch"), envelope)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_an_unnamed_runner_failure_still_seals_a_blocked_review(self):
        self.session._runner = lambda challenge: dict(
            observed_run(challenge), state="blocked", diagnostic="[Errno 28] No space left on device",
            provenance={},
        )
        handle = self.started()
        code, envelope = self.complete(handle, "blocked")
        self.assertEqual(code, 0, envelope)
        self.assertEqual(self.fx.event(self.event_id)["state"], "complete")

    def test_a_failed_predicate_cannot_seal_a_clean_review(self):
        failed = dict(STAGES, predicate=stage(exit_code=1))
        self.session._runner = lambda challenge: dict(
            observed_run(challenge), observations=failed, exit=1,
        )
        handle = self.started()
        code, envelope = self.complete(handle)
        self.assertEqual((code, envelope.get("diagnostic")), (1, "replay-predicate-failed"), envelope)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_complete_seals_what_the_session_observed(self):
        handle = self.started()
        code, envelope = self.complete(handle)
        self.assertEqual(code, 0, envelope)
        row = self.fx.event(self.event_id)
        authority = ef.json.loads((self.fx.repo / ef.SCOPE / row["authority_path"]).read_bytes())
        self.assertEqual(authority["native_profile"], "protocol-fixture-profile")
        self.assertEqual(authority["worker_handle"], handle)
        self.assertEqual(
            authority["stage_results_sha256"],
            ef.sha256(observer_module.canonical_bytes(observer_module.sanitize_stage_records(STAGES))),
        )

    def test_complete_without_replay_is_blocked(self):
        handle = self.started()
        body = ef.review_body("clean", [])
        self.transport.bodies[handle] = body
        run(self.session.wait_worker(handle))
        source = self.fx.write(ef.SCOPE + "/.tmp/body.md", body.decode("utf-8")).relative_to(self.fx.repo / ef.SCOPE).as_posix()
        code, envelope = self.fx.run("complete", "--event", self.event_id, "--body-source", source, observer=self.session)
        self.assertEqual((code, envelope["diagnostic"]), (1, "run-observation-missing"), envelope)

    def test_substituted_bytes_cannot_be_sealed(self):
        handle = self.started()
        self.returned(handle)
        binding = self.sealed_binding(handle)
        binding["returned_body_sha256"] = "f" * 64
        self.refused("authority-unobserved", self.session.seal_authority(binding))


    def test_a_revoked_worker_cannot_be_sealed(self):
        handle = self.started()
        self.returned(handle)
        binding = self.sealed_binding(handle)
        run(self.session.revoke(handle))
        self.refused("observer-unavailable", self.session.seal_authority(binding))

    def test_a_closed_session_cannot_seal_or_complete(self):
        handle = self.started()
        source = self.returned(handle)
        binding = self.sealed_binding(handle)
        run(self.session.close())
        self.refused("observer-unavailable", self.session.seal_authority(binding))
        code, envelope = self.fx.run("complete", "--event", self.event_id, "--body-source", source, observer=self.session)
        self.assertEqual((code, envelope["diagnostic"]), (1, "worker-unavailable"), envelope)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_the_same_session_anchors_and_the_gate_survives_close(self):
        handle = self.started()
        code, envelope = self.complete(handle)
        self.assertEqual(code, 0, envelope)
        generation = self.custody.custody_chain(self.event_id, self.session)
        run(self.session.close())
        code, envelope = self.fx.run("set-gate", "--event", self.event_id, "--restored", cf.RESTORED)
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["result"]["generation_sha256"], generation)

    def test_a_closed_session_cannot_anchor(self):
        handle = self.started()
        self.assertEqual(self.complete(handle)[0], 0)
        generation = self.custody.archive(self.event_id)["generation_sha256"]
        run(self.session.close())
        with self.assertRaises(cf.store.StoreBlocked) as caught:
            self.custody.anchor(generation, self.session)
        self.assertEqual(caught.exception.diagnostic, "observer-unavailable")



class ApprovalTests(SessionCase):
    human = True

    def approve(self, answer):
        code, envelope = self.fx.run("issue-approval", "--event", self.event_id, "--manifest", self.fx.event(self.event_id)["manifest_path"])
        self.assertEqual(code, 0, envelope)
        self.transport.answers.append(answer)
        return self.fx.run("present-approval", "--event", self.event_id, observer=self.session)

    OBSERVED = {"answer_state": "observed", "answer": "approve", "observation_ref": "form-1",
                "session_ref": "user-session-1", "observed_at": "2099-01-01T00:00:00Z"}

    def consume(self):
        for operation in ("reserve-answer", "consume-answer"):
            code, envelope = self.fx.run(operation, "--event", self.event_id, observer=self.session)
            self.assertEqual(code, 0, envelope)

    def test_seal_refuses_a_rejected_answer_even_when_request_and_digests_are_supplied(self):
        handle = self.started()
        self.returned(handle)
        code, issued = self.fx.run(
            "issue-approval", "--event", self.event_id,
            "--manifest", self.fx.event(self.event_id)["manifest_path"],
        )
        self.assertEqual(code, 0, issued)
        self.transport.answers.append(dict(self.OBSERVED, answer="reject"))
        code, presented = self.fx.run("present-approval", "--event", self.event_id, observer=self.session)
        self.assertEqual(code, 0, presented)
        binding = self.sealed_binding(handle)
        binding.update(
            approval_request_sha256=issued["result"]["request_sha256"],
            approval_receipt_sha256="a" * 64,
            approval_sha256="b" * 64,
        )
        self.refused("authority-unobserved", self.session.seal_authority(binding))

    def test_seal_rechecks_the_observed_reservation_and_consumption_digests(self):
        handle = self.started()
        self.returned(handle)
        self.approve(dict(self.OBSERVED))
        self.consume()
        row = self.fx.event(self.event_id)
        binding = self.sealed_binding(handle)
        binding.update(
            approval_request_sha256=row["approval_request_sha256"],
            approval_receipt_sha256=row["approval_receipt_sha256"],
            approval_sha256=row["approval_sha256"],
        )
        binding["approval_receipt_sha256"] = "f" * 64
        self.refused("authority-unobserved", self.session.seal_authority(binding))

    def test_an_observed_answer_is_consumed_once_and_sealed(self):
        handle = self.started()
        source = self.returned(handle)
        code, envelope = self.approve(dict(self.OBSERVED))
        self.assertEqual(code, 0, envelope)
        self.consume()
        code, envelope = self.fx.run("complete", "--event", self.event_id, "--body-source", source, observer=self.session)
        self.assertEqual(code, 0, envelope)
        self.assertIsNotNone(self.fx.event(self.event_id)["approval_sha256"])

    def test_the_question_shows_the_exact_review_the_worker_returned(self):
        handle = self.started()
        self.returned(handle, outcome="actionable")
        code, envelope = self.approve(dict(self.OBSERVED))
        self.assertEqual(code, 0, envelope)
        self.assertEqual([review for _, review in self.transport.asked], [self.session._workers[handle].body])

    def test_approval_before_any_returned_review_opens_no_question(self):
        self.started()
        code, envelope = self.approve(dict(self.OBSERVED))
        self.assertEqual((code, envelope.get("diagnostic")), (1, "approval-review-unobserved"), envelope)
        self.assertEqual(self.transport.asked, [])

    def test_an_approval_of_one_review_cannot_seal_another(self):
        first = self.started()
        self.returned(first, outcome="actionable")
        code, envelope = self.approve(dict(self.OBSERVED))
        self.assertEqual(code, 0, envelope)
        self.consume()
        # The approved worker dies; a fresh worker for the same event returns a different review.
        self.transport.cancelled.append(first)
        second = self.started()
        self.assertNotEqual(second, first)
        code, envelope = self.complete(second)
        self.assertEqual((code, envelope.get("diagnostic")), (1, "authority-unobserved"), envelope)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_a_declined_answer_is_not_retained(self):
        self.returned(self.started())
        code, envelope = self.approve({"answer_state": "declined", "observation_ref": "form-2"})
        request = self.fx.event(self.event_id)["approval_request_sha256"]
        self.assertIsNone(run(self.session.observed_answer(request)))
        code, envelope = self.fx.run("reserve-answer", "--event", self.event_id, observer=self.session)
        self.assertEqual(code, 1, envelope)


class BodyFormatTests(unittest.TestCase):
    """The manifest example every worker prompt shows is one the checker accepts verbatim."""

    def example(self):
        start = observer_module.BODY_FORMAT.index('{"finding_inventory"')
        end = observer_module.BODY_FORMAT.index("}", start) + 1
        return observer_module.BODY_FORMAT[start:end]

    def test_the_prompt_example_is_an_accepted_manifest_line(self):
        body = (self.example() + "\n\nnotes\n").encode("utf-8")
        manifest = ef.events._body_manifest(body, "review-body-invalid")
        self.assertEqual(manifest["outcome"], "clean")

    def test_a_finding_row_written_as_the_prompt_says_is_accepted(self):
        line = ('{"finding_inventory":[{"fingerprint":"stale-digest-check","severity":"P2","source":"review-body"}],'
                '"outcome":"actionable","schema":"review-body/v1"}')
        manifest = ef.events._body_manifest((line + "\nnotes\n").encode("utf-8"), "review-body-invalid")
        self.assertEqual(manifest["finding_inventory"][0]["severity"], "P2")
        self.assertIn("ASCII letters, digits, and hyphens", observer_module.BODY_FORMAT)

    def test_the_prompt_names_the_canonical_key_order(self):
        # A worker copying the example's key order must produce canonical JSON (live
        # unit:U1:1, 2026-12-14: a schema-first manifest was refused as not canonical).
        keys = list(json.loads(self.example()))
        self.assertEqual(keys, sorted(keys))
        for prompt in (observer_module.WORKER_PROMPT, observer_module.BODY_FORMAT):
            self.assertIn("finding_inventory, outcome, and schema", prompt)


if __name__ == "__main__":
    unittest.main()
