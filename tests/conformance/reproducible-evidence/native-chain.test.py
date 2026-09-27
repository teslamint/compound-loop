#!/usr/bin/env python3
"""U5B.5 ordered native chain through the packaged controller.

The controller runs dispatch -> start once -> wait -> USER approval (when the
event requires it) -> complete -> archive -> anchor -> export -> fresh restore ->
gate, with real custody and a labeled protocol-fixture Claude client
(`native_fixture.FAKE_CLAUDE`) and a labeled fixture runner. The live chain
with real clients runs separately under a USER grant.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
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
session_module = ef.load("native_evidence_session", "native-evidence-session.py")
REAL_REPLAY_RUNNER = observer_module._replay_runner
from native_fixture import FAKE_CLAUDE, configure_form_directory  # noqa: E402

VERSION = "2.1.278"
STAGES = {"setup": {"exit": 0}, "execution": {"exit": 0}, "predicate": {"exit": 0}, "cleanup": {"exit": 0}}
APPROVE = {"action": "accept", "content": {"approval": "approve"}}


class ChainBase(unittest.TestCase):
    human = False

    def setUp(self):
        self.custody = cf.CustodyFixture(human=self.human)
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.repo = self.custody.repo
        self.client_dir = self.custody.custody / "claude"
        self.client_dir.mkdir()
        claude = self.client_dir / "claude"
        claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
        claude.chmod(0o755)
        self.mode()
        for key, value in (("claudeexecutable", str(claude)), ("claudeversion", VERSION),
                           ("claudesha256", hashlib.sha256(claude.read_bytes()).hexdigest())):
            ef.git(self.repo, "config", "--local", "compound-loop-native." + key, value)
        configure_form_directory(ef.git, self.repo, self.custody.custody)
        self.runs = []
        real = observer_module._replay_runner
        observer_module._replay_runner = lambda repo, progress, manifest: self.runner
        self.addCleanup(setattr, observer_module, "_replay_runner", real)
        self.event_id = self.bind_event()

    def bind_event(self):
        return self.fx.bound_event()

    def runner(self, challenge):
        self.runs.append(challenge)
        return {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

    def mode(self, outcome="clean", **values):
        values.setdefault("version", VERSION)
        values.setdefault("body", ef.review_body(outcome, [ef.finding("fp-1")] if outcome == "actionable" else []).decode("utf-8"))
        values.setdefault("exit_after", True)
        (self.client_dir / "mode.json").write_text(json.dumps(values))

    def launches(self):
        path = self.client_dir / "launches.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def control(self, allowance=2, terminal=True):
        return asyncio.run(session_module.run_controller(self.repo, ef.PROGRESS, self.event_id, "claude", allowance,
                                                          terminal=lambda: terminal))

    def verify_gate(self, restored):
        result = subprocess.run([sys.executable, str(ef.EVENTS_CLI), "verify-gate", "--repo", str(self.repo),
                                 "--progress-path", ef.PROGRESS, "--event", self.event_id, "--restored", restored],
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        return result.returncode, json.loads(result.stdout)


class IndependentChainTests(ChainBase):
    def test_the_chain_is_accepted_and_verifies_after_the_controller_exits(self):
        decision = self.control(allowance=1)
        self.assertEqual((decision["state"], decision["outcome"]), ("accepted", "clean"))
        self.assertEqual(decision["gate"], {"event_id": self.event_id, "head": self.custody.head()})
        self.assertEqual([anchor["event_id"] for anchor in self.custody.anchors()], [self.event_id])
        self.assertEqual(len(self.launches()), 1)
        code, envelope = self.verify_gate(decision["restored"])
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["result"]["generation_sha256"], decision["generation_sha256"])

    def test_the_bound_runner_receives_a_manifest_path_the_contract_accepts(self):
        import evidence_runner
        received = []

        def run_replay(repo, progress_path, manifest_path, engine):
            received.append(ef.contract.validate_contract(repo, progress_path, manifest_path)["manifest_path"])
            return {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

        real_run = evidence_runner.run_replay
        evidence_runner.run_replay = run_replay
        self.addCleanup(setattr, evidence_runner, "run_replay", real_run)
        runner = REAL_REPLAY_RUNNER(self.repo, ef.PROGRESS, self.fx.event(self.event_id)["manifest_path"])
        self.assertEqual(runner({"engine": "podman"})["state"], "observed")
        self.assertEqual(len(received), 1)

    def test_an_actionable_body_keeps_custody_without_a_gate(self):
        self.mode(outcome="actionable")
        decision = self.control(allowance=1)
        self.assertEqual((decision["state"], decision["outcome"]), ("completed", "actionable"))
        self.assertNotIn("gate", decision)
        self.assertEqual([anchor["event_id"] for anchor in self.custody.anchors()], [self.event_id])

    def test_an_unknown_event_returns_a_named_decision(self):
        self.event_id = "standalone:absent:9"
        decision = self.control(allowance=1)
        self.assertEqual((decision["state"], decision["diagnostic"]), ("blocked", "event-unknown"))
        self.assertEqual(self.launches(), [])

    def test_invalid_custody_blocks_before_any_client(self):
        self.custody.configure(bundleroot="/tmp/compound-loop-not-durable")
        decision = self.control(allowance=1)
        self.assertEqual(decision["state"], "blocked")
        self.assertEqual(self.launches(), [])
        self.assertIsNone(self.fx.event(self.event_id)["dispatch_receipt_path"])


class HumanChainTests(ChainBase):
    human = True

    def test_an_observed_approval_is_consumed_before_acceptance(self):
        self.mode(response=APPROVE)
        decision = self.control(allowance=2)
        self.assertEqual(decision["state"], "accepted")
        self.assertEqual(self.fx.event(self.event_id)["approval_state"], "consumed")
        self.assertEqual(["--print" in launch["argv"] for launch in self.launches()], [True, False])

    def test_a_declined_form_blocks_before_completion(self):
        self.mode(response={"action": "decline"})
        decision = self.control(allowance=2)
        self.assertEqual(decision["diagnostic"], "approval-declined")
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")
        self.assertEqual(self.custody.anchors(), [])

    def test_no_visible_terminal_blocks_before_any_client(self):
        self.mode(response=APPROVE)
        decision = self.control(allowance=2, terminal=False)
        self.assertEqual(decision["diagnostic"], "native-ui-unavailable")
        self.assertEqual(self.launches(), [])

    def test_a_grant_for_the_worker_only_blocks_the_form(self):
        self.mode(response=APPROVE)
        decision = self.control(allowance=1)
        self.assertEqual(decision["diagnostic"], "native-grant-exhausted")
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")


class RealReplayChainTests(ChainBase):
    """The human chain with the real bound runner, real Podman, and real custody.

    Only the Claude client is a fixture here, and fake-recording-claude.test.py
    holds its traffic to a recorded live run. The materials match the live U5 chain.
    """

    human = True
    RECIPE = "#!/bin/sh\nset -eu\nprintf 'recipe-ran\\n'\n"
    PREDICATE = ("#!/bin/sh\nset -eu\nif [ \"$(cat /inputs/control-0)\" = yes ]; then\n  printf 'predicate=yes\\n'\n"
                 "  exit 0\nfi\nprintf 'predicate=no\\n'\nexit 7\n")
    REPLAY = (("podmanimage", "sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221"),
              ("dockercontext", "colima-compound-loop-replay"),
              ("dockerimage", "sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77"))

    def setUp(self):
        super().setUp()
        observer_module._replay_runner = REAL_REPLAY_RUNNER

    def bind_event(self):
        for key, value in self.REPLAY:
            ef.git(self.repo, "config", "--local", "compound-loop-replay." + key, value)
        code, allocation = self.fx.allocate("standalone", ef.FEATURE, None)
        self.assertEqual(code, 0, allocation)
        event_id = allocation["event_id"]
        materials = []
        for role, content in (("recipe", self.RECIPE), ("control", "yes\n"), ("predicate", self.PREDICATE)):
            relative = ef.SCOPE + "/.tmp/" + role + ".sh"
            self.fx.write(relative, content)
            materials.append({"path": relative, "role": role})
        collected = ef.contract.collect_contract(self.repo, ef.PROGRESS, event_id,
                                                 environment=ef.ENVIRONMENT, materials=materials)
        code, bound = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, bound)
        return event_id

    def test_a_real_podman_replay_is_bound_certified_and_restored(self):
        self.mode(response=APPROVE, arguments={"engine": "podman"})
        decision = self.control(allowance=2)
        self.assertEqual((decision["state"], decision["outcome"]), ("accepted", "clean"), decision)
        self.assertEqual(self.fx.event(self.event_id)["approval_state"], "consumed")
        replay = self.repo / ef.SCOPE / "evidence" / "replay" / self.event_id.replace(":", "-") / "podman"
        self.assertIn("recipe-ran\n", (replay / "execution.stdout").read_text())
        code, envelope = self.verify_gate(decision["restored"])
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["result"]["generation_sha256"], decision["generation_sha256"])


if __name__ == "__main__":
    unittest.main()
