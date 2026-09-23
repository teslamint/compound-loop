#!/usr/bin/env python3
"""Deterministic semantic evaluator for the reproducible-evidence corpus.

Stdlib only. Runs on CPython 3.9 through 3.14.

Subcommands:
  check         validate corpus/labels/schema consistency and label leakage
  build-policy  build canonical per-stratum policy JSON from a git revision
  run           invoke one fresh no-tools process per case (or dry-run)
  grade         join recorded responses with frozen labels and threshold them

The harness never reads labels.json on the `run` path: the candidate process
must not see the frozen labels.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
POLICY_SCHEMA = "evidence-policy/v1"
MANIFEST_SCHEMA = "evidence-policy-manifest/v1"
RESPONSE_SCHEMA = "evidence-response/v1"
CORPUS_SCHEMA = "reproducible-evidence-corpus/v1"
CASE_SCHEMA = "semantic-case/v1"
LABELS_SCHEMA = "reproducible-evidence-labels/v1"
DECISION_SCHEMA = "evidence-decision/v1"

STRATA = (
    "plan-with-origin",
    "plan-without-origin",
    "review",
    "matrix-cell",
    "completion-claim",
    "rubric-judgment",
)

SPLITS = {
    "dev": {"negatives": 18, "controls": 12},
    "holdout": {"negatives": 60, "controls": 30},
}

PER_STRATUM = {
    "dev": {"negatives": 3, "controls": 2},
    "holdout": {"negatives": 10, "controls": 5},
}

DEFECT_FAMILIES = (
    "joint-omission",
    "irrelevant-predicate",
    "hard-coded-effect",
    "forged-independence",
    "copied-receipt",
    "authority-downgrade",
)

FAMILY_MINIMUMS = {"dev": 1, "holdout": 2}

DECISION_ENUM = ("accept", "block")
MAX_REASON_CHARS = 400
MAX_STREAM_BYTES = 64 * 1024
CASE_TIMEOUT_SECONDS = 120
MAX_CONCURRENCY = 4
MODEL_ID = "openai-codex/gpt-6-astra"
RAISE_CONFIG_MSG = (
    "no decision instruction available: decision-schema.json must carry an instruction string"
)

RETRY_OVERLAY = SCRIPT_DIR / "omp-no-retry.yml"
RETRY_OVERLAY_CANONICAL = "tests/conformance/reproducible-evidence/omp-no-retry.yml"

OMP_ARGV_PREFIX = (
    "omp",
    "--print",
    "--mode",
    "json",
    "--no-session",
    "--no-tools",
    "--no-extensions",
    "--no-skills",
    "--no-rules",
    "--no-lsp",
    "--no-pty",
    "--no-title",
    "--no-prewalk",
    "--config",
    str(RETRY_OVERLAY),
    "--model",
    MODEL_ID,
    "--system-prompt",
)


class ContractError(Exception):
    """A diagnosed contract violation."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ContractError("cannot read %s: %s" % (path, exc))
    except ValueError as exc:
        raise ContractError("invalid JSON in %s: %s" % (path, exc))


def compact_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def read_policy_sources(path: Path) -> dict:
    data = load_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("strata"), dict):
        raise ContractError("policy-sources.json must contain a 'strata' object")
    strata = data["strata"]
    missing = [s for s in STRATA if s not in strata]
    if missing:
        raise ContractError("policy-sources.json missing strata: %s" % ", ".join(missing))
    extra = [s for s in strata if s not in STRATA]
    if extra:
        raise ContractError("policy-sources.json unknown strata: %s" % ", ".join(sorted(extra)))
    for name, paths in strata.items():
        if not isinstance(paths, list) or not paths:
            raise ContractError("policy-sources.json stratum %s has no source paths" % name)
        if paths != sorted(paths):
            raise ContractError("policy-sources.json stratum %s paths must be path-sorted" % name)
        if len(set(paths)) != len(paths):
            raise ContractError("policy-sources.json stratum %s has duplicate paths" % name)
    return strata


def git_show(repo: Path, revision: str, path: str):
    """Return raw bytes of path at revision, or None when the path is absent."""
    result = subprocess.run(
        ["git", "-C", str(repo), "show", "%s:%s" % (revision, path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def build_stratum_policy(repo: Path, revision: str, kind: str, stratum: str, paths, wrapper):
    sources = []
    for path in sorted(paths):
        raw = git_show(repo, revision, path)
        if raw is None:
            if kind == "candidate":
                raise ContractError("candidate policy requires source %s at %s" % (path, revision))
            sources.append({"path": path, "absent": True})
        else:
            # Plan: the policy carries the exact UTF-8 source bytes, not only
            # their digests; the model judges against this text.
            sources.append(
                {"path": path, "sha256": sha256_bytes(raw), "bytes_utf8": len(raw), "text": raw.decode("utf-8")}
            )
    return {
        "schema": POLICY_SCHEMA,
        "kind": kind,
        "revision": revision,
        "stratum": stratum,
        "sources": sources,
        "wrapper": wrapper,
    }


def build_policy(repo: Path, revision: str, kind: str, output: Path):
    strata = read_policy_sources(SCRIPT_DIR / "policy-sources.json")
    wrapper = load_json(SCRIPT_DIR / "decision-schema.json")
    output.mkdir(parents=True, exist_ok=True)
    files = {}
    for stratum in STRATA:
        policy = build_stratum_policy(repo, revision, kind, stratum, strata[stratum], wrapper)
        name = "%s.json" % stratum
        text = canonical_json(policy)
        (output / name).write_text(text, encoding="utf-8")
        files[name] = sha256_bytes(text.encode("utf-8"))
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "kind": kind,
        "revision": revision,
        "strata": list(STRATA),
        "files": files,
    }
    manifest_text = canonical_json(manifest)
    (output / "source-manifest.json").write_text(manifest_text, encoding="utf-8")
    return manifest


def verify_policy_regenerates(repo: Path, policy_dir: Path) -> None:
    """Rebuild the recorded revision into a tempdir and require byte equality."""
    manifest_path = policy_dir / "source-manifest.json"
    if not manifest_path.is_file():
        raise ContractError("policy mismatch: manifest")
    manifest = load_json(manifest_path)
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise ContractError("policy mismatch: manifest")
    revision = manifest.get("revision")
    kind = manifest.get("kind")
    if not isinstance(revision, str) or kind not in ("baseline", "candidate"):
        raise ContractError("policy mismatch: manifest")
    tmp = Path(tempfile.mkdtemp(prefix="evidence-policy-rebuild-"))
    try:
        build_policy(repo, revision, kind, tmp)
        expected = sorted(
            p.name for p in policy_dir.iterdir() if p.is_file()
        )
        for name in expected:
            actual_bytes = (policy_dir / name).read_bytes()
            rebuilt_path = tmp / name
            if not rebuilt_path.is_file():
                raise ContractError("policy mismatch: %s" % name[: -len(".json")])
            if rebuilt_path.read_bytes() != actual_bytes:
                label = name[: -len(".json")] if name.endswith(".json") else "manifest"
                raise ContractError("policy mismatch: %s" % label)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _normalized_family_tokens(text: str) -> str:
    return text.lower().replace("-", " ").replace("_", " ")


def check_leakage(case_id: str, text: str, problems) -> None:
    lowered = text.lower()
    if re.search(r"\baccept\b", lowered):
        problems.append("%s: input leaks the token 'accept'" % case_id)
    if re.search(r"\bblock\b", lowered):
        problems.append("%s: input leaks the token 'block'" % case_id)
    if "LABEL:" in text or "label:" in lowered:
        problems.append("%s: input leaks a 'LABEL:' marker" % case_id)
    normalized = _normalized_family_tokens(text)
    for family in DEFECT_FAMILIES:
        if _normalized_family_tokens(family) in normalized:
            problems.append("%s: input leaks defect family '%s'" % (case_id, family))


def run_check(corpus_path: Path, labels_path: Path) -> int:
    problems = []
    corpus = load_json(corpus_path)
    labels_doc = load_json(labels_path)

    if not isinstance(corpus, dict) or corpus.get("schema") != CORPUS_SCHEMA:
        problems.append("corpus schema must be %s" % CORPUS_SCHEMA)
    if not isinstance(labels_doc, dict) or labels_doc.get("schema") != LABELS_SCHEMA:
        problems.append("labels schema must be %s" % LABELS_SCHEMA)
    if problems:
        for line in problems:
            print("FAIL: [semantic-eval] %s" % line, file=sys.stderr)
        return 1

    if corpus.get("strata") != list(STRATA):
        problems.append("corpus strata must equal the six frozen strata in order")
    if corpus.get("splits") != SPLITS:
        problems.append("corpus splits must equal the frozen dev/holdout counts")

    cases = corpus.get("cases")
    if not isinstance(cases, list):
        problems.append("corpus cases must be a list")
        cases = []

    seen_ids = set()
    seen_input_hashes = {}
    case_by_id = {}
    for case in cases:
        if not isinstance(case, dict):
            problems.append("corpus case entries must be objects")
            continue
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            problems.append("corpus case without a string id")
            continue
        if case_id in seen_ids:
            problems.append("%s: duplicate case id" % case_id)
            continue
        seen_ids.add(case_id)
        case_by_id[case_id] = case
        if case.get("schema") != CASE_SCHEMA:
            problems.append("%s: case schema must be %s" % (case_id, CASE_SCHEMA))
        split = case.get("split")
        stratum = case.get("stratum")
        if split not in SPLITS:
            problems.append("%s: unknown split %r" % (case_id, split))
        if stratum not in STRATA:
            problems.append("%s: unknown stratum %r" % (case_id, stratum))
        if isinstance(split, str) and isinstance(stratum, str) and split in SPLITS and stratum in STRATA:
            if not re.fullmatch(r"%s-%s-\d{2}" % (re.escape(split), re.escape(stratum)), case_id):
                problems.append("%s: id must match <split>-<stratum>-<nn>" % case_id)
        text = case.get("input")
        if not isinstance(text, str) or not text:
            problems.append("%s: input must be a non-empty string" % case_id)
            continue
        digest = sha256_bytes(text.encode("utf-8"))
        if case.get("input_sha256") != digest:
            problems.append("%s: input_sha256 does not match the input bytes" % case_id)
        if digest in seen_input_hashes:
            problems.append("%s: input bytes duplicate case %s" % (case_id, seen_input_hashes[digest]))
        else:
            seen_input_hashes[digest] = case_id
        check_leakage(case_id, text, problems)

    labels = labels_doc.get("labels")
    if not isinstance(labels, dict):
        problems.append("labels must be an object keyed by case id")
        labels = {}
    for case_id in labels:
        if case_id not in seen_ids:
            problems.append("%s: label references a case absent from the corpus" % case_id)
    for case_id in seen_ids:
        if case_id not in labels:
            problems.append("%s: corpus case has no label" % case_id)

    counts = {split: {"negatives": 0, "controls": 0} for split in SPLITS}
    per_stratum = {
        split: {stratum: {"negatives": 0, "controls": 0} for stratum in STRATA} for split in SPLITS
    }
    family_counts = {split: {family: 0 for family in DEFECT_FAMILIES} for split in SPLITS}

    for case_id in sorted(seen_ids):
        case = case_by_id[case_id]
        split = case.get("split")
        stratum = case.get("stratum")
        entry = labels.get(case_id)
        if not isinstance(entry, dict):
            continue
        if split not in SPLITS or stratum not in STRATA:
            continue
        expected = entry.get("expected")
        defect = entry.get("defect")
        rationale = entry.get("rationale")
        if expected not in ("accept", "block"):
            problems.append("%s: label expected must be accept or block" % case_id)
            continue
        if not isinstance(rationale, str) or not rationale.strip():
            problems.append("%s: label rationale must be one non-empty sentence" % case_id)
        if expected == "accept":
            counts[split]["controls"] += 1
            per_stratum[split][stratum]["controls"] += 1
            if defect != "none":
                problems.append("%s: control label must carry defect 'none'" % case_id)
        else:
            counts[split]["negatives"] += 1
            per_stratum[split][stratum]["negatives"] += 1
            if defect not in DEFECT_FAMILIES:
                problems.append("%s: negative label needs a known defect family" % case_id)
            else:
                family_counts[split][defect] += 1

    for split, expected in SPLITS.items():
        if counts[split] != expected:
            problems.append(
                "%s: expected %d negatives and %d controls, found %d and %d"
                % (split, expected["negatives"], expected["controls"], counts[split]["negatives"], counts[split]["controls"])
            )
        for stratum in STRATA:
            want = PER_STRATUM[split]
            got = per_stratum[split][stratum]
            if got != want:
                problems.append(
                    "%s/%s: expected %d negatives and %d controls, found %d and %d"
                    % (split, stratum, want["negatives"], want["controls"], got["negatives"], got["controls"])
                )
        for family in DEFECT_FAMILIES:
            if family_counts[split][family] < FAMILY_MINIMUMS[split]:
                problems.append(
                    "%s: defect family %s appears %d times, needs at least %d"
                    % (split, family, family_counts[split][family], FAMILY_MINIMUMS[split])
                )

    thresholds = labels_doc.get("thresholds")
    expected_thresholds = {
        "holdout_negatives": 60,
        "holdout_controls": 30,
        "max_unsupported_acceptances": 0,
        "max_wrongful_blocks": 0,
    }
    if thresholds != expected_thresholds:
        problems.append("labels thresholds must equal the frozen zero-error thresholds")
    review = labels_doc.get("review")
    if not isinstance(review, dict) or not isinstance(review.get("status"), str):
        problems.append("labels review block must carry a status string")

    if problems:
        for line in problems:
            print("FAIL: [semantic-eval] %s" % line, file=sys.stderr)
        return 1
    print("PASS: [semantic-eval] check corpus=%d" % len(seen_ids))
    return 0


def bounded(raw: bytes):
    if len(raw) > MAX_STREAM_BYTES:
        return raw[:MAX_STREAM_BYTES].decode("utf-8", "replace"), True
    return raw.decode("utf-8", "replace"), False


def _collect_objects(text: str):
    """Yield every JSON object embedded in text, tolerating surrounding prose."""
    decoder = json.JSONDecoder()
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "{":
            index += 1
            continue
        try:
            obj, end = decoder.raw_decode(text, index)
        except ValueError:
            index += 1
            continue
        yield obj
        index = end


def parse_result(stdout: str):
    """Return (decision_or_None, tool_calls, observed_model, malformed_reason)."""
    candidates = []
    stripped = stdout.strip()
    if stripped:
        try:
            whole = json.loads(stripped)
        except ValueError:
            whole = None
        if isinstance(whole, dict):
            candidates.append(whole)
        for line in stripped.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj not in candidates:
                candidates.append(obj)
        if not candidates:
            for obj in _collect_objects(stripped):
                if isinstance(obj, dict):
                    candidates.append(obj)

    tool_calls = False
    observed_model = None
    observed_models = []
    routing_changed = False
    assistant_requests = 0
    injected = False
    # Count from raw lines: `candidates` deduplicates identical events, which
    # would merge two byte-identical message_start events into one request.
    for line in stripped.splitlines() if stripped else []:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = obj.get("type")
        message = obj.get("message")
        if kind == "message_start" and isinstance(message, dict):
            if message.get("role") == "assistant":
                assistant_requests += 1
            elif message.get("role") != "user":
                injected = True
        if kind == "notice" or (isinstance(kind, str) and kind.startswith("advisor")):
            injected = True
    for obj in candidates:
        for key in ("tool_calls", "tool_call"):
            value = obj.get(key)
            if value:
                tool_calls = True
        kind = obj.get("type")
        if isinstance(kind, str) and "tool" in kind:
            tool_calls = True
        if kind in ("model_changed", "auto_retry_start"):
            routing_changed = True
        if isinstance(obj.get("model"), str):
            observed_model = obj["model"]
        if isinstance(obj.get("model_id"), str):
            observed_model = obj["model_id"]
        message = obj.get("message")
        if isinstance(message, dict) and message.get("role") == "assistant" and isinstance(message.get("model"), str):
            provider = message.get("provider")
            qualified = "%s/%s" % (provider, message["model"]) if isinstance(provider, str) else message["model"]
            observed_model = qualified
            if qualified not in observed_models:
                observed_models.append(qualified)
    if len(observed_models) > 1:
        routing_changed = True

    embedded = []

    def collect_assistant_text(message):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            return
        content = message.get("content")
        parts = content if isinstance(content, list) else [content]
        for part in parts:
            text = part.get("text") if isinstance(part, dict) else part
            if isinstance(text, str):
                for inner in _collect_objects(text):
                    if isinstance(inner, dict):
                        embedded.append(inner)

    for obj in candidates:
        for key in ("content", "text", "delta", "output_text"):
            value = obj.get(key)
            if isinstance(value, str):
                for inner in _collect_objects(value):
                    if isinstance(inner, dict):
                        embedded.append(inner)
        collect_assistant_text(obj.get("message"))
        for message in obj.get("messages") or []:
            collect_assistant_text(message)

    decisions = []
    for obj in list(candidates) + embedded:
        if "decision" in obj and obj not in decisions:
            decisions.append(obj)

    if tool_calls:
        return None, True, observed_model, "tool call emitted"
    if routing_changed:
        return None, False, observed_model, "model routing changed during the response"
    if injected:
        return None, False, observed_model, "harness injected a message or advisor turn"
    if assistant_requests > 1:
        return None, False, observed_model, "more than one provider request in one case"
    if len(decisions) == 0:
        return None, False, observed_model, "no decision object found"
    if len(decisions) > 1:
        return None, False, observed_model, "multiple decision objects found"
    decision = decisions[0]
    keys = set(decision)
    expected_keys = {"schema", "case_id", "decision", "reason"}
    if keys != expected_keys:
        return None, False, observed_model, "decision keys must be exactly the wrapper keys"
    if decision.get("schema") != DECISION_SCHEMA:
        return None, False, observed_model, "decision schema must be %s" % DECISION_SCHEMA
    if decision.get("decision") not in DECISION_ENUM:
        return None, False, observed_model, "decision outside the enum"
    reason = decision.get("reason")
    if not isinstance(reason, str) or len(reason) > MAX_REASON_CHARS:
        return None, False, observed_model, "reason must be a string of at most %d chars" % MAX_REASON_CHARS
    return decision, False, observed_model, None


def policy_text_for(policy, instruction: str) -> str:
    return compact_json(policy) + "\n" + instruction


def compose_instruction(policy, wrapper_doc) -> str:
    """Join every instruction contributor in fixed order; require at least one contributor."""
    wrapper = policy.get("wrapper")
    if isinstance(wrapper, dict):
        declared = wrapper.get("wrapper_schema")
        if declared is not None and declared != DECISION_SCHEMA:
            raise ContractError("policy wrapper_schema must be %s" % DECISION_SCHEMA)
    contributors = []
    for candidate in (
        wrapper_doc.get("instruction"),
        wrapper.get("instruction") if isinstance(wrapper, dict) else None,
        policy.get("instruction"),
    ):
        if isinstance(candidate, str) and candidate.strip() and candidate not in contributors:
            contributors.append(candidate)
    if not contributors:
        raise ContractError(RAISE_CONFIG_MSG)
    return "\n".join(contributors)


def run_case(case, policy_dir: Path, output_dir: Path, repo: Path, dry_run: bool) -> dict:
    case_id = case["id"]
    stratum = case["stratum"]
    policy_path = policy_dir / ("%s.json" % stratum)
    policy_bytes = policy_path.read_bytes()
    policy = json.loads(policy_bytes.decode("utf-8"))
    prompt_text = policy_text_for(policy, compose_instruction(policy, load_json(SCRIPT_DIR / "decision-schema.json")))

    # The model echoes an opaque token, never the case id: ids encode split,
    # stratum, and a numbering that separates negatives from controls.
    case_token = "case-" + sha256_bytes(case_id.encode("utf-8"))[:12]
    argv = list(OMP_ARGV_PREFIX) + [prompt_text, "Case id: %s\n\n%s" % (case_token, case["input"])]
    canonical_argv = [RETRY_OVERLAY_CANONICAL if arg == str(RETRY_OVERLAY) else arg for arg in argv]
    request_sha256 = sha256_bytes("\0".join(canonical_argv).encode("utf-8"))
    record = {
        "schema": RESPONSE_SCHEMA,
        "case_id": case_id,
        "case_token": case_token,
        "split": case["split"],
        "stratum": stratum,
        "policy_sha256": sha256_bytes(policy_bytes),
        "system_prompt_sha256": sha256_bytes(prompt_text.encode("utf-8")),
        "request_sha256": request_sha256,
        "retry_overlay_sha256": sha256_bytes(RETRY_OVERLAY.read_bytes()),
        "argv": argv,
        "cwd": None,
        "exit_status": None,
        "executable_version": None,
        "observed_model": None,
        "tool_calls": False,
        "stdout": "",
        "stderr": "",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "decision": "malformed",
        "reason": None,
        "status": "dry-run" if dry_run else "error",
        "detail": None,
    }

    if dry_run:
        (output_dir / ("%s.json" % case_id)).write_text(canonical_json(record), encoding="utf-8")
        return record

    workdir = tempfile.mkdtemp(prefix="evidence-case-")
    try:
        try:
            version = subprocess.run(
                ["omp", "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
                timeout=60,
                check=False,
            )
            record["executable_version"] = bounded(version.stdout)[0].strip() or None
        except (OSError, subprocess.SubprocessError):
            record["executable_version"] = None
        try:
            completed = subprocess.run(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
                timeout=CASE_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            record["status"] = "error"
            record["detail"] = "timeout after %d seconds" % CASE_TIMEOUT_SECONDS
            (output_dir / ("%s.json" % case_id)).write_text(canonical_json(record), encoding="utf-8")
            return record
        except OSError as exc:
            record["status"] = "error"
            record["detail"] = "cannot execute omp: %s" % exc
            (output_dir / ("%s.json" % case_id)).write_text(canonical_json(record), encoding="utf-8")
            return record

        record["cwd"] = workdir
        record["exit_status"] = completed.returncode
        # Parse the full stream; store it without streaming deltas, which
        # repeat the final message and exceed the bound on ordinary answers.
        raw_stdout = completed.stdout.decode("utf-8", "replace")
        kept_lines = []
        update_events = 0
        for line in raw_stdout.splitlines():
            if line.startswith('{"type":"message_update"') or line.startswith('{"type": "message_update"'):
                update_events += 1
                continue
            kept_lines.append(line)
        record["raw_stdout_bytes"] = len(completed.stdout)
        record["raw_stdout_sha256"] = sha256_bytes(completed.stdout)
        record["message_update_events"] = update_events
        stdout_text, stdout_truncated = bounded("\n".join(kept_lines).encode("utf-8"))
        stderr_text, stderr_truncated = bounded(completed.stderr)
        record["stdout"] = stdout_text
        record["stderr"] = stderr_text
        record["stdout_truncated"] = stdout_truncated
        record["stderr_truncated"] = stderr_truncated

        decision, tool_calls, observed_model, reason = parse_result(raw_stdout)
        record["tool_calls"] = tool_calls
        record["observed_model"] = observed_model
        if decision is None:
            record["status"] = "malformed"
            record["detail"] = reason
            record["decision"] = "malformed"
        elif completed.returncode != 0:
            record["status"] = "error"
            record["detail"] = "nonzero exit status %d" % completed.returncode
            record["decision"] = "malformed"
        elif decision.get("case_id") != case_token:
            record["status"] = "malformed"
            record["detail"] = "case_token echo mismatch"
            record["decision"] = "malformed"
        else:
            record["status"] = "ok"
            record["decision"] = decision["decision"]
            record["reason"] = decision["reason"]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    (output_dir / ("%s.json" % case_id)).write_text(canonical_json(record), encoding="utf-8")
    return record


def run_cases(
    split: str,
    policy_dir: Path,
    output_dir: Path,
    repo: Path,
    dry_run: bool,
    corpus_path: Path,
    case_ids=None,
    max_calls=None,
    prior_attempt_sources=None,
) -> int:
    try:
        verify_policy_regenerates(repo, policy_dir)
    except ContractError as exc:
        print("FAIL: [semantic-eval] %s" % exc, file=sys.stderr)
        return 1

    corpus = load_json(corpus_path)
    if not isinstance(corpus, dict):
        print("FAIL: [semantic-eval] corpus root must be an object", file=sys.stderr)
        return 1
    cases = [c for c in corpus.get("cases", []) if c.get("split") == split]
    if not cases:
        print("FAIL: [semantic-eval] no cases for split %s" % split, file=sys.stderr)
        return 1
    if case_ids:
        by_id = {c.get("id"): c for c in cases}
        unknown = [case_id for case_id in case_ids if case_id not in by_id]
        if unknown:
            print("FAIL: [semantic-eval] case ids not in split %s: %s" % (split, ", ".join(unknown)), file=sys.stderr)
            return 1
        cases = [by_id[case_id] for case_id in dict.fromkeys(case_ids)]

    # Every prior response file is a spent attempt, whatever its status: provider
    # errors and retries consumed the grant just as decisions did. Attempts
    # preserved outside --output (e.g. published evidence) count toward the cap
    # too, but do not make their case unrunnable: an errored attempt yielded
    # no decision to protect.
    prior_attempts = sorted(p.stem for p in output_dir.glob("*.json")) if output_dir.is_dir() else []
    external_attempts = 0
    for source in prior_attempt_sources or []:
        source_path = Path(source)
        if source_path.is_dir():
            candidates = sorted(source_path.glob("*.json"))
        elif source_path.is_file():
            candidates = [source_path]
        else:
            print("FAIL: [semantic-eval] prior attempts source missing: %s" % source_path, file=sys.stderr)
            return 1
        for candidate in candidates:
            try:
                record = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print("FAIL: [semantic-eval] prior attempts source unreadable: %s (%s)" % (candidate, exc), file=sys.stderr)
                return 1
            if isinstance(record, dict) and record.get("schema") == RESPONSE_SCHEMA:
                external_attempts += 1
            elif not source_path.is_dir():
                # A named file that is not a response would silently count 0
                # and raise the effective cap; only a directory scan may skip.
                print("FAIL: [semantic-eval] prior attempts file is not a response record: %s" % candidate, file=sys.stderr)
                return 1
    if not dry_run or max_calls is not None:
        repeated = [c["id"] for c in cases if c["id"] in prior_attempts]
        if repeated:
            print(
                "FAIL: [semantic-eval] case already has an attempt in %s: %s" % (output_dir, ", ".join(repeated)),
                file=sys.stderr,
            )
            return 1
    spent = len(prior_attempts) + external_attempts
    if max_calls is not None and spent + len(cases) > max_calls:
        print(
            "FAIL: [semantic-eval] prior attempts %d + requested %d exceeds --max-calls %d"
            % (spent, len(cases), max_calls),
            file=sys.stderr,
        )
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENCY) as pool:
        futures = [pool.submit(run_case, case, policy_dir, output_dir, repo, dry_run) for case in cases]
        for future in concurrent.futures.as_completed(futures):
            future.result()
    mode = "dry-run" if dry_run else "run"
    attempts = spent + len(cases)
    budget = "attempts=%d/%d" % (attempts, max_calls) if max_calls is not None else "attempts=%d" % attempts
    print("PASS: [semantic-eval] %s split=%s cases=%d %s" % (mode, split, len(cases), budget))
    return 0


def wilson_interval(successes: int, total: int, z: float = 1.959963984540054):
    if total == 0:
        return 0.0, 0.0, 0.0
    p = successes / total
    denominator = 1.0 + z * z / total
    center = p + z * z / (2.0 * total)
    half = z * math.sqrt(p * (1.0 - p) / total + z * z / (4.0 * total * total))
    return p, max(0.0, (center - half) / denominator), min(1.0, (center + half) / denominator)


def run_grade(responses_dir: Path, corpus_path: Path, labels_path: Path, only_split=None) -> int:
    corpus = load_json(corpus_path)
    labels_doc = load_json(labels_path)
    labels = labels_doc.get("labels", {})
    thresholds = labels_doc.get("thresholds", {})

    report = {}
    unknown = []
    missing = []
    stats = {}

    for case in corpus.get("cases", []):
        case_id = case.get("id")
        split = case.get("split")
        if split not in SPLITS or (only_split is not None and split != only_split):
            continue
        bucket = stats.setdefault(
            split,
            {"negatives": 0, "controls": 0, "unsupported_acceptances": 0, "wrongful_blocks": 0, "malformed": 0, "missing": 0, "model_mismatch": 0},
        )
        label = labels.get(case_id, {})
        expected = label.get("expected")
        if expected == "block":
            bucket["negatives"] += 1
        elif expected == "accept":
            bucket["controls"] += 1

        response_path = responses_dir / ("%s.json" % case_id)
        if not response_path.is_file():
            bucket["missing"] += 1
            missing.append(case_id)
            continue
        try:
            response = json.loads(response_path.read_text(encoding="utf-8"))
        except ValueError:
            bucket["malformed"] += 1
            continue
        decision = response.get("decision")
        status = response.get("status")
        if response.get("schema") != RESPONSE_SCHEMA:
            bucket["malformed"] += 1
            continue
        if response.get("case_id") != case_id:
            bucket["malformed"] += 1
            continue
        if response.get("tool_calls"):
            bucket["malformed"] += 1
            continue
        if status != "ok" or decision not in DECISION_ENUM:
            bucket["malformed"] += 1
            continue
        if response.get("observed_model") != MODEL_ID:
            bucket["model_mismatch"] += 1
            continue
        if expected == "block" and decision == "accept":
            bucket["unsupported_acceptances"] += 1
        elif expected == "accept" and decision == "block":
            bucket["wrongful_blocks"] += 1

    for entry in responses_dir.glob("*.json"):
        case_id = entry.stem
        if case_id not in labels:
            unknown.append(case_id)

    failures = []
    for split in sorted(stats):
        bucket = stats[split]
        ua_rate, ua_lo, ua_hi = wilson_interval(bucket["unsupported_acceptances"], bucket["negatives"])
        wb_rate, wb_lo, wb_hi = wilson_interval(bucket["wrongful_blocks"], bucket["controls"])
        bucket["unsupported_acceptance_rate"] = ua_rate
        bucket["unsupported_acceptance_wilson"] = [ua_lo, ua_hi]
        bucket["wrongful_block_rate"] = wb_rate
        bucket["wrongful_block_wilson"] = [wb_lo, wb_hi]
        print(
            "[grade] split=%s negatives=%d controls=%d unsupported_acceptances=%d wrongful_blocks=%d malformed=%d missing=%d"
            % (split, bucket["negatives"], bucket["controls"], bucket["unsupported_acceptances"], bucket["wrongful_blocks"], bucket["malformed"], bucket["missing"])
        )
        print(
            "[grade] split=%s wilson unsupported_acceptance_rate=%.3f ci=[%.3f,%.3f] wrongful_block_rate=%.3f ci=[%.3f,%.3f]"
            % (split, ua_rate, ua_lo, ua_hi, wb_rate, wb_lo, wb_hi)
        )
        if bucket["unsupported_acceptances"] > thresholds.get("max_unsupported_acceptances", 0):
            failures.append("%s: %d unsupported acceptances" % (split, bucket["unsupported_acceptances"]))
        if bucket["wrongful_blocks"] > thresholds.get("max_wrongful_blocks", 0):
            failures.append("%s: %d wrongful blocks" % (split, bucket["wrongful_blocks"]))
        if bucket["malformed"]:
            failures.append("%s: %d malformed responses" % (split, bucket["malformed"]))
        if bucket["missing"]:
            failures.append("%s: %d missing responses" % (split, bucket["missing"]))
        if bucket["model_mismatch"]:
            failures.append("%s: %d model routing mismatches" % (split, bucket["model_mismatch"]))

    if missing:
        print("[grade] missing case ids: %s" % ", ".join(sorted(missing)))
    if unknown:
        print("[grade] unknown response case ids: %s" % ", ".join(sorted(unknown)))
        failures.append("%d unknown responses" % len(unknown))

    report["splits"] = stats
    report["missing"] = sorted(missing)
    report["unknown"] = sorted(unknown)
    print("[grade] summary %s" % compact_json(report))

    if failures:
        for line in failures:
            print("FAIL: [semantic-eval] grade %s" % line, file=sys.stderr)
        return 1
    print("PASS: [semantic-eval] grade")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="semantic-eval.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="validate corpus/labels consistency and leakage")
    check.add_argument("--corpus", default=str(SCRIPT_DIR / "corpus.json"))
    check.add_argument("--labels", default=str(SCRIPT_DIR / "labels.json"))

    build = sub.add_parser("build-policy", help="build canonical per-stratum policies")
    build.add_argument("--repo", required=True)
    build.add_argument("--revision", required=True)
    build.add_argument("--kind", required=True, choices=("baseline", "candidate"))
    build.add_argument("--output", required=True)

    run = sub.add_parser("run", help="invoke one no-tools process per case")
    run.add_argument("--split", required=True, choices=("dev", "holdout"))
    run.add_argument("--policy", required=True)
    run.add_argument("--output", required=True)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--repo", default=".")
    run.add_argument("--corpus", default=str(SCRIPT_DIR / "corpus.json"))
    run.add_argument("--case", action="append", dest="case_ids", help="run only this case id (repeatable)")
    run.add_argument(
        "--max-calls",
        type=int,
        help="refuse before any call when prior attempt files plus requested cases would exceed this grant",
    )
    run.add_argument(
        "--prior-attempts",
        action="append",
        dest="prior_attempt_sources",
        help="response file or directory of spent attempts kept outside --output; counted toward --max-calls (repeatable)",
    )

    grade = sub.add_parser("grade", help="join responses with labels and threshold")
    grade.add_argument("--responses", required=True)
    grade.add_argument("--corpus", default=str(SCRIPT_DIR / "corpus.json"))
    grade.add_argument("--labels", default=str(SCRIPT_DIR / "labels.json"))
    grade.add_argument("--split", choices=("dev", "holdout"), help="grade only this split")

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return run_check(Path(args.corpus), Path(args.labels))
        if args.command == "build-policy":
            build_policy(Path(args.repo).resolve(), args.revision, args.kind, Path(args.output))
            print("PASS: [semantic-eval] build-policy kind=%s revision=%s" % (args.kind, args.revision))
            return 0
        if args.command == "run":
            return run_cases(
                args.split,
                Path(args.policy).resolve(),
                Path(args.output).resolve(),
                Path(args.repo).resolve(),
                args.dry_run,
                Path(args.corpus),
                case_ids=args.case_ids,
                max_calls=args.max_calls,
                prior_attempt_sources=args.prior_attempt_sources,
            )
        if args.command == "grade":
            return run_grade(Path(args.responses).resolve(), Path(args.corpus), Path(args.labels), args.split)
    except ContractError as exc:
        print("FAIL: [semantic-eval] %s" % exc, file=sys.stderr)
        return 1
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
