#!/usr/bin/env python3
"""Contract tests for the canonical replay manifest (unit U3, transition T1).

Every fixture is a disposable Git repository. The module under test is
skills/implementing/scripts/evidence_contract.py.

`--matrix T1 --outcome all|forced-failure` prints one JSON observation per
outcome for the T1 row of the plan's mutation/failure-state matrix.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCRIPTS = ROOT / "skills" / "implementing" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import phase_artifact_core  # noqa: E402

spec = importlib.util.spec_from_file_location("evidence_contract", SCRIPTS / "evidence_contract.py")
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)

FEATURE = "fx"
SCOPE = ".release-loop/runs/fx"
PROGRESS = SCOPE + "/progress.md"
PLAN = "docs/plans/fixture-plan.md"
EVENT = "standalone:fx:1"
HEADER = "| ID | Statement | Layer | Obligation | Owner | Gate | Reviewer class |"
ROWS = (
    "| FX1 | Resume keeps the checkpoint digest. | integration | planning-time | planner | plan | independent-agent |",
    "| FX2 | Retry stops after three attempts. | unit | implementation-time | U1 | review | independent-agent |",
    "| FX3 | Operators approve the migration window. | end-to-end | implementation-time | U2 | review | human |",
)
ENVIRONMENT = {
    "schema": "replay-environment/v1",
    "dimensions": [
        {"name": "python", "value": "3.12", "prerequisite_check": "python3 --version"},
        {"name": "locale", "value": "C.UTF-8", "prerequisite_check": "locale"},
    ],
    "excluded": [{"name": "network", "reason": "The recipe reads only staged files."}],
}


def plan_text(rows=ROWS, extra=""):
    table = "\n".join((HEADER, "|---|---|---|---|---|---|---|") + tuple(rows))
    return "---\nschema: plan/v1\nstatus: draft\ndate: 2026-09-24\n---\n\n# Fixture plan\n\n## Claim inventory\n\n" + table + "\n" + extra


def git(repo, *args):
    result = subprocess.run(("git",) + args, cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def progress_text(base, head, plan=PLAN, events=None):
    if events is None:
        events = [(EVENT, "standalone", head)]
    rows = ""
    for event_id, kind, reviewed in events:
        rows += (
            "  - id: " + event_id + "\n"
            "    kind: " + kind + "\n"
            "    subject: fx\n"
            "    ordinal: " + event_id.rsplit(":", 1)[1] + "\n"
            "    state: started\n"
            "    reviewed_head: " + reviewed + "\n"
            "    result_path: " + SCOPE + "/reviews/events/" + event_id.replace(":", "-") + ".md\n"
            "    result_sha256: null\n"
            "    outcome: null\n"
            "    finding_inventory: []\n"
            "    source_review_event: null\n"
            "    re_review_of: null\n"
            "    source_adoption_path: null\n"
            "    source_adoption_sha256: null\n"
        )
    return (
        "---\nschema: release-loop/v1\nfeature: " + FEATURE + "\nartifact_root: " + SCOPE + "\n"
        "phase: implement\nplan: " + (plan or "null") + "\n"
        "review_events:\n" + (rows or "  []\n") +
        "current_commit_range:\n  base: " + base + "\n  head: " + head + "\n"
        "review_gate:\n  event_id: null\n  head: null\n---\n\n## Log\n"
    )


class Fixture:
    def __init__(self, plan_body=None, with_plan=True):
        self._dir = tempfile.TemporaryDirectory()
        self.repo = Path(self._dir.name).resolve() / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "false"), ("core.safecrlf", "false"), ("commit.gpgsign", "false")):
            git(self.repo, "config", key, value)
        (self.repo / ".gitignore").write_text(".release-loop/\n", encoding="utf-8")
        (self.repo / "src.txt").write_text("v1\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        if with_plan:
            self.write(PLAN, plan_body if plan_body is not None else plan_text())
        self.write("tests/check.sh", "#!/bin/sh\ntest \"$(cat src.txt)\" = v2\n")
        self.write("src.txt", "v2\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "head")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.set_progress()

    def close(self):
        self._dir.cleanup()

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def set_progress(self, **kwargs):
        self.write(PROGRESS, progress_text(self.base, self.head, **kwargs))

    def scratch(self, name, text):
        return self.write(SCOPE + "/.tmp/" + name, text).relative_to(self.repo).as_posix()

    def collect(self, materials=None, environment=ENVIRONMENT):
        if materials is None:
            materials = [{"path": self.scratch("recipe.sh", "sh tests/check.sh\n"), "role": "recipe"}]
        return contract.collect_contract(self.repo, PROGRESS, EVENT, environment=environment, materials=materials)

    def manifest(self, result):
        return json.loads((self.repo / result["manifest_path"]).read_text(encoding="utf-8"))

    def republish(self, manifest, name, reseal=True):
        if reseal:
            manifest["source_inventory_sha256"] = contract.section_sha256(manifest["claim_inventory"])
            manifest["materials_sha256"] = contract.section_sha256(manifest["materials"])
        source = self.scratch(name, contract.canonical_json(manifest))
        target = SCOPE + "/evidence/manifests/" + name
        phase_artifact_core.publish(self.repo, PROGRESS, source, target)
        return target

    def tree_state(self):
        paths = git(self.repo, "ls-files", "-co", "--exclude-standard")
        return git(self.repo, "rev-parse", "HEAD"), hashlib.sha256(paths.encode()).hexdigest(), git(self.repo, "status", "--porcelain")


class ContractCase(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.addCleanup(self.fx.close)

    def assertBlocked(self, diagnostic, target):
        with self.assertRaises(contract.ContractBlocked) as caught:
            contract.validate_contract(self.fx.repo, PROGRESS, target)
        self.assertEqual(caught.exception.diagnostic, diagnostic, str(caught.exception))
        self.assertTrue(str(caught.exception).startswith(diagnostic + ": "))

    def mutated(self, mutate, name="mutated.json", reseal=True):
        result = self.fx.collect()
        manifest = self.fx.manifest(result)
        mutate(manifest)
        return self.fx.republish(manifest, name, reseal=reseal)


class HappyPath(ContractCase):
    def test_collect_then_validate_binds_head_inventory_and_materials(self):
        result = self.fx.collect()
        self.assertEqual(set(result), {"manifest_path", "manifest_sha256", "source_inventory_sha256"})
        checked = contract.validate_contract(self.fx.repo, PROGRESS, result["manifest_path"])
        self.assertEqual(checked["manifest_sha256"], result["manifest_sha256"])
        self.assertEqual(checked["source_inventory_sha256"], result["source_inventory_sha256"])
        manifest = self.fx.manifest(result)
        self.assertEqual(manifest["schema"], "replay-manifest/v1")
        self.assertEqual((manifest["baseline"], manifest["head"]), (self.fx.base, self.fx.head))
        self.assertEqual(manifest["requirements"], ["FX1", "FX2", "FX3"])
        self.assertEqual(manifest["required_reviewer_class"], "human")
        self.assertEqual(manifest["approval_reference"], "reviews/approvals/standalone-fx-1.json")
        roles = sorted(m["role"] for m in manifest["materials"]["materials"])
        self.assertEqual(roles, ["environment", "input", "recipe"])
        assets = [a["path"] for a in manifest["verification"]["verification_assets"]]
        self.assertEqual(assets, sorted([PLAN, "src.txt", "tests/check.sh"]))
        self.assertEqual(set(manifest["verification"]), {"schema", "baseline", "head", "verification_assets", "requirements", "result_refs"})
        for material in manifest["materials"]["materials"]:
            self.assertNotIn(".tmp", material["path"])

    def test_planning_time_and_implementation_time_claims_stay_distinct(self):
        manifest = self.fx.manifest(self.fx.collect())
        obligations = {c["id"]: c["obligation"] for c in manifest["claim_inventory"]["claims"]}
        self.assertEqual(obligations, {"FX1": "planning-time", "FX2": "implementation-time", "FX3": "implementation-time"})
        anchors = {c["id"]: c["source_anchor"] for c in manifest["claim_inventory"]["claims"]}
        self.assertTrue(all(a.startswith(PLAN + "#L") for a in anchors.values()))

    def test_serialization_is_canonical_and_rerun_is_idempotent(self):
        first = self.fx.collect()
        second = self.fx.collect()
        self.assertEqual(first, second)
        text = (self.fx.repo / first["manifest_path"]).read_text(encoding="utf-8")
        self.assertEqual(text, contract.canonical_json(json.loads(text)))

    def test_changed_source_changes_every_bound_digest(self):
        first = self.fx.collect()
        self.fx.write(PLAN, plan_text(rows=(ROWS[0].replace("checkpoint digest", "checkpoint digest and size"),) + ROWS[1:]))
        git(self.fx.repo, "commit", "-qam", "revise")
        head = git(self.fx.repo, "rev-parse", "HEAD")
        self.fx.write(PROGRESS, progress_text(self.fx.base, head, events=[(EVENT, "standalone", head), ("standalone:fx:2", "standalone", head)]))
        recipe = self.fx.scratch("recipe2.sh", "sh tests/check.sh\n")
        second = contract.collect_contract(self.fx.repo, PROGRESS, "standalone:fx:2", environment=ENVIRONMENT, materials=[{"path": recipe, "role": "recipe"}])
        self.assertNotEqual(first["manifest_sha256"], second["manifest_sha256"])
        self.assertNotEqual(first["source_inventory_sha256"], second["source_inventory_sha256"])


class InventoryMutations(ContractCase):
    def test_omitted_claim(self):
        self.assertBlocked("claim-omitted", self.mutated(lambda m: m["claim_inventory"]["claims"].pop()))

    def test_extra_claim(self):
        def mutate(m):
            extra = copy.deepcopy(m["claim_inventory"]["claims"][0])
            extra["id"] = "FX9"
            m["claim_inventory"]["claims"].append(extra)
        self.assertBlocked("claim-extra", self.mutated(mutate))

    def test_duplicate_claim(self):
        self.assertBlocked("claim-duplicate", self.mutated(lambda m: m["claim_inventory"]["claims"].append(copy.deepcopy(m["claim_inventory"]["claims"][0]))))

    def test_wrong_source_claim(self):
        def mutate(m):
            m["claim_inventory"]["claims"][0]["source_anchor"] = "docs/plans/other.md#L9"
        self.assertBlocked("claim-wrong-source", self.mutated(mutate))

    def test_wrong_source_artifact(self):
        def mutate(m):
            m["source"]["path"] = "docs/plans/other.md"
        self.assertBlocked("claim-wrong-source", self.mutated(mutate))

    def test_obligation_flip_is_a_claim_mismatch(self):
        def mutate(m):
            m["claim_inventory"]["claims"][0]["obligation"] = "implementation-time"
        self.assertBlocked("claim-mismatch", self.mutated(mutate))

    def test_manifest_selected_downgrade(self):
        def mutate(m):
            for claim in m["claim_inventory"]["claims"]:
                claim["required_reviewer_class"] = "independent-agent"
            m["required_reviewer_class"] = "independent-agent"
            m["approval_reference"] = None
        self.assertBlocked("reviewer-class-downgrade", self.mutated(mutate))

    def test_manifest_level_class_must_follow_dominance(self):
        def mutate(m):
            m["required_reviewer_class"] = "independent-agent"
        self.assertBlocked("reviewer-class-downgrade", self.mutated(mutate))

    def test_stale_digest(self):
        def mutate(m):
            m["claim_inventory"]["claims"][0]["statement"] = "changed"
        self.assertBlocked("digest-mismatch", self.mutated(mutate, reseal=False))

    def test_requirements_must_equal_claim_ids(self):
        def mutate(m):
            m["requirements"] = ["FX1", "FX2"]
        self.assertBlocked("requirements-mismatch", self.mutated(mutate))

    def test_unknown_field(self):
        self.assertBlocked("manifest-shape", self.mutated(lambda m: m.update({"note": "x"})))

    def test_unknown_obligation_value(self):
        def mutate(m):
            m["claim_inventory"]["claims"][0]["obligation"] = "someday"
        self.assertBlocked("manifest-shape", self.mutated(mutate))


class MaterialMutations(ContractCase):
    def first(self, manifest, role):
        return next(m for m in manifest["materials"]["materials"] if m["role"] == role)

    def test_uncaptured_material_change(self):
        result = self.fx.collect()
        manifest = self.fx.manifest(result)
        recipe = self.first(manifest, "recipe")
        path = self.fx.repo / SCOPE / recipe["path"]
        path.write_text("sh tests/other.sh\n", encoding="utf-8")
        self.assertBlocked("material-changed", result["manifest_path"])

    def test_size_mismatch(self):
        self.assertBlocked("material-changed", self.mutated(lambda m: self.first(m, "recipe").update({"size": 1})))

    def test_temporary_final_reference(self):
        self.assertBlocked("temporary-reference", self.mutated(lambda m: self.first(m, "recipe").update({"path": ".tmp/recipe.sh"})))

    def test_absolute_material_path(self):
        self.assertBlocked("material-path-invalid", self.mutated(lambda m: self.first(m, "recipe").update({"path": "/etc/passwd"})))

    def test_traversal_material_path(self):
        self.assertBlocked("material-path-invalid", self.mutated(lambda m: self.first(m, "recipe").update({"path": "../outside"})))

    def test_abbreviated_selector(self):
        self.assertBlocked("invalid-selector", self.mutated(lambda m: self.first(m, "input").update({"selector": self.fx.head[:12]})))

    def test_branch_selector(self):
        self.assertBlocked("invalid-selector", self.mutated(lambda m: self.first(m, "input").update({"selector": "main"})))

    def test_full_oid_selector_accepted(self):
        target = self.mutated(lambda m: self.first(m, "input").update({"selector": self.fx.head}))
        contract.validate_contract(self.fx.repo, PROGRESS, target)

    def test_unknown_role(self):
        self.assertBlocked("manifest-shape", self.mutated(lambda m: self.first(m, "recipe").update({"role": "notes"})))

    def test_missing_environment(self):
        def mutate(m):
            m["materials"]["materials"] = [x for x in m["materials"]["materials"] if x["role"] != "environment"]
        self.assertBlocked("environment-missing", self.mutated(mutate))

    def test_omitted_source_input_material(self):
        def mutate(m):
            m["materials"]["materials"] = [x for x in m["materials"]["materials"] if x["role"] != "input"]
        self.assertBlocked("material-omitted", self.mutated(mutate))

    def test_no_recipe_or_predicate(self):
        def mutate(m):
            m["materials"]["materials"] = [x for x in m["materials"]["materials"] if x["role"] != "recipe"]
        self.assertBlocked("material-omitted", self.mutated(mutate))

    def test_collect_without_recipe_blocks(self):
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect(materials=[])
        self.assertEqual(caught.exception.diagnostic, "material-omitted")

    def test_duplicate_material(self):
        def mutate(m):
            m["materials"]["materials"].append(copy.deepcopy(self.first(m, "recipe")))
            m["materials"]["materials"].sort(key=lambda x: (x["role"], x["kind"], x["path"]))
        self.assertBlocked("material-duplicate", self.mutated(mutate))

    def test_material_order_is_canonical(self):
        self.assertBlocked("manifest-shape", self.mutated(lambda m: m["materials"]["materials"].reverse()))

    def test_environment_dimension_without_prerequisite(self):
        env = copy.deepcopy(ENVIRONMENT)
        del env["dimensions"][0]["prerequisite_check"]
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect(environment=env)
        self.assertEqual(caught.exception.diagnostic, "environment-invalid")

    def test_excluded_dimension_without_reason(self):
        env = copy.deepcopy(ENVIRONMENT)
        env["excluded"][0]["reason"] = ""
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect(environment=env)
        self.assertEqual(caught.exception.diagnostic, "environment-invalid")

    def test_unowned_manifest(self):
        result = self.fx.collect()
        text = (self.fx.repo / result["manifest_path"]).read_text(encoding="utf-8")
        self.fx.write(SCOPE + "/evidence/manifests/handwritten.json", text)
        self.assertBlocked("manifest-not-owned", SCOPE + "/evidence/manifests/handwritten.json")

    def test_scratch_manifest(self):
        result = self.fx.collect()
        text = (self.fx.repo / result["manifest_path"]).read_text(encoding="utf-8")
        scratch = self.fx.scratch("manifest.json", text)
        self.assertBlocked("temporary-reference", scratch)


class CoverageMutations(ContractCase):
    def test_incomplete_asset_coverage(self):
        self.assertBlocked("asset-coverage-incomplete", self.mutated(lambda m: m["verification"]["verification_assets"].pop()))

    def test_asset_order_is_canonical(self):
        self.assertBlocked("manifest-shape", self.mutated(lambda m: m["verification"]["verification_assets"].reverse()))

    def test_observations_must_be_a_list(self):
        self.assertBlocked("manifest-shape", self.mutated(lambda m: m["verification"]["verification_assets"][0].update({"observations": ""})))

    def test_extra_asset(self):
        def mutate(m):
            extra = copy.deepcopy(m["verification"]["verification_assets"][0])
            extra["path"] = "unchanged.txt"
            m["verification"]["verification_assets"].append(extra)
        self.assertBlocked("asset-coverage-extra", self.mutated(mutate))

    def test_verification_head_must_match(self):
        self.assertBlocked("event-head-mismatch", self.mutated(lambda m: m["verification"].update({"head": self.fx.base})))

    def test_event_head_mismatch(self):
        self.assertBlocked("event-head-mismatch", self.mutated(lambda m: m.update({"head": self.fx.base})))

    def test_unknown_event(self):
        self.assertBlocked("event-unknown", self.mutated(lambda m: m.update({"event_id": "standalone:fx:7"})))

    def test_baseline_mismatch(self):
        self.assertBlocked("baseline-mismatch", self.mutated(lambda m: m.update({"baseline": self.fx.head})))

    def test_approval_reference_required_for_human(self):
        self.assertBlocked("approval-reference-invalid", self.mutated(lambda m: m.update({"approval_reference": None})))

    def test_approval_reference_rejects_other_path(self):
        self.assertBlocked("approval-reference-invalid", self.mutated(lambda m: m.update({"approval_reference": "reviews/approvals/other.json"})))


class SourceContracts(unittest.TestCase):
    def blocked(self, fx, diagnostic):
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, diagnostic, str(caught.exception))

    def test_missing_source_contract_blocks_before_dispatch(self):
        fx = Fixture(plan_body="---\nschema: plan/v1\ndate: 2026-09-24\n---\n\n# No claims here\n")
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-missing")

    def test_two_claim_tables_are_ambiguous(self):
        fx = Fixture(plan_body=plan_text() + "\n" + plan_text().split("## Claim inventory\n\n", 1)[1])
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-ambiguous")

    def test_duplicate_source_ids_are_ambiguous(self):
        fx = Fixture(plan_body=plan_text(rows=ROWS + (ROWS[0],)))
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-ambiguous")

    def test_unknown_reviewer_class_in_source(self):
        fx = Fixture(plan_body=plan_text(rows=(ROWS[0].replace("independent-agent", "lead"),)))
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-invalid")

    def test_manifest_claim_requires_layer_and_owner(self):
        fx = Fixture()
        self.addCleanup(fx.close)
        manifest = fx.manifest(fx.collect())
        for field in ("layer", "owner"):
            invalid = copy.deepcopy(manifest)
            invalid["claim_inventory"]["claims"][0][field] = None
            with self.subTest(field=field):
                with self.assertRaises(contract.ContractBlocked) as caught:
                    contract.check_shape(invalid)
                self.assertEqual(caught.exception.diagnostic, "manifest-shape")

    def test_reviewed_empty_inventory_requires_reason(self):
        fx = Fixture(plan_body="---\nschema: plan/v1\ndate: 2026-09-24\n---\n\n## Claim inventory\n\nEmpty claim inventory: \n")
        self.addCleanup(fx.close)
        self.blocked(fx, "empty-inventory-reason")

    def test_stray_claim_row_after_table_is_ambiguous(self):
        fx = Fixture(plan_body=plan_text(rows=ROWS[:2]) + "\n" + ROWS[2] + "\n")
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-ambiguous")

    def test_claim_inventory_marker_outside_section_does_not_certify(self):
        body = (
            "---\nschema: plan/v1\nstatus: draft\ndate: 2026-09-24\n---\n\n"
            "## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, "source-contract-missing")

    def test_crlf_post_cutover_inventory_marker_outside_section_blocks(self):
        body = (
            "---\r\nschema: plan/v1\r\nstatus: draft\r\ndate: 2026-09-24\r\n---\r\n\r\n"
            "## Scope\r\nEmpty claim inventory: no acceptance criterion was added.\r\n"
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        self.blocked(fx, "source-contract-missing")

    def test_invalid_calendar_plan_date_blocks_collection(self):
        body = plan_text().replace("date: 2026-09-24", "date: 2026-08-32")
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        self.blocked(fx, "plan-date-invalid")

    def test_missing_plan_date_blocks_collection(self):
        body = plan_text().replace("date: 2026-09-24\n", "")
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        self.blocked(fx, "plan-date-invalid")

    def test_duplicate_old_then_new_plan_dates_block_collection(self):
        body = (
            "---\nschema: plan/v1\nstatus: draft\n"
            "date: 2026-08-31\ndate: 2026-09-24\n---\n\n"
            "## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        self.blocked(fx, "plan-date-duplicate")

    def test_duplicate_new_then_old_plan_dates_block_collection(self):
        body = (
            "---\nschema: plan/v1\nstatus: draft\n"
            "date: 2026-09-24\ndate: 2026-08-31\n---\n\n"
            "## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        self.blocked(fx, "plan-date-duplicate")

    def test_quoted_valid_plan_date_accepts_collection(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                body = plan_text().replace(
                    "date: 2026-09-24", "date: %s2026-09-24%s" % (quote, quote)
                )
                fx = Fixture(plan_body=body)
                self.addCleanup(fx.close)
                result = fx.collect()
                manifest = fx.manifest(result)
                self.assertEqual(
                    [claim["id"] for claim in manifest["claim_inventory"]["claims"]],
                    ["FX1", "FX2", "FX3"],
                )

    def test_quoted_invalid_plan_date_blocks_collection(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                body = plan_text().replace(
                    "date: 2026-09-24", "date: %s2026-08-32%s" % (quote, quote)
                )
                fx = Fixture(plan_body=body)
                self.addCleanup(fx.close)
                self.blocked(fx, "plan-date-invalid")

    def test_claim_table_outside_section_does_not_certify(self):
        table = plan_text().split("## Claim inventory\n\n", 1)[1]
        body = (
            "---\nschema: plan/v1\nstatus: draft\ndate: 2026-09-24\n---\n\n"
            "## Scope\n" + table
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, "source-contract-missing")

    def test_fenced_nested_inventory_example_does_not_certify(self):
        body = (
            "---\nschema: plan/v1\nstatus: draft\ndate: 2026-09-24\n---\n\n"
            "## Scope\n\n````markdown\n```\n## Claim inventory\n"
            "Empty claim inventory: example only\n```\n````\n"
        )
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, "source-contract-missing")

    def test_duplicate_claim_inventory_sections_are_ambiguous(self):
        fx = Fixture(plan_body=plan_text() + "\n## Claim inventory\n")
        self.addCleanup(fx.close)
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, "source-contract-ambiguous")

    def test_malformed_claim_table_outside_section_is_ambiguous(self):
        body = plan_text() + "\n## Scope\n| ID | Statement |\n|---|---|\n"
        fx = Fixture(plan_body=body)
        self.addCleanup(fx.close)
        with self.assertRaises(contract.ContractBlocked) as caught:
            fx.collect()
        self.assertEqual(caught.exception.diagnostic, "source-contract-ambiguous")

    def test_historical_plan_without_inventory_is_uncertified(self):
        fx = Fixture(plan_body="---\nschema: plan/v1\nstatus: approved\ndate: 2026-09-22\n---\n\n# Old plan\n")
        self.addCleanup(fx.close)
        self.blocked(fx, "historical-uncertified")

    def test_event_without_kind_is_unknown(self):
        fx = Fixture()
        self.addCleanup(fx.close)
        text = (fx.repo / PROGRESS).read_text(encoding="utf-8").replace("    kind: standalone\n", "")
        fx.write(PROGRESS, text)
        self.blocked(fx, "event-unknown")

    def test_reviewed_empty_inventory_with_reason(self):
        fx = Fixture(plan_body="---\nschema: plan/v1\ndate: 2026-09-24\n---\n\n## Claim inventory\n\nEmpty claim inventory: documentation-only change with no behavior claim.\n")
        self.addCleanup(fx.close)
        result = fx.collect()
        manifest = fx.manifest(result)
        self.assertEqual(manifest["claim_inventory"]["claims"], [])
        self.assertEqual(manifest["claim_inventory"]["empty_reason"], "documentation-only change with no behavior claim.")
        self.assertEqual(manifest["required_reviewer_class"], "independent-agent")
        self.assertIsNone(manifest["approval_reference"])
        contract.validate_contract(fx.repo, PROGRESS, result["manifest_path"])


class CallerRequirements(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(with_plan=False)
        self.addCleanup(self.fx.close)
        self.fx.set_progress(plan=None)
        self.fx.write("docs/issue.md", "Imports reject duplicate keys.\n")
        git(self.fx.repo, "add", ".")
        git(self.fx.repo, "commit", "-qm", "issue")
        self.fx.head = git(self.fx.repo, "rev-parse", "HEAD")
        self.fx.set_progress(plan=None)
        self.issue_sha = hashlib.sha256(b"Imports reject duplicate keys.\n").hexdigest()

    def record(self, rows):
        payload = {"schema": "caller-requirements/v1", "event_id": EVENT, "requirements": rows}
        source = self.fx.scratch("caller.json", contract.canonical_json(payload))
        phase_artifact_core.publish(self.fx.repo, PROGRESS, source, SCOPE + "/evidence/caller-requirements/standalone-fx-1.json")

    def row(self, ident="REQ1", cls="independent-agent", sha=None, layer="integration", owner="U1"):
        return {
            "id": ident,
            "source_ref": "reviewed-head:docs/issue.md",
            "source_sha256": sha or self.issue_sha,
            "layer": layer,
            "owner": owner,
            "required_reviewer_class": cls,
        }

    def blocked(self, diagnostic):
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect()
        self.assertEqual(caught.exception.diagnostic, diagnostic, str(caught.exception))

    def test_no_plan_without_record_blocks(self):
        self.blocked("source-contract-missing")

    def test_no_plan_record_derives_inventory(self):
        self.record([self.row("REQ1"), self.row("REQ2", "human")])
        result = self.fx.collect()
        manifest = self.fx.manifest(result)
        self.assertEqual(manifest["source"]["kind"], "caller-requirements")
        self.assertEqual(manifest["requirements"], ["REQ1", "REQ2"])
        self.assertEqual(manifest["required_reviewer_class"], "human")
        self.assertEqual(manifest["claim_inventory"]["claims"][0]["statement"], "Imports reject duplicate keys.")
        self.assertEqual(manifest["claim_inventory"]["claims"][0]["layer"], "integration")
        self.assertEqual(manifest["claim_inventory"]["claims"][0]["owner"], "U1")
        contract.validate_contract(self.fx.repo, PROGRESS, result["manifest_path"])

    def test_null_layer_blocks_caller_record(self):
        self.record([self.row(layer=None)])
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect()
        self.assertEqual(str(caught.exception), "caller-requirements-invalid: row 'REQ1' layer")

    def test_unknown_layer_blocks_caller_record(self):
        self.record([self.row(layer="unknown")])
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect()
        self.assertEqual(str(caught.exception), "caller-requirements-invalid: row 'REQ1' layer")

    def test_null_owner_blocks_caller_record(self):
        self.record([self.row(owner=None)])
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect()
        self.assertEqual(str(caught.exception), "caller-requirements-invalid: row 'REQ1' owner")

    def test_empty_owner_blocks_caller_record(self):
        self.record([self.row(owner="  ")])
        with self.assertRaises(contract.ContractBlocked) as caught:
            self.fx.collect()
        self.assertEqual(str(caught.exception), "caller-requirements-invalid: row 'REQ1' owner")

    def test_duplicate_rows(self):
        self.record([self.row("REQ1"), self.row("REQ1")])
        self.blocked("caller-requirements-invalid")

    def test_conflicting_classes(self):
        self.record([self.row("REQ1"), self.row("REQ1", "human")])
        self.blocked("caller-requirements-invalid")

    def test_unsorted_rows(self):
        self.record([self.row("REQ2"), self.row("REQ1")])
        self.blocked("caller-requirements-invalid")

    def test_source_digest_mismatch(self):
        self.record([self.row(sha="0" * 64)])
        self.blocked("material-changed")
    def test_invalid_utf8_source_blocks_caller_requirements(self):
        source = self.fx.repo / "docs" / "issue.md"
        source.write_bytes(b"\xff")
        git(self.fx.repo, "add", "docs/issue.md")
        git(self.fx.repo, "commit", "-qm", "invalid text source")
        self.fx.head = git(self.fx.repo, "rev-parse", "HEAD")
        self.fx.set_progress(plan=None)
        digest = hashlib.sha256(b"\xff").hexdigest()
        self.record([self.row(sha=digest)])
        self.blocked("caller-requirements-invalid")


    def test_unowned_record(self):
        payload = {"schema": "caller-requirements/v1", "event_id": EVENT, "requirements": [self.row()]}
        self.fx.write(SCOPE + "/evidence/caller-requirements/standalone-fx-1.json", contract.canonical_json(payload))
        self.blocked("caller-requirements-not-owned")

    def test_plan_and_record_together_are_ambiguous(self):
        self.record([self.row()])
        self.fx.write(PLAN, plan_text())
        git(self.fx.repo, "add", ".")
        git(self.fx.repo, "commit", "-qm", "plan")
        self.fx.head = git(self.fx.repo, "rev-parse", "HEAD")
        self.fx.set_progress()
        self.blocked("source-contract-ambiguous")


FAULT = "before-material-publish"
CORE_FAULT = "publish-before-prepare"
# The existing publisher can compensate only a prepared pending row, so the
# compensation probe interrupts after prepare, still before final publication.
COMPENSATION_CORE_FAULT = "publish-after-prepare"
MATERIALS_PREFIX = "injected publish interruption: " + SCOPE + "/evidence/materials/"


class Cancelled(BaseException):
    """Fixture-only stand-in for an operator cancellation signal."""


def inject(core_fault, action):
    os.environ[phase_artifact_core.FAILURE_ENV] = core_fault
    try:
        action()
    except phase_artifact_core.ArtifactBlocked as exc:
        message = str(exc)
    else:
        raise AssertionError("fault did not interrupt capture")
    finally:
        del os.environ[phase_artifact_core.FAILURE_ENV]
    if not message.startswith(MATERIALS_PREFIX):
        raise AssertionError("wrong-cause evidence: " + message)
    return message


def scope_state(fx, scratch):
    _, _, journal = phase_artifact_core.read_journal(fx.repo, SCOPE)
    materials = {k: v for k, v in journal["owned"].items() if k.startswith("evidence/materials/")}
    return {
        "scratch_exists": (fx.repo / scratch).is_file(),
        "materials_owned": len(materials),
        "material_digests": sorted(materials.values()),
        "manifest_absent": not (fx.repo / SCOPE / "evidence" / "manifests").exists(),
        "journal_pending": journal["pending"],
        "owned": journal["owned"],
    }


def cancelling_publish(stop_at):
    real = contract.publish

    def publish(repo, progress, source, target):
        if "/evidence/" + stop_at + "/" in target:
            raise Cancelled(target)
        return real(repo, progress, source, target)
    return publish


def observe_t1(outcome):
    fx = Fixture()
    try:
        recipe = fx.scratch("recipe.sh", "sh tests/check.sh\n")
        materials = [{"path": recipe, "role": "recipe"}]
        collect = lambda: fx.collect(materials=materials)  # noqa: E731
        before = fx.tree_state()
        record = {"transition": "T1", "outcome": outcome, "fault_name": None, "mechanism_fired": False}
        if outcome == "success":
            result = collect()
            record.update(state="published", manifest_sha256=result["manifest_sha256"])
        elif outcome in ("forced-failure", "rerun"):
            message = inject(CORE_FAULT, collect)
            state = scope_state(fx, recipe)
            partial = {
                "owned_scratch_exists": state["scratch_exists"],
                "final_snapshot_absent": state["materials_owned"] == 0,
                "journal_pending": state["journal_pending"],
                "manifest_absent": state["manifest_absent"],
            }
            if partial != {"owned_scratch_exists": True, "final_snapshot_absent": True, "journal_pending": None, "manifest_absent": True}:
                raise AssertionError("unexpected partial state: " + json.dumps(partial))
            record.update(fault_name=FAULT, mechanism_fired=True, operation="collect_contract/material-publish", output=message, partial_state=partial)
            if outcome == "rerun":
                result = collect()
                contract.validate_contract(fx.repo, PROGRESS, result["manifest_path"])
                record.update(state="published-after-rerun", manifest_sha256=result["manifest_sha256"])
            else:
                record.update(state="interrupted")
        elif outcome == "compensation":
            message = inject(COMPENSATION_CORE_FAULT, collect)
            state = scope_state(fx, recipe)
            pending = state["journal_pending"] or {}
            record["pending_state"] = {
                "scratch_exists": state["scratch_exists"],
                "final_absent": state["materials_owned"] == 0 and not (fx.repo / SCOPE / pending.get("target", "x")).exists(),
                "pending_source": pending.get("source"),
            }
            result = phase_artifact_core.compensate(fx.repo, PROGRESS)
            state = scope_state(fx, recipe)
            record["post_compensation"] = {
                "scratch_exists": state["scratch_exists"],
                "final_absent": state["materials_owned"] == 0 and not (fx.repo / SCOPE / pending.get("target", "x")).exists(),
                "journal_pending": state["journal_pending"],
                "owned": state["owned"],
            }
            record.update(fault_name=FAULT, core_fault=COMPENSATION_CORE_FAULT, mechanism_fired=True,
                          operation="phase_artifact_core.compensate", output=message, compensation_result=result, state="compensated")
        elif outcome == "headless":
            ledger_before = (fx.repo / PROGRESS).read_bytes()
            result = collect()
            checked = contract.validate_contract(fx.repo, PROGRESS, result["manifest_path"])
            manifest = fx.manifest(result)
            events = contract.ledger(fx.repo, PROGRESS)[2]
            record.update(
                state="captured-not-accepted",
                required_reviewer_class=checked["required_reviewer_class"],
                approval_record_absent=not (fx.repo / SCOPE / manifest["approval_reference"]).exists(),
                ledger_unchanged=(fx.repo / PROGRESS).read_bytes() == ledger_before,
                event_state=contract.bound_event(events, EVENT)["state"],
            )
        elif outcome == "abort":
            fired = []
            for stop_at, key in (("materials", "before_publication"), ("manifests", "after_publication")):
                if key == "after_publication":
                    recipe = fx.scratch("recipe.sh", "sh tests/check.sh\n")
                original = contract.publish
                contract.publish = cancelling_publish(stop_at)
                try:
                    collect()
                except Cancelled as exc:
                    fired.append(str(exc))
                else:
                    raise AssertionError("cancellation did not interrupt " + stop_at)
                finally:
                    contract.publish = original
                state = scope_state(fx, recipe)
                if key == "before_publication":
                    record[key] = {k: state[k] for k in ("scratch_exists", "materials_owned", "manifest_absent", "journal_pending")}
                else:
                    record[key] = {k: state[k] for k in ("materials_owned", "material_digests", "manifest_absent", "journal_pending")}
            recipe = fx.scratch("recipe.sh", "sh tests/check.sh\n")
            result = collect()
            contract.validate_contract(fx.repo, PROGRESS, result["manifest_path"])
            record.update(
                state="aborted-then-resumed", mechanism_fired=len(fired) == 2, operation="collect_contract/cancel",
                cancelled_targets=fired, resumed_material_digests=scope_state(fx, recipe)["material_digests"],
                manifest_sha256=result["manifest_sha256"],
            )
        else:
            raise AssertionError("unknown outcome " + outcome)
        after = fx.tree_state()
        if before != after:
            raise AssertionError("project tree or HEAD changed")
        record["before_state_sha256"] = hashlib.sha256(json.dumps(before).encode()).hexdigest()
        record["after_state_sha256"] = hashlib.sha256(json.dumps(after).encode()).hexdigest()
        record["exit"] = 0
        return record
    finally:
        fx.close()


T1_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T1_STATES = {
    "success": "published",
    "forced-failure": "interrupted",
    "rerun": "published-after-rerun",
    "compensation": "compensated",
    "headless": "captured-not-accepted",
    "abort": "aborted-then-resumed",
}


class MatrixT1(unittest.TestCase):
    def test_all_six_outcomes(self):
        seen = []
        for outcome in T1_OUTCOMES:
            record = observe_t1(outcome)
            seen.append(record["outcome"])
            self.assertEqual(record["state"], T1_STATES[outcome])
            self.assertEqual(record["exit"], 0)
            self.assertEqual(record["before_state_sha256"], record["after_state_sha256"])
            if outcome in ("forced-failure", "rerun", "compensation", "abort"):
                self.assertTrue(record["mechanism_fired"], outcome)
        self.assertEqual(tuple(seen), T1_OUTCOMES)

    def test_compensation_removes_only_the_owned_pending_scratch(self):
        record = observe_t1("compensation")
        self.assertEqual(record["pending_state"], {"scratch_exists": True, "final_absent": True, "pending_source": ".tmp/recipe.sh"})
        self.assertEqual(record["post_compensation"], {"scratch_exists": False, "final_absent": True, "journal_pending": None, "owned": {}})

    def test_headless_capture_is_not_acceptance(self):
        record = observe_t1("headless")
        self.assertEqual(record["required_reviewer_class"], "human")
        self.assertTrue(record["approval_record_absent"])
        self.assertTrue(record["ledger_unchanged"])
        self.assertEqual(record["event_state"], "started")

    def test_abort_before_and_after_material_publication(self):
        record = observe_t1("abort")
        self.assertEqual(record["before_publication"], {"scratch_exists": True, "materials_owned": 0, "manifest_absent": True, "journal_pending": None})
        after = record["after_publication"]
        self.assertEqual((after["materials_owned"], after["manifest_absent"], after["journal_pending"]), (2, True, None))
        self.assertEqual(record["resumed_material_digests"], after["material_digests"])


def matrix_main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", required=True, choices=("T1",))
    parser.add_argument("--outcome", required=True, choices=("all", "forced-failure"))
    args = parser.parse_args(argv)
    outcomes = T1_OUTCOMES if args.outcome == "all" else ("forced-failure",)
    try:
        for outcome in outcomes:
            print(json.dumps(observe_t1(outcome), sort_keys=True))
    except AssertionError as exc:
        print("FAIL: [reproducible-evidence] matrix T1: " + str(exc), file=sys.stderr)
        return 1
    print("PASS: [reproducible-evidence] matrix T1 outcomes=" + ",".join(outcomes))
    return 0


if __name__ == "__main__":
    if "--matrix" in sys.argv[1:]:
        raise SystemExit(matrix_main(sys.argv[1:]))
    unittest.main()
