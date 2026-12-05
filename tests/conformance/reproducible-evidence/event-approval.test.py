#!/usr/bin/env python3
"""Contract tests for semantic-review approval operations (U2.2).

Covers `issue-approval`, `present-approval`, `reserve-answer`, `consume-answer`,
and `cancel-approval` in skills/implementing/scripts/review-event-integrity.py.

Every fixture is a disposable Git repository created by event_fixture.py.
`FixtureObserver` is a labeled protocol fixture: it exercises the observer
protocol and never counts as a real observation or a real USER approval.
"""

from __future__ import annotations

import asyncio
import datetime
import fcntl
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS
FEATURE = ef.FEATURE

EVENT = "standalone:fx:1"
SLUG = "standalone-fx-1"
MANIFEST = "evidence/manifests/" + SLUG + ".json"
REQUEST_ONE = "reviews/approvals/requests/" + SLUG + "-1.json"
REQUEST_TWO = "reviews/approvals/requests/" + SLUG + "-2.json"
SCRATCH_ONE = ".tmp/approvals/requests/" + SLUG + "-1.json"
RECEIPT_ONE = "reviews/approvals/receipts/" + SLUG + "-1.json"
APPROVAL = "reviews/approvals/" + SLUG + ".json"

REQUEST_SCHEMA = "semantic-review-approval-request/v1"
RECEIPT_SCHEMA = "semantic-review-answer-receipt/v1"
APPROVAL_SCHEMA = "semantic-review-approval/v1"
TTL_SECONDS = 3600

APPROVAL_STATES = (None, "issued", "reserved", "consumed", "cancelled")


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def request_digest(record: dict) -> str:
    """The request digest exactly as the fixture observer computes it."""
    return ef.sha256(canonical(record).encode("utf-8"))


def shift(timestamp: str, seconds: int) -> str:
    moment = datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    return (moment + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def seconds_between(earlier: str, later: str) -> int:
    first = datetime.datetime.strptime(earlier, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    second = datetime.datetime.strptime(later, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    return int((second - first).total_seconds())


class BogusAnswerState(ef.FixtureObserver):
    """Reports an answer state outside the closed set."""

    async def present_user(self, request):
        return {"request_sha256": request_digest(request), "answer_state": "maybe", "observation_ref": "observation-x"}


class MissingAnswerState(ef.FixtureObserver):
    """Reports an observation with no answer state at all."""

    async def present_user(self, request):
        return {"request_sha256": request_digest(request), "observation_ref": "observation-x"}


class WrongDigest(ef.FixtureObserver):
    """Reports a different request digest than the issued request."""

    async def present_user(self, request):
        return {"request_sha256": "0" * 64, "answer_state": "observed", "observation_ref": "observation-x"}


class MismatchedObservedAnswer(ef.FixtureObserver):
    """Returns an observation carrying a different request_sha256."""

    def __init__(self, claimed_sha256):
        self.claimed_sha256 = claimed_sha256
        super().__init__()

    async def observed_answer(self, request_sha256):
        seen = await super().observed_answer(request_sha256)
        if seen is None:
            return None
        return dict(seen, request_sha256=self.claimed_sha256)


class DispatchOnly:
    """An observer that implements the dispatch protocol and nothing else."""

    async def dispatch(self, binding):
        return {}

    async def is_live(self, handle):
        return False

    async def owns(self, handle, task_sha256):
        return False

    async def activate_replay(self, handle, receipt):
        return None

    async def revoke(self, handle):
        return None


class ApprovalCase(unittest.TestCase):
    """One initialized scope ledger whose bound manifest requires a human reviewer."""

    human = True

    def setUp(self):
        self.fx = ef.EventFixture(phase="plan", human=self.human)
        self.addCleanup(self.fx.close)

    # Assertions -----------------------------------------------------------

    def assert_ok(self, code, envelope):
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["state"], "ok", envelope)
        self.assertIsNone(envelope.get("diagnostic"), envelope)

    def assert_blocked(self, code, envelope, diagnostic):
        self.assertEqual(code, 1, envelope)
        self.assertEqual(envelope["state"], "blocked", envelope)
        self.assertEqual(envelope["diagnostic"], diagnostic, envelope)
        self.assertIsNone(envelope["result"], envelope)

    def assert_argument_error(self, code, envelope):
        self.assertEqual(code, 2, envelope)
        self.assertEqual(envelope["state"], "argument-error", envelope)
        self.assertEqual(envelope["diagnostic"], "invalid-arguments", envelope)

    def assert_blocked_any(self, code, envelope, diagnostics):
        """The contract names a closed set but leaves the exact member to the writer."""
        self.assertEqual(code, 1, envelope)
        self.assertEqual(envelope["state"], "blocked", envelope)
        self.assertIn(envelope["diagnostic"], diagnostics, envelope)
        self.assertIsNone(envelope["result"], envelope)

    # Helpers --------------------------------------------------------------

    def bound(self):
        event_id = self.fx.bound_event()
        self.assertEqual(event_id, EVENT)
        return event_id

    def observer(self):
        return ef.FixtureObserver()

    def scope_of(self, value):
        """Accept a scope-relative path or one carrying the scope prefix."""
        prefix = SCOPE + "/"
        return value[len(prefix):] if value.startswith(prefix) else value

    def scope_dir(self):
        return self.fx.repo / SCOPE

    def owned(self, relative):
        return relative in self.fx.journal()["owned"]

    def record(self, relative):
        return json.loads((self.scope_dir() / relative).read_text(encoding="utf-8"))

    def patch_now(self, seconds):
        """Shift the module clock forward; restored after the test."""
        original = ef.events.now
        self.addCleanup(lambda: setattr(ef.events, "now", original))
        stamp = shift(original(), seconds)
        ef.events.now = lambda: stamp
        return stamp

    def issue(self, event_id=EVENT, manifest=MANIFEST):
        return self.fx.run("issue-approval", "--event", event_id, "--manifest", manifest)

    def issued(self, event_id=EVENT):
        """Issue one request and return its result payload."""
        code, envelope = self.issue(event_id)
        self.assert_ok(code, envelope)
        return envelope["result"]

    def present(self, observer, event_id=EVENT):
        return self.fx.run("present-approval", "--event", event_id, observer=observer)

    def reserve(self, observer, event_id=EVENT):
        return self.fx.run("reserve-answer", "--event", event_id, observer=observer)

    def consume(self, observer, event_id=EVENT):
        return self.fx.run("consume-answer", "--event", event_id, observer=observer)

    def cancel(self, reason="operator withdrew the request", event_id=EVENT):
        return self.fx.cli("cancel-approval", "--event", event_id, "--reason", reason)

    def reserved(self):
        """Drive issue + scripted observation + reservation; returns (observer, reservation)."""
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"])
        code, envelope = self.reserve(observer)
        self.assert_ok(code, envelope)
        return observer, result, envelope["result"]

    def row(self, event_id=EVENT):
        return self.fx.event(event_id)


class ApprovalTransitionLock(ApprovalCase):
    def git_common_directory(self):
        value = Path(ef.git(self.fx.repo, "rev-parse", "--git-common-dir"))
        if not value.is_absolute():
            value = self.fx.repo / value
        return value.resolve(strict=True)

    def lock_directory(self, euid=None):
        euid = os.geteuid() if euid is None else euid
        return self.git_common_directory() / "compound-loop" / ("review-event-locks-" + str(euid))

    def lock_path(self, directory):
        identity = (str(self.fx.repo.resolve(strict=True)) + "\0" + PROGRESS).encode("utf-8")
        lock_name = "compound-loop-review-event-" + ef.events.sha256_bytes(identity) + ".lock"
        return directory / lock_name

    def fast_timeout(self):
        originals = {
            name: getattr(ef.events, name)
            for name in ("_lock_monotonic", "_lock_sleep", "APPROVAL_LOCK_TIMEOUT_SECONDS", "APPROVAL_LOCK_POLL_SECONDS")
        }
        simulated_time = [0.0]

        def restore():
            for name, value in originals.items():
                setattr(ef.events, name, value)

        self.addCleanup(restore)
        ef.events._lock_monotonic = lambda: simulated_time[0]
        ef.events._lock_sleep = lambda seconds: simulated_time.__setitem__(0, simulated_time[0] + seconds)
        ef.events.APPROVAL_LOCK_TIMEOUT_SECONDS = 0.02
        ef.events.APPROVAL_LOCK_POLL_SECONDS = 0.01

    def invoke_with_progress(self, operation, progress_path, *extra):
        argv = [
            operation, "--repo", str(self.fx.repo), "--progress-path", progress_path,
            "--event", EVENT,
        ] + list(extra)
        return asyncio.run(ef.events.invoke(argv))

    def test_precreated_loose_lock_directory_is_refused(self):
        directory = self.lock_directory()
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700)
        directory.chmod(0o777)

        with self.assertRaises(ef.events.Blocked) as raised:
            with ef.events._approval_transition_lock(self.fx.repo, PROGRESS):
                pass
        self.assertEqual(raised.exception.diagnostic, "approval-lock-invalid")

    def test_precreated_foreign_owner_lock_directory_is_refused(self):
        directory = self.lock_directory()
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700)
        original_lstat = os.lstat

        def foreign_owner_lstat(path, *args, **kwargs):
            result = original_lstat(path, *args, **kwargs)
            if Path(path) == directory:
                return SimpleNamespace(st_mode=result.st_mode, st_uid=result.st_uid + 1)
            return result

        os.lstat = foreign_owner_lstat
        self.addCleanup(setattr, os, "lstat", original_lstat)

        with self.assertRaises(ef.events.Blocked) as raised:
            with ef.events._approval_transition_lock(self.fx.repo, PROGRESS):
                pass
        self.assertEqual(raised.exception.diagnostic, "approval-lock-invalid")

    def test_precreated_loose_lock_file_is_refused(self):
        directory = self.lock_directory()
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700)
        path = self.lock_path(directory)
        descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        os.close(descriptor)
        path.chmod(0o666)

        with self.assertRaises(ef.events.Blocked) as raised:
            with ef.events._approval_transition_lock(self.fx.repo, PROGRESS):
                pass
        self.assertEqual(raised.exception.diagnostic, "approval-lock-invalid")

    def test_held_lock_times_out_with_named_diagnostic(self):
        directory = self.lock_directory()
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700)
        path = self.lock_path(directory)
        descriptor = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
        original_flock = fcntl.flock
        original_lock_now = getattr(ef.events, "_lock_monotonic", None)
        original_lock_sleep = getattr(ef.events, "_lock_sleep", None)
        original_timeout = getattr(ef.events, "APPROVAL_LOCK_TIMEOUT_SECONDS", None)
        original_poll = getattr(ef.events, "APPROVAL_LOCK_POLL_SECONDS", None)
        had_lock_now = hasattr(ef.events, "_lock_monotonic")
        had_lock_sleep = hasattr(ef.events, "_lock_sleep")
        had_timeout = hasattr(ef.events, "APPROVAL_LOCK_TIMEOUT_SECONDS")
        had_poll = hasattr(ef.events, "APPROVAL_LOCK_POLL_SECONDS")
        original_flock(descriptor, fcntl.LOCK_EX)

        def restore_lock_seams():
            original_flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
            for name, existed, value in (
                ("_lock_monotonic", had_lock_now, original_lock_now),
                ("_lock_sleep", had_lock_sleep, original_lock_sleep),
                ("APPROVAL_LOCK_TIMEOUT_SECONDS", had_timeout, original_timeout),
                ("APPROVAL_LOCK_POLL_SECONDS", had_poll, original_poll),
            ):
                if existed:
                    setattr(ef.events, name, value)
                else:
                    delattr(ef.events, name)

        self.addCleanup(restore_lock_seams)
        simulated_time = [0.0]
        ef.events._lock_monotonic = lambda: simulated_time[0]
        ef.events._lock_sleep = lambda seconds: simulated_time.__setitem__(0, simulated_time[0] + seconds)
        ef.events.APPROVAL_LOCK_TIMEOUT_SECONDS = 0.02
        ef.events.APPROVAL_LOCK_POLL_SECONDS = 0.01

        with self.assertRaises(ef.events.Blocked) as raised:
            with ef.events._approval_transition_lock(self.fx.repo, PROGRESS):
                pass
        self.assertEqual(raised.exception.diagnostic, "approval-lock-timeout")

    def test_equivalent_progress_paths_share_reservation_lock(self):
        self.bound()
        request = self.issued()
        observer = self.observer()
        observer.script_answer(request["request_sha256"])
        alternate = PROGRESS.replace("/progress.md", "/./progress.md")
        publishing = threading.Event()
        release_publish = threading.Event()
        original_publish = ef.events._publish_record

        def pause_publish(*args, **kwargs):
            publishing.set()
            if not release_publish.wait(3):
                raise AssertionError("reservation publish was not released")
            return original_publish(*args, **kwargs)

        ef.events._publish_record = pause_publish
        self.addCleanup(setattr, ef.events, "_publish_record", original_publish)
        outcomes = []
        errors = []

        def reserve_in_thread():
            try:
                outcomes.append(self.reserve(observer))
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=reserve_in_thread)
        worker.start()
        try:
            self.assertTrue(publishing.wait(3), "reservation did not reach receipt publication")
            self.fast_timeout()
            code, envelope = self.invoke_with_progress(
                "cancel-approval", alternate, "--reason", "withdrawn during reservation",
            )
            self.assert_blocked(code, envelope, "approval-lock-timeout")
            self.assertEqual(envelope["progress_path"], PROGRESS)
            self.assertEqual(self.row()["approval_state"], "issued")
        finally:
            release_publish.set()
            worker.join(3)
        self.assertFalse(worker.is_alive(), "reservation thread did not finish")
        self.assertEqual(errors, [])
        reserve_code, reserve_envelope = outcomes[0]
        self.assert_ok(reserve_code, reserve_envelope)
        self.assertEqual(self.row()["approval_state"], "reserved")

        code, envelope = self.invoke_with_progress(
            "cancel-approval", alternate, "--reason", "withdrawn after reservation",
        )
        self.assert_ok(code, envelope)
        self.assertEqual(self.row()["approval_state"], "cancelled")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-cancelled")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())

    def test_tempdir_squatter_does_not_block_approval(self):
        self.bound()
        request = self.issued()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        temp_root = Path(temporary.name)
        squatter = temp_root / ("compound-loop-review-event-locks-" + str(os.geteuid()))
        squatter.mkdir(mode=0o700)
        squatter.chmod(0o777)
        old_tmpdir = os.environ.get("TMPDIR")
        old_tempdir = tempfile.tempdir
        os.environ["TMPDIR"] = str(temp_root)
        tempfile.tempdir = None

        def restore_tempdir():
            if old_tmpdir is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old_tmpdir
            tempfile.tempdir = old_tempdir

        self.addCleanup(restore_tempdir)
        observer = self.observer()
        observer.script_answer(request["request_sha256"])
        code, envelope = self.reserve(observer)
        self.assert_ok(code, envelope)
        self.assertEqual(self.row()["approval_state"], "reserved")


class ApprovalIssue(ApprovalCase):
    def test_fresh_row_declares_the_approval_fields(self):
        self.bound()
        row = self.row()
        self.assertIsNone(row.get("approval_state"), row)
        self.assertEqual(row.get("approval_requests"), "0", row)
        for field in ("approval_request_path", "approval_request_sha256", "approval_receipt_path",
                      "approval_receipt_sha256", "approval_path", "approval_sha256"):
            self.assertIsNone(row.get(field), (field, row))

    def test_happy_issue_binds_the_manifest_and_mints_one_request(self):
        self.bound()
        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        result = envelope["result"]
        self.assertEqual(ef.events.APPROVAL_TTL_SECONDS, TTL_SECONDS)
        self.assertEqual(result["gate_id"], "semantic-review-approval:" + EVENT)
        self.assertEqual(seconds_between(result["issued_at"], result["expires_at"]), TTL_SECONDS)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{32}", result["nonce"]), result["nonce"])
        self.assertEqual(self.scope_of(result["request_path"]), REQUEST_ONE)

        payload = (self.scope_dir() / REQUEST_ONE).read_bytes()
        self.assertEqual(result["request_sha256"], ef.sha256(payload), result)
        self.assertTrue(self.owned(REQUEST_ONE))

        record = self.record(REQUEST_ONE)
        self.assertEqual(record["schema"], REQUEST_SCHEMA)
        self.assertEqual(record["gate_id"], result["gate_id"])
        self.assertEqual(record["event_id"], EVENT)
        self.assertEqual(record["reviewed_head"], self.fx.head)
        self.assertEqual(self.scope_of(record["manifest_path"]), MANIFEST)
        self.assertEqual(record["manifest_sha256"], self.row()["manifest_sha256"])
        self.assertEqual(record["source_inventory_sha256"], self.row()["source_inventory_sha256"])
        self.assertEqual(record["requirements"], ["FX1", "FX2", "FX3"])
        self.assertEqual(record["human_requirements"], ["FX3"])
        self.assertEqual(record["issued_at"], result["issued_at"])
        self.assertEqual(record["expires_at"], result["expires_at"])
        self.assertEqual(record["nonce"], result["nonce"])

        row = self.row()
        self.assertEqual(row["approval_state"], "issued")
        self.assertEqual(row["approval_requests"], "1")
        self.assertEqual(row["approval_request_path"], REQUEST_ONE)
        self.assertEqual(row["approval_request_sha256"], result["request_sha256"])

    def test_reissue_while_unexpired_is_reused_without_a_write(self):
        self.bound()
        first = self.issued()
        before = self.fx.ledger_bytes()
        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(envelope["result"], first)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(len([p for p in self.scope_dir().glob("reviews/approvals/requests/*")]), 1)

    def test_expired_request_mints_the_next_number_and_keeps_the_first(self):
        self.bound()
        first = self.issued()
        self.patch_now(2 * TTL_SECONDS)
        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        result = envelope["result"]
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.scope_of(result["request_path"]), "reviews/approvals/requests/" + SLUG + "-2.json")
        self.assertNotEqual(result["request_sha256"], first["request_sha256"])
        self.assertTrue((self.scope_dir() / REQUEST_ONE).is_file())
        self.assertTrue(self.owned(REQUEST_ONE))
        self.assertTrue(self.owned("reviews/approvals/requests/" + SLUG + "-2.json"))
        self.assertEqual(self.row()["approval_requests"], "2")

    def test_unbound_event_blocks(self):
        code, envelope = self.fx.allocate()
        self.assert_ok(code, envelope)
        code, envelope = self.issue()
        self.assert_blocked(code, envelope, "event-unbound")

    def test_another_events_manifest_conflicts(self):
        self.bound()
        code, envelope = self.fx.allocate(subject="other")
        self.assert_ok(code, envelope)
        other = envelope["event_id"]
        collected = self.fx.collect(other)
        code, envelope = self.fx.bind(other, collected["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.issue(manifest=collected["manifest_path"])
        self.assert_blocked(code, envelope, "manifest-binding-conflict")

    def test_cli_issue_needs_no_observer(self):
        self.bound()
        code, envelope, stderr = self.fx.cli("issue-approval", "--event", EVENT, "--manifest", MANIFEST)
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["gate_id"], "semantic-review-approval:" + EVENT)
        self.assertEqual(stderr, "")


class ApprovalNotRequired(ApprovalCase):
    """A manifest whose dominant reviewer class is independent-agent."""

    human = False

    def test_independent_agent_manifest_needs_no_approval(self):
        self.bound()
        code, envelope = self.issue()
        self.assert_blocked(code, envelope, "approval-not-required")
        self.assertIsNone(self.row().get("approval_request_path"))
        self.assertFalse((self.scope_dir() / "reviews").exists())


class ApprovalPresent(ApprovalCase):
    def test_cli_presentation_has_no_observer(self):
        self.bound()
        self.issued()
        code, envelope, _ = self.fx.cli("present-approval", "--event", EVENT)
        self.assert_blocked(code, envelope, "observer-unavailable")

    def test_dispatch_only_observer_is_unavailable(self):
        self.bound()
        self.issued()
        code, envelope = self.present(DispatchOnly())
        self.assert_blocked(code, envelope, "observer-unavailable")

    def test_present_before_issue_conflicts(self):
        self.bound()
        code, envelope = self.present(self.observer())
        self.assert_blocked(code, envelope, "approval-state-conflict")

    def test_scripted_observation_reports_the_observation_ref(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], observation_ref="observation-42")
        code, envelope = self.present(observer)
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["request_sha256"], result["request_sha256"])
        self.assertEqual(envelope["result"]["observation_ref"], "observation-42")
        self.assertEqual(envelope["result"]["answer_state"], "observed")
        self.assertEqual(len(observer.presented), 1)
        self.assertEqual(observer.presented[0]["gate_id"], result["gate_id"])
        self.assertEqual(observer.presented[0]["nonce"], result["nonce"])

    def test_unscripted_observer_reports_unavailable(self):
        self.bound()
        result = self.issued()
        code, envelope = self.present(self.observer())
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["request_sha256"], result["request_sha256"])
        self.assertEqual(envelope["result"]["answer_state"], "unavailable")

    def test_declined_answer_state_is_reported_not_hidden(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], answer_state="declined")
        code, envelope = self.present(observer)
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["answer_state"], "declined")

    def test_presentation_leaves_the_request_issued(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"])
        code, envelope = self.present(observer)
        self.assert_ok(code, envelope)
        self.assertEqual(self.row()["approval_state"], "issued")
        self.assertEqual(self.row()["approval_requests"], "1")

    def test_unknown_answer_state_blocks(self):
        self.bound()
        self.issued()
        code, envelope = self.present(BogusAnswerState())
        self.assert_blocked(code, envelope, "answer-unknown")

    def test_missing_answer_state_is_unresolved(self):
        self.bound()
        self.issued()
        code, envelope = self.present(MissingAnswerState())
        self.assert_blocked(code, envelope, "answer-unresolved")

    def test_mismatched_request_digest_blocks(self):
        self.bound()
        self.issued()
        code, envelope = self.present(WrongDigest())
        self.assert_blocked(code, envelope, "observation-mismatch")

    def test_expired_request_cannot_be_presented(self):
        self.bound()
        self.issued()
        observer = self.observer()
        self.patch_now(2 * TTL_SECONDS)
        code, envelope = self.present(observer)
        self.assert_blocked(code, envelope, "approval-expired")
        self.assertEqual(observer.presented, None)


class ApprovalReserve(ApprovalCase):
    def test_missing_observation_blocks_and_publishes_no_receipt(self):
        self.bound()
        self.issued()
        code, envelope = self.reserve(self.observer())
        self.assert_blocked(code, envelope, "observation-missing")
        self.assertFalse((self.scope_dir() / RECEIPT_ONE).exists())
        self.assertEqual(self.row()["approval_state"], "issued")
        self.assertIsNone(self.row()["approval_receipt_path"])

    def test_reservation_needs_the_event_to_be_issued(self):
        self.bound()
        code, envelope = self.reserve(self.observer())
        self.assert_blocked(code, envelope, "approval-state-conflict")

    def test_declined_observation_cannot_reserve(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], answer_state="declined")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-declined")
        self.assertEqual(self.row()["approval_state"], "issued")

    def test_observed_but_rejecting_answer_cannot_reserve(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], answer_state="observed", answer="reject")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-declined")
        self.assertFalse((self.scope_dir() / RECEIPT_ONE).exists())

    def test_unavailable_observation_blocks_as_missing(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], answer_state="unavailable")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "observation-missing")

    def test_unknown_answer_state_blocks(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], answer_state="maybe")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "answer-unknown")

    def test_observation_for_another_request_blocks(self):
        self.bound()
        result = self.issued()
        observer = MismatchedObservedAnswer(claimed_sha256="f" * 64)
        observer.script_answer(result["request_sha256"])
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "observation-mismatch")
        self.assertEqual(self.row()["approval_state"], "issued")

    def test_observation_older_than_the_request_blocks(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(
            result["request_sha256"],
            observed_at=shift(result["issued_at"], -60),
        )
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "observation-mismatch")

    def test_reservation_before_expiry_succeeds(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], observation_ref="observation-7")
        code, envelope = self.reserve(observer)
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        reserved = envelope["result"]
        self.assertEqual(self.scope_of(reserved["receipt_path"]), RECEIPT_ONE)

        payload = (self.scope_dir() / RECEIPT_ONE).read_bytes()
        self.assertEqual(reserved["receipt_sha256"], ef.sha256(payload), reserved)
        self.assertTrue(self.owned(RECEIPT_ONE))

        receipt = self.record(RECEIPT_ONE)
        self.assertEqual(receipt["schema"], RECEIPT_SCHEMA)
        self.assertEqual(receipt["event_id"], EVENT)
        self.assertEqual(receipt["request_sha256"], result["request_sha256"])
        self.assertEqual(receipt["nonce"], result["nonce"])
        self.assertEqual(receipt["answer"], "approve")
        self.assertEqual(receipt["observation_ref"], "observation-7")
        self.assertEqual(receipt["session_ref"], ef.FixtureObserver.session)
        self.assertEqual(receipt["observed_at"], "2099-01-01T00:00:00Z")
        self.assertEqual(receipt["reserved_at"], reserved["reserved_at"])

        row = self.row()
        self.assertEqual(row["approval_state"], "reserved")
        self.assertEqual(row["approval_receipt_path"], RECEIPT_ONE)
        self.assertEqual(row["approval_receipt_sha256"], reserved["receipt_sha256"])
        self.assertEqual(row["approval_request_path"], REQUEST_ONE)

    def test_expired_request_cannot_be_reserved(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"])
        self.patch_now(2 * TTL_SECONDS)
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-expired")
        self.assertFalse((self.scope_dir() / RECEIPT_ONE).exists())

    def test_second_reservation_is_a_forbidden_replay(self):
        self.bound()
        observer, result, first = self.reserved()
        before = self.fx.ledger_bytes()
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "answer-already-reserved")
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(self.row()["approval_receipt_sha256"], first["receipt_sha256"])

    def test_consumed_request_cannot_be_reserved_again(self):
        self.bound()
        observer, _, _ = self.reserved()
        code, envelope = self.consume(observer)
        self.assert_ok(code, envelope)
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-already-consumed")

    def test_cancelled_request_cannot_be_reserved(self):
        self.bound()
        observer, result, _ = self.reserved()
        code, envelope, _ = self.cancel()
        self.assertEqual(code, 0, envelope)
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-cancelled")

    def test_cancellation_during_observation_prevents_reservation(self):
        self.bound()
        request = self.issued()
        observer = self.observer()
        observer.script_answer(request["request_sha256"])
        observed_answer = observer.observed_answer

        async def cancel_before_answer_returns(request_sha256):
            code, envelope, _ = self.cancel("withdrawn during answer observation")
            self.assertEqual(code, 0, envelope)
            return await observed_answer(request_sha256)

        observer.observed_answer = cancel_before_answer_returns
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "approval-cancelled")
        self.assertEqual(self.row()["approval_state"], "cancelled")
        self.assertFalse((self.scope_dir() / RECEIPT_ONE).exists())
        self.assertIsNone(self.row()["approval_receipt_path"])

        code, envelope = self.consume(observer)
        self.assert_blocked_any(code, envelope, ("approval-cancelled", "approval-state-conflict"))
        self.assertFalse((self.scope_dir() / APPROVAL).exists())

    def test_cli_cannot_supply_an_answer(self):
        self.bound()
        self.issued()
        code, envelope, _ = self.fx.cli("reserve-answer", "--event", EVENT, "--answer", "approve")
        self.assert_argument_error(code, envelope)
        self.assertFalse((self.scope_dir() / RECEIPT_ONE).exists())

    def test_cli_reservation_has_no_observer(self):
        self.bound()
        self.issued()
        code, envelope, _ = self.fx.cli("reserve-answer", "--event", EVENT)
        self.assert_blocked(code, envelope, "observer-unavailable")


class ApprovalConsume(ApprovalCase):
    def test_consume_requires_a_reservation(self):
        self.bound()
        self.issued()
        code, envelope = self.consume(self.observer())
        self.assert_blocked(code, envelope, "approval-state-conflict")

    def test_cli_consumption_has_no_observer(self):
        self.bound()
        self.reserved()
        code, envelope, _ = self.fx.cli("consume-answer", "--event", EVENT)
        self.assert_blocked(code, envelope, "observer-unavailable")

    def test_happy_consumption_publishes_the_approval(self):
        self.bound()
        observer, request, reservation = self.reserved()
        code, envelope = self.consume(observer)
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        consumed = envelope["result"]
        self.assertEqual(self.scope_of(consumed["approval_path"]), APPROVAL)

        payload = (self.scope_dir() / APPROVAL).read_bytes()
        self.assertEqual(consumed["approval_sha256"], ef.sha256(payload), consumed)
        self.assertTrue(self.owned(APPROVAL))

        approval = self.record(APPROVAL)
        self.assertEqual(approval["schema"], APPROVAL_SCHEMA)
        self.assertEqual(approval["event_id"], EVENT)
        self.assertEqual(approval["gate_id"], "semantic-review-approval:" + EVENT)
        self.assertEqual(approval["request_sha256"], request["request_sha256"])
        self.assertEqual(approval["receipt_sha256"], reservation["receipt_sha256"])
        self.assertEqual(approval["manifest_sha256"], self.row()["manifest_sha256"])
        self.assertEqual(approval["source_inventory_sha256"], self.row()["source_inventory_sha256"])
        self.assertEqual(approval["requirements"], ["FX1", "FX2", "FX3"])
        self.assertEqual(approval["human_requirements"], ["FX3"])
        self.assertEqual(approval["answer"], "approve")
        self.assertEqual(approval["observation_ref"], "observation-1")
        self.assertEqual(approval["session_ref"], ef.FixtureObserver.session)
        self.assertEqual(approval["consumed_at"], consumed["consumed_at"])

        row = self.row()
        self.assertEqual(row["approval_state"], "consumed")
        self.assertEqual(row["approval_path"], APPROVAL)
        self.assertEqual(row["approval_sha256"], consumed["approval_sha256"])
        self.assertEqual(row["approval_receipt_sha256"], reservation["receipt_sha256"])

    def test_second_consumption_is_forbidden(self):
        self.bound()
        observer, _, _ = self.reserved()
        code, envelope = self.consume(observer)
        self.assert_ok(code, envelope)
        before = self.fx.ledger_bytes()
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "approval-already-consumed")
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_a_different_session_cannot_consume(self):
        self.bound()
        observer, _, _ = self.reserved()
        observer.session = "session-other"
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "session-mismatch")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())

    def test_withdrawn_observation_blocks_consumption(self):
        self.bound()
        observer, request, _ = self.reserved()
        observer.answers[request["request_sha256"]]["observation_ref"] = "observation-elsewhere"
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "observation-mismatch")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())

    def test_expiry_between_reservation_and_consumption_blocks(self):
        self.bound()
        observer, _, _ = self.reserved()
        self.patch_now(2 * TTL_SECONDS)
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "approval-expired")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())
        self.assertEqual(self.row()["approval_state"], "reserved")

    def test_tampered_receipt_blocks_without_publishing(self):
        self.bound()
        observer, _, _ = self.reserved()
        (self.scope_dir() / RECEIPT_ONE).write_text("{}\n", encoding="utf-8")
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "approval-binding-mismatch")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())
        self.assertEqual(self.row()["approval_state"], "reserved")

    def test_cancelled_request_cannot_be_consumed(self):
        self.bound()
        observer, _, _ = self.reserved()
        code, envelope, _ = self.cancel()
        self.assertEqual(code, 0, envelope)
        code, envelope = self.consume(observer)
        self.assert_blocked_any(code, envelope, ("approval-cancelled", "approval-state-conflict"))


    def test_cancellation_during_observation_wins_over_consumption(self):
        self.bound()
        observer, _, _ = self.reserved()
        current_session = observer.current_session

        async def cancel_then_return_session():
            code, envelope, _ = self.cancel("withdrawn during answer check")
            self.assertEqual(code, 0, envelope)
            return await current_session()

        observer.current_session = cancel_then_return_session
        code, envelope = self.consume(observer)
        self.assert_blocked(code, envelope, "approval-cancelled")
        self.assertEqual(self.row()["approval_state"], "cancelled")
        self.assertFalse((self.scope_dir() / APPROVAL).exists())

class ApprovalCancel(ApprovalCase):
    def test_cancel_requires_a_nonempty_reason(self):
        self.bound()
        self.issued()
        code, envelope, _ = self.fx.cli("cancel-approval", "--event", EVENT, "--reason", "   ")
        self.assert_argument_error(code, envelope)
        self.assertEqual(self.row()["approval_state"], "issued")

    def test_cancel_an_issued_request_retains_the_file(self):
        self.bound()
        result = self.issued()
        code, envelope, _ = self.fx.cli("cancel-approval", "--event", EVENT, "--reason", "window closed")
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["cancelled_request_sha256"], result["request_sha256"])
        self.assertEqual(envelope["result"]["reason"], "window closed")
        self.assertEqual(self.row()["approval_state"], "cancelled")
        self.assertTrue((self.scope_dir() / REQUEST_ONE).is_file())
        self.assertTrue(self.owned(REQUEST_ONE))
        self.assertEqual(self.row()["approval_request_path"], REQUEST_ONE)
        self.assertIn("window closed", (self.fx.repo / PROGRESS).read_text(encoding="utf-8"))

    def test_repeating_the_same_cancel_is_reused(self):
        self.bound()
        self.issued()
        code, first, _ = self.fx.cli("cancel-approval", "--event", EVENT, "--reason", "window closed")
        self.assert_ok(code, first)
        before = self.fx.ledger_bytes()
        code, second, _ = self.fx.cli("cancel-approval", "--event", EVENT, "--reason", "window closed")
        self.assert_ok(code, second)
        self.assertTrue(second["reused"], second)
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_cancel_a_reserved_request_blocks_later_consumption(self):
        self.bound()
        observer, _, _ = self.reserved()
        code, envelope, _ = self.cancel()
        self.assert_ok(code, envelope)
        self.assertEqual(self.row()["approval_state"], "cancelled")
        self.assertTrue((self.scope_dir() / RECEIPT_ONE).is_file())
        code, envelope = self.consume(observer)
        self.assert_blocked_any(code, envelope, ("approval-cancelled", "approval-state-conflict"))

    def test_cancel_an_unissued_request_conflicts(self):
        self.bound()
        code, envelope, _ = self.cancel()
        self.assert_blocked(code, envelope, "approval-state-conflict")

    def test_cancel_a_consumed_request_is_forbidden(self):
        self.bound()
        observer, _, _ = self.reserved()
        code, envelope = self.consume(observer)
        self.assert_ok(code, envelope)
        code, envelope, _ = self.cancel()
        self.assert_blocked(code, envelope, "approval-already-consumed")
        self.assertEqual(self.row()["approval_state"], "consumed")

    def test_a_cancelled_request_can_be_issued_again_as_the_next_number(self):
        self.bound()
        self.issued()
        code, envelope, _ = self.cancel()
        self.assert_ok(code, envelope)
        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.scope_of(envelope["result"]["request_path"]), "reviews/approvals/requests/" + SLUG + "-2.json")
        self.assertEqual(self.row()["approval_state"], "issued")
        self.assertEqual(self.row()["approval_requests"], "2")


class ApprovalRecovery(ApprovalCase):
    """An interrupted publish at issue-approval leaves a recoverable, wedged state.

    The failed publish leaves its transaction pending. No later publish may run
    (an unrelated one is blocked), and the next issue-approval must recover the
    transaction, reconcile the ledger, and report the ledger's own digest.
    """

    def interrupted_issue(self, failure):
        """Run issue-approval with the requested injected publish failure."""
        core = ef.phase_artifact_core
        prior = os.environ.get(core.FAILURE_ENV)
        self.addCleanup(self._restore_failure_env, prior)
        os.environ[core.FAILURE_ENV] = failure
        try:
            return self.issue()
        finally:
            if prior is None:
                os.environ.pop(core.FAILURE_ENV, None)
            else:
                os.environ[core.FAILURE_ENV] = prior

    def _restore_failure_env(self, prior):
        core = ef.phase_artifact_core
        if prior is None:
            os.environ.pop(core.FAILURE_ENV, None)
        else:
            os.environ[core.FAILURE_ENV] = prior

    def assert_pending_transaction(self, source, target):
        pending = self.fx.journal()["pending"]
        self.assertIsInstance(pending, dict, pending)
        self.assertEqual(pending.get("source"), source, pending)
        self.assertEqual(pending.get("target"), target, pending)
        self.assertRegex(pending.get("sha256") or "", r"^[0-9a-f]{64}$", pending)

    def assert_unrelated_publish_is_wedged(self):
        """A pending transaction of another artifact blocks every later publish."""
        core = ef.phase_artifact_core
        self.fx.write(SCOPE + "/.tmp/other.txt", "other artifact\n")
        try:
            core.publish(self.fx.repo, PROGRESS, SCOPE + "/.tmp/other.txt", SCOPE + "/reports/other.txt")
        except core.ArtifactBlocked as exc:
            self.assertIn("pending transaction", str(exc))
        else:
            self.fail("an unrelated publish succeeded while a transaction was pending")

    def assert_resumed_issue(self, envelope):
        """The recovery rerun reports the ledger's digest and clears the state."""
        result = envelope["result"]
        self.assertEqual(self.scope_of(result["request_path"]), REQUEST_ONE)
        self.assertEqual(result["request_sha256"], self.row()["approval_request_sha256"])
        self.assertIsNone(self.fx.journal()["pending"])
        self.assertFalse((self.scope_dir() / SCRATCH_ONE).exists())
        self.assertTrue(self.owned(REQUEST_ONE))

    def test_issue_after_final_interruption_blocks_then_resumes(self):
        self.bound()
        code, envelope = self.interrupted_issue("publish-after-final")
        self.assert_blocked(code, envelope, "approval-state-conflict")

        # The bytes already moved: the final artifact exists and the scratch is gone.
        self.assertTrue((self.scope_dir() / REQUEST_ONE).is_file())
        self.assertFalse((self.scope_dir() / SCRATCH_ONE).exists())
        self.assert_pending_transaction(SCRATCH_ONE, REQUEST_ONE)
        self.assert_unrelated_publish_is_wedged()

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assert_resumed_issue(envelope)

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)

    def test_issue_after_prepare_interruption_compensates_and_reissues(self):
        self.bound()
        code, envelope = self.interrupted_issue("publish-after-prepare")
        self.assert_blocked(code, envelope, "approval-state-conflict")

        # The bytes never moved: the scratch survives and the final artifact is absent.
        self.assertFalse((self.scope_dir() / REQUEST_ONE).exists())
        self.assertTrue((self.scope_dir() / SCRATCH_ONE).is_file())
        self.assert_pending_transaction(SCRATCH_ONE, REQUEST_ONE)
        self.assert_unrelated_publish_is_wedged()

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assert_resumed_issue(envelope)

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)


class ApprovalCancelAfterConsume(ApprovalCase):
    """An answer ledger write that fails leaves the approval owned but unconsumed."""

    def test_interrupted_consume_keeps_the_approval_owned_and_cancellable_as_taken(self):
        self.bound()
        observer, _, _ = self.reserved()

        original = ef.events.replace_ledger
        self.addCleanup(lambda: setattr(ef.events, "replace_ledger", original))

        def explode(path, text):
            raise RuntimeError("boom")

        ef.events.replace_ledger = explode
        try:
            with self.assertRaises(RuntimeError):
                self.consume(observer)
        finally:
            ef.events.replace_ledger = original

        # The approval artifact was published, so the ledger still says reserved.
        self.assertEqual(self.row()["approval_state"], "reserved")
        self.assertTrue(self.owned(APPROVAL))

        code, envelope, _ = self.cancel()
        self.assert_blocked(code, envelope, "approval-already-consumed")
        self.assertEqual(envelope["detail"], APPROVAL)
        self.assertEqual(self.row()["approval_state"], "reserved")

        code, envelope = self.issue()
        self.assert_blocked(code, envelope, "approval-state-conflict")


class ApprovalAdoptOwnedRequest(ApprovalCase):
    """Recovery adopts only the exact bytes a crash left behind."""

    FORGED_NONCE = "attacker-chosen"

    def forge(self, human_requirements, dumper):
        """Compose a field-valid request record from the ledger's own values."""
        row = self.row()
        issued_at = ef.events.now()
        record = {
            "schema": REQUEST_SCHEMA,
            "gate_id": "semantic-review-approval:" + EVENT,
            "event_id": EVENT,
            "reviewed_head": row["reviewed_head"],
            "manifest_path": MANIFEST,
            "manifest_sha256": row["manifest_sha256"],
            "source_inventory_sha256": row["source_inventory_sha256"],
            "requirements": ["FX1", "FX2", "FX3"],
            "human_requirements": human_requirements,
            "issued_at": issued_at,
            "expires_at": shift(issued_at, TTL_SECONDS),
            "nonce": self.FORGED_NONCE,
        }
        return dumper(record)

    def publish_owned(self, payload):
        """Publish forged bytes into slot one, exactly as an interrupted writer would."""
        source = SCOPE + "/.tmp/forged.json"
        target = SCOPE + "/" + REQUEST_ONE
        self.fx.write(source, payload)
        target_path, digest, status = ef.phase_artifact_core.publish(
            self.fx.repo, PROGRESS, source, target,
        )
        self.assertEqual(status, "published")
        self.assertTrue(self.owned(REQUEST_ONE))
        return digest

    def test_non_canonical_owned_bytes_are_superseded_not_adopted(self):
        self.bound()
        # Byte-for-byte canonical encoding is required to adopt: differing bytes
        # would make the recomputed digest disagree with the ledger's.
        self.publish_owned(self.forge(["FX3"], lambda record: json.dumps(record, indent=2) + "\n"))

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        result = envelope["result"]
        self.assertEqual(self.scope_of(result["request_path"]), REQUEST_TWO)
        self.assertNotEqual(result["nonce"], self.FORGED_NONCE)
        self.assertTrue(result["nonce"])
        self.assertEqual(result["request_sha256"], self.row()["approval_request_sha256"])
        self.assertEqual(self.row()["approval_requests"], "2")
        self.assertEqual(self.scope_of(self.row()["approval_request_path"]), REQUEST_TWO)

        observer = self.observer()
        observer.script_answer(result["request_sha256"])
        code, envelope = self.present(observer)
        self.assert_ok(code, envelope)

    def test_canonical_owned_bytes_are_adopted_with_the_ledger_digest(self):
        self.bound()
        digest = self.publish_owned(self.forge(["FX3"], lambda record: canonical(record)))

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        result = envelope["result"]
        self.assertEqual(self.scope_of(result["request_path"]), REQUEST_ONE)
        self.assertEqual(result["request_sha256"], digest)
        self.assertEqual(result["request_sha256"], self.row()["approval_request_sha256"])
        self.assertEqual(self.row()["approval_requests"], "1")
        self.assertEqual(self.scope_of(self.row()["approval_request_path"]), REQUEST_ONE)

        observer = self.observer()
        observer.script_answer(result["request_sha256"])
        code, envelope = self.present(observer)
        self.assert_ok(code, envelope)

    def test_canonical_owned_bytes_with_a_widened_human_set_are_superseded(self):
        # Byte-exact canonical encoding alone is not enough: only the manifest's
        # own human reviewer class may be adopted, so a widened set is superseded.
        self.bound()
        self.publish_owned(self.forge(["FX1", "FX2", "FX3"], lambda record: canonical(record)))

        code, envelope = self.issue()
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        result = envelope["result"]
        self.assertEqual(self.scope_of(result["request_path"]), REQUEST_TWO)
        self.assertNotEqual(result["nonce"], self.FORGED_NONCE)
        self.assertEqual(result["request_sha256"], self.row()["approval_request_sha256"])
        self.assertEqual(self.row()["approval_requests"], "2")
        self.assertEqual(self.record(REQUEST_TWO)["human_requirements"], ["FX3"])


class ApprovalObservedAt(ApprovalCase):
    """The observation must carry a canonical time at or after the request."""

    def test_observation_without_a_canonical_time_blocks(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], observed_at=None)
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "observation-mismatch")
        self.assertEqual(envelope["detail"], "the observation carries no canonical time")
        self.assertEqual(self.row()["approval_state"], "issued")
        self.assertIsNone(self.row()["approval_receipt_path"])

    def test_observation_predating_the_request_blocks_with_its_own_detail(self):
        self.bound()
        result = self.issued()
        observer = self.observer()
        observer.script_answer(result["request_sha256"], observed_at="2000-01-01T00:00:00Z")
        code, envelope = self.reserve(observer)
        self.assert_blocked(code, envelope, "observation-mismatch")
        self.assertEqual(envelope["detail"], "the observation predates the request")
        self.assertEqual(self.row()["approval_state"], "issued")
        self.assertIsNone(self.row()["approval_receipt_path"])


if __name__ == "__main__":
    unittest.main()
