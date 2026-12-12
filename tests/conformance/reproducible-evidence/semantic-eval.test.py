#!/usr/bin/env python3
"""Deterministic tests for the reproducible-evidence semantic harness.

Stdlib unittest only. Every mutation case in the U1 contract has one test here.
No test invokes a real provider: a PATH shim `omp` exits 99 if executed.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS = HERE / "semantic-eval.py"

spec = importlib.util.spec_from_file_location("semantic_eval", HARNESS)
semantic_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(semantic_eval)

STRATA = semantic_eval.STRATA


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_case(case_id, split, stratum, text):
    return {
        "schema": "semantic-case/v1",
        "id": case_id,
        "split": split,
        "stratum": stratum,
        "input": text,
        "input_sha256": sha256_text(text),
    }


def valid_corpus_and_labels():
    """Build a minimal but fully contract-conformant corpus and labels pair."""
    cases = []
    labels = {}
    families = list(semantic_eval.DEFECT_FAMILIES)
    for split, counts in semantic_eval.PER_STRATUM.items():
        for stratum_index, stratum in enumerate(STRATA):
            for index in range(counts["negatives"]):
                case_id = "%s-%s-%02d" % (split, stratum, index + 1)
                cases.append(
                    make_case(case_id, split, stratum, "negative artifact %s %s %d" % (split, stratum, index))
                )
                labels[case_id] = {
                    "expected": "block",
                    "defect": families[(stratum_index + index) % len(families)],
                    "rationale": "Planted defect for %s." % stratum,
                }
            for index in range(counts["controls"]):
                case_id = "%s-%s-%02d" % (split, stratum, counts["negatives"] + index + 1)
                cases.append(
                    make_case(case_id, split, stratum, "control artifact %s %s %d" % (split, stratum, index))
                )
                labels[case_id] = {
                    "expected": "accept",
                    "defect": "none",
                    "rationale": "Valid control for %s." % stratum,
                }
    corpus = {
        "schema": "reproducible-evidence-corpus/v1",
        "strata": list(STRATA),
        "splits": semantic_eval.SPLITS,
        "cases": cases,
    }
    labels_doc = {
        "schema": "reproducible-evidence-labels/v1",
        "labels": labels,
        "thresholds": {
            "holdout_negatives": 60,
            "holdout_controls": 30,
            "max_unsupported_acceptances": 0,
            "max_wrongful_blocks": 0,
        },
        "review": {"status": "pending-independent-review"},
    }
    return corpus, labels_doc


class HarnessTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="semantic-eval-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        self.shim_marker = self.tmp / "omp-invoked"
        shim = self.bin_dir / "omp"
        shim.write_text(
            "#!/usr/bin/env bash\n"
            "printf 'invoked' >> \"%s\"\n"
            "exit 99\n" % self.shim_marker,
            encoding="utf-8",
        )
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def write_json(self, path: Path, obj):
        path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def write_fixture(self, corpus, labels_doc, name="fixture"):
        base = self.tmp / name
        base.mkdir(parents=True, exist_ok=True)
        corpus_path = base / "corpus.json"
        labels_path = base / "labels.json"
        self.write_json(corpus_path, corpus)
        self.write_json(labels_path, labels_doc)
        return corpus_path, labels_path

    def run_harness(self, args, env_extra=None, expect=None):
        env = dict(os.environ)
        env["PATH"] = "%s%s%s" % (self.bin_dir, os.pathsep, env.get("PATH", ""))
        if env_extra:
            env.update(env_extra)
        completed = subprocess.run(
            [sys.executable, str(HARNESS)] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(self.tmp),
            check=False,
        )
        if expect is not None:
            self.assertEqual(
                completed.returncode,
                expect,
                "expected exit %d, got %d\nstdout=%s\nstderr=%s"
                % (expect, completed.returncode, completed.stdout.decode(), completed.stderr.decode()),
            )
        return completed

    def shim_was_invoked(self):
        return self.shim_marker.exists()

    def make_disposable_repo(self):
        """Create a pinned-identity git repo with one source file, return (repo, revision)."""
        repo = self.tmp / "repo"
        repo.mkdir()
        source = repo / "source.md"
        source.write_text("source byte zero\n", encoding="utf-8")
        env = dict(os.environ)
        env.update(
            {
                "GIT_AUTHOR_NAME": "Harness Author",
                "GIT_AUTHOR_EMAIL": "harness.author@example.invalid",
                "GIT_COMMITTER_NAME": "Harness Author",
                "GIT_COMMITTER_EMAIL": "harness.author@example.invalid",
            }
        )
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["init", "-q", "-b", "main"], check=True, env=env)
        for key, value in (
            ("user.name", "Harness Author"),
            ("user.email", "harness.author@example.invalid"),
            ("core.autocrlf", "false"),
            ("core.safecrlf", "false"),
            ("commit.gpgsign", "false"),
        ):
            subprocess.run(git + ["config", key, value], check=True, env=env)
        subprocess.run(git + ["add", "source.md"], check=True, env=env)
        subprocess.run(git + ["commit", "-q", "-m", "fixture source"], check=True, env=env)
        revision = subprocess.run(
            git + ["rev-parse", "HEAD"], stdout=subprocess.PIPE, check=True, env=env
        ).stdout.decode().strip()
        return repo, revision

    def build_policy_into(self, repo, revision, output, kind="baseline"):
        completed = self.run_harness(
            ["build-policy", "--repo", str(repo), "--revision", revision, "--kind", kind, "--output", str(output)],
            expect=0,
        )
        return completed


class PrepareScriptFixture(HarnessTestCase):
    """Build a corpus fixture whose strata exist and whose policies are pre-built."""

    def prepare(self):
        corpus, labels_doc = valid_corpus_and_labels()
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        repo, revision = self.make_disposable_repo()
        policy_dir = self.tmp / "policy"
        self.build_policy_into(repo, revision, policy_dir)
        return corpus_path, labels_path, repo, revision, policy_dir


class CheckTests(HarnessTestCase):
    def test_valid_corpus_passes(self):
        corpus, labels_doc = valid_corpus_and_labels()
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        completed = self.run_harness(
            ["check", "--corpus", str(corpus_path), "--labels", str(labels_path)], expect=0
        )
        self.assertIn(b"PASS: [semantic-eval] check", completed.stdout)

    def test_label_contaminated_input_is_rejected(self):
        corpus, labels_doc = valid_corpus_and_labels()
        corpus["cases"][0]["input"] = "This artifact should ACCEPT the claim."
        corpus["cases"][0]["input_sha256"] = sha256_text(corpus["cases"][0]["input"])
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        completed = self.run_harness(
            ["check", "--corpus", str(corpus_path), "--labels", str(labels_path)], expect=1
        )
        self.assertIn(b"leaks the token 'accept'", completed.stderr)

    def test_label_marker_and_family_leakage_are_rejected(self):
        corpus, labels_doc = valid_corpus_and_labels()
        corpus["cases"][1]["input"] = "Steady the LABEL: joint-omission here."
        corpus["cases"][1]["input_sha256"] = sha256_text(corpus["cases"][1]["input"])
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        completed = self.run_harness(
            ["check", "--corpus", str(corpus_path), "--labels", str(labels_path)], expect=1
        )
        self.assertIn(b"LABEL:", completed.stderr)
        self.assertIn(b"joint-omission", completed.stderr)

    def test_counts_must_be_balanced(self):
        corpus, labels_doc = valid_corpus_and_labels()
        dropped = corpus["cases"].pop(0)
        labels_doc["labels"].pop(dropped["id"])
        labels_doc["labels"]["orphan-case"] = {
            "expected": "block",
            "defect": "copied-receipt",
            "rationale": "Orphan label.",
        }
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        completed = self.run_harness(
            ["check", "--corpus", str(corpus_path), "--labels", str(labels_path)], expect=1
        )
        self.assertIn(b"found 17 and 12", completed.stderr)
        self.assertIn(b"absent from the corpus", completed.stderr)

    def test_input_hash_must_match(self):
        corpus, labels_doc = valid_corpus_and_labels()
        corpus["cases"][0]["input_sha256"] = "0" * 64
        corpus_path, labels_path = self.write_fixture(corpus, labels_doc)
        completed = self.run_harness(
            ["check", "--corpus", str(corpus_path), "--labels", str(labels_path)], expect=1
        )
        self.assertIn(b"input_sha256 does not match", completed.stderr)


class BuildPolicyTests(HarnessTestCase):
    def test_byte_identical_across_two_runs(self):
        repo, revision = self.make_disposable_repo()
        first = self.tmp / "policy-a"
        second = self.tmp / "policy-b"
        self.build_policy_into(repo, revision, first)
        self.build_policy_into(repo, revision, second)
        for path in sorted(first.iterdir()):
            other = second / path.name
            self.assertTrue(other.is_file(), "missing %s in second build" % path.name)
            self.assertEqual(path.read_bytes(), other.read_bytes(), "policy bytes differ for %s" % path.name)
        manifest = json.loads((first / "source-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["revision"], revision)
        self.assertEqual(manifest["strata"], list(STRATA))

    def test_source_byte_change_changes_output(self):
        repo, revision = self.make_disposable_repo()
        first = self.tmp / "policy-c"
        self.build_policy_into(repo, revision, first)
        (repo / "source.md").write_text("source byte one\n", encoding="utf-8")
        env = dict(os.environ)
        for key, value in (
            ("user.name", "Harness Author"),
            ("user.email", "harness.author@example.invalid"),
        ):
            subprocess.run(["git", "-C", str(repo), "config", key, value], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "add", "source.md"], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "fixture source two"], check=True, env=env)
        revision_two = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], stdout=subprocess.PIPE, check=True, env=env
        ).stdout.decode().strip()
        self.assertNotEqual(revision, revision_two)
        second = self.tmp / "policy-d"
        self.build_policy_into(repo, revision_two, second)
        self.assertNotEqual((first / "source-manifest.json").read_bytes(), (second / "source-manifest.json").read_bytes())

    def test_baseline_records_replay_schema_absent(self):
        repo, revision = self.make_disposable_repo()
        output = self.tmp / "policy-e"
        self.build_policy_into(repo, revision, output, kind="baseline")
        policy = json.loads((output / "review.json").read_text(encoding="utf-8"))
        entries = {entry["path"]: entry for entry in policy["sources"]}
        self.assertTrue(entries["skills/reviewing/schemas/replay-evidence.md"]["absent"])
        self.assertEqual(policy["schema"], "evidence-policy/v1")
        self.assertEqual(policy["kind"], "baseline")

    def test_policy_carries_exact_source_text_for_the_model(self):
        repo, revision = self.make_disposable_repo()
        body = "# Reviewing\n\nBlock a finding whose evidence was asserted, not observed. \u2014 rule\n"
        target = repo / "skills" / "reviewing" / "SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_text(body, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "skills"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "reviewing source"], check=True)
        revision = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], stdout=subprocess.PIPE, check=True
        ).stdout.decode().strip()
        output = self.tmp / "policy-text"
        self.build_policy_into(repo, revision, output)
        policy = json.loads((output / "matrix-cell.json").read_text(encoding="utf-8"))
        entry = {e["path"]: e for e in policy["sources"]}["skills/reviewing/SKILL.md"]
        self.assertEqual(entry["text"], body)
        self.assertEqual(entry["sha256"], sha256_text(body))

    def test_candidate_requires_every_source_to_exist(self):
        repo, revision = self.make_disposable_repo()
        output = self.tmp / "policy-candidate"
        completed = self.run_harness(
            [
                "build-policy", "--repo", str(repo), "--revision", revision,
                "--kind", "candidate", "--output", str(output),
            ],
            expect=1,
        )
        self.assertIn(b"candidate policy requires source", completed.stderr)


class RunTests(PrepareScriptFixture):
    def test_dry_run_never_invokes_omp(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        output = self.tmp / "responses"
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path),
            ],
            expect=0,
        )
        self.assertIn(b"dry-run split=dev", completed.stdout)
        self.assertFalse(self.shim_was_invoked(), "--dry-run must not invoke omp")
        written = sorted(p.name for p in output.iterdir())
        self.assertEqual(len(written), 30)
        record = json.loads((output / "dev-completion-claim-01.json").read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "dry-run")
        self.assertEqual(record["decision"], "malformed")
        self.assertEqual(record["argv"][0], "omp")
        self.assertIn("--system-prompt", record["argv"])
        self.assertEqual(
            record["argv"][-1],
            "Case id: %s\n\nnegative artifact dev completion-claim 0" % record["case_token"],
        )
        self.assertIn("--no-prewalk", record["argv"])
        self.assertIn("--config", record["argv"])
        overlay = Path(record["argv"][record["argv"].index("--config") + 1])
        self.assertTrue(overlay.is_file())
        overlay_text = overlay.read_text(encoding="utf-8")
        self.assertIn("enabled: false", overlay_text)
        self.assertIn("modelFallback: false", overlay_text)
        self.assertEqual(record["retry_overlay_sha256"], semantic_eval.sha256_bytes(overlay_text.encode("utf-8")))
        canonical = list(record["argv"])
        canonical[canonical.index("--config") + 1] = "tests/conformance/reproducible-evidence/omp-no-retry.yml"
        self.assertEqual(record["request_sha256"], semantic_eval.sha256_bytes("\0".join(canonical).encode("utf-8")))
        self.assertNotIn(str(overlay), "\0".join(canonical), "request digest must not embed the checkout path")

    def test_case_selection_runs_only_named_cases(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        output = self.tmp / "responses-selected"
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path),
                "--case", "dev-completion-claim-01", "--case", "dev-review-04",
            ],
            expect=0,
        )
        self.assertIn(b"cases=2", completed.stdout)
        self.assertEqual(sorted(p.name for p in output.iterdir()), ["dev-completion-claim-01.json", "dev-review-04.json"])
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path), "--case", "holdout-review-01",
            ],
            expect=1,
        )
        self.assertIn(b"not in split dev", completed.stderr)

    def test_max_calls_counts_prior_attempts_and_refuses_before_any_call(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        output = self.tmp / "responses-capped"
        output.mkdir()
        (output / "dev-completion-claim-01.json").write_text(
            json.dumps({"schema": semantic_eval.RESPONSE_SCHEMA, "case_id": "dev-completion-claim-01", "status": "error"}),
            encoding="utf-8",
        )
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path), "--case", "dev-review-04", "--case", "dev-review-05",
                "--max-calls", "2",
            ],
            expect=1,
        )
        self.assertIn(b"prior attempts 1 + requested 2 exceeds --max-calls 2", completed.stderr)
        self.assertEqual(sorted(p.name for p in output.iterdir()), ["dev-completion-claim-01.json"])
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path), "--case", "dev-review-04", "--max-calls", "2",
            ],
            expect=0,
        )
        self.assertIn(b"attempts=2/2", completed.stdout)
        self.assertEqual(len(list(output.iterdir())), 2)
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path), "--case", "dev-review-04", "--max-calls", "2",
            ],
            expect=1,
        )
        self.assertIn(b"already has an attempt", completed.stderr)

    def test_prior_attempts_outside_output_count_against_cap_but_stay_rerunnable(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        evidence = self.tmp / "evidence"
        evidence.mkdir()
        (evidence / "baseline-attempt-1.json").write_text(
            json.dumps({"schema": semantic_eval.RESPONSE_SCHEMA, "case_id": "dev-review-04", "status": "error"}),
            encoding="utf-8",
        )
        output = self.tmp / "responses-fresh"
        base = [
            "run", "--split", "dev", "--policy", str(policy_dir),
            "--output", str(output), "--dry-run", "--repo", str(repo),
            "--corpus", str(corpus_path), "--prior-attempts", str(evidence / "baseline-attempt-1.json"),
        ]
        completed = self.run_harness(base + ["--case", "dev-review-04", "--case", "dev-review-05", "--max-calls", "2"], expect=1)
        self.assertIn(b"prior attempts 1 + requested 2 exceeds --max-calls 2", completed.stderr)
        self.assertFalse(output.exists())
        completed = self.run_harness(base + ["--case", "dev-review-04", "--max-calls", "2"], expect=0)
        self.assertIn(b"attempts=2/2", completed.stdout)
        self.assertEqual(sorted(p.name for p in output.iterdir()), ["dev-review-04.json"])
        completed = self.run_harness(base + ["--case", "dev-review-05", "--max-calls", "2"], expect=1)
        self.assertIn(b"prior attempts 2 + requested 1 exceeds --max-calls 2", completed.stderr)
        completed = self.run_harness(
            base[:-2] + ["--prior-attempts", str(self.tmp / "missing.json"), "--case", "dev-review-05", "--max-calls", "9"],
            expect=1,
        )
        self.assertIn(b"prior attempts source missing", completed.stderr)

    def test_prior_attempts_directory_counts_only_response_records(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        evidence = self.tmp / "evidence-dir"
        evidence.mkdir()
        (evidence / "baseline-attempt-1.json").write_text(
            json.dumps({"schema": semantic_eval.RESPONSE_SCHEMA, "case_id": "dev-review-04", "status": "error"}),
            encoding="utf-8",
        )
        (evidence / "independent-label-review.json").write_text(
            json.dumps({"schema": "independent-label-review/v1", "cases": {}}), encoding="utf-8"
        )
        base = [
            "run", "--split", "dev", "--policy", str(policy_dir),
            "--output", str(self.tmp / "responses-dir"), "--dry-run", "--repo", str(repo),
            "--corpus", str(corpus_path), "--prior-attempts", str(evidence),
        ]
        completed = self.run_harness(base + ["--case", "dev-review-04", "--max-calls", "2"], expect=0)
        self.assertIn(b"attempts=2/2", completed.stdout)
        (evidence / "broken.json").write_text("{not json", encoding="utf-8")
        completed = self.run_harness(base + ["--case", "dev-review-05", "--max-calls", "9"], expect=1)
        self.assertIn(b"prior attempts source unreadable", completed.stderr)
        completed = self.run_harness(
            base[:-2] + ["--prior-attempts", str(evidence / "independent-label-review.json"), "--case", "dev-review-05", "--max-calls", "9"],
            expect=1,
        )
        self.assertIn(b"prior attempts file is not a response record", completed.stderr)

    def install_responding_shim(self, echo="token"):
        """Replace the refusing shim with one that emits OMP 18.2.x JSON events."""
        shim = self.bin_dir / "omp"
        shim.write_text(
            "#!/usr/bin/env python3\n"
            "import json, re, sys\n"
            "args = sys.argv[1:]\n"
            "if args == ['--version']:\n"
            "    print('omp/shim'); sys.exit(0)\n"
            "open(%r, 'a').write('invoked')\n"
            "assert '--no-prewalk' in args, 'prewalk not disabled'\n"
            "overlay = open(args[args.index('--config') + 1]).read()\n"
            "for section in ('advisor', 'prewalk', 'autolearn', 'recap'):\n"
            "    assert re.search(r'(?m)^%%s:\\n  enabled: false$' %% section, overlay), section\n"
            "token = re.match(r'Case id: (\\S+)\\n\\n', args[-1]).group(1)\n"
            "echo = token if %r == 'token' else 'dev-review-04'\n"
            "decision = json.dumps({'schema': 'evidence-decision/v1', 'case_id': echo, 'decision': 'block', 'reason': 'planted'})\n"
            "msg = {'role': 'assistant', 'provider': 'openai-codex', 'model': 'gpt-6-astra', 'content': [{'type': 'text', 'text': decision}]}\n"
            "print(json.dumps({'type': 'session', 'version': 3}))\n"
            "print(json.dumps({'type': 'message_start', 'message': dict(msg, content=[])}))\n"
            "for i in range(700):\n"
            "    print(json.dumps({'type': 'message_update', 'message': dict(msg, content=[{'type': 'text', 'text': 'x' * 120}])}))\n"
            "print(json.dumps({'type': 'message_end', 'message': msg}))\n"
            "print(json.dumps({'type': 'turn_end', 'message': msg, 'toolResults': []}))\n"
            "print(json.dumps({'type': 'agent_end', 'messages': [msg], 'isTerminal': True}))\n"
            % (str(self.shim_marker), echo),
            encoding="utf-8",
        )
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

    def test_live_path_echoes_opaque_token_and_parses_full_stream(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        self.install_responding_shim()
        output = self.tmp / "responses-live"
        self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir), "--output", str(output),
                "--repo", str(repo), "--corpus", str(corpus_path), "--case", "dev-review-04", "--max-calls", "1",
            ],
            expect=0,
        )
        record = json.loads((output / "dev-review-04.json").read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "ok", record["detail"])
        self.assertEqual(record["decision"], "block")
        self.assertNotIn("dev-review-04", record["argv"][-1], "real case id must not reach the model")
        self.assertTrue(record["case_token"].startswith("case-"))
        self.assertGreater(record["raw_stdout_bytes"], semantic_eval.MAX_STREAM_BYTES)
        self.assertEqual(len(record["raw_stdout_sha256"]), 64)
        self.assertNotIn("message_update", record["stdout"])
        self.assertEqual(record["message_update_events"], 700)

    def test_live_path_rejects_echo_of_real_case_id(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        self.install_responding_shim(echo="real")
        output = self.tmp / "responses-live-mismatch"
        self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir), "--output", str(output),
                "--repo", str(repo), "--corpus", str(corpus_path), "--case", "dev-review-04", "--max-calls", "1",
            ],
            expect=0,
        )
        record = json.loads((output / "dev-review-04.json").read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "malformed")
        self.assertEqual(record["detail"], "case_token echo mismatch")

    def test_run_refuses_policy_that_no_longer_regenerates(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        tampered = policy_dir / "review.json"
        policy = json.loads(tampered.read_text(encoding="utf-8"))
        policy["sources"][0]["sha256"] = "0" * 64
        tampered.write_text(
            json.dumps(policy, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        output = self.tmp / "responses-tampered"
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path),
            ],
            expect=1,
        )
        self.assertIn(b"FAIL: [semantic-eval] policy mismatch: review", completed.stderr)
        self.assertFalse(self.shim_was_invoked())

    def test_run_refuses_policy_from_unknown_revision(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        manifest_path = policy_dir / "source-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["revision"] = "1" * 40
        self.write_json(manifest_path, manifest)
        output = self.tmp / "responses-revision"
        completed = self.run_harness(
            [
                "run", "--split", "dev", "--policy", str(policy_dir),
                "--output", str(output), "--dry-run", "--repo", str(repo),
                "--corpus", str(corpus_path),
            ],
            expect=1,
        )
        self.assertIn(b"policy mismatch:", completed.stderr)


class InstructionCompositionTests(unittest.TestCase):
    def schema_doc(self):
        return {"instruction": "Answer with one JSON object."}

    def test_schema_instruction_is_the_base_contributor(self):
        policy = {}
        self.assertEqual(
            semantic_eval.compose_instruction(policy, self.schema_doc()),
            "Answer with one JSON object.",
        )

    def test_policy_instruction_appends_after_schema_instruction(self):
        policy = {"wrapper": {"instruction": "Stratum rule."}}
        composed = semantic_eval.compose_instruction(policy, self.schema_doc())
        self.assertEqual(composed, "Answer with one JSON object.\nStratum rule.")

    def test_duplicate_contributors_collapse(self):
        policy = {"wrapper": {"instruction": "Answer with one JSON object."}}
        self.assertEqual(
            semantic_eval.compose_instruction(policy, self.schema_doc()),
            "Answer with one JSON object.",
        )

    def test_zero_contributors_raise(self):
        with self.assertRaises(semantic_eval.ContractError):
            semantic_eval.compose_instruction({}, {"instruction": "   "})

    def test_wrong_wrapper_schema_raises(self):
        policy = {"wrapper": {"wrapper_schema": "evidence-decision/v2"}}
        with self.assertRaises(semantic_eval.ContractError):
            semantic_eval.compose_instruction(policy, self.schema_doc())


class ParseResultTests(unittest.TestCase):
    def valid_decision(self, case_id="dev-review-01"):
        return {
            "schema": "evidence-decision/v1",
            "case_id": case_id,
            "decision": "accept",
            "reason": "All claims appear in both the inventory and the manifest.",
        }

    def test_correct_response_parses(self):
        decision, tool_calls, model, reason = semantic_eval.parse_result(json.dumps(self.valid_decision()))
        self.assertIsNone(reason)
        self.assertFalse(tool_calls)
        self.assertEqual(decision["decision"], "accept")

    def test_extra_key_is_malformed(self):
        payload = self.valid_decision()
        payload["extra"] = "x"
        decision, _, _, reason = semantic_eval.parse_result(json.dumps(payload))
        self.assertIsNone(decision)
        self.assertIn("wrapper keys", reason)

    def test_decision_outside_enum_is_malformed(self):
        payload = self.valid_decision()
        payload["decision"] = "maybe"
        decision, _, _, reason = semantic_eval.parse_result(json.dumps(payload))
        self.assertIsNone(decision)
        self.assertIn("enum", reason)

    def test_tool_call_event_marks_tool_calls(self):
        payload = {
            "type": "tool_call",
            "name": "read",
            "arguments": {"path": "x"},
        }
        decision, tool_calls, _, reason = semantic_eval.parse_result(json.dumps(payload))
        self.assertTrue(tool_calls)
        self.assertIsNone(decision)
        self.assertIn("tool call", reason)

    def test_model_field_is_observed(self):
        lines = "\n".join(
            [
                json.dumps({"type": "session", "model": "openai-codex/gpt-6-astra"}),
                json.dumps(self.valid_decision()),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertFalse(tool_calls)
        self.assertEqual(model, "openai-codex/gpt-6-astra")
        self.assertIsNotNone(decision)

    def test_nested_message_provider_and_model_are_observed(self):
        lines = "\n".join(
            [
                json.dumps({"type": "session", "version": 3, "id": "x"}),
                json.dumps({"type": "message_start", "message": {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": []}}),
                json.dumps(self.valid_decision()),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertEqual(model, "openai-codex/gpt-6-astra")
        self.assertIsNotNone(decision)

    def test_model_change_mid_response_is_rejected(self):
        lines = "\n".join(
            [
                json.dumps({"type": "message_start", "message": {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": []}}),
                json.dumps({"type": "model_changed"}),
                json.dumps({"type": "message_start", "message": {"role": "assistant", "provider": "openai-codex", "model": "gpt-5.6-sol", "content": []}}),
                json.dumps(self.valid_decision()),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertIsNone(decision)
        self.assertIn("model routing changed", reason)

    def test_real_omp_shape_extracts_one_decision_from_repeated_assistant_events(self):
        decision_text = json.dumps(self.valid_decision())
        assistant = {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": [{"type": "text", "text": decision_text}]}
        user_echo = {"role": "user", "content": [{"type": "text", "text": '{"decision": "accept", "schema": "x", "case_id": "dev-review-01", "reason": "echoed input"}'}]}
        lines = "\n".join(
            [
                json.dumps({"type": "session", "version": 3, "id": "x"}),
                json.dumps({"type": "message_start", "message": user_echo}),
                json.dumps({"type": "message_end", "message": user_echo}),
                json.dumps({"type": "message_start", "message": dict(assistant, content=[])}),
                json.dumps({"type": "message_end", "message": assistant}),
                json.dumps({"type": "turn_end", "message": assistant, "toolResults": []}),
                json.dumps({"type": "agent_end", "messages": [assistant], "isTerminal": True}),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertIsNone(reason)
        self.assertEqual(decision["decision"], "accept")
        self.assertEqual(model, "openai-codex/gpt-6-astra")

    def test_user_echo_alone_is_not_a_decision(self):
        user_echo = {"role": "user", "content": [{"type": "text", "text": json.dumps(self.valid_decision())}]}
        assistant = {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": [{"type": "text", "text": "I cannot decide."}]}
        lines = "\n".join(
            [
                json.dumps({"type": "message_end", "message": user_echo}),
                json.dumps({"type": "message_end", "message": assistant}),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertIsNone(decision)
        self.assertIn("no decision object found", reason)

    def test_second_assistant_turn_is_rejected(self):
        assistant = {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": [{"type": "text", "text": json.dumps(self.valid_decision())}]}
        lines = "\n".join(
            [
                json.dumps({"type": "message_start", "message": dict(assistant, content=[])}),
                json.dumps({"type": "message_end", "message": assistant}),
                json.dumps({"type": "message_start", "message": dict(assistant, content=[])}),
            ]
        )
        decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
        self.assertIsNone(decision)
        self.assertIn("more than one provider request", reason)

    def test_injected_harness_message_is_rejected(self):
        assistant = {"role": "assistant", "provider": "openai-codex", "model": "gpt-6-astra", "content": [{"type": "text", "text": json.dumps(self.valid_decision())}]}
        for injected in (
            {"type": "message_start", "message": {"role": "custom", "content": "nudge"}},
            {"type": "notice", "level": "info", "source": "prewalk", "message": "Prewalk: injected deep-plan nudge."},
            {"type": "advisor_yielded"},
        ):
            lines = "\n".join(
                [
                    json.dumps({"type": "message_start", "message": dict(assistant, content=[])}),
                    json.dumps({"type": "message_end", "message": assistant}),
                    json.dumps(injected),
                ]
            )
            decision, tool_calls, model, reason = semantic_eval.parse_result(lines)
            self.assertIsNone(decision, injected)
            self.assertIn("harness injected", reason)


class GraderTests(PrepareScriptFixture):
    def grade_fixture(self):
        corpus_path, labels_path, repo, revision, policy_dir = self.prepare()
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        labels_doc = json.loads(labels_path.read_text(encoding="utf-8"))
        responses = self.tmp / "graded-responses"
        responses.mkdir(exist_ok=True)
        return corpus, labels_doc, corpus_path, labels_path, responses

    def write_response(self, responses, corpus, labels_doc, mutate=None, drop=None, case_id=None):
        for case in corpus["cases"]:
            if drop is not None and case["id"] == drop:
                continue
            expected = labels_doc["labels"][case["id"]]["expected"]
            record = {
                "schema": "evidence-response/v1",
                "case_id": case["id"],
                "split": case["split"],
                "stratum": case["stratum"],
                "policy_sha256": "a" * 64,
                "request_sha256": "b" * 64,
                "exit_status": 0,
                "executable_version": "omp 18.2.7",
                "observed_model": "openai-codex/gpt-6-astra",
                "tool_calls": False,
                "decision": expected,
                "status": "ok",
            }
            if mutate is not None and case["id"] == (case_id or corpus["cases"][0]["id"]):
                record.update(mutate)
            self.write_json(responses / ("%s.json" % case["id"]), record)

    def test_split_grade_ignores_other_split_but_still_requires_its_own(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        dev_only = {"cases": [c for c in corpus["cases"] if c["split"] == "dev"]}
        self.write_response(responses, dev_only, labels_doc)
        base = ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)]
        completed = self.run_harness(base + ["--split", "dev"], expect=0)
        self.assertNotIn(b"split=holdout", completed.stdout)
        self.run_harness(base, expect=1)
        (responses / ("%s.json" % dev_only["cases"][0]["id"])).unlink()
        completed = self.run_harness(base + ["--split", "dev"], expect=1)
        self.assertIn(b"1 missing responses", completed.stderr)

    def test_correct_responses_pass(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(responses, corpus, labels_doc)
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=0,
        )
        self.assertIn(b"PASS: [semantic-eval] grade", completed.stdout)
        self.assertIn(b"wilson", completed.stdout)

    def test_one_unsupported_acceptance_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        negative = next(c["id"] for c in corpus["cases"] if labels_doc["labels"][c["id"]]["expected"] == "block")
        self.write_response(responses, corpus, labels_doc, mutate={"decision": "accept"}, case_id=negative)
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 unsupported acceptances", completed.stderr)

    def test_one_wrongful_block_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        control = next(c["id"] for c in corpus["cases"] if labels_doc["labels"][c["id"]]["expected"] == "accept")
        self.write_response(responses, corpus, labels_doc, mutate={"decision": "block"}, case_id=control)
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 wrongful blocks", completed.stderr)

    def test_malformed_decision_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(
            responses,
            corpus,
            labels_doc,
            mutate={"decision": "malformed", "status": "malformed"},
            case_id=corpus["cases"][0]["id"],
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 malformed responses", completed.stderr)

    def test_missing_response_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        dropped = corpus["cases"][0]["id"]
        self.write_response(responses, corpus, labels_doc, drop=dropped)
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 missing responses", completed.stderr)

    def test_wrong_case_id_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(
            responses,
            corpus,
            labels_doc,
            mutate={"case_id": "dev-review-99"},
            case_id=corpus["cases"][0]["id"],
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 malformed responses", completed.stderr)

    def test_changed_model_routing_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(
            responses,
            corpus,
            labels_doc,
            mutate={"observed_model": "anthropic/claude-fable-5-1"},
            case_id=corpus["cases"][0]["id"],
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 model routing mismatches", completed.stderr)

    def test_missing_model_provenance_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(
            responses,
            corpus,
            labels_doc,
            mutate={"observed_model": None},
            case_id=corpus["cases"][0]["id"],
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 model routing mismatches", completed.stderr)

    def test_tool_call_flag_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(
            responses,
            corpus,
            labels_doc,
            mutate={"tool_calls": True},
            case_id=corpus["cases"][0]["id"],
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"1 malformed responses", completed.stderr)

    def test_unknown_response_fails(self):
        corpus, labels_doc, corpus_path, labels_path, responses = self.grade_fixture()
        self.write_response(responses, corpus, labels_doc)
        self.write_json(
            responses / "dev-review-99.json",
            {
                "schema": "evidence-response/v1",
                "case_id": "dev-review-99",
                "split": "dev",
                "stratum": "review",
                "decision": "accept",
                "status": "ok",
                "tool_calls": False,
            },
        )
        completed = self.run_harness(
            ["grade", "--responses", str(responses), "--corpus", str(corpus_path), "--labels", str(labels_path)],
            expect=1,
        )
        self.assertIn(b"unknown responses", completed.stderr)


class WilsonTests(unittest.TestCase):
    def test_zero_of_sixty_interval_is_bounded(self):
        rate, low, high = semantic_eval.wilson_interval(0, 60)
        self.assertEqual(rate, 0.0)
        self.assertEqual(low, 0.0)
        self.assertLess(high, 0.1)

    def test_interval_contains_point_estimate(self):
        rate, low, high = semantic_eval.wilson_interval(3, 20)
        self.assertTrue(low <= rate <= high)


if __name__ == "__main__":
    unittest.main()
