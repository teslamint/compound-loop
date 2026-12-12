#!/usr/bin/env python3
"""Contract tests for review-event authority operations (U2.3).

Covers `complete`, `verify-re-review`, `defer`, `set-gate`, and `verify-gate`
in skills/implementing/scripts/review-event-integrity.py.

Every fixture is a disposable Git repository created by event_fixture.py.
`FixtureObserver` is a labeled protocol fixture: it exercises the observer
protocol and never counts as a real observation or a real USER approval.
"""

from __future__ import annotations

import datetime
import itertools
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS
FEATURE = ef.FEATURE

RESULT_SCHEMA = "review-result/v1"
BODY_SCHEMA = "review-body/v1"
AUTHORITY_SCHEMA = "observer-authority/v1"
ADOPTION_SCHEMA = "review-legacy-source-adoption/v1"

AUTHORITY_KEYS = (
    "event_id", "reviewed_head", "manifest_sha256", "source_inventory_sha256",
    "required_reviewer_class", "worker_handle", "native_session_ref",
    "dispatch_receipt_sha256", "returned_body_sha256", "stage_results_sha256",
    "approval_request_sha256", "approval_receipt_sha256", "approval_sha256",
)

STAGE_SHA = ef.FIXTURE_STAGE_SHA

TAIL = b"Reviewer notes.\n---\nlooks like a delimiter but is not one\n"


def body_source(event_id):
    return ".tmp/body-" + event_id.replace(":", "-") + ".md"


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def scalar(raw):
    """One ledger block value: a canonical-JSON scalar, or the bare text."""
    if raw == "null":
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def request_digest(record):
    """The request digest exactly as the fixture observer computes it."""
    return ef.sha256(canonical(record).encode("utf-8"))


def shift(timestamp, seconds):
    moment = datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    return (moment + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def seconds_between(earlier, later):
    first = datetime.datetime.strptime(earlier, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    second = datetime.datetime.strptime(later, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    return int((second - first).total_seconds())


def wrapper_metadata(event_id, body, reviewed_head, re_review_of=None):
    """`review-result/v1` metadata for one reviewer body, exactly as the writer emits it."""
    head, _, tail = body.partition(b"\n")
    manifest = json.loads(head.decode("utf-8"))
    return {
        "schema": RESULT_SCHEMA,
        "event_id": event_id,
        "reviewed_head": reviewed_head,
        "re_review_of": re_review_of,
        "outcome": manifest["outcome"],
        "body_length": len(body),
        "body_sha256": ef.sha256(body),
        "finding_inventory": list(manifest["finding_inventory"]),
    }


def wrapper_bytes(metadata, body):
    return json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n" + body


# Protocol fixtures: each one violates the observer contract in one way. ----

class ExtraKeyAuthority(ef.FixtureObserver):
    """Seals an authority record with a key the schema does not define."""

    async def seal_authority(self, binding):
        record = await super().seal_authority(binding)
        record["reviewer_notes"] = "not part of the schema"
        return record


class ForeignAuthority(ef.FixtureObserver):
    """Seals an authority record that binds a different event."""

    async def seal_authority(self, binding):
        record = await super().seal_authority(binding)
        record["event_id"] = "standalone:fx:9"
        return record


class ProfilelessAuthority(ef.FixtureObserver):
    """Seals an authority record with no native profile."""

    async def seal_authority(self, binding):
        record = await super().seal_authority(binding)
        del record["native_profile"]
        return record


class BodylessWorker(ef.FixtureObserver):
    """A worker that never returned any body bytes."""

    def return_body(self, worker_handle, body):
        """Deliberately discard the bytes."""


class AuthorityCase(unittest.TestCase):
    """One initialized scope ledger plus helpers shared by the U2.3 suites."""

    human = False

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

    def assert_exit_two(self, code, envelope):
        """An argument error; a bare parser rejection carries no envelope at all."""
        if envelope is None:
            self.assertEqual(code, 2)
            return
        self.assert_argument_error(code, envelope)

    def assert_blocked_any(self, code, envelope, diagnostics):
        """The contract names a closed set but leaves the exact member to the writer."""
        self.assertEqual(code, 1, envelope)
        self.assertEqual(envelope["state"], "blocked", envelope)
        self.assertIn(envelope["diagnostic"], diagnostics, envelope)
        self.assertIsNone(envelope["result"], envelope)

    # CLI ------------------------------------------------------------------

    def cli(self, operation, *extra):
        """Run the CLI; a bare parser rejection is reported as exit 2 with no envelope."""
        try:
            return self.fx.cli(operation, *extra)
        except AssertionError:
            return 2, None, ""

    # Ledger and scope helpers --------------------------------------------

    def bound(self):
        return self.fx.bound_event()

    def scope_of(self, value):
        return value[len(SCOPE) + 1:] if value.startswith(SCOPE + "/") else value

    def scope_dir(self):
        return self.fx.repo / SCOPE

    def owned(self, relative):
        return self.scope_of(relative) in self.fx.journal()["owned"]

    def owned_digest(self, relative):
        return self.fx.journal()["owned"].get(self.scope_of(relative))

    def record(self, relative):
        return json.loads((self.scope_dir() / self.scope_of(relative)).read_text(encoding="utf-8"))

    def row(self, event_id):
        return self.fx.event(event_id)

    def authority(self, event_id):
        return self.record(self.row(event_id)["authority_path"])

    def authority_bytes(self, event_id):
        return (self.scope_dir() / self.row(event_id)["authority_path"]).read_bytes()

    def row_path(self, event_id, key):
        """The on-disk path of one ledger pointer, scope-relative or root-prefixed."""
        return self.scope_dir() / self.scope_of(self.row(event_id)[key])

    def row_bytes(self, event_id, key):
        return self.row_path(event_id, key).read_bytes()

    def approved(self, kind="standalone", subject=FEATURE, re_review_of=None, outcome="clean", inventory=(), approve=None):
        """A complete event plus the fixture observer that produced it.

        `approve` defaults to whether this case's manifest requires a human reviewer.
        """
        observer = ef.FixtureObserver()
        event_id = self.fx.completed_event(
            observer, outcome=outcome, inventory=list(inventory), kind=kind,
            subject=subject, re_review_of=re_review_of, approve=self.human if approve is None else approve,
        )
        return event_id, observer

    def ledger_text(self):
        return self.fx.ledger_bytes().decode("utf-8")

    def tail_from(self, line):
        text = self.ledger_text()
        return text[text.rindex(line):]

    def block_lines(self, name):
        """The indented body lines of one top-level ledger block."""
        lines = self.ledger_text().splitlines()
        start = None
        for index, line in enumerate(lines):
            if line == name + ":":
                start = index + 1
                break
        if start is None:
            return None
        body = []
        for line in lines[start:]:
            if line and not line.startswith(" "):
                break
            body.append(line)
        return body

    def counts(self):
        """The derived review counters as written."""
        values = {}
        for line in self.block_lines("review_counts") or []:
            key, _, raw = line.strip().partition(": ")
            if not raw:
                continue
            values[key] = int(raw) if raw.isdigit() else raw
        return values

    def dispositions(self):
        """The current finding disposition rows as written."""
        rows = []
        for line in self.block_lines("finding_dispositions") or []:
            stripped = line.strip()
            if stripped.startswith("- "):
                rows.append({})
            elif not rows:
                continue
            key, _, raw = stripped.lstrip("- ").partition(": ")
            rows[-1][key] = scalar(raw)
        return rows

    def disposition(self, fingerprint):
        matches = [row for row in self.dispositions() if row.get("fingerprint") == fingerprint]
        self.assertEqual(len(matches), 1, matches)
        return matches[0]

    def gate(self):
        """The review_gate block as written."""
        values = {}
        for line in self.block_lines("review_gate") or []:
            key, _, raw = line.strip().partition(": ")
            values[key] = None if raw == "null" else raw
        return values

    def mirrored(self, event_id, dest="verification/restored"):
        """The scope-relative paths fx.restore copies for one event (mirrors its selection)."""
        row = self.row(event_id)
        paths = [self.scope_of(row["result_path"])]
        paths += [
            row[key] for key in
            ("manifest_path", "dispatch_receipt_path", "authority_path", "approval_path")
            if row.get(key)
        ]
        return [dest + "/members/" + path for path in paths]

    # Seams ----------------------------------------------------------------

    def patch_now(self, seconds):
        """Shift the module clock so canonical timestamps stay reapable."""
        original = ef.events.now
        self.addCleanup(lambda: setattr(ef.events, "now", original))
        ef.events.now = lambda: shift(original(), seconds)
        return original

    def break_ledger(self):
        """Fail the next ledger replace, then restore the real seam."""
        original = ef.events.replace_ledger
        self._ledger_original = original

        def explode(path, text):
            ef.events.replace_ledger = original
            raise RuntimeError("ledger replace interrupted")

        ef.events.replace_ledger = explode
        self.addCleanup(lambda: setattr(ef.events, "replace_ledger", original))
        return original

    def heal_ledger(self):
        """Restore the real ledger seam after an intentionally interrupted write."""
        ef.events.replace_ledger = self._ledger_original


class AuthorityComplete(AuthorityCase):
    """`complete` publishes the reviewer bytes, seals authority, and closes the row."""

    def started(self, observer, kind="standalone"):
        """Allocate, bind, and dispatch one event; returns its id and worker handle."""
        code, envelope = self.fx.allocate(kind)
        self.assert_ok(code, envelope)
        event_id = envelope["event_id"]
        code, envelope = self.fx.bind(event_id, self.fx.collect(event_id)["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_ok(code, envelope)
        return event_id, observer.last_handle()

    def complete(self, observer, event_id, key=None, *extra):
        return self.fx.run("complete", "--event", event_id, "--body-source", key or body_source(event_id), *extra, observer=observer)

    # Happy path -----------------------------------------------------------

    def test_completion_binds_result_bytes_and_authority(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body("clean", [ef.finding("fp-a", "P3")], TAIL)
        key = body_source(event_id)
        self.fx.write(SCOPE + "/" + key, body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_ok(code, envelope)

        row = self.row(event_id)
        result = envelope["result"]
        self.assertEqual(row["state"], "complete", row)
        self.assertEqual(row["outcome"], "clean", row)
        self.assertEqual(row["reviewed_head"], self.fx.head, row)
        self.assertEqual(result["result_path"], row["result_path"])
        self.assertEqual(result["finding_inventory"], [ef.finding("fp-a", "P3")], result)
        self.assertEqual(result["outcome"], "clean")
        self.assertEqual(row["result_sha256"], self.owned_digest(row["result_path"]))
        self.assertIn("fp-a", row["finding_inventory"])

        published = (self.scope_dir() / self.scope_of(row["result_path"])).read_bytes()
        metadata = json.loads(published.split(b"\n", 1)[0].decode("utf-8"))
        self.assertEqual(metadata, wrapper_metadata(event_id, body, self.fx.head), metadata)
        self.assertEqual(metadata["body_length"], len(body))
        self.assertEqual(published, wrapper_bytes(metadata, body))
        # The reviewer's bytes survive verbatim, including a delimiter-like tail line.
        self.assertTrue(published.endswith(TAIL))

        authority = self.authority(event_id)
        self.assertEqual(authority["schema"], AUTHORITY_SCHEMA, authority)
        self.assertEqual(set(authority), set(AUTHORITY_KEYS) | {"schema", "native_profile", "sealed_at"}, authority)
        self.assertEqual(authority["event_id"], event_id)
        self.assertEqual(authority["reviewed_head"], self.fx.head)
        self.assertEqual(authority["worker_handle"], handle)
        self.assertEqual(authority["returned_body_sha256"], ef.sha256(body))
        self.assertEqual(authority["stage_results_sha256"], STAGE_SHA)
        self.assertEqual(authority["manifest_sha256"], row["manifest_sha256"])
        self.assertEqual(authority["dispatch_receipt_sha256"], row["dispatch_receipt_sha256"])
        for field in ("approval_request_sha256", "approval_receipt_sha256", "approval_sha256"):
            self.assertIsNone(authority[field], field)
        self.assertEqual(row["authority_sha256"], self.owned_digest(row["authority_path"]))
        self.assertTrue(self.owned(row["authority_path"]))
        self.assertEqual(row["authority_path"], "reviews/authority/" + event_id.replace(":", "-") + ".json")

        counts = self.counts()
        self.assertEqual(counts["standalone_passes"], 1, counts)
        self.assertEqual(counts["completeness"], "exact", counts)
        self.assertEqual(counts["unit_passes"], 0, counts)
        self.assertEqual(
            self.ledger_text().count("review-event: complete " + event_id), 1, self.ledger_text()
        )
        self.assertEqual(self.dispositions(), [])

    # Refusals -------------------------------------------------------------

    def test_completion_without_an_observer_is_unavailable(self):
        observer = ef.FixtureObserver()
        event_id, _ = self.started(observer)
        self.fx.write(SCOPE + "/" + body_source(event_id), "x")
        code, envelope, _ = self.cli("complete", "--event", event_id, "--body-source", body_source(event_id))
        self.assert_blocked(code, envelope, "observer-unavailable")

    def test_missing_body_source_is_required(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        observer.return_body(handle, ef.review_body())
        code, envelope = self.fx.run("complete", "--event", event_id, observer=observer)
        self.assert_blocked(code, envelope, "body-source-required")

    def test_unreturned_body_is_unobserved(self):
        observer = ef.FixtureObserver()
        event_id, _ = self.started(observer)
        self.fx.write(SCOPE + "/" + body_source(event_id), ef.review_body().decode("utf-8"))
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "body-unobserved")

    def test_different_body_bytes_are_mismatched(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        self.fx.write(SCOPE + "/" + body_source(event_id), ef.review_body().decode("utf-8"))
        observer.return_body(handle, ef.review_body(outcome="actionable"))
        observer.record_run(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "body-mismatch")

    def test_body_never_returned_by_the_worker_is_unobserved(self):
        observer = BodylessWorker()
        event_id, handle = self.started(observer)
        self.fx.write(SCOPE + "/" + body_source(event_id), ef.review_body().decode("utf-8"))
        observer.record_run(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "body-unobserved")

    def test_unknown_outcome_is_invalid(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body("maybe")
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "review-body-invalid")

    def test_duplicate_fingerprint_is_invalid(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body("actionable", [ef.finding("fp-a", "P1"), ef.finding("fp-a", "P2")])
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "review-body-invalid")

    def test_missing_run_observation_blocks(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body()
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "run-observation-missing")

    def test_authority_record_with_extra_key_blocks(self):
        for offender in (ExtraKeyAuthority, ForeignAuthority, ProfilelessAuthority):
            observer = offender()
            with self.subTest(observer=offender.__name__):
                event_id, handle = self.started(observer)
                body = ef.review_body()
                self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
                observer.return_body(handle, body)
                observer.record_run(handle)
                code, envelope = self.complete(observer, event_id)
                self.assert_blocked(code, envelope, "authority-invalid")
                row = self.row(event_id)
                self.assertEqual(row["state"], "started", row)
                self.assertIsNone(row["authority_path"])
                self.assertEqual(self.counts()["standalone_passes"], 0)
                observer.kill(handle)

    def test_dead_worker_is_unavailable(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body()
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        observer.kill(handle)
        code, envelope = self.complete(observer, event_id)
        self.assert_blocked(code, envelope, "worker-unavailable")

    def test_unknown_event_is_refused(self):
        observer = ef.FixtureObserver()
        self.bound()
        code, envelope = self.fx.run("complete", "--event", "standalone:fx:9", observer=observer)
        self.assert_blocked_any(code, envelope, ("event-not-started", "event-unknown"))

    # Replay and integrity -------------------------------------------------

    def test_second_completion_is_reused(self):
        observer = ef.FixtureObserver()
        event_id = self.fx.completed_event(observer)
        row = self.row(event_id)
        before = self.ledger_text()
        code, envelope = self.complete(observer, event_id)
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(envelope["result"]["result_sha256"], row["result_sha256"])
        self.assertEqual(self.ledger_text(), before)

    def test_deleted_result_reports_integrity(self):
        observer = ef.FixtureObserver()
        event_id = self.fx.completed_event(observer)
        (self.scope_dir() / self.scope_of(self.row(event_id)["result_path"])).unlink()
        code, envelope = self.complete(observer, event_id, body_source(event_id))
        self.assert_blocked(code, envelope, "review-event-integrity")
        self.assertIn("completed review result missing", envelope["detail"], envelope)

    def test_tampered_result_reports_digest_mismatch(self):
        observer = ef.FixtureObserver()
        event_id = self.fx.completed_event(observer)
        path = self.scope_dir() / self.scope_of(self.row(event_id)["result_path"])
        path.write_bytes(path.read_bytes() + b"tampered\n")
        code, envelope = self.complete(observer, event_id, body_source(event_id))
        self.assert_blocked(code, envelope, "review-event-integrity")
        self.assertIn("completed review digest mismatch", envelope["detail"], envelope)

    # Interrupted completion ----------------------------------------------

    def test_interrupted_completion_leaves_one_recoverable_row(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body("actionable", [ef.finding("fp-a", "P1")])
        key = body_source(event_id)
        self.fx.write(SCOPE + "/" + key, body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        before = self.ledger_text()
        self.break_ledger()
        with self.assertRaises(RuntimeError):
            self.complete(observer, event_id)
        row = self.row(event_id)
        self.assertEqual(row["state"], "started", row)
        self.assertIsNone(row["authority_path"], row)
        self.assertEqual(row["result_sha256"], None, row)
        self.assertEqual(self.counts()["standalone_passes"], 0)
        self.assertTrue(self.owned(row["result_path"]), self.fx.scope_entries())
        # Only the evidence log was left untouched: the failed transition wrote nothing.
        self.assertEqual(self.ledger_text(), before)

    def test_resume_adopts_the_published_result(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body("actionable", [ef.finding("fp-a", "P1")])
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        self.break_ledger()
        with self.assertRaises(RuntimeError):
            self.complete(observer, event_id)
        code, envelope = self.fx.run("complete", "--event", event_id, observer=observer)
        self.assert_ok(code, envelope)
        row = self.row(event_id)
        self.assertEqual(row["state"], "complete", row)
        self.assertEqual(row["outcome"], "actionable", row)
        self.assertIn("fp-a", row["finding_inventory"])
        self.assertEqual(envelope["result"]["finding_inventory"], [ef.finding("fp-a", "P1")], envelope)
        self.assertEqual(self.owned_digest(row["result_path"]), row["result_sha256"])
        self.assertTrue(self.owned(row["authority_path"]))

    def test_resume_refuses_a_different_body_source(self):
        observer = ef.FixtureObserver()
        event_id, handle = self.started(observer)
        body = ef.review_body()
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(handle, body)
        observer.record_run(handle)
        self.break_ledger()
        with self.assertRaises(RuntimeError):
            self.complete(observer, event_id)
        other = ".tmp/body-other.md"
        self.fx.write(SCOPE + "/" + other, ef.review_body(outcome="blocked").decode("utf-8"))
        code, envelope = self.complete(observer, event_id, other)
        self.assert_blocked_any(code, envelope, ("review-event-conflict", "body-mismatch"))


class AuthorityReReview(AuthorityCase):
    """`verify-re-review` retires an actionable source's findings in one ledger write."""

    def test_verifying_re_review_marks_the_source_finding_fixed(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="clean", re_review_of=source)
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["source_event"], source, envelope)
        self.assertEqual(envelope["result"]["fixed_fingerprints"], ["fp-a"], envelope)
        self.assertEqual(envelope["result"]["derived_counts"]["findings_fixed"], 1, envelope)
        row = self.disposition("fp-a")
        self.assertEqual(row["status"], "fixed", row)
        self.assertEqual(row["severity"], "P1", row)
        self.assertEqual(row["introduced_by"], source, row)
        self.assertEqual(row["resolved_by"], review, row)
        self.assertIsNone(row["rationale"], row)
        self.assertEqual(self.counts()["findings_fixed"], 1)
        self.assertEqual(self.counts()["unit_passes"], 2)

    def test_re_review_that_still_reports_the_finding_blocks(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="actionable", re_review_of=source, inventory=[ef.finding("fp-a", "P1")])
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_blocked(code, envelope, "finding-still-present")
        self.assertIn("fp-a", envelope["detail"], envelope)
        self.assertEqual(self.dispositions(), [])

    def test_an_event_without_a_source_is_not_a_re_review(self):
        event, _ = self.approved(kind="unit", outcome="clean")
        code, envelope, _ = self.cli("verify-re-review", "--event", event)
        self.assert_blocked(code, envelope, "re-review-source-mismatch")
        self.assertIn(event, envelope["detail"], envelope)

    def test_declared_re_review_without_a_deferral_blocks(self):
        event, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P2")])
        code, envelope, _ = self.cli("verify-re-review", "--event", event)
        self.assert_blocked(code, envelope, "re-review-source-mismatch")

    def test_repeating_the_re_review_is_reused(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="clean", re_review_of=source)
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_ok(code, envelope)
        written = self.ledger_text()
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(envelope["result"]["fixed_fingerprints"], ["fp-a"], envelope)
        self.assertEqual(self.ledger_text(), written)
        self.assertEqual(self.counts()["findings_fixed"], 1)

    def test_a_fix_event_cannot_carry_a_re_review(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        code, envelope = self.fx.allocate("fix", FEATURE, None, "--source-review-event", source)
        self.assert_ok(code, envelope)
        fix = envelope["event_id"]
        observer = ef.FixtureObserver()
        code, envelope = self.fx.bind(fix, self.fx.collect(fix)["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.fx.dispatch(fix, observer)
        self.assert_ok(code, envelope)
        body = ef.review_body("clean", [ef.finding("fp-a", "P1")])
        self.fx.write(SCOPE + "/" + body_source(fix), body.decode("utf-8"))
        observer.return_body(observer.last_handle(), body)
        observer.record_run(observer.last_handle())
        code, envelope = self.fx.run(
            "complete", "--event", fix, "--body-source", body_source(fix), observer=observer,
        )
        self.assert_ok(code, envelope)
        code, envelope, _ = self.cli("verify-re-review", "--event", fix)
        self.assert_blocked(code, envelope, "re-review-source-mismatch")

    def test_an_unowned_legacy_adoption_is_refused(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="clean", re_review_of=source)
        code, envelope, _ = self.cli("verify-re-review", "--event", review, "--legacy-adoption", "reviews/adoptions/none.json")
        self.assert_blocked(code, envelope, "legacy-adoption-invalid")
        self.assertEqual(self.dispositions(), [])

    def test_interrupted_fixed_write_leaves_the_source_disposition_untouched(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="clean", re_review_of=source)
        before = self.ledger_text()
        self.break_ledger()
        with self.assertRaises(RuntimeError):
            self.fx.run("verify-re-review", "--event", review)
        self.assertEqual(self.ledger_text(), before)
        self.assertEqual(self.dispositions(), [])
        self.assertEqual(self.counts()["findings_fixed"], 0)
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.disposition("fp-a")["status"], "fixed")


class AuthorityDefer(AuthorityCase):
    """`defer` records one terminal deferral row and re-derives the counters."""

    def actionable(self, inventory):
        return self.approved(kind="standalone", outcome="actionable", inventory=list(inventory))

    def test_deferring_a_p3_records_a_terminal_row(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked in ISSUE-7")
        self.assert_ok(code, envelope)
        self.assertEqual(envelope["result"]["fingerprint"], "fp-a", envelope)
        self.assertEqual(envelope["result"]["status"], "deferred", envelope)
        self.assertEqual(envelope["result"]["original_severity"], "P3", envelope)
        self.assertEqual(envelope["result"]["derived_counts"]["findings_deferred"], 1, envelope)
        row = self.disposition("fp-a")
        self.assertEqual(row["status"], "deferred", row)
        self.assertEqual(row["severity"], "P3", row)
        self.assertEqual(row["introduced_by"], event, row)
        self.assertEqual(row["resolved_by"], event, row)
        self.assertEqual(row["rationale"], "tracked in ISSUE-7", row)
        self.assertEqual(self.counts()["findings_deferred"], 1)
        self.assertEqual(self.counts()["standalone_passes"], 1)
        # One transition, one Log line, and no result publication.
        self.assertEqual(self.ledger_text().count("review-event: defer " + event), 1, self.ledger_text())
        self.assertEqual(self.gate(), {"event_id": None, "head": None})

    def test_an_empty_reason_is_an_argument_error(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "   ")
        self.assert_exit_two(code, envelope)
        self.assertEqual(self.dispositions(), [])

    def test_an_unknown_fingerprint_is_refused(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-zzz", "--reason", "why")
        self.assert_blocked(code, envelope, "finding-unknown")
        self.assertIn("fp-zzz", envelope["detail"], envelope)
        self.assertEqual(self.dispositions(), [])

    def test_an_incomplete_event_cannot_defer(self):
        observer = ef.FixtureObserver()
        event_id, _ = self.bound_with_observer(observer)
        code, envelope, _ = self.cli("defer", "--event", event_id, "--fingerprint", "fp-a", "--reason", "why")
        self.assert_blocked(code, envelope, "event-not-complete")
        self.assertEqual(self.dispositions(), [])

    def bound_with_observer(self, observer):
        code, envelope = self.fx.allocate("standalone")
        self.assert_ok(code, envelope)
        event_id = envelope["event_id"]
        code, envelope = self.fx.bind(event_id, self.fx.collect(event_id)["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_ok(code, envelope)
        return event_id, observer

    def test_repeating_the_same_deferral_is_reused(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        written = self.ledger_text()
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(envelope["result"]["derived_counts"]["findings_deferred"], 1, envelope)
        self.assertEqual(self.ledger_text(), written)

    def test_a_different_reason_conflicts_with_the_recorded_deferral(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        written = self.ledger_text()
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "wontfix")
        self.assert_blocked(code, envelope, "disposition-conflict")
        self.assertEqual(self.ledger_text(), written)

    def test_a_fixed_finding_is_terminal(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        review, _ = self.approved(kind="unit", outcome="clean", re_review_of=source)
        code, envelope, _ = self.cli("verify-re-review", "--event", review)
        self.assert_ok(code, envelope)
        code, envelope, _ = self.cli("defer", "--event", review, "--fingerprint", "fp-a", "--reason", "later")
        self.assert_blocked(code, envelope, "finding-fixed-terminal")
        self.assertEqual(self.disposition("fp-a")["status"], "fixed")
        self.assertEqual(self.counts()["findings_deferred"], 0)

    def test_defer_has_no_fixed_option(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli(
            "defer", "--event", event, "--fingerprint", "fp-a", "--reason", "why", "--status", "fixed",
        )
        self.assert_exit_two(code, envelope)
        self.assertEqual(self.dispositions(), [])

    def test_a_fix_event_cannot_change_a_disposition(self):
        source, _ = self.approved(kind="unit", outcome="actionable", inventory=[ef.finding("fp-a", "P3")])
        fix = self.fix_event(source)
        code, envelope, _ = self.cli("defer", "--event", fix, "--fingerprint", "fp-a", "--reason", "why")
        self.assert_blocked(code, envelope, "re-review-source-mismatch")
        self.assertEqual(self.dispositions(), [])

    def fix_event(self, source):
        code, envelope = self.fx.allocate("fix", FEATURE, None, "--source-review-event", source)
        self.assert_ok(code, envelope)
        event_id = envelope["event_id"]
        observer = ef.FixtureObserver()
        code, envelope = self.fx.bind(event_id, self.fx.collect(event_id)["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_ok(code, envelope)
        body = ef.review_body("actionable", [ef.finding("fp-a", "P3")])
        self.fx.write(SCOPE + "/" + body_source(event_id), body.decode("utf-8"))
        observer.return_body(observer.last_handle(), body)
        observer.record_run(observer.last_handle())
        code, envelope = self.fx.run(
            "complete", "--event", event_id, "--body-source", body_source(event_id), observer=observer,
        )
        self.assert_ok(code, envelope)
        return event_id

    def test_interrupted_defer_write_leaves_the_ledger_untouched(self):
        event, _ = self.actionable([ef.finding("fp-a", "P3")])
        before = self.ledger_text()
        self.break_ledger()
        with self.assertRaises(RuntimeError):
            self.fx.run("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assertEqual(self.ledger_text(), before)
        self.assertEqual(self.dispositions(), [])
        self.assertEqual(self.counts()["findings_deferred"], 0)
        code, envelope, _ = self.cli("defer", "--event", event, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(self.disposition("fp-a")["status"], "deferred")


class AuthorityGate(AuthorityCase):
    """`set-gate`/`verify-gate`: every local check runs first; without an anchor, custody fails closed."""

    def gated(self, outcome="clean", inventory=(), kind="standalone", approve=None):
        """A complete event plus its restored generation directory."""
        event_id, _ = self.approved(kind=kind, outcome=outcome, inventory=list(inventory), approve=approve)
        dest = self.fx.restore(event_id)
        self.assertEqual(dest, "verification/restored")
        return event_id, dest

    def assert_no_gate_write(self, event_id, dest, operation="set-gate", diagnostic="custody-unproved"):
        """Both gate operations block at custody with the ledger byte-identical."""
        before = self.ledger_text()
        code, envelope, _ = self.cli(operation, "--event", event_id, "--restored", dest)
        self.assert_blocked(code, envelope, diagnostic)
        self.assertIsNone(envelope["result"], envelope)
        self.assertEqual(self.ledger_text(), before)
        self.assertEqual(self.gate(), {"event_id": None, "head": None})
        return envelope

    def test_a_verified_generation_still_lacks_custody(self):
        event_id, dest = self.gated()
        envelope = self.assert_no_gate_write(event_id, dest)
        self.assertIn("no independent custody anchor", envelope["detail"], envelope)
        envelope = self.assert_no_gate_write(event_id, dest, operation="verify-gate")
        self.assertIn("no independent custody anchor", envelope["detail"], envelope)

    def test_a_custody_block_is_not_reused(self):
        event_id, dest = self.gated()
        code, envelope, _ = self.cli("set-gate", "--event", event_id, "--restored", dest)
        self.assert_blocked(code, envelope, "custody-unproved")
        self.assertFalse(envelope["reused"], envelope)

    def test_an_incomplete_event_is_checked_first(self):
        code, envelope = self.fx.allocate("standalone")
        self.assert_ok(code, envelope)
        self.assert_no_gate_write(envelope["event_id"], "verification/restored", diagnostic="event-not-complete")

    def test_a_unit_event_cannot_gate(self):
        event_id, dest = self.gated(kind="unit")
        self.assert_no_gate_write(event_id, dest, diagnostic="gate-kind-invalid")

    def test_a_non_clean_outcome_cannot_gate(self):
        event_id, dest = self.gated(outcome="actionable", inventory=[ef.finding("fp-a", "P3")])
        self.assert_no_gate_write(event_id, dest, diagnostic="gate-not-clean")

    def test_a_blocked_outcome_cannot_gate(self):
        event_id, dest = self.gated(outcome="blocked")
        self.assert_no_gate_write(event_id, dest, diagnostic="gate-not-clean")

    def test_a_head_moved_after_completion_is_stale(self):
        event_id, dest = self.gated()
        ef.git(self.fx.repo, "commit", "-q", "--allow-empty", "-m", "later")
        self.assert_no_gate_write(event_id, dest, diagnostic="stale-head")

    def test_an_undisposed_finding_is_actionable(self):
        event_id, dest = self.gated(inventory=[ef.finding("fp-a", "P2")])
        envelope = self.assert_no_gate_write(event_id, dest, diagnostic="finding-actionable")
        self.assertIn("fp-a", envelope["detail"], envelope)

    def test_a_deferred_p3_is_tolerated(self):
        event_id, dest = self.gated(inventory=[ef.finding("fp-a", "P3")])
        code, envelope, _ = self.cli("defer", "--event", event_id, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        self.assert_no_gate_write(event_id, dest)

    def test_a_deferred_p2_stays_actionable(self):
        event_id, dest = self.gated(inventory=[ef.finding("fp-a", "P2")])
        code, envelope, _ = self.cli("defer", "--event", event_id, "--fingerprint", "fp-a", "--reason", "tracked")
        self.assert_ok(code, envelope)
        self.assert_no_gate_write(event_id, dest, diagnostic="finding-actionable")

    def test_a_deferral_without_a_rationale_is_actionable(self):
        event_id, dest = self.gated(inventory=[ef.finding("fp-a", "P3")])
        self.assert_no_gate_write(event_id, dest, diagnostic="finding-actionable")

    def test_a_tampered_authority_record_is_invalid(self):
        event_id, dest = self.gated()
        row = self.row(event_id)
        target = self.scope_dir() / row["authority_path"]
        record = json.loads(target.read_text())
        record["reviewed_head"] = "0" * 40
        target.write_text(json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        self.assert_no_gate_write(event_id, dest, diagnostic="authority-invalid")

    def test_a_missing_restored_copy_is_a_mismatch(self):
        event_id, dest = self.gated()
        mirror = self.mirrored(event_id, dest)
        (self.scope_dir() / mirror[0]).unlink()
        self.assert_no_gate_write(event_id, dest, diagnostic="restored-mismatch")

    def test_an_altered_restored_copy_is_a_mismatch(self):
        event_id, dest = self.gated()
        row = self.row(event_id)
        copy = self.scope_dir() / dest / "members" / row["authority_path"]
        copy.write_bytes(copy.read_bytes() + b"\n")
        self.assert_no_gate_write(event_id, dest, diagnostic="restored-mismatch")

    def test_a_restored_path_outside_the_scope_is_an_argument_error(self):
        event_id, _ = self.gated()
        code, envelope, _ = self.cli("set-gate", "--event", event_id, "--restored", "..")
        self.assert_argument_error(code, envelope)
        self.assertEqual(self.gate(), {"event_id": None, "head": None})

    def test_an_absolute_restored_path_is_an_argument_error(self):
        event_id, _ = self.gated()
        code, envelope, _ = self.cli("set-gate", "--event", event_id, "--restored", "/tmp/restored")
        self.assert_argument_error(code, envelope)

    def test_an_empty_restored_path_is_an_argument_error(self):
        event_id, _ = self.gated()
        code, envelope, _ = self.cli("set-gate", "--event", event_id, "--restored", "")
        self.assert_exit_two(code, envelope)

    def test_a_gate_never_runs_a_ledger_replace(self):
        event_id, dest = self.gated()
        calls = []
        original = ef.events.replace_ledger

        def refuse(path, text):
            calls.append(text)
            raise AssertionError("gate operations must not replace the ledger")

        ef.events.replace_ledger = refuse
        try:
            self.assert_no_gate_write(event_id, dest)
            self.assert_no_gate_write(event_id, dest, operation="verify-gate")
        finally:
            ef.events.replace_ledger = original
        self.assertEqual(calls, [])


class AuthorityGateHuman(AuthorityGate):
    """The same fail-closed gate on a human-class event, which needs a consumed approval."""

    human = True

    def test_a_missing_user_approval_blocks_before_custody(self):
        event_id, _ = self.approved(outcome="clean", approve=False)
        dest = self.fx.restore(event_id)
        self.assert_no_gate_write(event_id, dest, diagnostic="approval-required")

    def test_an_approved_human_event_still_lacks_custody(self):
        event_id, dest = self.gated()
        row = self.row(event_id)
        self.assertTrue(row["approval_path"], row)
        envelope = self.assert_no_gate_write(event_id, dest)
        self.assertIn("no independent custody anchor", envelope["detail"], envelope)

    def test_a_missing_restored_approval_is_a_mismatch(self):
        event_id, dest = self.gated()
        row = self.row(event_id)
        (self.scope_dir() / dest / "members" / row["approval_path"]).unlink()
        self.assert_no_gate_write(event_id, dest, diagnostic="restored-mismatch")


class AnchoredGate(unittest.TestCase):
    """`set-gate`/`verify-gate` with an anchored, exported, and freshly restored generation (U4)."""

    human = False

    def setUp(self):
        import custody_fixture as cf
        self.cf = cf
        self.custody = cf.CustodyFixture(human=self.human)
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.observer = ef.FixtureObserver()

    def anchored(self, restored="verification/restored"):
        event_id = self.custody.completed(self.observer, approve=self.human)
        generation = self.custody.custody_chain(event_id, self.observer, restored)
        return event_id, generation, restored

    def gate(self, operation, event_id, restored):
        return self.fx.run(operation, "--event", event_id, "--restored", restored)

    def stored_gate(self):
        text = self.fx.ledger_bytes().decode("utf-8").split("---", 2)[1]
        block = text[text.index("review_gate:\n"):].splitlines()[1:3]
        return dict(line.strip().split(": ", 1) for line in block)

    def test_an_anchored_restored_generation_persists_the_gate(self):
        event_id, generation, restored = self.anchored()
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(envelope["result"], {"event_id": event_id, "head": self.fx.head, "generation_sha256": generation})
        self.assertEqual(self.stored_gate(), {"event_id": event_id, "head": self.fx.head})
        code, envelope = self.gate("verify-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["result"]["generation_sha256"], generation)

    def test_a_repeated_set_gate_reuses_without_a_write(self):
        event_id, _, restored = self.anchored()
        self.assertEqual(self.gate("set-gate", event_id, restored)[0], 0)
        before = self.fx.ledger_bytes()
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_verify_gate_without_a_persisted_gate_is_gate_absent(self):
        event_id, _, restored = self.anchored()
        before = self.fx.ledger_bytes()
        code, envelope = self.gate("verify-gate", event_id, restored)
        self.assertEqual((code, envelope["diagnostic"]), (1, "gate-absent"), envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_anchored_custody_survives_observer_exit(self):
        event_id, generation, restored = self.anchored()
        self.observer.kill(self.observer.last_handle())
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["result"]["generation_sha256"], generation)

    def test_an_unanchored_archive_stays_custody_unproved(self):
        event_id = self.custody.completed(self.observer, approve=self.human)
        generation = self.custody.archive(event_id)["generation_sha256"]
        self.custody.export(generation)
        self.custody.restore(generation, self.fx.repo / ef.SCOPE / "verification/restored")
        before = self.fx.ledger_bytes()
        code, envelope = self.gate("set-gate", event_id, "verification/restored")
        self.assertEqual((code, envelope["diagnostic"]), (1, "custody-unproved"), envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_a_missing_profile_bundle_blocks_acceptance(self):
        event_id, generation, restored = self.anchored()
        (self.custody.bundle_root / (generation + ".bundle")).unlink()
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual((code, envelope["diagnostic"]), (1, "custody-unproved"), envelope)
        self.assertEqual(self.stored_gate(), {"event_id": "null", "head": "null"})

    def test_an_extra_restored_file_is_a_mismatch(self):
        event_id, _, restored = self.anchored()
        (self.fx.repo / ef.SCOPE / restored / "members" / "planted.txt").write_bytes(b"x\n")
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual((code, envelope["diagnostic"]), (1, "restored-mismatch"), envelope)

    def test_a_head_change_after_the_gate_fails_verification(self):
        event_id, _, restored = self.anchored()
        self.assertEqual(self.gate("set-gate", event_id, restored)[0], 0)
        ef.git(self.fx.repo, "commit", "-q", "--allow-empty", "-m", "later")
        code, envelope = self.gate("verify-gate", event_id, restored)
        self.assertEqual((code, envelope["diagnostic"]), (1, "stale-head"), envelope)


class AnchoredGateHuman(AnchoredGate):
    """A human-class generation also carries its consumed USER approval."""

    human = True

    def test_the_generation_holds_the_approval_record(self):
        event_id, generation, restored = self.anchored()
        approval = self.fx.event(event_id)["approval_path"]
        self.assertTrue((self.fx.repo / ef.SCOPE / restored / "members" / approval).is_file())
        paths = [item["path"] for item in json.loads((self.fx.repo / ef.SCOPE / restored / "generation.json").read_bytes())["members"]]
        self.assertIn(approval, paths)
    def test_persisted_human_gate_expires_at_the_request_boundary(self):
        event_id, _, restored = self.anchored()
        code, envelope = self.gate("set-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)
        request = self.fx.event(event_id)["approval_request_path"]
        record = json.loads((self.fx.repo / ef.SCOPE / request).read_bytes())

        original = ef.events.now
        self.addCleanup(setattr, ef.events, "now", original)
        ef.events.now = lambda: shift(record["expires_at"], -1)
        code, envelope = self.gate("verify-gate", event_id, restored)
        self.assertEqual(code, 0, envelope)

        before = self.fx.ledger_bytes()
        ef.events.now = lambda: record["expires_at"]
        code, envelope = self.gate("verify-gate", event_id, restored)
        self.assertEqual((code, envelope.get("diagnostic")), (1, "approval-expired"), envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)


class SealingObserver(ef.FixtureObserver):
    """A protocol fixture whose authority record can change between seals.

    `native_profile` stands for the runtime identity a real observer would report;
    `sealed_at` is the moment of sealing and must not affect adoption.
    """

    def __init__(self, profile="fixture-profile", clock=False, **kwargs):
        super().__init__(**kwargs)
        self.profile = profile
        self.clock = clock
        self.ticks = itertools.count()

    async def seal_authority(self, binding):
        record = await super().seal_authority(binding)
        record["native_profile"] = self.profile
        if self.clock:
            record["sealed_at"] = "2026-09-24T00:00:%02dZ" % next(self.ticks)
        return record


class AuthorityRegression(AuthorityCase):
    """Regressions for findings the reviewer raised against the U2.3 operations."""

    def spawn(self, observer, body=None):
        """Allocate, bind, dispatch, and record a return for one event."""
        code, envelope = self.fx.allocate()
        self.assert_ok(code, envelope)
        event_id = envelope["event_id"]
        code, envelope = self.fx.bind(event_id, self.fx.collect(event_id)["manifest_path"])
        self.assert_ok(code, envelope)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_ok(code, envelope)
        payload = ef.review_body("clean", []) if body is None else body
        self.fx.write(SCOPE + "/.tmp/regression.md", payload.decode("utf-8"))
        observer.return_body(observer.last_handle(), payload)
        observer.record_run(observer.last_handle())
        return event_id, ".tmp/regression.md"

    def complete(self, event_id, observer, body_source=".tmp/regression.md"):
        return self.fx.run("complete", "--event", event_id, "--body-source", body_source, observer=observer)

    def publish_as_user(self, source, target):
        """Publish one file through the ordinary publisher, as any worker could."""
        return subprocess.run(
            [sys.executable, str(ef.INIT_CLI), "publish", "--repo", str(self.fx.repo),
             "--progress-path", PROGRESS, "--source", source, "--target", target],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )

    def interrupt_authority_publish(self):
        """Interrupt the ledger's authority publish once, then restore the seam."""
        real = ef.events.publish
        failure_env = ef.phase_artifact_core.FAILURE_ENV

        def publish(repo, progress_path, source, target, **kwargs):
            if "/reviews/authority/" in target:
                os.environ[failure_env] = "publish-after-final"
            try:
                return real(repo, progress_path, source, target, **kwargs)
            finally:
                os.environ.pop(failure_env, None)

        ef.events.publish = publish
        self.addCleanup(setattr, ef.events, "publish", real)

    def forged_adoption(self, source_id, **overrides):
        row = self.row(source_id)
        adoption = {
            "schema": ADOPTION_SCHEMA,
            "source_event": source_id,
            "result_path": row["result_path"],
            "result_sha256": row["result_sha256"],
            "reviewed_head": row["reviewed_head"],
            "outcome": "clean",
            "finding_inventory": [],
        }
        adoption.update(overrides)
        path = self.fx.write(SCOPE + "/.tmp/adoption.json",
                             json.dumps(adoption, sort_keys=True, separators=(",", ":")) + "\n")
        return path.relative_to(self.scope_dir()).as_posix()

    def test_an_adoption_cannot_replace_a_wrapper(self):
        """A forged legacy adoption must not overwrite a source's sealed inventory."""
        source, _ = self.approved(outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        re_review, _ = self.approved(outcome="actionable", inventory=[ef.finding("fp-a", "P1")], re_review_of=source)
        self.assert_blocked(*self.fx.run("verify-re-review", "--event", re_review)[:2], diagnostic="finding-still-present")

        adoption = self.forged_adoption(source)
        published = self.publish_as_user(SCOPE + "/.tmp/adoption.json", SCOPE + "/reviews/adoptions/forged.json")
        self.assertEqual(published.returncode, 0, published.stderr)
        self.assertTrue(self.owned("reviews/adoptions/forged.json"))

        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run("verify-re-review", "--event", re_review,
                                     "--legacy-adoption", "reviews/adoptions/forged.json")
        self.assert_blocked(code, envelope, "legacy-adoption-invalid")
        self.assertIn("valid sealed wrapper", envelope["detail"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertIsNone(self.row(source)["source_adoption_path"], self.row(source))

        code, envelope = self.fx.run("verify-re-review", "--event", re_review)
        self.assert_blocked(code, envelope, "finding-still-present")
        self.assertIsNone(self.row(source)["source_adoption_path"], self.row(source))

    def test_review_body_rejects_duplicate_manifest_keys(self):
        observer = ef.FixtureObserver()
        body = (
            b'{"schema":"review-body/v1","outcome":"blocked",'
            b'"finding_inventory":[{"fingerprint":"fp-p0","severity":"P0","source":"review-body"}],'
            b'"outcome":"clean","finding_inventory":[]}\nReviewer notes.\n'
        )
        event_id, _ = self.spawn(observer, body)
        before = self.fx.ledger_bytes()
        code, envelope = self.complete(event_id, observer)
        self.assert_blocked(code, envelope, "review-body-invalid")
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_review_body_requires_a_canonical_manifest_line(self):
        observer = ef.FixtureObserver()
        body = b'{ "schema": "review-body/v1", "outcome": "clean", "finding_inventory": [] }\nReviewer notes.\n'
        event_id, _ = self.spawn(observer, body)
        code, envelope = self.complete(event_id, observer)
        self.assert_blocked(code, envelope, "review-body-invalid")
        self.assertEqual(self.row(event_id)["state"], "started")

    def test_a_fingerprint_the_frontmatter_cannot_hold_is_rejected(self):
        observer = ef.FixtureObserver()
        event_id, body_source = self.spawn(observer, ef.review_body("actionable", [ef.finding("x---y", "P1")]))
        before = self.fx.ledger_bytes()
        code, envelope = self.complete(event_id, observer)
        self.assert_blocked(code, envelope, "review-body-invalid")
        self.assertEqual(self.fx.ledger_bytes(), before)
        row = self.row(event_id)
        self.assertEqual(row["state"], "started", row)
        self.assertIsNone(row["result_sha256"], row)
        self.assertIsNone(row["outcome"], row)

        observer.return_body(observer.last_handle(), ef.review_body("actionable", [ef.finding("fp-a", "P1")]))
        self.fx.write(SCOPE + "/.tmp/regression.md",
                      ef.review_body("actionable", [ef.finding("fp-a", "P1")]).decode("utf-8"))
        code, envelope = self.complete(event_id, observer)
        self.assert_ok(code, envelope)
        self.assertEqual(self.row(event_id)["state"], "complete")
        self.assertEqual([item["fingerprint"] for item in envelope["result"]["finding_inventory"]], ["fp-a"])

        code, envelope = self.fx.run("defer", "--event", event_id, "--fingerprint", "fp-a",
                                     "--reason", "accepted --- see ADR")
        self.assert_argument_error(code, envelope)
        self.assertIn("---", envelope["detail"], envelope)
        self.assertNotIn("fp-a", [row["fingerprint"] for row in self.dispositions()])

    def test_a_interrupted_authority_publish_is_recovered_by_resealing(self):
        """The pending write is adopted only when the live observer reseals the same binding."""
        observer = SealingObserver(clock=True)
        event_id, body_source = self.spawn(observer)
        self.interrupt_authority_publish()
        code, envelope = self.complete(event_id, observer, body_source)
        self.assert_blocked(code, envelope, "authority-invalid")
        self.assertIn("injected publish interruption", envelope["detail"], envelope)
        self.assertIsNone(self.row(event_id)["authority_path"], self.row(event_id))

        pending = list((self.scope_dir() / "reviews/authority").iterdir())
        self.assertEqual(len(pending), 1, pending)
        record = json.loads(pending[0].read_bytes())

        code, envelope = self.complete(event_id, observer, body_source)
        self.assert_ok(code, envelope)
        self.assertEqual(self.authority(event_id), record)
        self.assertEqual(self.row(event_id)["state"], "complete")
        self.assertEqual(self.row(event_id)["authority_sha256"], ef.sha256(self.authority_bytes(event_id)))

    def test_a_record_sealed_by_another_profile_is_still_rejected(self):
        observer = SealingObserver()
        event_id, body_source = self.spawn(observer)
        self.interrupt_authority_publish()
        code, envelope = self.complete(event_id, observer, body_source)
        self.assert_blocked(code, envelope, "authority-invalid")

        observer.profile = "other-profile"
        code, envelope = self.complete(event_id, observer, body_source)
        self.assert_blocked(code, envelope, "authority-invalid")
        self.assertIn("was not sealed by this observer", envelope["detail"], envelope)
        self.assertEqual(self.row(event_id)["state"], "started")
        self.assertIsNone(self.row(event_id)["authority_path"], self.row(event_id))

    def test_the_scope_root_is_not_a_restored_directory(self):
        event_id, _ = self.approved()
        for value in (".", "./"):
            code, envelope = self.fx.run("set-gate", "--event", event_id, "--restored", value)
            self.assert_argument_error(code, envelope)
            self.assertIn("scope-relative", envelope["detail"], envelope)
        self.assertEqual(self.gate(), {"event_id": None, "head": None})

    def rebind_result(self, event_id, payload):
        """Replace a result's bytes with a pre-wrapper artifact, keeping every digest consistent."""
        row = self.row(event_id)
        digest = ef.sha256(payload)
        (self.scope_dir() / self.scope_of(row["result_path"])).write_bytes(payload)

        journal_path = self.scope_dir() / ef.phase_artifact_core.JOURNAL_NAME
        journal = self.fx.journal()
        journal["owned"][self.scope_of(row["result_path"])] = digest
        journal_path.write_text(json.dumps(journal, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")

        text = self.ledger_text()
        rebound = text.replace("    result_sha256: " + row["result_sha256"] + "\n",
                               "    result_sha256: " + digest + "\n", 1)
        self.assertNotEqual(rebound, text)
        (self.fx.repo / PROGRESS).write_text(rebound, encoding="utf-8")
        self.assertEqual(self.row(event_id)["result_sha256"], digest)
        return digest

    def test_a_legacy_adoption_cannot_erase_recorded_findings(self):
        source, _ = self.approved(outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        re_review, _ = self.approved(outcome="clean", inventory=[], re_review_of=source)
        self.rebind_result(source, b"legacy pre-wrapper review output\nfinding: fp-a P1\n")
        adoption = self.forged_adoption(source)
        published = self.publish_as_user(SCOPE + "/" + adoption, SCOPE + "/reviews/adoptions/erased.json")
        self.assertEqual(published.returncode, 0, published.stderr)

        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run(
            "verify-re-review", "--event", re_review, "--legacy-adoption", "reviews/adoptions/erased.json",
        )
        self.assert_blocked(code, envelope, "legacy-adoption-invalid")
        self.assertIn("source metadata", envelope["detail"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertIsNone(self.row(source)["source_adoption_path"], self.row(source))

    def test_a_pre_wrapper_source_adopts_once_and_then_reuses(self):
        """A genuine legacy adoption is bound to the source, and a replay is a no-op."""
        source, _ = self.approved(outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        re_review, _ = self.approved(outcome="clean", inventory=[], re_review_of=source)
        digest = self.rebind_result(source, b"legacy pre-wrapper review output\nfinding: fp-a P1\n")

        row = self.row(source)
        adoption = {
            "schema": ADOPTION_SCHEMA,
            "source_event": source,
            "result_path": row["result_path"],
            "result_sha256": digest,
            "reviewed_head": row["reviewed_head"],
            "outcome": "actionable",
            "finding_inventory": [ef.finding("fp-a", "P1")],
        }
        self.fx.write(SCOPE + "/.tmp/adoption.json",
                      json.dumps(adoption, sort_keys=True, separators=(",", ":")) + "\n")
        published = self.publish_as_user(SCOPE + "/.tmp/adoption.json", SCOPE + "/reviews/adoptions/prewrap.json")
        self.assertEqual(published.returncode, 0, published.stderr)

        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run("verify-re-review", "--event", re_review,
                                     "--legacy-adoption", "reviews/adoptions/prewrap.json")
        self.assert_ok(code, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertNotEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(self.row(source)["source_adoption_path"], "reviews/adoptions/prewrap.json")
        self.assertEqual(self.owned_digest("reviews/adoptions/prewrap.json"), self.row(source)["source_adoption_sha256"])
        self.assertNotEqual(self.row(source)["source_adoption_sha256"], digest, self.row(source))

        settled = self.fx.ledger_bytes()
        code, envelope = self.fx.run("verify-re-review", "--event", re_review,
                                     "--legacy-adoption", "reviews/adoptions/prewrap.json")
        self.assert_ok(code, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), settled)

    def test_a_legacy_source_cannot_swap_its_adoption(self):
        source, _ = self.approved(outcome="actionable", inventory=[ef.finding("fp-a", "P1")])
        re_review, _ = self.approved(outcome="clean", inventory=[], re_review_of=source)
        digest = self.rebind_result(source, b"legacy pre-wrapper review output\n")
        row = self.row(source)
        self.fx.write(SCOPE + "/.tmp/adoption.json", json.dumps({
            "schema": ADOPTION_SCHEMA, "source_event": source, "result_path": row["result_path"],
            "result_sha256": digest, "reviewed_head": row["reviewed_head"],
            "outcome": "actionable", "finding_inventory": [ef.finding("fp-a", "P1")],
        }, sort_keys=True, separators=(",", ":")) + "\n")
        self.assertEqual(self.publish_as_user(SCOPE + "/.tmp/adoption.json",
                                             SCOPE + "/reviews/adoptions/one.json").returncode, 0)
        code, envelope = self.fx.run("verify-re-review", "--event", re_review,
                                     "--legacy-adoption", "reviews/adoptions/one.json")
        self.assert_ok(code, envelope)

        forged = self.forged_adoption(source)
        self.assertEqual(self.publish_as_user(SCOPE + "/" + forged,
                                             SCOPE + "/reviews/adoptions/two.json").returncode, 0)
        code, envelope = self.fx.run("verify-re-review", "--event", re_review,
                                     "--legacy-adoption", "reviews/adoptions/two.json")
        self.assert_blocked(code, envelope, "legacy-adoption-invalid")
        self.assertIn("already binds another adoption", envelope["detail"], envelope)

class HumanReReviewAuthority(AuthorityCase):
    """A human-class re-review cannot write terminal dispositions without approval."""

    human = True

    def test_verify_re_review_requires_consumed_human_approval(self):
        source = self.fx.completed_event(
            ef.FixtureObserver(), outcome="actionable", inventory=[ef.finding("fp-p0", "P0")],
        )
        re_review = self.fx.completed_event(
            ef.FixtureObserver(), outcome="clean", re_review_of=source,
        )
        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run("verify-re-review", "--event", re_review)
        self.assert_blocked(code, envelope, "approval-required")
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertNotIn("fixed", [row.get("status") for row in self.dispositions()])

    def test_retrying_complete_reuses_an_unapproved_actionable_human_event(self):
        observer = ef.FixtureObserver()
        source = self.fx.completed_event(
            observer, outcome="actionable", inventory=[ef.finding("fp-p0", "P0")],
        )
        code, envelope = self.fx.run("complete", "--event", source, observer=observer)
        self.assertEqual(code, 0, envelope)
        self.assertTrue(envelope["reused"], envelope)



if __name__ == "__main__":
    unittest.main()
