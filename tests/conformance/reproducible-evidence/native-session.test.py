#!/usr/bin/env python3
"""U5B.1 common observer session, driven through the real U2 event operations.

`ProtocolTransport` is a labeled protocol fixture: it stands in for a native
worker and USER channel so the session's ordering rules can be tested. It is
never a real native observation; U5B.2-5 prove the live transports.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

observer_module = ef.load("evidence_observer", "evidence_observer.py")
ObserverSession = observer_module.ObserverSession
Refused = observer_module.ObserverRefused

STAGES = {"setup": {"exit": 0}, "execution": {"exit": 0}, "predicate": {"exit": 0}, "cleanup": {"exit": 0}}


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

    def complete(self, handle):
        return self.fx.run("complete", "--event", self.event_id, "--body-source", self.returned(handle), observer=self.session)

    def refused(self, diagnostic, coroutine):
        with self.assertRaises(Refused) as caught:
            run(coroutine)
        self.assertEqual(caught.exception.diagnostic, diagnostic)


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
    def test_complete_seals_what_the_session_observed(self):
        handle = self.started()
        code, envelope = self.complete(handle)
        self.assertEqual(code, 0, envelope)
        row = self.fx.event(self.event_id)
        authority = ef.json.loads((self.fx.repo / ef.SCOPE / row["authority_path"]).read_bytes())
        self.assertEqual(authority["native_profile"], "protocol-fixture-profile")
        self.assertEqual(authority["worker_handle"], handle)
        self.assertEqual(authority["stage_results_sha256"], ef.sha256(observer_module.canonical_bytes(STAGES)))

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


if __name__ == "__main__":
    unittest.main()
