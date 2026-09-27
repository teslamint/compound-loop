#!/usr/bin/env python3
"""T19 matrix row: an armed, bound worker is released exactly once.

Plan row T19 / U5 and fault `before-native-task-submit`: the controller calls
start_worker once after T18 binding. An interruption before submission leaves
zero deliveries and zero replay runs. Uncertain delivery revokes the worker, and
the same worker is never resubmitted. A fresh dispatch revokes first and keeps
prior receipts. The worker is a real subprocess started from the labeled
protocol fixture `native_fixture.FAKE_CLAUDE`; the runner is a labeled fixture.

Usage: native-matrix.test.py --matrix T19 --outcome all|<outcome> [--fault before-native-task-submit]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

observer_module = ef.load("evidence_observer", "evidence_observer.py")
sys.modules["evidence_observer"] = observer_module
sys.modules["review_event_integrity"] = ef.events
from native_fixture import FAKE_CLAUDE, configure_form_directory  # noqa: E402

FAULT = "before-native-task-submit"
OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")
# The fault each outcome actually injects. Only forced-failure and rerun use the
# plan's T19 fault; compensation and abort interrupt after a real delivery.
FAULTS = {"compensation": "after-native-task-submit", "abort": "user-abort-while-running"}
VERSION = "2.1.278"
STAGES = {"setup": {"exit": 0}, "execution": {"exit": 0}, "predicate": {"exit": 0}, "cleanup": {"exit": 0}}
Refused = observer_module.ObserverRefused


class Interrupted(BaseException):
    """An injected interruption; a BaseException like KeyboardInterrupt."""


STATES = {
    "success": "started-once",
    "forced-failure": "interrupted-before-submit",
    "rerun": "revoked-then-redispatched",
    "compensation": "delivery-uncertain-revoked",
    "headless": "started-without-approval",
    "abort": "aborted-after-possible-delivery",
}
EXPECTED = {
    "success": {"submissions": 1, "runs": 1, "body_returned": True, "worker_revoked": False, "event_state": "started"},
    "forced-failure": {"armed_before_submit": True, "submissions": 0, "runs": 0, "body_returned": False,
                       "worker_revoked": True, "result_recorded": False, "event_state": "started"},
    "rerun": {"old_worker_restart": "worker-revoked", "dispatch_attempts": "2", "fresh_worker": True,
              "submissions": 1, "runs": 1, "body_returned": True},
    "compensation": {"submissions": 1, "runs": 0, "worker_revoked": True, "client_stopped": True,
                     "delivery_record_retained": True, "wait_after_revoke": "worker-revoked", "result_recorded": False},
    "headless": {"required_class": "human", "user_asks": 0, "approval_state": None, "submissions": 1, "body_returned": True},
    "abort": {"submissions": 1, "runs": 0, "worker_revoked": True, "client_stopped": True,
              "wait_after_abort": "observer-unavailable", "result_recorded": False, "event_state": "started"},
}


class Harness(object):
    def __init__(self, human=False, **mode):
        self.custody = cf.CustodyFixture(human=human)
        self.fx = self.custody.fx
        self.repo = self.custody.repo
        self.client_dir = self.custody.custody / "claude"
        self.client_dir.mkdir()
        claude = self.client_dir / "claude"
        claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
        claude.chmod(0o755)
        mode.setdefault("version", VERSION)
        mode.setdefault("body", ef.review_body("clean", []).decode("utf-8"))
        (self.client_dir / "mode.json").write_text(json.dumps(mode))
        for key, value in (("claudeexecutable", str(claude)), ("claudeversion", VERSION),
                           ("claudesha256", hashlib.sha256(claude.read_bytes()).hexdigest())):
            ef.git(self.repo, "config", "--local", "compound-loop-native." + key, value)
        configure_form_directory(ef.git, self.repo, self.custody.custody)
        self.event_id = self.fx.bound_event()
        self.runs = []
        self.asks = []
        attempt = self.custody.custody / "attempt"
        attempt.mkdir()
        profile = observer_module.load_native_profile(self.repo, "claude")
        self.transport = observer_module.ClaudeTransport(profile, self.repo, attempt, observer_module.ClientAllowance(4))
        real_ask = self.transport.ask_user

        async def counted_ask(payload, review):
            self.asks.append(payload)
            return await real_ask(payload, review)

        self.transport.ask_user = counted_ask
        self.session = observer_module.ObserverSession(self.transport, self.runner)
        self.transport.session = self.session

    def runner(self, challenge):
        self.runs.append(challenge)
        return {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

    async def dispatch(self):
        code, envelope = await ef.events.invoke(
            ["dispatch", "--repo", str(self.repo), "--progress-path", ef.PROGRESS, "--event", self.event_id], observer=self.session)
        if code:
            raise AssertionError(envelope)
        return list(self.session._workers)[-1]

    def task(self):
        return ef.events.review_task(self.fx.event(self.event_id), self.fx.repo, ef.SCOPE)

    async def returned(self, handle, seconds=30):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = await self.session.wait_worker(handle)
            if result is not None:
                return result
            await asyncio.sleep(0.1)
        raise AssertionError("no worker return")

    def submissions(self):
        """Task deliveries the transport observed: one launch record per released task."""
        return sum(1 for worker in self.transport._workers.values() if (worker.attempt / "launch.json").is_file())

    def row(self):
        return self.fx.event(self.event_id)

    async def refused(self, coroutine):
        try:
            await coroutine
        except Refused as exc:
            return exc.diagnostic
        return None

    def close(self):
        asyncio.run(self.session.close())
        self.custody.close()


def intercept_submit(transport, deliver):
    """Replace one native submission: raise before it (deliver=False) or right after it (True)."""
    real = transport.submit_task
    fired = []

    async def submit(handle, payload):
        if deliver:
            await real(handle, payload)
        fired.append(handle)
        raise Interrupted(FAULT if not deliver else "after-native-task-submit")

    transport.submit_task = submit
    return real, fired


async def observe_async(outcome, harness):
    record = {"outcome": outcome, "transition": "T19", "fault_name": FAULTS.get(outcome, FAULT),
              "mechanism_fired": False, "state": STATES[outcome]}
    if outcome == "success":
        handle = await harness.dispatch()
        await harness.session.start_worker(handle, harness.task())
        returned = await harness.returned(handle)
        record.update(body_returned=bool(returned["body"]), worker_revoked=harness.session._workers[handle].revoked)
    elif outcome in ("forced-failure", "rerun"):
        handle = await harness.dispatch()
        record["armed_before_submit"] = harness.session._workers[handle].armed
        real, fired = intercept_submit(harness.transport, deliver=False)
        try:
            await harness.session.start_worker(handle, harness.task())
        except Interrupted:
            record["mechanism_fired"] = bool(fired)
            record["operation"] = "start_worker/submit"
        harness.transport.submit_task = real
        record.update(worker_revoked=harness.session._workers[handle].revoked, body_returned=False,
                      result_recorded=harness.row().get("result_sha256") is not None)
        if outcome == "rerun":
            record["old_worker_restart"] = await harness.refused(harness.session.start_worker(handle, harness.task()))
            fresh = await harness.dispatch()
            await harness.session.start_worker(fresh, harness.task())
            returned = await harness.returned(fresh)
            record.update(fresh_worker=fresh != handle, dispatch_attempts=harness.row().get("dispatch_attempts"),
                          body_returned=bool(returned["body"]))
            for key in ("armed_before_submit", "worker_revoked", "result_recorded"):
                record.pop(key)
    elif outcome == "compensation":
        handle = await harness.dispatch()
        real, fired = intercept_submit(harness.transport, deliver=True)
        try:
            await harness.session.start_worker(handle, harness.task())
        except Interrupted:
            record["mechanism_fired"] = bool(fired)
            record["operation"] = "start_worker/after-submit"
        worker = harness.transport._workers[handle]
        record.update(worker_revoked=harness.session._workers[handle].revoked,
                      client_stopped=worker.process is not None and worker.process.poll() is not None,
                      delivery_record_retained=(worker.attempt / "launch.json").is_file(),
                      wait_after_revoke=await harness.refused(harness.session.wait_worker(handle)),
                      result_recorded=harness.row().get("result_sha256") is not None)
    elif outcome == "headless":
        handle = await harness.dispatch()
        await harness.session.start_worker(handle, harness.task())
        returned = await harness.returned(handle)
        record.update(required_class=observer_module.required_class(ef.events, harness.repo, ef.PROGRESS, harness.event_id),
                      user_asks=len(harness.asks), approval_state=harness.row().get("approval_state"),
                      body_returned=bool(returned["body"]))
    elif outcome == "abort":
        handle = await harness.dispatch()
        await harness.session.start_worker(handle, harness.task())
        await asyncio.sleep(0.5)
        worker = harness.transport._workers[handle]
        running = worker.process is not None and worker.process.poll() is None
        await harness.session.close()
        record["mechanism_fired"] = running
        record["operation"] = "session/close"
        record.update(worker_revoked=harness.session._workers[handle].revoked,
                      client_stopped=worker.process.poll() is not None,
                      wait_after_abort=await harness.refused(harness.session.wait_worker(handle)),
                      result_recorded=harness.row().get("result_sha256") is not None)
    record.update(submissions=harness.submissions(), runs=len(harness.runs), event_state=harness.row().get("state"))
    return record


def observe(outcome):
    harness = Harness(human=(outcome == "headless"), hang=(outcome == "abort"))
    try:
        return asyncio.run(observe_async(outcome, harness))
    finally:
        harness.close()


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", default="T19")
    parser.add_argument("--outcome", default="all")
    parser.add_argument("--fault", default="")
    args, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    return args


ARGS = None


class MatrixT19(unittest.TestCase):
    def test_t19_outcomes(self):
        self.assertEqual(ARGS.matrix, "T19")
        self.assertIn(ARGS.fault, ("", FAULT))
        outcomes = OUTCOMES if ARGS.outcome == "all" else (ARGS.outcome,)
        for outcome in outcomes:
            record = observe(outcome)
            context = "T19 " + outcome
            self.assertEqual(record["state"], STATES[outcome], context)
            self.assertEqual(record["fault_name"], FAULTS.get(outcome, FAULT), context)
            for key, value in EXPECTED[outcome].items():
                self.assertIn(key, record, context + " lacks " + key)
                self.assertEqual(record[key], value, context + " " + key)
            if outcome in FAULT_OUTCOMES:
                self.assertTrue(record["mechanism_fired"], context)
                self.assertIn("operation", record, context)
            else:
                self.assertFalse(record["mechanism_fired"], context)


if __name__ == "__main__":
    ARGS = parse_args()
    unittest.main()
