#!/usr/bin/env python3
"""Integrated U7 proof for the minimal-gate evidence contract."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402


def load_scenario_harness():
    spec = importlib.util.spec_from_file_location("reproducible_evidence_scenarios", HERE / "scenario-chains.test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ScenarioHarness


ScenarioHarness = load_scenario_harness()
runner = ef.load("evidence_runner", "evidence_runner.py")
store = ef.load("evidence_store", "evidence_store.py")
REPLAY_CLI = ef.SCRIPTS / "replay-evidence.py"
RESTORED = "verification/restored"


RECIPE = "#!/bin/sh\nset -eu\ncat /inputs/control-0 >/dev/null\nprintf 'recipe-ran\\n'\n"
PREDICATE = "#!/bin/sh\nset -eu\ntest \"$(cat /inputs/control-0)\" = expected\nprintf 'predicate-ran\\n'\n"
ENVIRONMENT = {
    "schema": "replay-environment/v1",
    "dimensions": [{"name": "python", "value": "3.12", "prerequisite_check": "python3 --version"}],
    "excluded": [{"name": "network", "reason": "Replay reads only staged files."}],
}


class MinimalProject:
    """Ordinary source-only consumer repository with a real review-event scope."""

    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = (Path(self.temporary.name) / "repo").resolve()
        self.repo.mkdir()
        ef.git(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                           ("core.autocrlf", "false"), ("core.safecrlf", "false"),
                           ("commit.gpgsign", "false")):
            ef.git(self.repo, "config", key, value)
        self.write(".gitignore", ".release-loop/\n")
        self.write("src/app.sh", "#!/bin/sh\nprintf 'source\\n'\n")
        self.write("tests/check.sh", "#!/bin/sh\ntest -f src/app.sh\n")
        self.write("requirements.lock", "fixture-package==1.0\n")
        self.write("Makefile", "check:\n\tsh tests/check.sh\n")
        ef.git(self.repo, "add", ".")
        ef.git(self.repo, "commit", "-q", "-m", "ordinary project")
        self.head = ef.git(self.repo, "rev-parse", "HEAD")
        initialized = subprocess.run(
            [sys.executable, str(ef.INIT_CLI), "initialize", "--repo", str(self.repo),
             "--phase", "review", "--subject", "minimal"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if initialized.returncode:
            raise AssertionError(initialized.stdout + initialized.stderr)
        payload = json.loads(initialized.stdout)
        self.progress = payload["progress_path"]
        self.scope = payload["artifact_root"]

    def close(self):
        self.temporary.cleanup()

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run(self, operation, *extra, observer=None):
        argv = [operation, "--repo", str(self.repo), "--progress-path", self.progress] + list(extra)
        return asyncio.run(ef.events.invoke(argv, observer=observer))

    def cli(self, operation, *extra):
        result = subprocess.run(
            [sys.executable, str(ef.EVENTS_CLI), operation, "--repo", str(self.repo),
             "--progress-path", self.progress] + list(extra),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        if len(lines) != 1:
            raise AssertionError(result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0]), result.stderr

    def allocate(self):
        code, envelope = self.run("allocate", "--kind", "standalone", "--subject", "minimal", "--head", self.head)
        if code:
            raise AssertionError(envelope)
        event_id = envelope["event_id"]
        slug = event_id.replace(":", "-")
        record = {
            "schema": "caller-requirements/v1",
            "event_id": event_id,
            "requirements": [{
                "id": "REQ1",
                "source_ref": "reviewed-head:tests/check.sh",
                "source_sha256": ef.sha256((self.repo / "tests/check.sh").read_bytes()),
                "layer": "integration",
                "owner": "U1",
                "required_reviewer_class": "independent-agent",
            }],
        }
        source = self.write(self.scope + "/.tmp/caller-" + slug + ".json", ef.contract.canonical_json(record))
        ef.phase_artifact_core.publish(
            self.repo, self.progress, source.relative_to(self.repo).as_posix(),
            self.scope + "/evidence/caller-requirements/" + slug + ".json",
        )
        return event_id

    def collect(self, event_id, materials=None, environment=None):
        slug = event_id.replace(":", "-")
        if materials is None:
            materials = (("recipe", RECIPE), ("predicate", PREDICATE), ("control", "expected\n"))
        requests = []
        for role, content in materials:
            relative = self.scope + "/.tmp/minimal/" + slug + "-" + role + ".txt"
            self.write(relative, content)
            requests.append({"path": relative, "role": role})
        return ef.contract.collect_contract(
            self.repo, self.progress, event_id,
            environment=ENVIRONMENT if environment is None else environment,
            materials=requests,
        )

    def event(self, event_id):
        _, _, rows = ef.contract.ledger(self.repo, self.progress)
        return next(row for row in rows if row["id"] == event_id)

    def configure_replay(self):
        ef.configure_replay_profile(self.repo)

    def replay(self, event_id, manifest_path=None):
        row = self.event(event_id)
        manifest = manifest_path or row["manifest_path"]
        result = subprocess.run(
            [sys.executable, str(REPLAY_CLI), "run", "--repo", str(self.repo),
             "--progress-path", self.progress, "--manifest", self.scope + "/" + manifest,
             "--engine", "podman"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        if len(lines) != 1:
            raise AssertionError(result.stdout + result.stderr)
        return result.returncode, json.loads(lines[0])


def publish_manifest_variant(fx, event_id, manifest, suffix):
    """Publish a validly-owned variant so the real binder checks its semantics."""
    manifest["materials_sha256"] = ef.contract.section_sha256(manifest["materials"])
    payload = ef.contract.canonical_json(manifest).encode("utf-8")
    scratch = ef.SCOPE + "/.tmp/minimal-gate/" + suffix + ".json"
    source = fx.write(scratch, payload.decode("utf-8"))
    target = ef.SCOPE + "/evidence/manifests/" + event_id.replace(":", "-") + "-" + suffix + ".json"
    ef.phase_artifact_core.publish(fx.repo, ef.PROGRESS, scratch, target)
    return target


class MinimalGateEvidenceTests(ScenarioHarness, unittest.TestCase):
    def test_source_only_project_replays_without_sidecars_or_plan(self):
        project = MinimalProject()
        self.addCleanup(project.close)
        project_paths_before = ef.git(project.repo, "ls-files", "--cached").splitlines()
        source_bytes_before = {path: (project.repo / path).read_bytes() for path in project_paths_before}
        project_status_before = ef.git(project.repo, "status", "--porcelain", "--untracked-files=all")
        self.assertEqual(set(project_paths_before),
                         {".gitignore", "Makefile", "requirements.lock", "src/app.sh", "tests/check.sh"})
        event_id = project.allocate()
        collected = project.collect(event_id)
        project.configure_replay()
        code, bound, _stderr = project.cli("bind-manifest", "--event", event_id, "--manifest", collected["manifest_path"])
        self.assertEqual(code, 0, bound)
        manifest = json.loads((project.repo / collected["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["source"]["kind"], "caller-requirements")
        self.assertIn(ef.contract.ledger(project.repo, project.progress)[1].get("plan"), (None, "", "null"))

        replay_code, envelope = project.replay(event_id)
        result = envelope.get("result", {})
        self.assertEqual((replay_code, envelope["state"], result.get("state"), result.get("exit")),
                         (0, "ok", "observed", 0), envelope)
        self.assertEqual(result["observations"]["predicate"]["stdout_sha256"], hashlib.sha256(b"predicate-ran\n").hexdigest())
        self.assertEqual(ef.git(project.repo, "rev-parse", "HEAD"), project.head)
        self.assertEqual(ef.git(project.repo, "ls-files", "--cached").splitlines(), project_paths_before)
        self.assertEqual({path: (project.repo / path).read_bytes() for path in project_paths_before}, source_bytes_before)
        self.assertEqual(ef.git(project.repo, "status", "--porcelain", "--untracked-files=all"), project_status_before)
        self.assertFalse((project.repo / "docs/plans").exists())
        self.assertFalse((project.repo / "evidence").exists())

    def test_one_or_twenty_task_steps_keep_one_manifest_and_one_narrative_per_event(self):
        fixture = self.fixture()
        observer = ef.FixtureObserver()
        counts = []
        for task_count in (1, 20):
            code, allocated = fixture.fx.allocate()
            self.assertEqual(code, 0, allocated)
            event_id = allocated["event_id"]
            collected = None
            for _task in range(task_count):
                # Each task presents the same event-bound source and identical material bytes.
                collected = fixture.fx.collect(event_id)
            self.assertIsNotNone(collected)
            code, bound = fixture.fx.bind(event_id, collected["manifest_path"])
            self.assertEqual(code, 0, bound)
            code, dispatched = fixture.fx.dispatch(event_id, observer)
            self.assertEqual(code, 0, dispatched)
            body = ef.review_body()
            observer.return_body(observer.last_handle(), body)
            observer.record_run(observer.last_handle())
            body_source = fixture.fx.write(ef.SCOPE + "/.tmp/minimal-gate/body-" + event_id.replace(":", "-") + ".md", body.decode("utf-8"))
            code, completed = fixture.fx.run(
                "complete", "--event", event_id,
                "--body-source", body_source.relative_to(fixture.repo / ef.SCOPE).as_posix(), observer=observer,
            )
            self.assertEqual(code, 0, completed)
            row = fixture.fx.event(event_id)
            manifest_key = row["manifest_path"]
            narrative_key = row["result_path"][len(ef.SCOPE) + 1:]
            manifests = [path for path in fixture.fx.scope_entries() if path == manifest_key]
            narratives = [path for path in fixture.fx.scope_entries() if path == narrative_key]
            self.assertEqual((len(manifests), len(narratives)), (1, 1), (task_count, row))
            self.assertEqual(Path(row["manifest_path"]).name, "standalone-" + ef.FEATURE + "-" + str(row["ordinal"]) + ".json")
            self.assertNotIn("task", row["manifest_path"] + row["result_path"])
            task_artifacts = [path for path in fixture.fx.scope_entries() if "task" in path.lower()]
            self.assertEqual(task_artifacts, [], (task_count, task_artifacts))
            manifest = json.loads((fixture.repo / ef.SCOPE / row["manifest_path"]).read_text(encoding="utf-8"))
            counts.append((len(manifest["materials"]["materials"]), len(manifest["requirements"]), len(manifest["verification"]["verification_assets"])))
        self.assertEqual(counts[0], counts[1], "compare metadata cardinality; timestamps are intentionally excluded")
        _, _, rows = ef.contract.ledger(fixture.repo, ef.PROGRESS)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len([path for path in fixture.fx.scope_entries() if path.startswith("evidence/manifests/")]), 2)
        self.assertEqual(len([path for path in fixture.fx.scope_entries() if path.startswith("reviews/events/")]), 2)

    def test_replay_observations_keep_each_execution_author_and_content_identity(self):
        fixture = self.fixture()
        observer = ef.FixtureObserver()
        generations = []
        author_handles = []
        for _ in range(2):
            event_id = self.prepare_event(fixture, {"recipe": RECIPE, "predicate": PREDICATE, "control": "expected\n"})
            code, dispatched = fixture.fx.dispatch(event_id, observer)
            self.assertEqual(code, 0, dispatched)
            observations = []
            for _attempt in range(2):
                replay_code, envelope = self.replay_run(fixture, event_id)
                self.assertEqual((replay_code, envelope["state"], envelope["result"]["state"], envelope["result"]["exit"]),
                                 (0, "ok", "observed", 0), envelope)
                observations.append(envelope["result"])
            self.complete_dispatched(fixture, event_id, observer, ef.review_body(), observations[-1])
            row = fixture.fx.event(event_id)
            receipt = json.loads((fixture.repo / ef.SCOPE / row["dispatch_receipt_path"]).read_text(encoding="utf-8"))
            author_handles.append(receipt["worker_handle"])
            generation = store.archive_generation(fixture.repo, ef.PROGRESS, row["manifest_path"])
            generations.append((event_id, generation))
        self.assertEqual(len(set(author_handles)), 2, author_handles)

        raw = []
        for event_id, archived in generations:
            record = json.loads(subprocess.run(
                ("git", "show", archived["evidence_ref_oid"] + ":generations/" + archived["generation_sha256"] + "/generation.json"),
                cwd=str(fixture.repo), stdout=subprocess.PIPE, check=True,
            ).stdout)
            occurrence_members = [item for item in record["members"]
                                  if item["path"].startswith("evidence/replay/" + event_id.replace(":", "-") + "/")
                                  and "/execution" in item["path"] and item["path"].endswith(".stdout")]
            self.assertEqual(len(occurrence_members), 2, (event_id, occurrence_members))
            self.assertEqual(len({item["path"] for item in occurrence_members}), 2)
            self.assertEqual(len({item["sha256"] for item in occurrence_members}), 1)
            raw.extend((archived["evidence_ref_oid"], archived["generation_sha256"], item) for item in occurrence_members)
        raw_oids = []
        for tip, generation, item in raw:
            oid = ef.git(fixture.repo, "rev-parse", tip + ":generations/" + generation + "/members/" + item["path"])
            raw_oids.append(oid)
        self.assertEqual(len(set(raw_oids)), 1, "identical raw bytes have one Git content identity")
        self.assertEqual(len(raw), 4, "all distinct execution occurrences remain attributable")

    def test_removed_raw_object_blocks_even_when_the_sealed_summary_survives(self):
        fixture = self.fixture()
        event_id, observer = self.complete_protocol_event(fixture)
        raw_relative = ef.SCOPE + "/.tmp/minimal-gate/raw-observation.txt"
        raw_source = fixture.fx.write(raw_relative, "raw observation\n")
        raw_target = ef.SCOPE + "/evidence/replay/" + event_id.replace(":", "-") + "/fixture/execution.stdout"
        ef.phase_artifact_core.publish(fixture.repo, ef.PROGRESS, raw_relative, raw_target)
        generation = fixture.archive(event_id)["generation_sha256"]
        fixture.anchor(generation, observer)
        fixture.export(generation)
        fixture.restore(generation, fixture.repo / ef.SCOPE / RESTORED)
        result_before = (fixture.repo / fixture.fx.event(event_id)["result_path"]).read_bytes()
        raw_copy = fixture.repo / ef.SCOPE / RESTORED / "members" / "evidence/replay" / event_id.replace(":", "-") / "fixture" / "execution.stdout"
        self.assertTrue(raw_copy.is_file())
        raw_copy.unlink()
        code, envelope = self.verify(fixture.repo, event_id)
        self.assertEqual((code, envelope["state"], envelope.get("diagnostic")), (1, "blocked", "restored-mismatch"), envelope)
        self.assertEqual((fixture.repo / fixture.fx.event(event_id)["result_path"]).read_bytes(), result_before)
        self.assertTrue((fixture.repo / ef.SCOPE / fixture.fx.event(event_id)["manifest_path"]).is_file())

    def test_fresh_restoration_without_author_scope_reruns_the_predicate(self):
        fixture = self.fixture()
        recipe = "#!/bin/sh\nset -eu\ncat /inputs/control-0 >/dev/null\nprintf 'fresh-recipe-ran\\n'\n"
        predicate = "#!/bin/sh\nset -eu\ntest \"$(cat /inputs/control-0)\" = expected\nprintf 'fresh-predicate-ran\\n'\n"
        event_id = self.prepare_event(fixture, {"recipe": recipe, "predicate": predicate, "control": "expected\n"})
        run_envelope, run_result, observer = self.run_and_complete(fixture, event_id)
        self.assertEqual((run_envelope["state"], run_result["exit"]), ("ok", 0), run_envelope)
        generation = self.archive_anchor_export_restore(fixture, event_id, observer)
        self.push_evidence_ref(fixture)
        clone, clone_scope, bundle_root = self.clone_with_state(
            fixture, "fresh-minimal-gate", delete_original_scope=True, generation=generation,
        )
        self.assertFalse((clone_scope / ".tmp").exists(), "no author scratch or unrecorded replay cache crossed into the clone")
        destination = self.fetch_restore_and_materialize(fixture, clone, clone_scope, generation, bundle_root)
        self.assertTrue((destination / "generation.json").is_file())
        original_repo = fixture.repo
        fixture.fx.close()
        self.assertFalse(original_repo.exists(), "the author workspace is removed before replay")

        replay_code, envelope = self.replay_run(fixture, event_id, repo=clone)
        result = envelope.get("result", {})
        self.assertEqual((replay_code, envelope["state"], result.get("state"), result.get("exit")),
                         (0, "ok", "observed", 0), envelope)
        self.assertEqual(result["observations"]["predicate"]["stdout_sha256"], hashlib.sha256(b"fresh-predicate-ran\n").hexdigest())
        self.assertEqual(result["observations"]["predicate"]["exit"], 0)

    def test_missing_source_input_recipe_environment_prerequisite_or_predicate_blocks_by_name(self):
        source_only = MinimalProject()
        self.addCleanup(source_only.close)
        event_id = source_only.allocate()
        source = source_only.repo / source_only.scope / "evidence/caller-requirements" / (event_id.replace(":", "-") + ".json")
        source.unlink()
        with self.assertRaises(ef.contract.ContractBlocked) as caught:
            source_only.collect(event_id)
        self.assertEqual(caught.exception.diagnostic, "source-contract-missing")
        for missing_role, expected in (("input", "material-omitted"), ("environment", "environment-missing")):
            with self.subTest(missing_role=missing_role):
                fx = ef.EventFixture()
                self.addCleanup(fx.close)
                code, allocated = fx.allocate()
                self.assertEqual(code, 0, allocated)
                event_id = allocated["event_id"]
                collected = fx.collect(event_id)
                path = fx.repo / collected["manifest_path"]
                manifest = json.loads(path.read_text(encoding="utf-8"))
                manifest["materials"]["materials"] = [item for item in manifest["materials"]["materials"] if item["role"] != missing_role]
                variant = publish_manifest_variant(fx, event_id, manifest, "without-" + missing_role)
                code, envelope, _stderr = fx.cli("bind-manifest", "--event", event_id, "--manifest", variant)
                self.assertEqual((code, envelope.get("diagnostic")), (1, "manifest-invalid"), envelope)
                self.assertTrue(envelope.get("detail", "").startswith(expected + ":"), envelope)

        for missing_role in ("recipe", "predicate"):
            with self.subTest(missing_role=missing_role):
                fx = ef.EventFixture()
                self.addCleanup(fx.close)
                code, allocated = fx.allocate()
                self.assertEqual(code, 0, allocated)
                event_id = allocated["event_id"]
                slug = event_id.replace(":", "-")
                recipe = fx.write(ef.SCOPE + "/.tmp/minimal-gate/" + slug + "-recipe.sh", RECIPE)
                predicate = fx.write(ef.SCOPE + "/.tmp/minimal-gate/" + slug + "-predicate.sh", PREDICATE)
                materials = [{"path": path.relative_to(fx.repo).as_posix(), "role": role}
                             for path, role in ((recipe, "recipe"), (predicate, "predicate"))]
                collected = ef.contract.collect_contract(fx.repo, ef.PROGRESS, event_id,
                                                         environment=ef.ENVIRONMENT, materials=materials)
                manifest = json.loads((fx.repo / collected["manifest_path"]).read_text(encoding="utf-8"))
                manifest["materials"]["materials"] = [item for item in manifest["materials"]["materials"] if item["role"] != missing_role]
                variant = publish_manifest_variant(fx, event_id, manifest, "without-" + missing_role)
                code, bound, _stderr = fx.cli("bind-manifest", "--event", event_id, "--manifest", variant)
                self.assertEqual(code, 0, bound)
                checked_manifest = json.loads((fx.repo / variant).read_text(encoding="utf-8"))
                staging = Path(tempfile.mkdtemp()) / "staging"
                self.addCleanup(shutil.rmtree, str(staging.parent), ignore_errors=True)
                with self.assertRaises(runner.RunnerBlocked) as caught:
                    runner.stage_materials(fx.repo, fx.repo / ef.SCOPE, checked_manifest,
                                           checked_manifest["head"], staging)
                self.assertEqual(caught.exception.diagnostic, "material-omitted")

        fx = ef.EventFixture()
        self.addCleanup(fx.close)
        code, allocated = fx.allocate()
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        bad_environment = json.loads(json.dumps(ef.ENVIRONMENT))
        del bad_environment["dimensions"][0]["prerequisite_check"]
        with self.assertRaises(ef.contract.ContractBlocked) as caught:
            ef.contract.collect_contract(fx.repo, ef.PROGRESS, event_id, environment=bad_environment, materials=[])
        self.assertEqual(caught.exception.diagnostic, "environment-invalid")

    def test_removing_an_unrelated_debug_dump_keeps_replay_valid(self):
        project = MinimalProject()
        self.addCleanup(project.close)
        event_id = project.allocate()
        collected = project.collect(event_id)
        debug = project.write(project.scope + "/.tmp/debug/verbose-run.log", "not a replay dependency\n")
        _, _, journal = ef.phase_artifact_core.read_journal(project.repo, project.scope)
        self.assertNotIn(debug.relative_to(project.repo).as_posix(), journal["owned"])
        debug.unlink()
        project.configure_replay()
        code, bound, _stderr = project.cli("bind-manifest", "--event", event_id, "--manifest", collected["manifest_path"])
        self.assertEqual(code, 0, bound)
        replay_code, envelope = project.replay(event_id)
        self.assertEqual((replay_code, envelope["state"], envelope["result"]["state"], envelope["result"]["exit"]),
                         (0, "ok", "observed", 0), envelope)

    def test_same_event_verify_rerun_adds_no_manifest_narrative_or_execution_claim(self):
        fixture = self.fixture()
        event_id, observer = self.complete_protocol_event(fixture)
        generation = self.archive_anchor_export_restore(fixture, event_id, observer)
        row = fixture.fx.event(event_id)
        manifest_path = fixture.repo / ef.SCOPE / row["manifest_path"]
        narrative_path = fixture.repo / row["result_path"]
        manifest_before = manifest_path.read_bytes()
        narrative_before = narrative_path.read_bytes()
        scope_before = fixture.fx.scope_entries()
        event_before = dict(row)
        first = self.assert_decision(fixture.repo, event_id, "accepted")
        second = self.assert_decision(fixture.repo, event_id, "accepted")
        archived_again = fixture.archive(event_id)
        row_after = fixture.fx.event(event_id)
        self.assertEqual(first["result"]["generation_sha256"], generation)
        self.assertEqual(second["result"]["generation_sha256"], generation)
        self.assertTrue(archived_again.get("reused"), archived_again)
        self.assertEqual(store.ref_tip(fixture.repo), archived_again["evidence_ref_oid"])
        self.assertEqual((manifest_path.read_bytes(), narrative_path.read_bytes()), (manifest_before, narrative_before))
        self.assertEqual(fixture.fx.scope_entries(), scope_before)
        self.assertEqual(row_after["dispatch_attempts"], event_before["dispatch_attempts"])
        self.assertEqual(len([path for path in scope_before if path == row["result_path"][len(ef.SCOPE) + 1:]]), 1)

    def test_compact_producer_approval_text_never_substitutes_for_native_response(self):
        fixture = self.fixture(human=True)
        observer = ef.FixtureObserver()
        code, allocated = fixture.fx.allocate()
        self.assertEqual(code, 0, allocated)
        event_id = allocated["event_id"]
        collected = fixture.fx.collect(event_id)
        code, bound = fixture.fx.bind(event_id, collected["manifest_path"])
        self.assertEqual(code, 0, bound)
        code, dispatched = fixture.fx.dispatch(event_id, observer)
        self.assertEqual(code, 0, dispatched)
        compact = (b"approved_by: user\napproval_state: consumed\n"
                   b'{"schema":"semantic-review-approval/v1","answer":"approve"}\n')
        body = ef.review_body(tail=compact)
        handle = observer.last_handle()
        observer.return_body(handle, body)
        observer.record_run(handle)
        source = fixture.fx.write(ef.SCOPE + "/.tmp/minimal-gate/compact-approval.md", body.decode("utf-8"))
        code, completed = fixture.fx.run(
            "complete", "--event", event_id,
            "--body-source", source.relative_to(fixture.repo / ef.SCOPE).as_posix(), observer=observer,
        )
        self.assertEqual(code, 0, completed)
        fixture.custody_chain(event_id, observer, RESTORED)
        result = fixture.repo / fixture.fx.event(event_id)["result_path"]
        self.assertIn(compact, result.read_bytes())
        decision = self.assert_decision(fixture.repo, event_id, "blocked", "approval-required")
        self.assertEqual(decision["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
