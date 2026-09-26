#!/usr/bin/env python3
"""U6 consumer gates: every bypass goes through the real acceptance entrypoints.

Consumers advance only on `replay-evidence.py verify` state `accepted`, and the final
gates use `review-event-integrity.py set-gate`/`verify-gate`. Each case runs the
ordinary CLI in a disposable repository with real Git custody.

Ways a consumer gate could wrongly pass, listed before the production change:
1. `verify` accepts custody alone and skips the gate prerequisites
   (outcome, dispositions, authority, approval).
2. An unanchored or self-assembled restored copy reads as accepted.
3. A human-class event is accepted from an agent result without a consumed USER approval.
4. One event's restored generation certifies another event (copied receipt).
5. A newly allocated event reuses an earlier acceptance.
6. Changed materials or a moved HEAD keep an old acceptance.
7. Unresolved disagreement (blocked outcome or an undisposed outside-diff finding) passes.
8. An exit code without an `accepted` state is treated as acceptance.
"""

from __future__ import annotations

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

REPLAY_CLI = ef.SCRIPTS / "replay-evidence.py"
RESTORED = "verification/restored"


class ConsumerGates(unittest.TestCase):
    human = False

    def setUp(self):
        self.fi = cf.CustodyFixture(human=self.human)
        self.addCleanup(self.fi.close)
        self.fx = self.fi.fx
        self.observer = ef.FixtureObserver()

    def anchored(self, restored=RESTORED, **kwargs):
        kwargs.setdefault("approve", self.human)
        event_id = self.fx.completed_event(self.observer, **kwargs)
        return event_id, self.fi.custody_chain(event_id, self.observer, restored)

    def verify(self, event_id, restored=RESTORED):
        manifest = ef.SCOPE + "/" + self.fx.event(event_id)["manifest_path"]
        result = subprocess.run(
            [sys.executable, str(REPLAY_CLI), "verify", "--repo", str(self.fx.repo), "--progress-path", ef.PROGRESS,
             "--manifest", manifest, "--restored", restored],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0])

    def assert_decision(self, event_id, state, diagnostic=None, restored=RESTORED):
        code, envelope = self.verify(event_id, restored)
        self.assertEqual((code, envelope["state"], envelope.get("diagnostic")),
                         (0 if state == "accepted" else 1, state, diagnostic), envelope)
        return envelope

    def gate(self, operation, event_id, restored=RESTORED):
        code, envelope, _ = self.fx.cli(operation, "--event", event_id, "--restored", restored)
        return code, envelope.get("diagnostic"), envelope

    def test_an_anchored_clean_event_is_accepted(self):
        event_id, generation = self.anchored()
        envelope = self.assert_decision(event_id, "accepted")
        self.assertEqual(envelope["result"], {"event_id": event_id, "generation_sha256": generation,
                                              "reviewed_head": self.fx.head})

    def test_an_unanchored_generation_is_historical_uncertified(self):
        event_id = self.fx.completed_event(self.observer, approve=self.human)
        generation = self.fi.archive(event_id)["generation_sha256"]
        self.fi.export(generation)
        self.fi.restore(generation, self.fx.repo / ef.SCOPE / RESTORED)
        self.assert_decision(event_id, "historical-uncertified", "custody-unproved")

    def test_a_self_assembled_restored_copy_is_historical_uncertified(self):
        event_id = self.fx.completed_event(self.observer, approve=self.human)
        self.fx.restore(event_id, RESTORED)
        self.assert_decision(event_id, "historical-uncertified", "custody-unproved")

    def test_another_events_generation_is_not_a_receipt(self):
        first, _ = self.anchored("verification/first")
        second, _ = self.anchored("verification/second")
        self.assert_decision(second, "blocked", "restored-mismatch", "verification/first")
        self.assert_decision(first, "accepted", None, "verification/first")

    def test_a_new_event_does_not_reuse_an_acceptance(self):
        self.anchored()
        code, envelope = self.fx.allocate()
        self.assertEqual(code, 0, envelope)
        new_id = envelope["event_id"]
        self.fx.bind(new_id, self.fx.collect(new_id)["manifest_path"])
        self.assert_decision(new_id, "blocked", "event-not-complete")

    def test_a_moved_head_blocks_a_standalone_acceptance(self):
        event_id, _ = self.anchored()
        ef.git(self.fx.repo, "commit", "-q", "--allow-empty", "-m", "later")
        self.assert_decision(event_id, "blocked", "stale-head")

    def test_a_changed_material_blocks_acceptance(self):
        event_id, _ = self.anchored()
        manifest = json.loads((self.fx.repo / ef.SCOPE / self.fx.event(event_id)["manifest_path"]).read_text())
        owned = [m for m in manifest["materials"]["materials"] if m["kind"] == "owned" and m["role"] == "recipe"]
        target = self.fx.repo / ef.SCOPE / owned[0]["path"]
        target.write_bytes(target.read_bytes() + b"# changed\n")
        code, envelope = self.verify(event_id)
        self.assertEqual((code, envelope["state"]), (1, "blocked"), envelope)

    def test_a_blocked_outcome_is_unresolved_disagreement(self):
        event_id, _ = self.anchored(outcome="blocked")
        self.assert_decision(event_id, "blocked", "gate-not-clean")

    def test_an_undisposed_outside_diff_finding_blocks_every_gate(self):
        event_id, _ = self.anchored(inventory=[ef.finding("fp-outside", "P1", "outside-diff")])
        self.assert_decision(event_id, "blocked", "finding-actionable")
        for operation in ("set-gate", "verify-gate"):
            code, diagnostic, envelope = self.gate(operation, event_id)
            self.assertEqual((code, diagnostic), (1, "finding-actionable"), envelope)

    def test_a_unit_event_is_accepted_without_the_head_rule_but_never_gates(self):
        event_id, _ = self.anchored(kind="unit", subject="U1")
        ef.git(self.fx.repo, "commit", "-q", "--allow-empty", "-m", "later unit")
        self.assert_decision(event_id, "accepted")
        code, diagnostic, envelope = self.gate("set-gate", event_id)
        self.assertEqual((code, diagnostic), (1, "gate-kind-invalid"), envelope)

    def test_an_agent_class_plan_review_cannot_approve_the_plan(self):
        if self.human:
            self.skipTest("T13 covers the human-class approval path")
        event_id, _ = self.anchored()
        before = (self.fx.repo / ef.PLAN).read_bytes()
        code, envelope, _ = self.fx.cli("approve-plan", "--event", event_id, "--restored", RESTORED)
        self.assertEqual((code, envelope["diagnostic"]), (1, "plan-approval-required"), envelope)
        self.assertEqual((self.fx.repo / ef.PLAN).read_bytes(), before)
        self.assertEqual(ef.git(self.fx.repo, "rev-parse", "HEAD"), self.fx.head)

    def hand_approval_commit(self):
        """Commit the exact status/body_seal transition by hand, outside approve-plan."""
        path = self.fx.repo / ef.PLAN
        draft = path.read_text(encoding="utf-8")
        seal = hashlib.sha256(draft.split("---", 2)[2].encode("utf-8")).hexdigest()
        path.write_text(draft.replace("status: draft", "status: approved\nbody_seal: " + seal, 1), encoding="utf-8")
        ef.git(self.fx.repo, "commit", "-q", "-m", "hand approval", "--", ef.PLAN)
        return ef.git(self.fx.repo, "rev-parse", "HEAD")

    def assert_hand_commit_not_reused(self, event_id, diagnostic):
        head = self.hand_approval_commit()
        code, envelope, _ = self.fx.cli("approve-plan", "--event", event_id, "--restored", RESTORED)
        self.assertEqual((code, envelope.get("diagnostic"), envelope["reused"]), (1, diagnostic, False), envelope)
        self.assertEqual(ef.git(self.fx.repo, "rev-parse", "HEAD"), head)

    def test_a_hand_made_approval_commit_is_not_reused_for_a_started_event(self):
        code, envelope = self.fx.allocate()
        self.assertEqual(code, 0, envelope)
        self.assert_hand_commit_not_reused(envelope["event_id"], "event-not-complete")

    def test_a_hand_made_approval_commit_is_not_reused_for_an_agent_class_review(self):
        if self.human:
            self.skipTest("the human class needs a consumed approval instead")
        event_id, _ = self.anchored()
        self.assert_hand_commit_not_reused(event_id, "plan-approval-required")


class HumanConsumerGates(ConsumerGates):
    human = True

    def test_an_agent_result_without_user_approval_is_blocked(self):
        event_id, _ = self.anchored(approve=False)
        self.assert_decision(event_id, "blocked", "approval-required")
        code, diagnostic, envelope = self.gate("set-gate", event_id)
        self.assertEqual((code, diagnostic), (1, "approval-required"), envelope)

    def test_a_hand_made_approval_commit_is_not_reused_without_user_approval(self):
        event_id, _ = self.anchored(approve=False)
        self.assert_hand_commit_not_reused(event_id, "approval-required")

    def test_a_hand_made_approval_commit_is_not_reused_without_custody(self):
        event_id = self.fx.completed_event(self.observer, approve=True)
        self.fx.restore(event_id, RESTORED)
        self.assert_hand_commit_not_reused(event_id, "custody-unproved")


if __name__ == "__main__":
    unittest.main()
