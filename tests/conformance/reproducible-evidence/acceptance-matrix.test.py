#!/usr/bin/env python3
"""Matrix rows owned by U6: acceptance consumers.

T12: named generation -> fresh restore/verify -> accepted decision for the exact event.

Every way T12 could fail, listed before the production change:
1. A killed restore leaves a partial destination that a gate accepts.
2. A killed restore leaves a partial destination that nothing can identify as owned,
   so a rerun is blocked forever or an operator must guess what to delete.
3. A rerun restores over a partial destination that holds another generation or foreign bytes.
4. Cleanup removes a directory the restore did not create (foreign bytes).
5. A restore interruption changes the evidence ref or the bundle (the source).
6. A human-class event is accepted without its consumed USER approval.
7. An in-process cancellation leaves a partial destination or a stale ownership claim.

The forced failure is an actual SIGKILL of a separate restore process after the first
counted chunk of a regular member reaches disk. The chunk size is lowered in that child
only, so one member streams in several chunks.

Run one row:  python3 acceptance-matrix.test.py --matrix T12 --outcome all
Run units:    python3 acceptance-matrix.test.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

store = cf.store
SCOPE = ef.SCOPE
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")
OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T12_FAULT = "restore-mid-member"
RESTORED = "verification/restored"
CHUNK = 64

KILL_CHILD = r"""
import json, os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import event_fixture as ef
store = ef.load("evidence_store", "evidence_store.py")
store.RESTORE_CHUNK_BYTES = int(sys.argv[6])
sentinel = Path(sys.argv[5])
current = {}
real_member = store._write_member
def tracking(directory, path, oid, size, digest, repo):
    current.update(path=path, size=size)
    return real_member(directory, path, oid, size, digest, repo)
store._write_member = tracking
real_write = os.write
def interrupting(fd, data):
    count = real_write(fd, data)
    if current.get("path", "").startswith("members/") and current["size"] > count:
        sentinel.write_text(json.dumps({"path": current["path"], "written": count, "size": current["size"]}))
        os.kill(os.getpid(), signal.SIGKILL)
    return count
os.write = interrupting
store.restore_generation(sys.argv[2], sys.argv[3], sys.argv[4])
"""


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def base(outcome, state):
    return {"outcome": outcome, "transition": "T12", "fault_name": T12_FAULT, "state": state, "mechanism_fired": False}


@contextmanager
def patched(module, attribute, replacement):
    real = getattr(module, attribute)
    setattr(module, attribute, replacement)
    try:
        yield real
    finally:
        setattr(module, attribute, real)


def claim_path(destination):
    return destination.parent / ("." + destination.name + ".restore-claim")


def stored_gate(fx):
    text = fx.ledger_bytes().decode("utf-8").split("---", 2)[1]
    block = text[text.index("review_gate:\n"):].splitlines()[1:3]
    return dict(line.strip().split(": ", 1) for line in block)


def gate(fx, event_id, restored=RESTORED):
    code, envelope = fx.run("set-gate", "--event", event_id, "--restored", restored)
    return code, envelope.get("diagnostic"), envelope


def anchored(human=False, approve=None):
    """A completed event whose generation is archived, anchored, and exported, not restored."""
    fi = cf.CustodyFixture(human=human)
    observer = ef.FixtureObserver()
    event_id = fi.completed(observer, approve=human if approve is None else approve)
    generation = fi.archive(event_id)["generation_sha256"]
    fi.anchor(generation, observer)
    fi.export(generation)
    return fi, event_id, generation


def killed_restore(fi, generation, destination):
    """Restore in a separate process and SIGKILL it after the first chunk of a member."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    sentinel = fi.custody / "t12-fired.json"
    result = subprocess.run(
        [sys.executable, "-c", KILL_CHILD, str(HERE), str(fi.repo), generation, str(destination), str(sentinel), str(CHUNK)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    fired = json.loads(sentinel.read_text()) if sentinel.exists() else None
    return result.returncode, fired


def partial_member(destination, fired):
    member = destination / fired["path"]
    return member.is_file() and member.stat().st_size == fired["written"] < fired["size"]


def discard_cli(fi, destination):
    result = subprocess.run(
        [sys.executable, str(cf.STORE_CLI), "discard-restore", "--destination", str(destination)],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    return result.returncode, json.loads(result.stdout.splitlines()[0])


def observe_t12(outcome):
    record = base(outcome, T12_STATES[outcome])
    fi, event_id, generation = anchored(human=outcome == "headless", approve=False if outcome == "headless" else None)
    try:
        fx = fi.fx
        destination = fi.repo / SCOPE / RESTORED
        before_head = fi.head()
        before_tip = fi.ref_tip()
        bundle = fi.bundle_root / (generation + ".bundle")
        bundle_sha = sha256_file(bundle)
        if outcome in ("success", "headless"):
            fi.restore(generation, destination)
            code, diagnostic, envelope = gate(fx, event_id)
            record.update(operation="restore/set-gate", exit=code, diagnostic=diagnostic,
                          claim_absent=not os.path.lexists(claim_path(destination)), gate=stored_gate(fx))
            if outcome == "success":
                record["accepted_generation"] = envelope["result"]["generation_sha256"] == generation
        elif outcome == "abort":
            fired = []
            current = {}
            real_write, real_member = os.write, store._write_member

            def tracking(directory, path, oid, size, digest, repo):
                current.update(path=path, size=size)
                return real_member(directory, path, oid, size, digest, repo)

            def cancelling(fd, data):
                count = real_write(fd, data)
                if current.get("path", "").startswith("members/") and current["size"] > count and not fired:
                    fired.append(current["path"])
                    raise ef.Cancelled("operator abort after the first chunk of " + current["path"])
                return count

            destination.parent.mkdir(parents=True, exist_ok=True)
            foreign = destination.parent / "foreign"
            foreign.mkdir()
            (foreign / "keep.txt").write_bytes(b"keep\n")
            cancelled = False
            with patched(store, "RESTORE_CHUNK_BYTES", CHUNK), patched(store, "_write_member", tracking), \
                    patched(os, "write", cancelling):
                try:
                    store.restore_generation(fi.repo, generation, destination)
                except ef.Cancelled:
                    cancelled = True
            record["mechanism_fired"] = cancelled and len(fired) == 1
            record.update(operation="restore/abort", destination_absent=not os.path.lexists(destination),
                          claim_absent=not os.path.lexists(claim_path(destination)),
                          foreign_unchanged=(foreign / "keep.txt").read_bytes() == b"keep\n",
                          gate=stored_gate(fx))
        else:
            code, fired = killed_restore(fi, generation, destination)
            record["mechanism_fired"] = code == -signal.SIGKILL and fired is not None and partial_member(destination, fired)
            if outcome == "forced-failure":
                gate_code, diagnostic, _ = gate(fx, event_id)
                claim = json.loads(claim_path(destination).read_text())
                record.update(operation="restore/killed", exit=gate_code, diagnostic=diagnostic,
                              claim_generation=claim["generation_sha256"] == generation,
                              gate=stored_gate(fx), ref_unchanged=fi.ref_tip() == before_tip,
                              bundle_unchanged=sha256_file(bundle) == bundle_sha)
            elif outcome == "rerun":
                result = fi.restore(generation, destination)
                gate_code, diagnostic, _ = gate(fx, event_id)
                record.update(operation="restore/resume-owned", discarded_partial=result.get("discarded_partial"),
                              exit=gate_code, diagnostic=diagnostic, gate=stored_gate(fx),
                              claim_absent=not os.path.lexists(claim_path(destination)))
            else:  # compensation: only the owned partial destination is removed
                foreign = destination.parent / "foreign"
                foreign.mkdir()
                (foreign / "keep.txt").write_bytes(b"keep\n")
                foreign_code, foreign_envelope = discard_cli(fi, foreign)
                owned_code, owned_envelope = discard_cli(fi, destination)
                record.update(operation="discard-restore", foreign_exit=foreign_code,
                              foreign_diagnostic=foreign_envelope.get("diagnostic"),
                              foreign_unchanged=(foreign / "keep.txt").read_bytes() == b"keep\n",
                              owned_exit=owned_code, destination_absent=not os.path.lexists(destination),
                              claim_absent=not os.path.lexists(claim_path(destination)), gate=stored_gate(fx))
        record["head_unchanged"] = fi.head() == before_head
        record["ref_unchanged_after"] = fi.ref_tip() == before_tip
        return record
    finally:
        fi.close()


NO_GATE = {"event_id": "null", "head": "null"}
T12_STATES = {
    "success": "accepted-exact-event",
    "forced-failure": "owned-partial-destination-not-accepted",
    "rerun": "owned-partial-replaced-then-accepted",
    "compensation": "only-owned-destination-removed",
    "headless": "human-binding-missing-blocks",
    "abort": "cancelled-restore-cleaned",
}
T12_EXPECTED = {
    "success": {"exit": 0, "diagnostic": None, "claim_absent": True, "accepted_generation": True},
    "forced-failure": {"exit": 1, "diagnostic": "restored-mismatch", "claim_generation": True, "gate": NO_GATE,
                       "ref_unchanged": True, "bundle_unchanged": True},
    "rerun": {"discarded_partial": True, "exit": 0, "diagnostic": None, "claim_absent": True},
    "compensation": {"foreign_exit": 1, "foreign_diagnostic": "restore-target-foreign", "foreign_unchanged": True,
                     "owned_exit": 0, "destination_absent": True, "claim_absent": True, "gate": NO_GATE},
    "headless": {"exit": 1, "diagnostic": "approval-required", "claim_absent": True, "gate": NO_GATE},
    "abort": {"destination_absent": True, "claim_absent": True, "foreign_unchanged": True, "gate": NO_GATE},
}
for _expected in T12_EXPECTED.values():
    _expected.update(head_unchanged=True, ref_unchanged_after=True)


# T13: accepted draft body plus actual Plan approval -> status/seal commit ----
#
# Ways T13 could fail, listed before the production change:
# 1. The approval commit changes the plan body, another frontmatter field, or another file.
# 2. An agent-class result or an unconsumed USER request writes the approval.
# 3. An interruption after the frontmatter write leaves a state a rerun cannot finish,
#    or a rerun commits a transition the operator changed after the interruption.
# 4. A rerun after the commit writes a second approval commit.
# 5. The body_seal does not match the canonical extraction of the reviewed draft body.


def plan_path(fx):
    return fx.repo / ef.PLAN


def dirty(fx):
    return ef.git(fx.repo, "status", "--porcelain", "--untracked-files=no")


def frontmatter_changes(fx, rev="HEAD"):
    """The +/- lines of the plan diff against `rev`, without headers."""
    diff = ef.git(fx.repo, "diff", "--unified=0", rev, "--", ef.PLAN)
    return sorted(line for line in diff.splitlines()
                  if line[:1] in "+-" and not line.startswith(("+++", "---")))


def expected_changes(seal):
    return sorted(["-status: draft", "+status: approved", "+body_seal: " + seal])


def draft_seal(fx):
    """The canonical body_seal extraction of the reviewed draft (schemas/plan-schema.md)."""
    draft = subprocess.run(("git", "show", fx.head + ":" + ef.PLAN), cwd=str(fx.repo), stdout=subprocess.PIPE, check=True).stdout
    return hashlib.sha256(draft.split(b"---", 2)[2]).hexdigest()


def approve(fx, event_id, restored=RESTORED):
    code, envelope = fx.run("approve-plan", "--event", event_id, "--restored", restored)
    return code, envelope.get("diagnostic"), envelope


def interrupted_commit(fx, fired):
    def replacement(repo, plan, event_id, seal):
        fired.append({"dirty": dirty(fx), "changes": frontmatter_changes(fx), "head": ef.git(fx.repo, "rev-parse", "HEAD")})
        raise ef.events.Blocked("injected-interruption", "interrupted after the frontmatter write, before the commit")
    return replacement


def commits_after(fx):
    return int(ef.git(fx.repo, "rev-list", "--count", fx.head + "..HEAD"))


def observe_t13(outcome):
    record = {"outcome": outcome, "transition": "T13", "fault_name": T13_FAULT, "state": T13_STATES[outcome],
              "mechanism_fired": False}
    fi, event_id, generation = anchored(human=True, approve=outcome != "headless")
    try:
        fx = fi.fx
        fi.restore(generation, fi.repo / SCOPE / RESTORED)
        seal = draft_seal(fx)
        draft_bytes = plan_path(fx).read_bytes()
        if outcome in ("success", "headless"):
            code, diagnostic, envelope = approve(fx, event_id)
            record.update(operation="approve-plan", exit=code, diagnostic=diagnostic, commits=commits_after(fx))
            if outcome == "success":
                record.update(changes=frontmatter_changes(fx, fx.head) == expected_changes(seal),
                              only_plan=ef.git(fx.repo, "diff", "--name-only", fx.head, "HEAD") == ef.PLAN,
                              parent_is_draft=ef.git(fx.repo, "rev-parse", "HEAD^") == fx.head,
                              clean=dirty(fx) == "", seal_matches=envelope["result"]["body_seal"] == seal)
            else:
                record.update(plan_unchanged=plan_path(fx).read_bytes() == draft_bytes, clean=dirty(fx) == "")
            return record
        fired = []
        with patched(ef.events, "_commit_approval", interrupted_commit(fx, fired)):
            code, diagnostic, _ = approve(fx, event_id)
        record["mechanism_fired"] = (len(fired) == 1 and fired[0]["dirty"] == "M " + ef.PLAN
                                     and fired[0]["changes"] == expected_changes(seal) and fired[0]["head"] == fx.head)
        if outcome == "forced-failure":
            record.update(operation="approve-plan/interrupted", exit=code, diagnostic=diagnostic,
                          dirty=dirty(fx), changes=frontmatter_changes(fx) == expected_changes(seal),
                          commits=commits_after(fx))
        elif outcome == "rerun":
            code, diagnostic, envelope = approve(fx, event_id)
            record.update(operation="approve-plan/resume", exit=code, diagnostic=diagnostic, commits=commits_after(fx),
                          reused=envelope.get("reused"), clean=dirty(fx) == "",
                          changes=frontmatter_changes(fx, fx.head) == expected_changes(seal))
        elif outcome == "compensation":
            text = plan_path(fx).read_text(encoding="utf-8")
            plan_path(fx).write_text(text.replace("# Fixture plan", "# Changed fixture plan"), encoding="utf-8")
            code, diagnostic, _ = approve(fx, event_id)
            ef.git(fx.repo, "checkout", "--", ef.PLAN)
            record.update(operation="approve-plan/operator-restore", exit=code, diagnostic=diagnostic,
                          commits=commits_after(fx), restored_draft=plan_path(fx).read_bytes() == draft_bytes,
                          clean=dirty(fx) == "")
        else:  # abort: before commit the dirty state is bounded; after commit the record is retained
            bounded = dirty(fx) == "M " + ef.PLAN and frontmatter_changes(fx) == expected_changes(seal)
            approve(fx, event_id)
            committed = plan_path(fx).read_bytes()
            code, diagnostic, envelope = approve(fx, event_id)
            record.update(operation="approve-plan/abort", bounded_before_commit=bounded, exit=code,
                          reused=envelope.get("reused"), commits=commits_after(fx),
                          retained=plan_path(fx).read_bytes() == committed)
        return record
    finally:
        fi.close()


T13_FAULT = "after-frontmatter-before-commit"
T13_STATES = {
    "success": "approved-unchanged-body",
    "forced-failure": "bounded-dirty-frontmatter",
    "rerun": "same-authorized-transition-committed",
    "compensation": "operator-restored-frontmatter",
    "headless": "no-plan-approval-no-write",
    "abort": "approved-record-retained",
}
T13_EXPECTED = {
    "success": {"exit": 0, "diagnostic": None, "commits": 1, "changes": True, "only_plan": True,
                "parent_is_draft": True, "clean": True, "seal_matches": True},
    "forced-failure": {"exit": 1, "diagnostic": "injected-interruption", "dirty": "M " + ef.PLAN, "changes": True,
                       "commits": 0},
    "rerun": {"exit": 0, "diagnostic": None, "commits": 1, "reused": False, "clean": True, "changes": True},
    "compensation": {"exit": 1, "diagnostic": "plan-transition-conflict", "commits": 0, "restored_draft": True,
                     "clean": True},
    "headless": {"exit": 1, "diagnostic": "approval-required", "commits": 0, "plan_unchanged": True, "clean": True},
    "abort": {"bounded_before_commit": True, "exit": 0, "reused": True, "commits": 1, "retained": True},
}

ROWS = {
    "T12": (observe_t12, OUTCOMES, T12_STATES, T12_FAULT, T12_EXPECTED),
    "T13": (observe_t13, OUTCOMES, T13_STATES, T13_FAULT, T13_EXPECTED),
}


class MatrixRow(unittest.TestCase):
    def run_row(self, name):
        observe, outcomes, states, fault, expected = ROWS[name]
        seen = []
        for outcome in outcomes:
            record = observe(outcome)
            seen.append(record["outcome"])
            context = name + "/" + outcome
            self.assertEqual((record["transition"], record["fault_name"], record["state"]), (name, fault, states[outcome]), context)
            self.assertIn("operation", record, context)
            for key, value in expected[outcome].items():
                self.assertIn(key, record, context + " lacks " + key)
                self.assertEqual(record[key], value, context + " " + key)
            self.assertEqual(record["mechanism_fired"], outcome in FAULT_OUTCOMES, context + " mechanism_fired")
        self.assertEqual(tuple(seen), outcomes, name)


class MatrixT12(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T12")


class MatrixT13(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T13")


class ClaimedDestinationSubstitution(unittest.TestCase):
    """A claim names one directory inode; a directory substituted at the path is foreign."""

    def test_a_substituted_claimed_destination_is_never_emptied(self):
        fi, event_id, generation = anchored()
        self.addCleanup(fi.close)
        destination = fi.repo / SCOPE / RESTORED
        code, fired = killed_restore(fi, generation, destination)
        self.assertEqual(code, -signal.SIGKILL)
        self.assertIsNotNone(fired)
        os.rename(destination, destination.parent / "moved-owned")
        destination.mkdir()
        (destination / "keep.txt").write_bytes(b"keep\n")
        exit_code, envelope = discard_cli(fi, destination)
        self.assertEqual((exit_code, envelope["diagnostic"]), (1, "restore-target-foreign"), envelope)
        with self.assertRaises(store.StoreBlocked) as caught:
            fi.restore(generation, destination)
        self.assertEqual(caught.exception.diagnostic, "restore-target-foreign")
        self.assertEqual((destination / "keep.txt").read_bytes(), b"keep\n")
        self.assertTrue(claim_path(destination).exists())


def matrix_main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", required=True, choices=tuple(sorted(ROWS)))
    parser.add_argument("--outcome", required=True, choices=("all", "forced-failure"))
    args = parser.parse_args(argv)
    observe, outcomes, states, fault, expected = ROWS[args.matrix]
    selected = outcomes if args.outcome == "all" else ("forced-failure",)
    failures = []
    for outcome in selected:
        record = observe(outcome)
        print(json.dumps(record, sort_keys=True, default=str))
        wrong = {key: record.get(key) for key, value in expected[outcome].items() if record.get(key) != value}
        if wrong or record["mechanism_fired"] != (outcome in FAULT_OUTCOMES):
            failures.append(outcome + " " + json.dumps(wrong, sort_keys=True))
    if failures:
        print("FAIL: [reproducible-evidence] matrix " + args.matrix + ": " + "; ".join(failures), file=sys.stderr)
        return 1
    print("PASS: [reproducible-evidence] matrix " + args.matrix + " outcomes=" + ",".join(selected))
    return 0


if __name__ == "__main__":
    if "--matrix" in sys.argv[1:]:
        raise SystemExit(matrix_main(sys.argv[1:]))
    unittest.main()
