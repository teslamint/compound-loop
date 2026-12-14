#!/usr/bin/env python3
"""U5B.2 OMP transport: bridge resolution, profile pin, and resumable steps.

`FakeRunner`, `FakeAgent`, and `FakeTool` are labeled protocol fixtures for the
OMP runner, agent(), and eval-defined tool surfaces. They exercise ordering and
rejection rules only; the live OMP chain is proven separately in U5B.5.
"""

from __future__ import annotations

import asyncio
import datetime
import os
import stat
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

observer_module = ef.load("evidence_observer_omp", "evidence_observer.py")
sys.modules["review_event_integrity"] = ef.events
Refused = observer_module.ObserverRefused
REVIEW = b'{"schema":"review-body/v1","outcome":"actionable","finding_inventory":[]}\n\nThe predicate ignores the source.\n'
STAGES = ef.FIXTURE_STAGES


def run(coroutine):
    return asyncio.run(coroutine)


class FakeProxy(object):
    """Protocol fixture for the prelude tool proxy."""

    __omp_tool_bridge__ = True

    def __init__(self):
        self.registered = {}
        self.asked = []
        self.reply = None

    def __call__(self, function, name=None, description=None):
        self.registered[name] = function
        return function

    async def ask(self, payload):
        self.asked.append(payload)
        return self.reply


class FakeRunner(object):
    """Protocol fixture for the runner module attributes the bridge reads."""

    def __init__(self, proxy, agent, gate="intact", prelude=True, anchored=True):
        namespace = {"__omp_prelude_loaded__": prelude, "tool": proxy, "agent": agent}
        self._STATE = type("State", (), {"user_ns": namespace})()
        self._TRUSTED_TOOL_BRIDGE = {"bridge": proxy} if anchored else {"bridge": FakeProxy()}
        self._tool_binding_state = lambda user_ns: gate


class FakeRegistryProxy(object):
    """Protocol fixture for the omp 19.x prelude tool proxy (measured live on 19.6.0).

    It carries no bridge marker; `tool(fn, name=..., description=...)` writes an
    entry whose `fn` is the function into the namespace's `__omp_tools__`, which
    the runner's request handler dispatches from, and `undefine(name)` removes it.
    """

    def __init__(self, namespace, registers=True, removes=True, undefine_raises=False):
        self.namespace = namespace
        self.registers = registers
        self.removes = removes
        self.undefine_raises = undefine_raises
        self.asked = []

    def __call__(self, function, name=None, description=None):
        if self.registers:
            entry = type("EvalTool", (), {})()
            entry.fn = function
            self.namespace.setdefault("__omp_tools__", {})[name] = entry
        return function

    def undefine(self, name):
        if self.undefine_raises:
            raise RuntimeError("undefine failed")
        if self.removes:
            self.namespace.get("__omp_tools__", {}).pop(name, None)

    async def ask(self, payload):
        self.asked.append(payload)


class FakeRunner19(object):
    """Protocol fixture for the omp 19.x runner: no anchor and no binding gate."""

    def __init__(self, agent, prelude=True, registers=True, removes=True, registry=True, undefine_raises=False):
        namespace = {"__omp_prelude_loaded__": prelude, "agent": agent}
        if registry:
            namespace["__omp_tools__"] = {}
        self.proxy = FakeRegistryProxy(namespace, registers, removes, undefine_raises)
        namespace["tool"] = self.proxy
        self.namespace = namespace
        self._STATE = type("State", (), {"user_ns": namespace})()


class FakeHandle(object):
    """Protocol fixture for AgentHandle; public members match recordings/omp.json.

    A test finishes the worker by setting `_result`. Live, a strict-schema task
    returns {"body": "<text>"}, so `finished` wraps a body that way.
    """

    def __init__(self, identifier):
        self.id = identifier
        self.status = "running"
        self._result = None
        self._cancelled = False

    def done(self):
        return self._result is not None or self._cancelled

    def wait(self, timeout=None):
        return self._result

    def cancel(self):
        self._cancelled = True
        self.status = "cancelled"


def finished(body):
    """The live strict-schema task result for a review body."""
    return {"body": body.decode("utf-8")}


class FakeAgent(object):
    """Protocol fixture for agent(): the child polls its assignment immediately."""

    def __init__(self, proxy):
        self.proxy = proxy
        self.handles = []
        self.early_assignments = []
        self.calls = []

    # Mirrors the live OMP 19.6.0 Python signature, so a wrong keyword fails here as it does live.
    def __call__(self, prompt, *, agent=None, label=None, schema=None, schema_mode=None, isolated=None,
                 apply=None, merge=None, tools=None, model=None):
        self.calls.append({"prompt": prompt, "agent": agent, "tools": list(tools or []),
                           "schema": schema, "schema_mode": schema_mode})
        handle = FakeHandle("child-" + str(len(self.handles) + 1))
        self.handles.append(handle)
        self.early_assignments.append(self.proxy.registered[tools[0]]())
        return handle


class OmpBase(unittest.TestCase):
    def setUp(self):
        self.custody = cf.CustodyFixture()
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.proxy = FakeProxy()
        self.agent = FakeAgent(self.proxy)
        self.runs = []
        self.now = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
        self.patch("resolve_omp_bridge", lambda version, main=None: {"agent": self.agent, "tool": self.proxy})
        self.patch("load_native_profile", lambda repo: {"executable": "/opt/omp", "version": "omp/18.3.0"})
        self.patch("_replay_runner", lambda repo, progress, manifest: self.runner)
        self.event_id = self.fx.bound_event()
        self.addCleanup(observer_module._OMP_SESSIONS.clear)

    def runner(self, challenge):
        self.runs.append(challenge)
        return {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

    def patch(self, name, value):
        real = getattr(observer_module, name)
        setattr(observer_module, name, value)
        self.addCleanup(setattr, observer_module, name, real)

    def step(self, cancel_reason=None):
        return run(observer_module.step_omp_event(self.fx.repo, ef.PROGRESS, self.event_id, cancel_reason, _clock=lambda: self.now))

    def tools(self):
        return self.agent.calls[-1]["tools"]


V18 = "omp/18.3.0"
V19 = "omp/19.6.0"


class BridgeTests(unittest.TestCase):
    def resolve(self, **kwargs):
        proxy = FakeProxy()
        return proxy, observer_module.resolve_omp_bridge(V18, FakeRunner(proxy, lambda *a, **k: None, **kwargs))

    def refused(self, version, runner):
        with self.assertRaises(Refused) as caught:
            observer_module.resolve_omp_bridge(version, runner)
        self.assertEqual(caught.exception.diagnostic, "native-runtime-unavailable")

    def test_an_intact_anchored_bridge_resolves(self):
        proxy, bridge = self.resolve()
        self.assertIs(bridge["tool"], proxy)

    def test_an_unloaded_prelude_is_unavailable(self):
        self.refused(V18, FakeRunner(FakeProxy(), lambda *a, **k: None, prelude=False))

    def test_a_broken_runner_gate_is_unavailable(self):
        self.refused(V18, FakeRunner(FakeProxy(), lambda *a, **k: None, gate="replaced"))

    def test_a_tool_that_is_not_the_anchored_bridge_is_unavailable(self):
        self.refused(V18, FakeRunner(FakeProxy(), lambda *a, **k: None, anchored=False))

    def test_an_18x_pin_on_an_anchorless_runner_is_unavailable(self):
        # The pin selects the anchor check; a runner that drops its anchor cannot opt into the probe.
        self.refused(V18, FakeRunner19(lambda *a, **k: None))

    def test_a_19x_pin_on_an_anchored_runner_still_runs_the_registry_probe(self):
        # An intact 18.x anchor cannot stand in for the 19.x probe the pin selects.
        self.refused(V19, FakeRunner(FakeProxy(), lambda *a, **k: None))

    def test_a_19x_runner_with_the_registry_tool_resolves(self):
        runner = FakeRunner19(lambda *a, **k: None)
        bridge = observer_module.resolve_omp_bridge(V19, runner)
        self.assertIs(bridge["tool"], runner.proxy)
        self.assertEqual(runner.namespace["__omp_tools__"], {})

    def test_a_19x_tool_that_does_not_register_is_unavailable(self):
        self.refused(V19, FakeRunner19(lambda *a, **k: None, registers=False))

    def test_a_19x_runner_whose_proxy_leaves_the_probe_is_unavailable(self):
        self.refused(V19, FakeRunner19(lambda *a, **k: None, removes=False))

    def test_a_19x_runner_without_a_tool_registry_is_unavailable(self):
        runner = FakeRunner19(lambda *a, **k: None, registry=False)
        self.refused(V19, runner)
        # Refused before registering: the probe never enters a registry it created.
        self.assertNotIn("__omp_tools__", runner.namespace)

    def test_a_refused_probe_leaves_no_tool_behind(self):
        runner = FakeRunner19(lambda *a, **k: None, removes=False)
        self.refused(V19, runner)
        self.assertEqual(runner.namespace["__omp_tools__"], {})

    def test_a_probe_whose_undefine_raises_is_refused_and_removed(self):
        runner = FakeRunner19(lambda *a, **k: None, undefine_raises=True)
        self.refused(V19, runner)
        self.assertEqual(runner.namespace["__omp_tools__"], {})

    def test_a_19x_runner_without_the_prelude_is_unavailable(self):
        self.refused(V19, FakeRunner19(lambda *a, **k: None, prelude=False))

    def test_an_unmeasured_pinned_version_is_unavailable(self):
        for version in ("omp/20.0.0", "omp/17.9.9", "19.6.0", "", None):
            self.refused(version, FakeRunner19(lambda *a, **k: None))

    def test_a_kernel_without_runner_state_is_unavailable(self):
        self.refused(V19, type("Bare", (), {})())


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.custody = cf.CustodyFixture()
        self.addCleanup(self.custody.close)
        self.repo = self.custody.repo
        self.omp = self.custody.custody / "omp"
        self.omp.write_text("#!/bin/sh\necho omp/18.3.0\n")
        self.omp.chmod(self.omp.stat().st_mode | stat.S_IEXEC)

    def configure(self, **values):
        for key, value in values.items():
            ef.git(self.repo, "config", "--local", "compound-loop-native." + key, value)

    def test_the_pinned_version_resolves(self):
        self.configure(ompexecutable=str(self.omp), ompversion="omp/18.3.0")
        self.assertEqual(observer_module.load_native_profile(self.repo)["version"], "omp/18.3.0")

    def test_a_different_version_blocks(self):
        self.configure(ompexecutable=str(self.omp), ompversion="omp/18.2.10")
        with self.assertRaises(Refused) as caught:
            observer_module.load_native_profile(self.repo)
        self.assertEqual(caught.exception.diagnostic, "native-runtime-unavailable")

    def test_a_missing_profile_blocks(self):
        with self.assertRaises(Refused) as caught:
            observer_module.load_native_profile(self.repo)
        self.assertEqual(caught.exception.diagnostic, "native-runtime-unavailable")

    def test_an_unknown_key_is_invalid(self):
        self.configure(ompexecutable=str(self.omp), ompversion="omp/18.3.0", path="/usr/bin")
        with self.assertRaises(Refused) as caught:
            observer_module.load_native_profile(self.repo)
        self.assertEqual(caught.exception.diagnostic, "native-profile-invalid")


class StepTests(OmpBase):
    def test_first_step_dispatches_binds_and_releases_once(self):
        step = self.step()
        self.assertEqual((step["schema"], step["state"], step["decision"]), ("native-session-step/v1", "pending", None))
        self.assertEqual(self.agent.early_assignments, [{"state": "pending", "assignment": None}])
        self.assertEqual(self.agent.calls[0]["agent"], "task")
        self.assertNotIn(self.fx.event(self.event_id)["manifest_path"], self.agent.calls[0]["prompt"])
        assignment = self.proxy.registered[self.tools()[0]]()
        self.assertEqual(assignment["state"], "assigned")
        self.assertEqual(assignment["task"], ef.events.review_task(self.fx.event(self.event_id), self.fx.repo, ef.SCOPE))
        self.assertIsNotNone(self.fx.event(self.event_id)["dispatch_receipt_path"])

    def test_the_worker_result_shape_is_pinned_to_one_body_string(self):
        # Measured live: without a schema the task agent chose {"body": ...} once and {"review_body": ...} once.
        self.step()
        call = self.agent.calls[0]
        self.assertEqual(call["schema_mode"], "strict")
        self.assertEqual(call["schema"], {"type": "object", "properties": {"body": {"type": "string"}},
                                          "required": ["body"], "additionalProperties": False})

    def test_the_assigned_task_locates_the_manifest_from_any_working_directory(self):
        # Measured live: the OMP worker runs outside the event repo and read the scope-relative
        # manifest_path against the wrong base, so it reviewed blocked.
        self.step()
        task = self.proxy.registered[self.tools()[0]]()["task"]
        self.assertEqual(task["repository"], str(self.fx.repo.resolve()))
        manifest = ef.Path(task["manifest_file"])
        self.assertTrue(manifest.is_absolute())
        self.assertEqual(ef.hashlib.sha256(manifest.read_bytes()).hexdigest(), task["manifest_sha256"])

    def test_pending_steps_never_resubmit_or_redispatch(self):
        self.step()
        for _ in range(3):
            self.assertEqual(self.step()["state"], "pending")
        self.assertEqual(len(self.agent.calls), 1)
        self.assertEqual(self.fx.event(self.event_id)["dispatch_attempts"], "1")

    def test_replay_runs_once_through_the_granted_tool(self):
        self.step()
        replay = self.proxy.registered[self.tools()[1]]
        self.assertEqual(replay({"engine": "podman"})["state"], "observed")
        self.assertEqual(replay({"engine": "podman"}), {"state": "blocked", "diagnostic": "replay-already-used"})
        self.assertEqual(len(self.runs), 1)

    def test_a_returned_body_completes_the_event(self):
        self.step()
        self.proxy.registered[self.tools()[1]]({})
        self.agent.handles[0]._result = finished(ef.review_body("clean", []))
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["state"], step["decision"]["outcome"]), ("finished", "accepted", "clean"))
        row = self.fx.event(self.event_id)
        self.assertEqual(row["state"], "complete")
        authority = ef.json.loads((self.fx.repo / ef.SCOPE / row["authority_path"]).read_bytes())
        self.assertEqual(authority["native_profile"], "omp omp/18.3.0 /opt/omp")

    def test_an_unloadable_event_at_finish_still_finishes_and_revokes(self):
        self.step()
        self.proxy.registered[self.tools()[1]]({})
        self.agent.handles[0]._result = finished(ef.review_body("clean", []))
        manifest = self.fx.repo / ef.SCOPE / self.fx.event(self.event_id)["manifest_path"]
        manifest.write_bytes(manifest.read_bytes() + b" ")
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["state"]), ("finished", "blocked"))
        self.assertEqual(observer_module._OMP_SESSIONS, {})
        # The worker already returned, so revocation shows as a disabled callback.
        self.assertEqual(self.proxy.registered[self.tools()[1]]({}), {"state": "blocked", "diagnostic": "replay-not-granted"})

    def test_invalid_custody_blocks_before_dispatch(self):
        self.custody.configure(bundleroot="/tmp/compound-loop-not-durable")
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["state"]), ("finished", "blocked"))
        self.assertEqual(self.agent.calls, [])

    def test_a_structured_result_with_other_fields_is_not_unwrapped(self):
        self.step()
        self.proxy.registered[self.tools()[1]]({})
        self.agent.handles[0]._result = dict(finished(ef.review_body("clean", [])), note="x")
        self.assertEqual(self.step()["decision"]["diagnostic"], "review-body-invalid")

    def test_an_expired_native_handle_finishes_blocked_and_revokes(self):
        # Measured live: a delivered agent result expires, and the handle then raises.
        self.step()

        def expired():
            raise RuntimeError("unknown agent handle child-1; result expired")

        self.agent.handles[0].done = expired
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["diagnostic"]), ("finished", "native-worker-unavailable"))
        self.assertEqual(observer_module._OMP_SESSIONS, {})
        self.assertEqual(self.proxy.registered[self.tools()[1]]({}), {"state": "blocked", "diagnostic": "replay-not-granted"})

    def test_a_handle_that_expires_after_its_result_was_read_still_completes(self):
        # Measured live: a USER form outlasted result expiry, and completion then found no live worker.
        self.step()
        self.proxy.registered[self.tools()[1]]({})
        handle = self.agent.handles[0]
        handle._result = finished(ef.review_body("clean", []))
        body = handle._result

        def expired():
            raise RuntimeError("unknown agent handle child-1; result expired")

        def wait_once(timeout=None):
            handle.done = expired
            return body

        handle.wait = wait_once
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["state"], step["decision"]["outcome"]), ("finished", "accepted", "clean"))
        self.assertEqual(self.fx.event(self.event_id)["state"], "complete")

    def test_a_body_without_replay_blocks_completion(self):
        self.step()
        self.agent.handles[0]._result = finished(ef.review_body("clean", []))
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["diagnostic"]), ("finished", "run-observation-missing"))
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")
        self.assertTrue(self.agent.handles[0].done())

    def test_cancellation_revokes_and_stops_the_worker(self):
        self.step()
        step = self.step(cancel_reason="user abort")
        self.assertEqual(step["decision"], {"state": "blocked", "diagnostic": "cancelled", "detail": "user abort"})
        self.assertTrue(self.agent.handles[0]._cancelled)
        self.assertEqual(self.proxy.registered[self.tools()[1]]({}), {"state": "blocked", "diagnostic": "replay-not-granted"})
        self.assertEqual(self.proxy.registered[self.tools()[0]](), {"state": "pending", "assignment": None})
        self.assertEqual(self.runs, [])

    def test_the_watchdog_expires_a_pending_worker(self):
        self.step()
        self.now = self.now + datetime.timedelta(seconds=observer_module.STEP_DEADLINE_SECONDS)
        step = self.step()
        self.assertEqual(step["decision"]["diagnostic"], "native-step-expired")
        self.assertTrue(self.agent.handles[0]._cancelled)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_the_step_resolves_the_bridge_with_the_pinned_version(self):
        seen = []

        def bridge(version, main=None):
            seen.append(version)
            raise Refused("native-runtime-unavailable", "stop after resolution")
        self.patch("resolve_omp_bridge", bridge)
        self.step()
        self.assertEqual(seen, ["omp/18.3.0"])

    def test_an_unavailable_runtime_finishes_blocked_without_dispatch(self):
        def unavailable(version, main=None):
            raise Refused("native-runtime-unavailable", "no loaded OMP prelude in this kernel")
        self.patch("resolve_omp_bridge", unavailable)
        step = self.step()
        self.assertEqual((step["state"], step["decision"]["diagnostic"]), ("finished", "native-runtime-unavailable"))
        self.assertEqual(self.agent.calls, [])
        self.assertIsNone(self.fx.event(self.event_id)["dispatch_receipt_path"])


def ask_result(selected, **extra):
    """Result shape per omp://tools/ask.md: text content plus single-question details."""
    details = {"question": "q", "options": ["Approve", "Decline"], "multi": False, "selectedOptions": list(selected)}
    details.update(extra)
    return {"content": [{"type": "text", "text": ", ".join(selected)}], "details": details}


class AskTests(OmpBase):
    def transport(self):
        return observer_module.OmpTransport({"agent": self.agent, "tool": self.proxy}, {"executable": "/opt/omp", "version": "v"}, "s")

    def ask(self, reply):
        self.proxy.reply = reply
        return run(self.transport().ask_user(b'{"event_id":"e","manifest_sha256":"m"}\n', REVIEW))

    def test_the_question_shows_the_review_before_the_request(self):
        self.ask(ask_result(["Approve"]))
        text = self.proxy.asked[0]["questions"][0]["question"]
        self.assertIn(REVIEW.decode("utf-8").rstrip("\n"), text)
        self.assertIn(observer_module.sha256_bytes(REVIEW), text)
        self.assertLess(text.index("The predicate ignores the source."), text.index("Request:"))

    def test_the_question_offers_exactly_approve_and_decline(self):
        self.ask(ask_result(["Approve"]))
        question = self.proxy.asked[0]["questions"][0]
        self.assertEqual([option["label"] for option in question["options"]], ["Approve", "Decline"])
        self.assertNotIn("recommended", question)

    def test_a_selected_approve_is_observed(self):
        answer = self.ask(ask_result(["Approve"]))
        self.assertEqual((answer["answer_state"], answer["answer"]), ("observed", "approve"))

    def test_a_selected_decline_is_declined(self):
        self.assertEqual(self.ask(ask_result(["Decline"]))["answer_state"], "declined")

    def test_a_timed_out_auto_selection_is_not_approval(self):
        answer = self.ask(ask_result(["Approve"], timedOut=True))
        self.assertNotEqual(answer["answer_state"], "observed")
        self.assertEqual(answer["answer_state"], "unavailable")

    def test_custom_input_is_never_approval(self):
        self.assertEqual(self.ask(ask_result([], customInput="Approve"))["answer_state"], "unknown")
        self.assertEqual(self.ask(ask_result(["Approve"], customInput="yes"))["answer_state"], "unknown")

    def test_a_note_does_not_change_the_selection(self):
        answer = self.ask(ask_result(["Decline"], note="Approve"))
        self.assertEqual(answer["answer_state"], "declined")
        answer = self.ask(ask_result(["Approve"], note="looks fine"))
        self.assertEqual((answer["answer_state"], answer["answer"]), ("observed", "approve"))

    def test_malformed_or_redirected_replies_are_unknown(self):
        for reply in (None, "Approve", {"content": [{"type": "text", "text": "Approve"}]},
                      {"details": {"chatRedirect": True, "questions": ["q"]}},
                      ask_result(["Approve"], chatRedirect=True),
                      ask_result(["Approve", "Decline"]),
                      ask_result(["Approve"], options=["Approve", "Decline", "Maybe"]),
                      ask_result(["Approve"], multi=True)):
            self.assertEqual(self.ask(reply)["answer_state"], "unknown", reply)

    def test_a_cancelled_or_headless_ask_is_unavailable(self):
        async def cancelled(payload):
            raise RuntimeError("Ask tool was cancelled by the user")
        self.proxy.ask = cancelled
        self.assertEqual(run(self.transport().ask_user(b'{"event_id":"e","manifest_sha256":"m"}\n', REVIEW))["answer_state"], "unavailable")


if __name__ == "__main__":
    unittest.main()
