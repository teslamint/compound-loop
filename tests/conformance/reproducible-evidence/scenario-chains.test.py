#!/usr/bin/env python3
"""End-to-end S1-S5 chains and the ways each could wrongly pass.

S1 could pass from synthetic replay output, a missing staged input, an unchecked
prerequisite, a contradicted plan, or artifacts copied from the author workspace.
S2 could pass without source-caused predicate change, with setup failure, or with
an always-true predicate. S3 could pass without replaying from the fresh clone,
with restored bytes still naming the old scope, or with a generation member absent.
S4 could pass by reading changed current bytes as history, or by accepting a
substituted result, manifest, dispatch receipt, authority, approval, material,
plan source, or HEAD. S5 could pass by dropping either assessment, omitting the
rubric, or accepting an undisposed disagreement.

FixtureObserver is only a labeled observer-protocol fixture. It is never a real
USER approval. Replay acceptance is driven through production CLIs and real
container execution where the scenario requires replay.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

PODMAN_IMAGE = "sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221"
DOCKER_CONTEXT = "colima-compound-loop-replay"
DOCKER_IMAGE = "sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77"
REPLAY_CLI = ef.SCRIPTS / "replay-evidence.py"
EVENTS_CLI = ef.EVENTS_CLI
STORE_CLI = cf.STORE_CLI
EVIDENCE_REF = cf.EVIDENCE_REF
RESTORED = "verification/restored"


class ScenarioHarness(object):
    """Small fixture helpers; every decision and replay remains production-owned."""

    def fixture(self, human=False):
        fixture = cf.CustodyFixture(human=human)
        self.addCleanup(fixture.close)
        for key, value in (("podmanimage", PODMAN_IMAGE), ("dockercontext", DOCKER_CONTEXT),
                           ("dockerimage", DOCKER_IMAGE)):
            ef.git(fixture.repo, "config", "--local", "compound-loop-replay." + key, value)
        return fixture

    def prepare_event(self, fixture, materials, environment=None, re_review_of=None):
        fx = fixture.fx
        extra = ("--re-review-of", re_review_of) if re_review_of else ()
        code, allocation = fx.allocate("standalone", ef.FEATURE, None, *extra)
        self.assertEqual(code, 0, allocation)
        event_id = allocation["event_id"]
        slug = event_id.replace(":", "-")
        requests = []
        for role, content in materials.items():
            relative = ef.SCOPE + "/.tmp/scenario/" + slug + "-" + role + ".txt"
            fx.write(relative, content)
            requests.append({"path": relative, "role": role})
        collected = ef.contract.collect_contract(
            fx.repo,
            ef.PROGRESS,
            event_id,
            environment=ef.ENVIRONMENT if environment is None else environment,
            materials=requests,
        )
        code, bound = fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, bound)
        return event_id

    def manifest(self, fixture, event_id):
        row = fixture.fx.event(event_id)
        return ef.SCOPE + "/" + row["manifest_path"]

    def replay_run(self, fixture, event_id, engine="podman", repo=None):
        if repo is None:
            repo = fixture.repo
            manifest = self.manifest(fixture, event_id)
        else:
            repo = Path(repo)
            rows = ef.contract.ledger(repo, ef.PROGRESS)[2]
            matches = [row for row in rows if row["id"] == event_id]
            self.assertEqual(len(matches), 1, event_id)
            manifest = ef.SCOPE + "/" + matches[0]["manifest_path"]
        result = subprocess.run(
            [sys.executable, str(REPLAY_CLI), "run", "--repo", str(repo),
             "--progress-path", ef.PROGRESS, "--manifest", manifest, "--engine", engine],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0])

    def complete_dispatched(self, fixture, event_id, observer, body, replay_result=None):
        handle = observer.last_handle()
        observer.return_body(handle, body)
        if replay_result is None:
            # The existing protocol fixture is used only for event plumbing in S4.
            observer.record_run(handle)
        else:
            stages = json.dumps(replay_result["observations"], sort_keys=True, separators=(",", ":")).encode("utf-8")
            observer.record_run(handle, hashlib.sha256(stages).hexdigest())
            executable = (replay_result.get("provenance") or {}).get("executable")
            if executable:
                observer.runs[handle]["engine_invocation"] = executable
        source = ".tmp/scenario/body-" + event_id.replace(":", "-") + ".md"
        fixture.fx.write(ef.SCOPE + "/" + source, body.decode("utf-8"))
        code, envelope = fixture.fx.run(
            "complete", "--event", event_id, "--body-source", source, observer=observer,
        )
        self.assertEqual(code, 0, envelope)
        return body

    def run_and_complete(self, fixture, event_id, outcome="clean", inventory=(), tail=b"Scenario assessment.\n"):
        observer = ef.FixtureObserver()
        code, dispatch = fixture.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, dispatch)
        run_code, run_envelope = self.replay_run(fixture, event_id)
        run_result = run_envelope.get("result", {})
        if run_envelope.get("state") == "ok":
            self.assertEqual(run_code, 0, run_envelope)
            self.assertEqual(run_result.get("state"), "observed", run_result)
            body = ef.review_body(outcome, inventory, tail=tail)
            self.complete_dispatched(fixture, event_id, observer, body, run_result)
        return run_envelope, run_result, observer

    def complete_protocol_event(self, fixture, outcome="clean", inventory=(), approve=False):
        observer = ef.FixtureObserver()
        event_id = fixture.fx.completed_event(observer, outcome=outcome, inventory=inventory, approve=approve)
        return event_id, observer

    def archive_anchor_export_restore(self, fixture, event_id, observer, restored=RESTORED):
        generation = fixture.archive(event_id)["generation_sha256"]
        fixture.anchor(generation, observer)
        fixture.export(generation)
        fixture.restore(generation, fixture.repo / ef.SCOPE / restored)
        return generation

    def verify(self, repo, event_id, restored=RESTORED, progress_path=ef.PROGRESS):
        rows = ef.contract.ledger(repo, progress_path)[2]
        matches = [row for row in rows if row["id"] == event_id]
        self.assertEqual(len(matches), 1, event_id)
        manifest = ef.SCOPE + "/" + matches[0]["manifest_path"]
        result = subprocess.run(
            [sys.executable, str(REPLAY_CLI), "verify", "--repo", str(repo),
             "--progress-path", progress_path, "--manifest", manifest, "--restored", restored],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0])

    def event_operation(self, repo, operation, event_id, restored=RESTORED, progress_path=ef.PROGRESS):
        result = subprocess.run(
            [sys.executable, str(EVENTS_CLI), operation, "--repo", str(repo),
             "--progress-path", progress_path, "--event", event_id, "--restored", restored],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0])

    def assert_decision(self, repo, event_id, state, diagnostic=None, restored=RESTORED, progress_path=ef.PROGRESS):
        code, envelope = self.verify(repo, event_id, restored, progress_path)
        self.assertEqual((code, envelope["state"], envelope.get("diagnostic")),
                         (0 if state == "accepted" else 1, state, diagnostic), envelope)
        return envelope

    def assert_historical_generation(self, fixture, generation, destination):
        restored = fixture.restore(generation, destination)
        self.assertEqual(restored["generation_sha256"], generation)
        self.assertEqual(hashlib.sha256((destination / "generation.json").read_bytes()).hexdigest(), generation)
        for member in restored["members"]:
            payload = (destination / "members" / member["path"]).read_bytes()
            self.assertEqual((hashlib.sha256(payload).hexdigest(), len(payload)),
                             (member["sha256"], member["size"]), member["path"])
        return restored

    def clone_with_state(self, fixture, name, delete_original_scope=False, generation=None, transfer_scope=False):
        clone = fixture.custody / name
        result = subprocess.run(
            ["git", "clone", "--no-hardlinks", str(fixture.repo), str(clone)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                           ("core.autocrlf", "false"), ("core.safecrlf", "false"),
                           ("commit.gpgsign", "false")):
            ef.git(clone, "config", key, value)
        for key, value in (("podmanimage", PODMAN_IMAGE), ("dockercontext", DOCKER_CONTEXT),
                           ("dockerimage", DOCKER_IMAGE)):
            ef.git(clone, "config", "--local", "compound-loop-replay." + key, value)
        source_scope = fixture.repo / ef.SCOPE
        clone_scope = clone / ef.SCOPE
        clone_scope.mkdir(parents=True, exist_ok=True)
        journal_name = ef.phase_artifact_core.JOURNAL_NAME
        if transfer_scope:
            # The ledger and journal are gitignored runtime state that handoff transfers as
            # the active scope. Evidence generations do not hold replay stage outputs, so the
            # journal-owned outputs travel with the scope. Temporaries, restored copies, and
            # every generation member stay behind; the members come back only from custody.
            record = json.loads((source_scope / RESTORED / "generation.json").read_text(encoding="utf-8"))
            members = {member["path"] for member in record["members"]}
            for path in sorted(source_scope.rglob("*")):
                key = path.relative_to(source_scope).as_posix()
                if (not path.is_file() or key in members or key.split("/", 1)[0] == ".tmp"
                        or key.startswith("verification/")):
                    continue
                target = clone_scope / key
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        else:
            for name_in_scope in ("progress.md", journal_name):
                shutil.copyfile(source_scope / name_in_scope, clone_scope / name_in_scope)
        if delete_original_scope:
            shutil.rmtree(source_scope)
            self.assertFalse(source_scope.exists())

        ef.git(clone, "remote", "add", "custody", str(fixture.remote))
        bundle_root = fixture.custody / (name + "-bundles")
        bundle_root.mkdir()
        if generation is not None:
            shutil.copyfile(fixture.bundle_root / (generation + ".bundle"), bundle_root / (generation + ".bundle"))
        for key, value in (("bundleroot", str(bundle_root)), ("retentionowner", "fixture-operator"),
                           ("supportlifetimedays", "365"), ("remote", "custody")):
            ef.git(clone, "config", "--local", "compound-loop-evidence." + key, value)
        return clone, clone_scope, bundle_root

    def fetch_restore_and_materialize(self, fixture, clone, clone_scope, generation, bundle_root):
        packet_process = subprocess.run(
            [sys.executable, str(STORE_CLI), "prepare-fetch", "--repo", str(clone)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(packet_process.returncode, 0, packet_process.stdout + packet_process.stderr)
        packet_envelope = json.loads(packet_process.stdout)
        self.assertEqual(packet_envelope["state"], "ok", packet_envelope)
        packet = packet_envelope["result"]
        self.assertEqual((packet["direction"], packet["ref"], packet["remote"]),
                         ("fetch", EVIDENCE_REF, "custody"), packet)
        fetched = subprocess.run(packet["command"], cwd=str(clone), text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        self.assertEqual(fetched.returncode, 0, fetched.stdout + fetched.stderr)
        remote_tip = subprocess.run(
            ["git", "--git-dir", str(fixture.remote), "rev-parse", EVIDENCE_REF],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(remote_tip.returncode, 0, remote_tip.stderr)
        remote_oid = remote_tip.stdout.strip()
        tracking = ef.git(clone, "rev-parse", "refs/remotes/custody/compound-loop-evidence")
        self.assertEqual(tracking, remote_oid)
        ef.git(clone, "update-ref", EVIDENCE_REF, tracking)

        destination = clone_scope / RESTORED
        destination.parent.mkdir(parents=True, exist_ok=True)
        restore_process = subprocess.run(
            [sys.executable, str(REPLAY_CLI), "restore", "--repo", str(clone),
             "--generation", generation, "--destination", str(destination),
             "--bundle", str(bundle_root / (generation + ".bundle"))],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(restore_process.returncode, 0, restore_process.stdout + restore_process.stderr)
        restore_envelope = json.loads(restore_process.stdout)
        self.assertEqual(restore_envelope["state"], "ok", restore_envelope)
        restored = restore_envelope["result"]
        members = restored.get("members", [])
        record = json.loads((destination / "generation.json").read_text(encoding="utf-8"))
        self.assertEqual(members, record["members"])
        for member in members:
            source = destination / "members" / member["path"]
            target = clone_scope / member["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return destination

    def push_evidence_ref(self, fixture):
        packet_process = subprocess.run(
            [sys.executable, str(STORE_CLI), "prepare-push", "--repo", str(fixture.repo)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(packet_process.returncode, 0, packet_process.stdout + packet_process.stderr)
        packet_envelope = json.loads(packet_process.stdout)
        self.assertEqual(packet_envelope["state"], "ok", packet_envelope)
        packet = packet_envelope["result"]
        self.assertEqual((packet["direction"], packet["ref"]), ("push", EVIDENCE_REF), packet)
        pushed = subprocess.run(packet["command"], cwd=str(fixture.repo), text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        self.assertEqual(pushed.returncode, 0, pushed.stdout + pushed.stderr)
        return packet

    def scope_key(self, value):
        return value[len(ef.SCOPE) + 1:] if value.startswith(ef.SCOPE + "/") else value


class PlanningPremiseFreshClone(ScenarioHarness, unittest.TestCase):
    def test_plan_inputs_replay_and_custody_survive_a_fresh_clone(self):
        fixture = self.fixture()
        recipe = "#!/bin/sh\nset -eu\ngrep -q 'Resume keeps the checkpoint digest' /inputs/input-0\ntest \"$(cat /inputs/control-0)\" = premise-input\n"
        predicate = "#!/bin/sh\nset -eu\ngrep -q 'Resume keeps the checkpoint digest' /inputs/input-0\ntest \"$(cat /inputs/control-0)\" = premise-input\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate, "control": "premise-input\n"})
        run_envelope, run_result, observer = self.run_and_complete(fixture, event_id)
        self.assertEqual((run_envelope["state"], run_result["exit"]), ("ok", 0), run_envelope)
        generation = self.archive_anchor_export_restore(fixture, event_id, observer)

        accepted = self.assert_decision(fixture.repo, event_id, "accepted")
        self.assertEqual(accepted["state"], "accepted")
        code, gate = self.event_operation(fixture.repo, "set-gate", event_id)
        self.assertEqual(code, 0, gate)
        code, gate = self.event_operation(fixture.repo, "verify-gate", event_id)
        self.assertEqual(code, 0, gate)
        self.assertEqual(gate["result"]["generation_sha256"], generation)

        self.push_evidence_ref(fixture)
        clone, clone_scope, bundle_root = self.clone_with_state(fixture, "clone-s1", generation=generation)
        self.fetch_restore_and_materialize(fixture, clone, clone_scope, generation, bundle_root)
        cloned = self.assert_decision(clone, event_id, "accepted")
        self.assertEqual(cloned["result"]["generation_sha256"], generation)
        code, cloned_gate = self.event_operation(clone, "verify-gate", event_id)
        self.assertEqual(code, 0, cloned_gate)
        self.assertEqual(cloned_gate["result"]["generation_sha256"], generation)

    def test_missing_bound_input_material_blocks_with_a_named_diagnostic(self):
        fixture = self.fixture()
        recipe = "#!/bin/sh\nset -eu\ntest \"$(cat /inputs/control-0)\" = present\n"
        predicate = "#!/bin/sh\nset -eu\ntest \"$(cat /inputs/control-0)\" = present\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate, "control": "present\n"})
        manifest = json.loads((fixture.repo / self.manifest(fixture, event_id)).read_text(encoding="utf-8"))
        material = next(row for row in manifest["materials"]["materials"] if row["role"] == "control")
        (fixture.repo / ef.SCOPE / material["path"]).unlink()
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "material-not-owned")
        self.assertEqual(decision["state"], "blocked")

    def test_unsupported_environment_prerequisite_blocks_acceptance(self):
        fixture = self.fixture()
        environment = {
            "schema": "replay-environment/v1",
            "dimensions": [{"name": "runtime", "value": "python-999", "prerequisite_check": "python-999 --version"}],
            "excluded": [{"name": "network", "reason": "The replay reads only staged files."}],
        }
        recipe = "#!/bin/sh\nset -eu\ncat /inputs/control-0 >/dev/null\n"
        predicate = "#!/bin/sh\nset -eu\ntest -f /inputs/control-0\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate, "control": "input\n"}, environment)
        observer = ef.FixtureObserver()
        code, dispatch = fixture.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, dispatch)
        run_code, run_envelope = self.replay_run(fixture, event_id)
        # The runner checks every declared prerequisite in the replay container before the
        # recipe runs; an unmet one blocks, so no observed result exists to complete with.
        self.assertEqual((run_code, run_envelope["state"], run_envelope.get("diagnostic")),
                         (1, "blocked", "environment-unsupported"), run_envelope)
        self.assertIsNone(run_envelope["result"]["observations"]["execution"]["exit"], run_envelope)
        self.assert_decision(fixture.repo, event_id, "blocked", "event-not-complete")

    def test_changed_plan_claim_at_head_contradicts_the_reviewed_premise(self):
        fixture = self.fixture()
        recipe = "#!/bin/sh\nset -eu\ngrep -q 'Resume keeps the checkpoint digest' /inputs/input-0\n"
        predicate = "#!/bin/sh\nset -eu\ngrep -q 'Resume keeps the checkpoint digest' /inputs/input-0\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate})
        run_envelope, run_result, observer = self.run_and_complete(fixture, event_id)
        self.assertEqual((run_envelope["state"], run_result["exit"]), ("ok", 0), run_envelope)
        self.archive_anchor_export_restore(fixture, event_id, observer)
        self.assertEqual(self.assert_decision(fixture.repo, event_id, "accepted")["state"], "accepted")
        plan = fixture.repo / ef.PLAN
        plan.write_text(plan.read_text(encoding="utf-8").replace(
            "Resume keeps the checkpoint digest.", "Resume may discard the checkpoint digest."), encoding="utf-8")
        ef.git(fixture.repo, "add", ef.PLAN)
        ef.git(fixture.repo, "commit", "-q", "-m", "contradict reviewed plan premise")
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "stale-head")
        self.assertEqual(decision["state"], "blocked")


class ReviewCausalPair(ScenarioHarness, unittest.TestCase):

    def test_real_defective_and_corrected_sources_change_predicate_outcome(self):
        predicate = "#!/bin/sh\nset -eu\ntest \"$(python3 /inputs/control-0)\" = corrected\n"
        cases = []
        for label, program, expected_exit, outcome in (
            ("defective", "print('defective')\n", 1, "blocked"),
            ("corrected", "print('corrected')\n", 0, "clean"),
        ):
            fixture = self.fixture()
            event_id = self.prepare_event(fixture, {
                "recipe": "#!/bin/sh\nset -eu\npython3 /inputs/control-0 >/dev/null\n",
                "predicate": predicate,
                "control": program,
            })
            observer = ef.FixtureObserver()
            code, dispatch = fixture.fx.dispatch(event_id, observer)
            self.assertEqual(code, 0, dispatch)
            run_code, run_envelope = self.replay_run(fixture, event_id)
            run_result = run_envelope.get("result", {})
            self.assertEqual((run_envelope["state"], run_result["state"], run_result["exit"]),
                             ("ok", "observed", expected_exit), run_envelope)
            body = ef.review_body(outcome, tail=(label + " source assessed.\n").encode("utf-8"))
            self.complete_dispatched(fixture, event_id, observer, body, run_result)
            generation = self.archive_anchor_export_restore(fixture, event_id, observer)
            cases.append((fixture, event_id, run_result, generation, outcome))
        self.assertNotEqual(cases[0][2]["exit"], cases[1][2]["exit"])
        defect_decision = self.assert_decision(cases[0][0].repo, cases[0][1], "blocked", "gate-not-clean")
        accepted = self.assert_decision(cases[1][0].repo, cases[1][1], "accepted")
        self.assertEqual(defect_decision["state"], "blocked")
        self.assertEqual(accepted["state"], "accepted")
        code, gate = self.event_operation(cases[1][0].repo, "set-gate", cases[1][1])
        self.assertEqual(code, 0, gate)

    def test_setup_only_failure_does_not_create_an_accepted_decision(self):
        fixture = self.fixture()
        event_id = self.prepare_event(fixture, {
            "recipe": "#!/bin/sh\nset -eu\ntrue\n",
            "predicate": "#!/bin/sh\nset -eu\ntrue\n",
            "control": "source\n",
        })
        ef.git(fixture.repo, "config", "--local", "compound-loop-replay.podmanimage", "sha256:" + "0" * 64)
        code, envelope = self.replay_run(fixture, event_id)
        self.assertEqual(code, 1, envelope)
        self.assertEqual((envelope["state"], envelope.get("diagnostic")), ("blocked", "engine-unavailable"), envelope)
        self.assertIsNone(envelope["result"]["observations"]["execution"]["exit"])
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "event-not-complete")
        self.assertEqual(decision["state"], "blocked")

    def test_always_true_predicate_does_not_certify_either_source(self):
        """Rule 2 ("Relevant predicate") belongs to the independent reviewer, not the decision.

        The real replay shows the evidence the reviewer judges: the same predicate exits 0
        for the defective and the corrected source. The decision never reads predicate
        exits, so the reviewer's `blocked` verdict is what stops certification; U7's
        semantic gate measures how often the reviewer policy catches this.
        """
        predicate = "#!/bin/sh\nset -eu\nexit 0\n"
        exits = {}
        for label, program in (("defective", "print('defective')\n"), ("corrected", "print('corrected')\n")):
            with self.subTest(source=label):
                fixture = self.fixture()
                event_id = self.prepare_event(fixture, {
                    "recipe": "#!/bin/sh\nset -eu\npython3 /inputs/control-0 >/dev/null\n",
                    "predicate": predicate,
                    "control": program,
                })
                observer = ef.FixtureObserver()
                code, dispatch = fixture.fx.dispatch(event_id, observer)
                self.assertEqual(code, 0, dispatch)
                run_code, envelope = self.replay_run(fixture, event_id)
                run_result = envelope.get("result", {})
                self.assertEqual((run_code, envelope["state"], run_result["state"]), (0, "ok", "observed"), envelope)
                exits[label] = run_result["exit"]
                fingerprint = "constant-predicate-" + label
                body = ef.review_body("blocked", [ef.finding(fingerprint, "P1")],
                                      tail=b"The predicate exits 0 for both the defective and the corrected source.\n")
                self.complete_dispatched(fixture, event_id, observer, body, run_result)
                self.archive_anchor_export_restore(fixture, event_id, observer)
                self.assert_decision(fixture.repo, event_id, "blocked", "gate-not-clean")
                code, gate = self.event_operation(fixture.repo, "set-gate", event_id)
                self.assertEqual((code, gate["diagnostic"]), (1, "gate-not-clean"), gate)
        self.assertEqual(exits, {"defective": 0, "corrected": 0})


class CustodyAfterAuthorRemoval(ScenarioHarness, unittest.TestCase):
    def test_remote_generation_restores_after_the_original_scope_is_deleted(self):
        fixture = self.fixture()
        recipe = "#!/bin/sh\nset -eu\ncat /inputs/control-0 >/dev/null\n"
        predicate = "#!/bin/sh\nset -eu\ntest -f /inputs/control-0\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate, "control": "independent\n"})
        run_envelope, run_result, observer = self.run_and_complete(fixture, event_id)
        self.assertEqual((run_envelope["state"], run_result["exit"]), ("ok", 0), run_envelope)
        generation = self.archive_anchor_export_restore(fixture, event_id, observer)
        code, gate = self.event_operation(fixture.repo, "set-gate", event_id)
        self.assertEqual(code, 0, gate)
        self.push_evidence_ref(fixture)

        original_scope = fixture.repo / ef.SCOPE
        self.assertTrue((original_scope / ".tmp").is_dir())
        clone, clone_scope, bundle_root = self.clone_with_state(
            fixture, "fresh-s3", delete_original_scope=True, generation=generation, transfer_scope=True,
        )
        destination = self.fetch_restore_and_materialize(fixture, clone, clone_scope, generation, bundle_root)
        original_path = str(fixture.repo).encode("utf-8")
        for path in destination.rglob("*"):
            if path.is_file():
                self.assertNotIn(original_path, path.read_bytes(), path.relative_to(destination).as_posix())
        replay_code, replay_envelope = self.replay_run(fixture, event_id, repo=clone)
        replay_result = replay_envelope.get("result", {})
        self.assertEqual(
            (replay_code, replay_envelope["state"], replay_result.get("state"), replay_result.get("exit")),
            (0, "ok", "observed", 0), replay_envelope,
        )
        decision = self.assert_decision(clone, event_id, "accepted")
        self.assertEqual(decision["result"]["generation_sha256"], generation)
        code, gate = self.event_operation(clone, "verify-gate", event_id)
        self.assertEqual(code, 0, gate)
        self.assertFalse(original_scope.exists())


class StaleAndCopiedReceipt(ScenarioHarness, unittest.TestCase):
    def anchored(self, human=False):
        fixture = self.fixture(human=human)
        event_id, observer = self.complete_protocol_event(fixture, approve=human)
        generation = self.archive_anchor_export_restore(fixture, event_id, observer)
        return fixture, event_id, generation

    def refuse_restored_member(self, field, human=False):
        fixture, event_id, generation = self.anchored(human=human)
        row = fixture.fx.event(event_id)
        if field == "material":
            manifest = json.loads((fixture.repo / self.manifest(fixture, event_id)).read_text(encoding="utf-8"))
            key = next(item["path"] for item in manifest["materials"]["materials"]
                       if item["kind"] == "owned" and item.get("role") == "recipe")
        else:
            key = self.scope_key(row[field])
        target = fixture.repo / ef.SCOPE / RESTORED / "members" / key
        self.assertTrue(target.is_file(), key)
        original = target.read_bytes()

        other_id = self.prepare_event(fixture, {
            "recipe": "#!/bin/sh\nset -eu\nprintf 'a different event material\\n'\n",
        })
        other_observer = ef.FixtureObserver()
        code, dispatch = fixture.fx.dispatch(other_id, other_observer)
        self.assertEqual(code, 0, dispatch)
        if human:
            fixture.fx.approve(other_id, other_observer)
        other_body = ef.review_body("clean", tail=b"Second event bytes.\n")
        self.complete_dispatched(fixture, other_id, other_observer, other_body)
        other_row = fixture.fx.event(other_id)
        if field == "material":
            other_manifest = json.loads((fixture.repo / self.manifest(fixture, other_id)).read_text(encoding="utf-8"))
            other_key = next(item["path"] for item in other_manifest["materials"]["materials"]
                             if item["kind"] == "owned" and item.get("role") == "recipe")
        else:
            other_key = self.scope_key(other_row[field])
        copied = (fixture.repo / ef.SCOPE / other_key).read_bytes()
        self.assertNotEqual(copied, original, "the second event must provide different member bytes")
        target.write_bytes(copied)

        historical = fixture.custody / ("historical-" + field)
        restored = self.assert_historical_generation(fixture, generation, historical)
        self.assertEqual(next(item["sha256"] for item in restored["members"] if item["path"] == key),
                         hashlib.sha256(original).hexdigest())
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "restored-mismatch")
        self.assertEqual(decision["state"], "blocked")

    def test_copied_result_bytes_keep_the_old_generation_but_block_now(self):
        self.refuse_restored_member("result_path")

    def test_copied_manifest_keeps_the_old_generation_but_blocks_now(self):
        self.refuse_restored_member("manifest_path")

    def test_copied_dispatch_receipt_is_not_current_custody(self):
        self.refuse_restored_member("dispatch_receipt_path")

    def test_copied_authority_is_not_current_custody(self):
        self.refuse_restored_member("authority_path")

    def test_copied_approval_is_not_current_custody(self):
        self.refuse_restored_member("approval_path", human=True)

    def test_copied_material_keeps_the_old_generation_but_blocks_now(self):
        self.refuse_restored_member("material")

    def test_changed_plan_source_at_head_blocks_but_old_generation_restores(self):
        fixture, event_id, generation = self.anchored()
        plan = fixture.repo / ef.PLAN
        plan.write_text(plan.read_text(encoding="utf-8").replace(
            "Resume keeps the checkpoint digest.", "Resume discards the checkpoint digest."), encoding="utf-8")
        ef.git(fixture.repo, "add", ef.PLAN)
        ef.git(fixture.repo, "commit", "-q", "-m", "change bound plan source")
        self.assert_historical_generation(fixture, generation, fixture.custody / "historical-plan-source")
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "stale-head")
        self.assertEqual(decision["state"], "blocked")

    def test_moved_head_blocks_but_old_generation_restores(self):
        fixture, event_id, generation = self.anchored()
        ef.git(fixture.repo, "commit", "-q", "--allow-empty", "-m", "move HEAD after review")
        self.assert_historical_generation(fixture, generation, fixture.custody / "historical-head")
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "stale-head")
        self.assertEqual(decision["state"], "blocked")


class RubricDisagreement(ScenarioHarness, unittest.TestCase):
    def test_verbatim_assessments_block_until_verified_rereview_resolves_finding(self):
        fixture = self.fixture()
        materials = {
            "recipe": "#!/bin/sh\nset -eu\ngrep -q 'retention-check' /inputs/rubric\n",
            "predicate": "#!/bin/sh\nset -eu\ngrep -q 'retention-check' /inputs/rubric\n",
            "rubric": "rubric/v1\nretention-check: compare every stated retention bound to the source.\n",
        }
        first = self.prepare_event(fixture, materials)
        manifest = json.loads((fixture.repo / self.manifest(fixture, first)).read_text(encoding="utf-8"))
        rubric = next(item for item in manifest["materials"]["materials"] if item["role"] == "rubric")
        self.assertEqual(rubric["sha256"], hashlib.sha256(materials["rubric"].encode("utf-8")).hexdigest())
        assessment_a = b"assessment/reviewer-a: rubric matches the retention claim.\n"
        assessment_b = b"assessment/reviewer-b: evidence does not establish the retention claim.\n"
        disagreements = assessment_a + assessment_b
        run_envelope, run_result, first_observer = self.run_and_complete(
            fixture, first, outcome="clean", inventory=[ef.finding("rubric-disagreement", "P1")],
            tail=disagreements,
        )
        self.assertEqual((run_envelope["state"], run_result["exit"]), ("ok", 0), run_envelope)
        first_body = ef.review_body("clean", [ef.finding("rubric-disagreement", "P1")], tail=disagreements)
        first_sealed = (fixture.repo / fixture.fx.event(first)["result_path"]).read_bytes()
        self.assertTrue(first_sealed.endswith(first_body), "the sealed body must preserve both assessments verbatim")
        self.assertIn(assessment_a, first_sealed)
        self.assertIn(assessment_b, first_sealed)
        first_generation = self.archive_anchor_export_restore(fixture, first, first_observer, "verification/first")
        unresolved = self.assert_decision(fixture.repo, first, "blocked", "finding-actionable", "verification/first")
        self.assertEqual(unresolved["state"], "blocked")

        second = self.prepare_event(fixture, materials, re_review_of=first)
        resolution = b"assessment/re-review: source now proves the retention bound; disagreement resolved.\n"
        second_envelope, second_result, second_observer = self.run_and_complete(
            fixture, second, outcome="clean", inventory=(), tail=resolution,
        )
        self.assertEqual((second_envelope["state"], second_result["exit"]), ("ok", 0), second_envelope)
        code, rereview, _stderr = fixture.fx.cli("verify-re-review", "--event", second)
        self.assertEqual(code, 0, rereview)
        self.assertEqual(rereview["result"]["fixed_fingerprints"], ["rubric-disagreement"], rereview)
        second_generation = self.archive_anchor_export_restore(fixture, second, second_observer)
        accepted = self.assert_decision(fixture.repo, second, "accepted")
        self.assertEqual(accepted["result"]["generation_sha256"], second_generation)
        code, gate = self.event_operation(fixture.repo, "set-gate", second)
        self.assertEqual(code, 0, gate)
        code, gate = self.event_operation(fixture.repo, "verify-gate", second)
        self.assertEqual(code, 0, gate)
        self.assertNotEqual(first_generation, second_generation)


if __name__ == "__main__":
    unittest.main()
