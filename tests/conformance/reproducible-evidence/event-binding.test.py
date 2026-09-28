#!/usr/bin/env python3
"""Unit contract tests for review-event allocate/bind/dispatch and initialization.

Every fixture is a disposable Git repository created by event_fixture.py; the
modules under test are skills/implementing/scripts/review-event-integrity.py and
skills/implementing/scripts/phase-artifact-integrity.py. FixtureObserver is a
labeled protocol fixture, never a real observation or approval.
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

import event_fixture as ef  # noqa: E402

EVENTS_CLI = ef.EVENTS_CLI
INIT_CLI = ef.INIT_CLI
SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS
PLAN = ef.PLAN
FEATURE = ef.FEATURE


def read_ledger_text(repo, relative=PROGRESS):
    return (repo / relative).read_text(encoding="utf-8")


def run_initializer(repo, *args):
    result = subprocess.run(
        [sys.executable, str(INIT_CLI), *args, "--repo", str(repo)],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    lines = result.stdout.splitlines()
    payload = json.loads(lines[0]) if len(lines) == 1 else None
    return result.returncode, payload, result.stderr, result.stdout


class EventCase(unittest.TestCase):
    """Base fixture: one initialized scope ledger per test."""

    phase = "plan"

    def setUp(self):
        self.fx = ef.EventFixture(phase=self.phase)
        self.addCleanup(self.fx.close)

    def assert_blocked(self, code, envelope, diagnostic):
        self.assertEqual(code, 1, envelope)
        self.assertEqual(envelope["state"], "blocked", envelope)
        self.assertEqual(envelope["diagnostic"], diagnostic, envelope)
        self.assertIsNone(envelope["result"], envelope)

    def assert_argument_error(self, code, envelope):
        self.assertEqual(code, 2, envelope)
        self.assertEqual(envelope["state"], "argument-error", envelope)
        self.assertEqual(envelope["diagnostic"], "invalid-arguments", envelope)

    def commit_change(self, relative, text):
        self.fx.write(relative, text)
        ef.git(self.fx.repo, "add", relative)
        ef.git(self.fx.repo, "commit", "-q", "-m", "next")
        return ef.git(self.fx.repo, "rev-parse", "HEAD")


class EventAllocate(EventCase):
    def test_first_ordinal_and_row_shape(self):
        code, envelope = self.fx.allocate()
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(envelope["event_id"], "standalone:fx:1")
        self.assertEqual(envelope["result"]["ordinal"], 1)
        self.assertEqual(envelope["result"]["reviewed_head"], self.fx.head)
        self.assertEqual(
            envelope["result"]["result_path"],
            SCOPE + "/reviews/events/standalone-fx-1.md",
        )
        row = self.fx.event("standalone:fx:1")
        self.assertEqual(row["kind"], "standalone")
        self.assertEqual(row["subject"], FEATURE)
        self.assertEqual(row["state"], "started")
        self.assertIsNone(row["outcome"])
        self.assertEqual(row["dispatch_attempts"], "0")
        self.assertIsNone(row["manifest_path"])
        self.assertIsNone(row["manifest_sha256"])
        self.assertIsNone(row["source_inventory_sha256"])
        self.assertIsNone(row["dispatch_receipt_path"])
        self.assertIsNone(row["dispatch_receipt_sha256"])
        self.assertIsNone(row["result_sha256"])

    def test_second_subject_restarts_ordinal_one(self):
        first, _ = self.fx.allocate(subject="alpha")
        second, _ = self.fx.allocate(subject="beta")
        self.assertEqual(first, 0)
        self.assertEqual(second, 0)
        self.assertEqual(self.fx.event("standalone:alpha:1")["ordinal"], "1")
        self.assertEqual(self.fx.event("standalone:beta:1")["ordinal"], "1")

    def test_matching_started_row_is_reused_without_write(self):
        code, first = self.fx.allocate()
        self.assertEqual(code, 0, first)
        before = self.fx.ledger_bytes()
        code, second = self.fx.allocate()
        self.assertEqual(code, 0, second)
        self.assertTrue(second["reused"], second)
        self.assertEqual(second["event_id"], first["event_id"])
        self.assertEqual(second["result"], first["result"])
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(len(self.fx.event_rows()), 1)

    def test_new_commit_blocks_conflicting_started_row(self):
        code, _ = self.fx.allocate()
        self.assertEqual(code, 0)
        head = self.commit_change("src.txt", "v3\n")
        before = self.fx.ledger_bytes()
        code, envelope = self.fx.allocate(head=head)
        self.assert_blocked(code, envelope, "review-event-conflict")
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_ordinal_gap_is_rejected(self):
        code, _ = self.fx.allocate()
        self.assertEqual(code, 0)
        text = read_ledger_text(self.fx.repo)
        tampered = text.replace("    ordinal: 1\n", "    ordinal: 2\n", 1)
        self.assertNotEqual(tampered, text)
        self.fx.write(PROGRESS, tampered)
        code, envelope = self.fx.allocate()
        self.assert_blocked(code, envelope, "ordinal-gap")
        self.assertEqual(envelope["detail"], "standalone:" + FEATURE)

    def test_stale_head_is_rejected(self):
        code, envelope = self.fx.allocate(head=self.fx.base)
        self.assert_blocked(code, envelope, "stale-head")

    def test_short_head_is_argument_error(self):
        code, envelope = self.fx.allocate(head=self.fx.head[:12])
        self.assert_argument_error(code, envelope)

    def test_re_review_of_started_source_is_mismatch(self):
        code, _ = self.fx.allocate(subject="alpha")
        self.assertEqual(code, 0)
        code, envelope = self.fx.allocate(
            "standalone", "beta", None, "--re-review-of", "standalone:alpha:1",
        )
        self.assert_blocked(code, envelope, "re-review-source-mismatch")

    def test_fix_without_source_review_event_is_mismatch(self):
        code, envelope = self.fx.allocate(kind="fix")
        self.assert_blocked(code, envelope, "fix-source-mismatch")

    def test_fix_with_started_source_is_mismatch(self):
        code, _ = self.fx.allocate(subject="alpha")
        self.assertEqual(code, 0)
        code, envelope = self.fx.allocate(
            "fix", FEATURE, None, "--source-review-event", "standalone:alpha:1",
        )
        self.assert_blocked(code, envelope, "fix-source-mismatch")

    def test_non_fix_with_source_review_event_is_mismatch(self):
        code, envelope = self.fx.allocate(
            "standalone", FEATURE, None, "--source-review-event", "standalone:alpha:1",
        )
        self.assert_blocked(code, envelope, "fix-source-mismatch")

    def test_unknown_kind_is_argument_error(self):
        code, envelope = self.fx.allocate(kind="bogus")
        self.assert_argument_error(code, envelope)

    def test_malformed_ordinal_row_blocks_allocate(self):
        code, _ = self.fx.allocate()
        self.assertEqual(code, 0)
        before = read_ledger_text(self.fx.repo)
        tampered = before.replace("    ordinal: 1\n", "    ordinal: one\n", 1)
        self.assertNotEqual(tampered, before)
        self.fx.write(PROGRESS, tampered)
        code, envelope = self.fx.allocate()
        self.assert_blocked(code, envelope, "progress-invalid")
        self.assertEqual(envelope["detail"], "review event ordinal is not an integer")

    def test_requirements_source_follows_the_ledger_plan(self):
        code, _ = self.fx.allocate()
        self.assertEqual(code, 0)
        self.assertEqual(
            self.fx.event("standalone:fx:1")["requirements_source"], "plan",
        )


class EventAllocateReviewPhase(EventCase):
    phase = "review"

    def test_requirements_source_is_caller_requirements(self):
        code, _ = self.fx.allocate()
        self.assertEqual(code, 0)
        self.assertEqual(
            self.fx.event("standalone:fx:1")["requirements_source"],
            "caller-requirements",
        )


class CallerRequirementsBinding(EventCase):
    phase = "review"

    def requirement_value(self, ident, path, layer="integration", owner="U1", reviewer_class="independent-agent"):
        record = {
            "source_ref": "reviewed-head:" + path,
            "layer": layer,
            "owner": owner,
            "required_reviewer_class": reviewer_class,
        }
        return ident + "=" + json.dumps(record, sort_keys=True, separators=(",", ":"))

    def test_bind_requirements_requires_layer_and_owner(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        value = "REQ1=" + json.dumps({
            "source_ref": "reviewed-head:src.txt",
            "required_reviewer_class": "independent-agent",
        }, sort_keys=True, separators=(",", ":"))
        code, envelope, _stderr = self.fx.cli(
            "bind-requirements", "--event", allocated["event_id"], "--requirement", value,
        )
        self.assert_argument_error(code, envelope)
        self.assertIn("layer", envelope["detail"])
        self.assertIn("owner", envelope["detail"])

    def test_bind_requirements_rejects_unknown_layer(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        value = self.requirement_value("REQ1", "src.txt", layer="unknown")
        code, envelope, _stderr = self.fx.cli(
            "bind-requirements", "--event", allocated["event_id"], "--requirement", value,
        )
        self.assert_argument_error(code, envelope)
        self.assertIn("layer", envelope["detail"])

    def test_bind_requirements_publishes_owned_sorted_source_rows_idempotently(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        sources = {
            "REQ2": ("src.txt", "independent-agent"),
            "REQ1": ("tests/check.sh", "human"),
        }
        args = []
        for ident, (path, reviewer_class) in sources.items():
            args.extend(("--requirement", self.requirement_value(ident, path, reviewer_class=reviewer_class)))

        code, envelope, _stderr = self.fx.cli("bind-requirements", "--event", event_id, *args)
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["reused"], envelope)
        row = self.fx.event(event_id)
        self.assertEqual(row["state"], "started")
        self.assertIsNone(row["manifest_path"])
        target = "evidence/caller-requirements/" + event_id.replace(":", "-") + ".json"
        payload = (self.fx.repo / SCOPE / target).read_bytes()
        record = json.loads(payload)
        self.assertEqual([item["id"] for item in record["requirements"]], ["REQ1", "REQ2"])
        for item in record["requirements"]:
            path = item["source_ref"].split(":", 1)[1]
            source = ef.contract.blob_bytes(self.fx.repo, self.fx.head, path)
            self.assertEqual(item["source_sha256"], hashlib.sha256(source).hexdigest())
        self.assertEqual(self.fx.journal()["owned"][target], hashlib.sha256(payload).hexdigest())

        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run("bind-requirements", "--event", event_id, *args)
        self.assertEqual(code, 0, envelope)
        self.assertTrue(envelope["reused"], envelope)
        self.assertEqual(self.fx.ledger_bytes(), before)

        collected = self.fx.collect(event_id)
        self.assertEqual(collected["manifest_path"], SCOPE + "/evidence/manifests/" + event_id.replace(":", "-") + ".json")
        code, envelope = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, envelope)
        code, envelope = self.fx.run("bind-requirements", "--event", event_id, *args)
        self.assert_blocked(code, envelope, "caller-requirements-binding-late")
        code, envelope = self.fx.dispatch(event_id, ef.FixtureObserver())
        self.assertEqual(code, 0, envelope)

    def test_full_selector_and_collector_keep_layer_owner_for_colon_path(self):
        path = "docs/claims:current.md"
        self.fx.write(path, "The serialized claim stays bound.\n")
        ef.git(self.fx.repo, "add", path)
        ef.git(self.fx.repo, "commit", "-q", "-m", "add claim source")
        self.fx.head = ef.git(self.fx.repo, "rev-parse", "HEAD")
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        requirement = self.requirement_value(
            "REQ1", path, layer="end-to-end", owner="owner:team", reviewer_class="human",
        )
        code, envelope, _stderr = self.fx.cli(
            "bind-requirements", "--event", event_id, "--requirement", requirement,
        )
        self.assertEqual(code, 0, envelope)

        record_path = "evidence/caller-requirements/" + event_id.replace(":", "-") + ".json"
        record = json.loads((self.fx.repo / SCOPE / record_path).read_text(encoding="utf-8"))
        self.assertEqual(record["requirements"][0]["source_ref"], "reviewed-head:" + path)
        self.assertEqual(record["requirements"][0]["layer"], "end-to-end")
        self.assertEqual(record["requirements"][0]["owner"], "owner:team")

        collected = self.fx.collect(event_id)
        manifest = json.loads((self.fx.repo / collected["manifest_path"]).read_text(encoding="utf-8"))
        claim = manifest["claim_inventory"]["claims"][0]
        self.assertEqual(claim["source_anchor"], "reviewed-head:" + path)
        self.assertEqual(claim["layer"], "end-to-end")
        self.assertEqual(claim["owner"], "owner:team")

    def test_bind_requirements_rejects_duplicate_ids(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        code, envelope = self.fx.run(
            "bind-requirements", "--event", allocated["event_id"],
            "--requirement", self.requirement_value("REQ1", "src.txt"),
            "--requirement", self.requirement_value("REQ1", "tests/check.sh", reviewer_class="human"),
        )
        self.assert_blocked(code, envelope, "caller-requirements-invalid")

    def test_bind_requirements_refuses_events_with_a_plan(self):
        planned = ef.EventFixture(phase="plan")
        self.addCleanup(planned.close)
        code, allocated = planned.allocate()
        self.assertEqual(code, 0, allocated)
        code, envelope = planned.run(
            "bind-requirements", "--event", allocated["event_id"],
            "--requirement", self.requirement_value("REQ1", "src.txt"),
        )
        self.assert_blocked(code, envelope, "source-contract-ambiguous")

    def test_bind_requirements_refuses_different_existing_bytes(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        source = ef.contract.blob_bytes(self.fx.repo, self.fx.head, "src.txt")
        record = {
            "schema": "caller-requirements/v1",
            "event_id": event_id,
            "requirements": [{
                "id": "REQ1",
                "source_ref": "reviewed-head:src.txt",
                "source_sha256": hashlib.sha256(source).hexdigest(),
                "layer": "integration",
                "owner": "U1",
                "required_reviewer_class": "human",
            }],
        }
        scratch = self.fx.write(SCOPE + "/.tmp/conflicting-requirements.json", ef.events.canonical_json(record))
        target = SCOPE + "/evidence/caller-requirements/" + event_id.replace(":", "-") + ".json"
        ef.phase_artifact_core.publish(
            self.fx.repo, PROGRESS, scratch.relative_to(self.fx.repo).as_posix(), target,
        )
        code, envelope = self.fx.run(
            "bind-requirements", "--event", event_id,
            "--requirement", self.requirement_value("REQ1", "src.txt"),
        )
        self.assert_blocked(code, envelope, "caller-requirements-conflict")

    def test_bind_requirements_rejects_non_utf8_source_bytes(self):
        source = self.fx.repo / "claim.txt"
        source.write_bytes(b"\xff\n")
        ef.git(self.fx.repo, "add", "claim.txt")
        ef.git(self.fx.repo, "commit", "-q", "-m", "invalid claim encoding")
        self.fx.head = ef.git(self.fx.repo, "rev-parse", "HEAD")
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        code, envelope = self.fx.run(
            "bind-requirements", "--event", allocated["event_id"],
            "--requirement", self.requirement_value("REQ1", "claim.txt"),
        )
        self.assert_blocked(code, envelope, "caller-requirements-invalid")

    def test_bind_requirements_rejects_empty_source_text(self):
        source = self.fx.repo / "claim.txt"
        source.write_bytes(b" \n\t\n")
        ef.git(self.fx.repo, "add", "claim.txt")
        ef.git(self.fx.repo, "commit", "-q", "-m", "empty claim text")
        self.fx.head = ef.git(self.fx.repo, "rev-parse", "HEAD")
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0, allocated)
        code, envelope = self.fx.run(
            "bind-requirements", "--event", allocated["event_id"],
            "--requirement", self.requirement_value("REQ1", "claim.txt"),
        )
        self.assert_blocked(code, envelope, "caller-requirements-invalid")

class EventEnvelope(EventCase):
    def test_ok_envelope_has_exactly_the_contract_keys(self):
        code, envelope, stderr = self.fx.cli("allocate", "--kind", "standalone", "--subject", FEATURE, "--head", self.fx.head)
        self.assertEqual(code, 0, envelope)
        self.assertEqual(
            set(envelope),
            {"schema", "operation", "state", "progress_path", "event_id", "reused", "result"},
        )
        self.assertEqual(envelope["schema"], "review-event-operation/v1")
        self.assertEqual(envelope["operation"], "allocate")
        self.assertEqual(envelope["state"], "ok")
        self.assertEqual(envelope["progress_path"], PROGRESS)
        self.assertEqual(envelope["reused"], False)
        self.assertNotIn("diagnostic", envelope)
        self.assertEqual(stderr, "")

    def test_blocked_envelope_carries_diagnostic_and_stderr(self):
        code, envelope, stderr = self.fx.cli("allocate", "--kind", "standalone", "--subject", FEATURE, "--head", self.fx.base)
        self.assertEqual(code, 1, envelope)
        self.assertEqual(envelope["state"], "blocked")
        self.assertEqual(envelope["diagnostic"], "stale-head")
        self.assertIsNone(envelope["result"])
        self.assertTrue(stderr.startswith("stale-head: "), stderr)

    def test_argument_error_envelope(self):
        code, envelope, stderr = self.fx.cli("allocate", "--kind", "bogus", "--subject", FEATURE, "--head", self.fx.head)
        self.assertEqual(code, 2, envelope)
        self.assertEqual(envelope["state"], "argument-error")
        self.assertEqual(envelope["diagnostic"], "invalid-arguments")
        self.assertIsNone(envelope["result"])

    def test_help_is_an_argument_error_with_one_json_line(self):
        code, envelope, stderr = self.fx.cli("--help")
        self.assertEqual(code, 2, envelope)
        self.assertEqual(envelope["state"], "argument-error")
        self.assertEqual(envelope["diagnostic"], "invalid-arguments")
        self.assertIsNone(envelope["result"])
        self.assertEqual(envelope["operation"], "--help")
        self.assertEqual(envelope["schema"], "review-event-operation/v1")

    def test_unknown_operation_is_argument_error(self):
        code, envelope, _ = self.fx.cli("nonsense")
        self.assertEqual(code, 2, envelope)
        self.assertEqual(envelope["state"], "argument-error")
        self.assertEqual(envelope["diagnostic"], "invalid-arguments")
        self.assertEqual(envelope["operation"], "nonsense")


class EventBindManifest(EventCase):
    def bind_event(self):
        code, envelope = self.fx.allocate()
        self.assertEqual(code, 0, envelope)
        event_id = envelope["event_id"]
        collected = self.fx.collect(event_id)
        return event_id, collected

    def test_happy_binding_records_digests(self):
        event_id, collected = self.bind_event()
        code, envelope = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["reused"], envelope)
        self.assertEqual(
            set(envelope["result"]),
            {"manifest_path", "manifest_sha256", "source_inventory_sha256"},
        )
        manifest_file = self.fx.repo / collected["manifest_path"]
        digest = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
        self.assertEqual(envelope["result"]["manifest_sha256"], digest)
        row = self.fx.event(event_id)
        self.assertEqual(row["manifest_path"], collected["manifest_path"][len(SCOPE) + 1:])
        self.assertEqual(row["manifest_sha256"], digest)
        self.assertEqual(
            row["source_inventory_sha256"], envelope["result"]["source_inventory_sha256"],
        )

    def test_identical_rebind_is_reused_without_write(self):
        event_id, collected = self.bind_event()
        code, first = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, first)
        before = self.fx.ledger_bytes()
        code, second = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, second)
        self.assertTrue(second["reused"], second)
        self.assertEqual(second["result"], first["result"])
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_different_binding_on_a_started_row_conflicts(self):
        event_id, collected = self.bind_event()
        code, _ = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0)
        text = read_ledger_text(self.fx.repo)
        old = self.fx.event(event_id)["manifest_sha256"]
        tampered = text.replace("    manifest_sha256: " + old + "\n", "    manifest_sha256: " + "0" * 64 + "\n", 1)
        self.assertNotEqual(tampered, text)
        self.fx.write(PROGRESS, tampered)
        code, envelope = self.fx.bind(event_id, collected["manifest_path"])
        self.assert_blocked(code, envelope, "manifest-binding-conflict")

    def test_unowned_manifest_copy_is_invalid(self):
        event_id, collected = self.bind_event()
        original = (self.fx.repo / collected["manifest_path"]).read_bytes()
        copy_relative = "evidence/manifests/standalone-fx-1-copy.json"
        self.fx.write(SCOPE + "/" + copy_relative, original.decode("utf-8"))
        code, envelope = self.fx.bind(event_id, copy_relative)
        self.assert_blocked(code, envelope, "manifest-invalid")
        self.assertTrue(
            envelope["detail"].startswith("manifest-not-owned"), envelope,
        )

    def test_binding_another_events_manifest_conflicts(self):
        first, _ = self.fx.allocate(subject="alpha")
        second, _ = self.fx.allocate(subject="beta")
        self.assertEqual((first, second), (0, 0))
        collected = self.fx.collect("standalone:alpha:1")
        code, envelope = self.fx.bind("standalone:beta:1", collected["manifest_path"])
        self.assert_blocked(code, envelope, "manifest-binding-conflict")
        self.assertIsNone(self.fx.event("standalone:beta:1")["manifest_path"])

    def test_relative_and_dot_relative_spellings_are_one_binding(self):
        event_id, collected = self.bind_event()
        collected_path = collected["manifest_path"]
        self.assertTrue(collected_path.startswith(SCOPE + "/"), collected_path)
        code, first = self.fx.bind(event_id, collected_path)
        self.assertEqual(code, 0, first)
        before = self.fx.ledger_bytes()
        dotted = SCOPE + "/./" + collected_path[len(SCOPE) + 1:]
        self.assertNotEqual(dotted, collected_path)
        code, second = self.fx.bind(event_id, dotted)
        self.assertEqual(code, 0, second)
        self.assertTrue(second["reused"], second)
        self.assertEqual(second["result"], first["result"])
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(
            self.fx.event(event_id)["manifest_path"], collected_path[len(SCOPE) + 1:],
        )

    def test_dot_prefix_spelling_is_not_silently_merged(self):
        event_id, collected = self.bind_event()
        code, first = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, first)
        before = self.fx.ledger_bytes()
        code, second = self.fx.bind(event_id, "./" + collected["manifest_path"])
        self.assert_blocked(code, second, "manifest-invalid")
        self.assertTrue(second["detail"].startswith("manifest-not-owned"), second)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(
            self.fx.event(event_id)["manifest_path"], collected["manifest_path"][len(SCOPE) + 1:],
        )

    def test_unknown_event_blocks(self):
        collected = self.fx.collect
        code, envelope = self.fx.allocate()
        self.assertEqual(code, 0)
        manifest = collected(envelope["event_id"])["manifest_path"]
        code, blocked = self.fx.bind("standalone:fx:9", manifest)
        self.assert_blocked(code, blocked, "event-unknown")

    def test_bind_leaves_gate_and_dispatch_fields_alone(self):
        event_id, collected = self.bind_event()
        before = read_ledger_text(self.fx.repo)
        gate_before = before.partition("review_gate:\n")[2].partition("\nrewrite_approvals:")[0]
        code, _ = self.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0)
        after = read_ledger_text(self.fx.repo)
        gate_after = after.partition("review_gate:\n")[2].partition("\nrewrite_approvals:")[0]
        self.assertEqual(gate_after, gate_before)
        row = self.fx.event(event_id)
        self.assertEqual(row["dispatch_attempts"], "0")
        self.assertIsNone(row["dispatch_receipt_path"])
        self.assertIsNone(row["result_sha256"])
        self.assertEqual(row["state"], "started")

    def test_requirements_source_tamper_blocks_collect(self):
        """A row declaring plan while a caller record exists is an ambiguity.

        A valid caller-requirements/v1 record alone is harmless while the row
        declares plan. Flipping only the row's `requirements_source` to
        caller-requirements while the ledger still binds a plan makes both
        sides claim the event, and collect must fail closed.
        """
        code, allocated = self.fx.allocate(kind="standalone")
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        self.assertEqual(self.fx.event(event_id)["requirements_source"], "plan")
        collected = self.fx.collect(event_id)
        self.assertEqual(collected["manifest_path"], SCOPE + "/evidence/manifests/standalone-fx-1.json")

        source_sha = hashlib.sha256((self.fx.repo / "src.txt").read_bytes()).hexdigest()
        record = {
            "schema": "caller-requirements/v1",
            "event_id": event_id,
            "requirements": [
                {
                    "id": "REQ1",
                    "source_ref": "reviewed-head:src.txt",
                    "source_sha256": source_sha,
                    "layer": "integration",
                    "owner": "U1",
                    "required_reviewer_class": "independent-agent",
                },
            ],
        }
        scratch = SCOPE + "/.tmp/caller-requirements.json"
        self.fx.write(scratch, ef.events.canonical_json(record))
        target = SCOPE + "/evidence/caller-requirements/standalone-fx-1.json"
        _, record_digest, state = ef.phase_artifact_core.publish(self.fx.repo, PROGRESS, scratch, target)
        self.assertEqual(state, "published")
        self.assertEqual(self.fx.journal()["owned"][target[len(SCOPE) + 1:]], record_digest)

        before = self.fx.ledger_bytes()
        text = before.decode("utf-8")
        tampered = text.replace(
            "    requirements_source: plan\n",
            "    requirements_source: caller-requirements\n", 1,
        )
        self.assertNotEqual(tampered, text)
        self.fx.write(PROGRESS, tampered)
        self.assertEqual(self.fx.event(event_id)["requirements_source"], "caller-requirements")

        with self.assertRaises(ef.contract.ContractBlocked) as caught:
            self.fx.collect(event_id)
        self.assertEqual(caught.exception.diagnostic, "source-contract-ambiguous", str(caught.exception))
        self.assertEqual(
            str(caught.exception),
            "source-contract-ambiguous: requirements_source is caller-requirements but the ledger binds a plan",
        )
        self.assertEqual(self.fx.ledger_bytes(), tampered.encode("utf-8"))
        self.assertEqual(self.fx.event(event_id)["source_inventory_sha256"], None)


class EventDispatch(EventCase):
    """T18 dispatch: the observer protocol, receipt ownership, and attempts."""

    RECEIPT_KEYS = {
        "schema", "event_id", "attempt", "reviewed_head", "manifest_path", "manifest_sha256",
        "source_inventory_sha256", "task_sha256", "worker_handle", "native_session_ref",
        "excluded_producer_handles",
    }
    KEY_1 = "reviews/dispatch/standalone-fx-1-1.json"

    def test_observer_less_dispatch_blocks_before_any_write(self):
        event_id = self.fx.bound_event()
        before = self.fx.ledger_bytes()
        code, envelope, stderr = self.fx.cli("dispatch", "--event", event_id)
        self.assert_blocked(code, envelope, "observer-unavailable")
        self.assertEqual(stderr, "observer-unavailable: dispatch requires a worker observer\n")
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_missing_observer_seam_blocks_in_process(self):
        event_id = self.fx.bound_event()
        before = self.fx.ledger_bytes()
        code, envelope = self.fx.run("dispatch", "--event", event_id, observer=None)
        self.assert_blocked(code, envelope, "observer-unavailable")
        self.assertEqual(self.fx.ledger_bytes(), before)

    def test_unbound_event_blocks_and_dispatches_nothing(self):
        code, allocated = self.fx.allocate()
        self.assertEqual(code, 0)
        observer = ef.FixtureObserver()
        code, envelope = self.fx.dispatch(allocated["event_id"], observer)
        self.assert_blocked(code, envelope, "event-unbound")
        self.assertEqual(observer.dispatched, [])
        self.assertEqual(observer.armed, [])

    def test_stale_observer_handle_is_revoked_without_owning_a_receipt(self):
        event_id = self.fx.bound_event()
        observer = ef.FixtureObserver(fresh=False)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_blocked(code, envelope, "dispatch-observation-invalid")
        self.assertTrue(envelope["detail"].startswith("the reviewer worker was not started"), envelope)
        self.assertEqual(observer.revoked, ["worker-1"])
        self.assertEqual(observer.armed, [])
        self.assertEqual(self.fx.event(event_id)["dispatch_attempts"], "0")
        self.assertNotIn(self.KEY_1, self.fx.journal()["owned"])

    def test_excluding_the_owning_producer_is_revoked(self):
        event_id = self.fx.bound_event()
        observer = ef.FixtureObserver(exclude_own=True)
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assert_blocked(code, envelope, "dispatch-observation-invalid")
        self.assertEqual(envelope["detail"], "the reviewer worker is an excluded producer")
        self.assertEqual(observer.revoked, ["worker-1"])
        self.assertNotIn(self.KEY_1, self.fx.journal()["owned"])
        self.assertEqual(self.fx.event(event_id)["dispatch_attempts"], "0")

    def test_happy_dispatch_publishes_an_owned_receipt(self):
        event_id = self.fx.bound_event()
        observer = ef.FixtureObserver()
        code, envelope = self.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, envelope)
        self.assertEqual(envelope["operation"], "dispatch")
        self.assertFalse(envelope["reused"])
        result = envelope["result"]
        self.assertEqual(set(result), {"dispatch_path", "dispatch_sha256", "attempt", "native_session_ref"})
        self.assertEqual(result["attempt"], 1)
        self.assertEqual(result["dispatch_path"], SCOPE + "/" + self.KEY_1)
        receipt_path = self.fx.repo / result["dispatch_path"]
        self.assertTrue(receipt_path.is_file())
        self.assertEqual(self.fx.journal()["owned"][self.KEY_1], result["dispatch_sha256"])
        self.assertEqual(ef.sha256(receipt_path.read_bytes()), result["dispatch_sha256"])
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(set(receipt), self.RECEIPT_KEYS)
        self.assertEqual(receipt["schema"], "review-dispatch-receipt/v1")
        self.assertEqual(receipt["worker_handle"], "worker-1")
        self.assertEqual(receipt["native_session_ref"], result["native_session_ref"])
        row = self.fx.event(event_id)
        self.assertEqual(row["dispatch_attempts"], "1")
        self.assertEqual(row["dispatch_receipt_path"], self.KEY_1)
        self.assertEqual(row["dispatch_receipt_sha256"], result["dispatch_sha256"])
        self.assertEqual(observer.armed, ["worker-1"])
        self.assertEqual(observer.submissions, 0)
        self.assertEqual(len(observer.dispatched), 1)
        self.assertTrue(observer.dispatched[0]["task_sha256"])
        self.assertEqual(receipt["task_sha256"], observer.dispatched[0]["task_sha256"])

    def test_live_bound_receipt_is_rearmed_without_redispatch(self):
        event_id = self.fx.bound_event()
        observer = ef.FixtureObserver()
        code, first = self.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, first)
        before = self.fx.ledger_bytes()
        code, second = self.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, second)
        self.assertTrue(second["reused"], second)
        self.assertEqual(second["result"], first["result"])
        self.assertEqual(len(observer.dispatched), 1)
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(set(observer.armed), {"worker-1"})

    def test_dead_worker_advances_to_the_next_attempt(self):
        event_id = self.fx.bound_event()
        observer = ef.FixtureObserver()
        code, first = self.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, first)
        first_receipt = (self.fx.repo / first["result"]["dispatch_path"]).read_bytes()
        observer.kill("worker-1")
        code, second = self.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, second)
        self.assertFalse(second["reused"])
        self.assertEqual(second["result"]["attempt"], 2)
        self.assertTrue(second["result"]["dispatch_path"].endswith("standalone-fx-1-2.json"), second)
        self.assertEqual((self.fx.repo / first["result"]["dispatch_path"]).read_bytes(), first_receipt)
        self.assertEqual(self.fx.journal()["owned"][self.KEY_1], first["result"]["dispatch_sha256"])
        second_receipt = json.loads((self.fx.repo / second["result"]["dispatch_path"]).read_text(encoding="utf-8"))
        self.assertEqual(second_receipt["worker_handle"], "worker-2")
        self.assertEqual(self.fx.event(event_id)["dispatch_attempts"], "2")
        self.assertEqual(observer.armed, ["worker-1", "worker-2"])

    def test_bound_receipt_requires_owning_this_task_not_just_a_live_handle(self):
        """A bound receipt is rearmed only by an observer that owns that task's worker.

        `owns` is keyed on the task digest, not the handle name. An observer
        that happens to hold a live `worker-1` for a different event must not
        be handed this event's receipt, and that foreign handle must survive.
        """
        observer_one = ef.FixtureObserver()
        event_id = self.fx.bound_event()
        code, first = self.fx.dispatch(event_id, observer_one)
        self.assertEqual(code, 0, first)
        self.assertEqual(first["result"]["attempt"], 1)
        self.assertFalse(first["reused"], first)
        self.assertEqual(observer_one.armed, ["worker-1"])
        standalone_receipt = first["result"]["dispatch_path"]
        standalone_digest = first["result"]["dispatch_sha256"]

        code, other = self.fx.allocate(kind="unit")
        self.assertEqual(code, 0, other)
        other_id = other["event_id"]
        other_collected = self.fx.collect(other_id)
        code, _ = self.fx.bind(other_id, other_collected["manifest_path"])
        self.assertEqual(code, 0)

        observer_two = ef.FixtureObserver()
        code, other_dispatch = self.fx.dispatch(other_id, observer_two)
        self.assertEqual(code, 0, other_dispatch)
        self.assertEqual(other_dispatch["result"]["attempt"], 1)
        self.assertFalse(other_dispatch["reused"], other_dispatch)
        self.assertEqual(observer_two.armed, ["worker-1"])
        self.assertIn("worker-1", observer_two.live)
        self.assertEqual(observer_two.revoked, [])
        other_receipt = other_dispatch["result"]["dispatch_path"]
        other_digest = other_dispatch["result"]["dispatch_sha256"]
        self.assertNotEqual(other_digest, standalone_digest)

        armed_before = list(observer_two.armed)
        code, second = self.fx.dispatch(event_id, observer_two)
        self.assertEqual(code, 0, second)
        self.assertFalse(second["reused"], second)
        self.assertEqual(second["result"]["attempt"], 2)
        self.assertTrue(second["result"]["dispatch_path"].endswith("standalone-fx-1-2.json"), second)
        self.assertNotEqual(second["result"]["dispatch_path"], standalone_receipt)
        self.assertEqual(observer_two.armed[len(armed_before):], ["worker-2"])
        self.assertEqual(observer_two.revoked, [])
        self.assertIn("worker-1", observer_two.live)
        self.assertEqual(self.fx.event(event_id)["dispatch_receipt_path"], "reviews/dispatch/standalone-fx-1-2.json")
        self.assertEqual(self.fx.journal()["owned"][self.KEY_1], standalone_digest)
        self.assertEqual(self.fx.event(other_id)["dispatch_receipt_sha256"], other_digest)

    def test_foreign_events_live_worker_is_not_revoked(self):
        """A leftover receipt naming another event's live worker must not revoke it.

        Worker-1 was dispatched by this observer for unit:fx:1's task. An
        interrupted receipt for standalone:fx:1 attempt 1 that names worker-1
        does not prove worker-1 belongs to standalone:fx:1, so the observer's
        live unit:fx:1 worker stays live and only a fresh worker-2 is armed.
        """
        observer = ef.FixtureObserver()
        code, unit = self.fx.allocate(kind="unit")
        self.assertEqual(code, 0, unit)
        unit_id = unit["event_id"]
        unit_collected = self.fx.collect(unit_id)
        code, _ = self.fx.bind(unit_id, unit_collected["manifest_path"])
        self.assertEqual(code, 0)
        code, unit_dispatch = self.fx.dispatch(unit_id, observer)
        self.assertEqual(code, 0, unit_dispatch)
        self.assertEqual(unit_dispatch["result"]["attempt"], 1)
        self.assertTrue((self.fx.repo / unit_dispatch["result"]["dispatch_path"]).is_file())
        self.assertEqual(observer.armed, ["worker-1"])
        self.assertEqual(observer.revoked, [])

        code, standalone = self.fx.allocate(kind="standalone")
        self.assertEqual(code, 0, standalone)
        standalone_id = standalone["event_id"]
        standalone_collected = self.fx.collect(standalone_id)
        code, _ = self.fx.bind(standalone_id, standalone_collected["manifest_path"])
        self.assertEqual(code, 0)
        row = self.fx.event(standalone_id)
        task = {
            "schema": "review-task/v1",
            "event_id": standalone_id,
            "kind": row["kind"],
            "subject": row["subject"],
            "reviewed_head": row["reviewed_head"],
            "repository": str(self.fx.repo.resolve()),
            "manifest_path": row["manifest_path"],
            "manifest_file": str(self.fx.repo.resolve() / SCOPE / row["manifest_path"]),
            "manifest_sha256": row["manifest_sha256"],
        }
        receipt = {
            "schema": "review-dispatch-receipt/v1",
            "event_id": standalone_id,
            "attempt": 1,
            "reviewed_head": row["reviewed_head"],
            "manifest_path": row["manifest_path"],
            "manifest_sha256": row["manifest_sha256"],
            "source_inventory_sha256": row["source_inventory_sha256"],
            "task_sha256": hashlib.sha256(
                ef.events.canonical_json(task).encode("utf-8"),
            ).hexdigest(),
            "worker_handle": "worker-1",
            "native_session_ref": "session-1",
            "excluded_producer_handles": ["producer-main"],
        }
        scratch = SCOPE + "/.tmp/dispatch/standalone-fx-1-1.json"
        self.fx.write(scratch, ef.events.canonical_json(receipt))
        target = SCOPE + "/" + self.KEY_1
        _, published_digest, state = ef.phase_artifact_core.publish(
            self.fx.repo, PROGRESS, scratch, target,
        )
        self.assertEqual(state, "published")
        self.assertTrue((self.fx.repo / target).is_file())
        self.assertEqual(self.fx.journal()["owned"][self.KEY_1], published_digest)
        self.assertIsNone(self.fx.event(standalone_id)["dispatch_receipt_path"])

        armed_before = list(observer.armed)
        code, second = self.fx.dispatch(standalone_id, observer)
        self.assertEqual(code, 0, second)
        self.assertFalse(second["reused"], second)
        self.assertEqual(second["result"]["attempt"], 2)
        self.assertTrue(second["result"]["dispatch_path"].endswith("standalone-fx-1-2.json"), second)
        self.assertNotEqual(second["result"]["dispatch_sha256"], published_digest)
        self.assertEqual(observer.armed[len(armed_before):], ["worker-2"])
        self.assertEqual(observer.revoked, [])
        self.assertIn("worker-1", observer.live)
        self.assertIn("worker-2", observer.live)
        self.assertEqual(len(observer.dispatched), 2)
        self.assertEqual(
            self.fx.event(standalone_id)["dispatch_receipt_path"],
            "reviews/dispatch/standalone-fx-1-2.json",
        )
        self.assertEqual(
            self.fx.journal()["owned"][self.KEY_1], published_digest,
        )

    def test_forged_hand_published_receipt_is_not_reused(self):
        event_id = self.fx.bound_event()
        first_observer = ef.FixtureObserver()
        code, first = self.fx.dispatch(event_id, first_observer)
        self.assertEqual(code, 0, first)
        receipt_path = self.fx.repo / first["result"]["dispatch_path"]
        task_sha256 = json.loads(receipt_path.read_text(encoding="utf-8"))["task_sha256"]
        forged = {
            "schema": "review-dispatch-receipt/v1",
            "event_id": event_id,
            "attempt": 1,
            "reviewed_head": self.fx.head,
            "manifest_path": self.fx.event(event_id)["manifest_path"],
            "manifest_sha256": self.fx.event(event_id)["manifest_sha256"],
            "source_inventory_sha256": self.fx.event(event_id)["source_inventory_sha256"],
            "task_sha256": task_sha256,
            "worker_handle": "worker-9",
            "native_session_ref": "session-forged",
            "excluded_producer_handles": ["producer-main"],
        }
        receipt_path.write_text(ef.events.canonical_json(forged), encoding="utf-8")
        forged_digest = ef.sha256(receipt_path.read_bytes())
        self.assertNotEqual(forged_digest, first["result"]["dispatch_sha256"])
        journal, temporary = ef.phase_artifact_core.journal_paths(self.fx.repo, SCOPE)
        _, _, state = ef.phase_artifact_core.read_journal(self.fx.repo, SCOPE)
        self.assertEqual(state["owned"][self.KEY_1], first["result"]["dispatch_sha256"])
        state["owned"][self.KEY_1] = forged_digest
        ef.phase_artifact_core.write_journal(journal, temporary, state)
        before = read_ledger_text(self.fx.repo)
        self.assertIn("    dispatch_receipt_sha256: " + first["result"]["dispatch_sha256"] + "\n", before)
        after = before.replace(
            "    dispatch_receipt_sha256: " + first["result"]["dispatch_sha256"] + "\n",
            "    dispatch_receipt_sha256: " + forged_digest + "\n", 1,
        )
        self.assertNotEqual(after, before)
        self.fx.write(PROGRESS, after)
        fresh = ef.FixtureObserver()
        code, second = self.fx.dispatch(event_id, fresh)
        self.assertEqual(code, 0, second)
        self.assertFalse(second["reused"], second)
        self.assertEqual(second["result"]["attempt"], 2)
        self.assertEqual(fresh.revoked, [])
        self.assertIn("worker-1", fresh.live)
        self.assertEqual(len(fresh.dispatched), 1)
        self.assertEqual(len(fresh.armed), 1)
        self.assertEqual(self.fx.journal()["owned"][self.KEY_1], forged_digest)


class EventInitialize(EventCase):
    """Standalone initialization: phases, resume, collisions, reservation release."""

    def setUp(self):
        self.fx = ef.EventFixture(initialize=False)
        self.addCleanup(self.fx.close)

    def test_plan_phase_creates_a_new_record(self):
        code, payload, stderr, stdout = run_initializer(self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(len(stdout.splitlines()), 1, stdout)
        self.assertEqual(payload["state"], "new")
        self.assertEqual(payload["progress_path"], PROGRESS)
        self.assertEqual(payload["artifact_root"], SCOPE)
        text = read_ledger_text(self.fx.repo)
        self.assertIn("phase: plan\n", text)
        self.assertIn("plan: " + PLAN + "\n", text)
        self.assertIn("review_events: []\n", text)
        self.assertIn("design_approved: null\n", text)
        self.assertIn("ship_approved: null\n", text)
        self.assertIn(
            "current_commit_range:\n  base: " + self.fx.head + "\n  head: " + self.fx.head + "\n",
            text,
        )
        self.assertIn("- standalone initialize: complete record published\n", text)

    def test_review_phase_creates_a_plan_less_record(self):
        code, payload, stderr, _ = run_initializer(
            self.fx.repo, "initialize", "--phase", "review", "--subject", FEATURE,
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(payload["state"], "new")
        self.assertEqual(payload["artifact_root"], SCOPE)
        text = read_ledger_text(self.fx.repo)
        self.assertIn("phase: review\n", text)
        self.assertIn("plan: null\n", text)
        self.assertIn("feature: " + FEATURE + "\n", text)
        self.assertIn("design_approved: null\n", text)
        self.assertIn("ship_approved: null\n", text)

    def test_rerun_resumes_without_touching_the_record(self):
        code, first, stderr, _ = run_initializer(self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN)
        self.assertEqual(code, 0, stderr)
        before = self.fx.ledger_bytes()
        code, second, stderr, _ = run_initializer(self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(first["state"], "new")
        self.assertEqual(second["state"], "resume")
        self.assertEqual(self.fx.ledger_bytes(), before)
        self.assertEqual(read_ledger_text(self.fx.repo).count("- standalone initialize: complete record published"), 1)

    def test_plan_phase_rejects_a_subject(self):
        code, payload, stderr, _ = run_initializer(
            self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN, "--subject", FEATURE,
        )
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertEqual(stderr, "invalid arguments: plan/implement initialization accepts no --subject\n")
        self.assertFalse((self.fx.repo / SCOPE).exists())

    def test_review_phase_rejects_a_plan(self):
        code, payload, stderr, _ = run_initializer(
            self.fx.repo, "initialize", "--phase", "review", "--subject", FEATURE, "--plan", PLAN,
        )
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertEqual(stderr, "invalid arguments: review initialization accepts no plan\n")

    def test_review_phase_requires_a_subject(self):
        code, payload, stderr, _ = run_initializer(self.fx.repo, "initialize", "--phase", "review")
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertEqual(stderr, "invalid arguments: review initialization requires --subject\n")

    def test_nonempty_scope_without_ledger_blocks(self):
        self.fx.write(SCOPE + "/stray.txt", "x\n")
        code, payload, stderr, _ = run_initializer(self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN)
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertTrue(stderr.startswith("artifact scope collision"), stderr)
        self.assertTrue((self.fx.repo / SCOPE / "stray.txt").is_file())
        self.assertFalse((self.fx.repo / PROGRESS).exists())

    def test_release_reservation_removes_an_empty_scope(self):
        (self.fx.repo / SCOPE).mkdir(parents=True)
        code, payload, stderr, _ = run_initializer(self.fx.repo, "release-reservation", "--scope", SCOPE)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(payload, {"scope": SCOPE, "state": "released"})
        self.assertFalse((self.fx.repo / SCOPE).exists())

    def test_release_reservation_refuses_a_ledger(self):
        code, _, stderr, _ = run_initializer(self.fx.repo, "initialize", "--phase", "plan", "--plan", PLAN)
        self.assertEqual(code, 0, stderr)
        code, payload, stderr, _ = run_initializer(self.fx.repo, "release-reservation", "--scope", SCOPE)
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertEqual(stderr, "artifact scope collision: scope holds a ledger\n")
        self.assertTrue((self.fx.repo / PROGRESS).is_file())

    def test_release_reservation_refuses_a_stray_entry(self):
        self.fx.write(SCOPE + "/stray.txt", "x\n")
        code, payload, stderr, _ = run_initializer(self.fx.repo, "release-reservation", "--scope", SCOPE)
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertTrue(stderr.startswith("artifact scope collision"), stderr)
        self.assertTrue((self.fx.repo / SCOPE / "stray.txt").is_file())

    def test_release_reservation_rejects_a_bad_scope_path(self):
        code, payload, stderr, _ = run_initializer(self.fx.repo, "release-reservation", "--scope", ".release-loop/runs")
        self.assertEqual(code, 1)
        self.assertIsNone(payload)
        self.assertTrue(stderr.startswith("path boundary"), stderr)


if __name__ == "__main__":
    unittest.main()
