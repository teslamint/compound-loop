#!/usr/bin/env python3
"""Prototype transport experiment 1 for the reproducible-evidence design.

Experiment (spec docs/specs/2026-09-22-reproducible-evidence-design.md,
"Mandatory Planning-Time Prototype Gate", experiment 1): preserve a complete
evidence generation through a local bare remote and the evidence ref
(refs/notes/compound-loop-evidence), remove the original disposable temporary
state, then prove a fresh clone fetches and validates every preserved byte and
binding with the original .tmp/ directory gone.

Boundary of this prototype (non-claims):
- Disposable experimental code, not production implementation.
- Manufactures no lifecycle authority. The progress record, review event and
  review-result wrapper are fixture-shaped rows built to the documented prose
  contract (skills/release-loop/references/progress-schema.md) and to the exact
  review-result/v1 wrapper math used by the existing fixture tests
  (scripts/test-run-artifact-integrity.sh). review_events itself is a prose
  contract, not executable code.
- Publisher custody is real: evidence bytes pass through the packaged
  skills/release-loop/scripts/phase_artifact_core.py publish() and its
  .phase-artifact-ownership.json journal.
- This certifies nobody: no review happens, no approval gate is exercised.
- The notes ref is an archive/transport of existing bytes, not another issuer
  of approval.

Run shape (real records are produced only when actually executed):
    python3 transport.py --output <ABS_PATH> --source-repo <ABS_PATH> \
        [--extra-payload <ABS_PATH> ...]

All fixture repos are created under --output. On success only durable custody
material remains at --output: generation-manifest.json, transport-receipt.json,
the evidence bundle, and optional payload_<name>.sha256 receipts. On a named
block, disposable state stays in place for diagnosis and the exit code is 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# --- pinned prototype constants ---------------------------------------------

EVIDENCE_REF = "refs/notes/compound-loop-evidence"
MANIFEST_SCHEMA = "transport-generation-manifest/v1"
RECEIPT_SCHEMA = "transport-run-receipt/v1"
NOTE_SCHEMA = "evidence-note/v1"
REVIEW_BODY_SCHEMA = "review-body/v1"
REVIEW_RESULT_SCHEMA = "review-result/v1"
JOURNAL_SCHEMA = "phase-artifact-ownership/v1"
PROGRESS_SCHEMA = "release-loop/v1"

FEATURE = "e2e-transport"
ARTIFACT_ROOT = f".release-loop/runs/{FEATURE}"
PROGRESS_REL = f"{ARTIFACT_ROOT}/progress.md"
JOURNAL_REL = f"{ARTIFACT_ROOT}/.phase-artifact-ownership.json"
REVIEW_RESULT_REL = f"{ARTIFACT_ROOT}/reviews/events/unit-U1-1.md"
REVIEW_RESULT_TMP_REL = f"{ARTIFACT_ROOT}/.tmp/unit-U1-1.tmp"

EVENT = {"id": "unit:U1:1", "kind": "unit", "subject": "U1", "ordinal": 1}

# Fixed fixture timestamps keep the material byte-reproducible; real wall-clock
# times live only in transport-receipt.json.
FIXED_TS = "2026-08-23T00:00:00Z"

REVIEW_TAIL = b"prototype review body for transport experiment 1\n"
REVIEW_INVENTORY: list[dict[str, str]] = []
REVIEW_OUTCOME = "clean"

PAYLOAD_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
BRANCH = "fixture"
FIXTURE_IDENTITY = ("test", "test@test")

REL_SPEC = "docs/specs/2026-09-22-reproducible-evidence-design.md"
REL_PUBLISHER = "skills/release-loop/scripts/phase_artifact_core.py"
REL_RUN_CLI = "skills/release-loop/scripts/run-artifact-integrity.py"
REL_SCHEMA_REF = "skills/release-loop/references/progress-schema.md"


class TransportBlocked(RuntimeError):
    """Fail-closed transport result with a named diagnostic kind."""

    def __init__(self, kind: str, detail: str = "") -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(f"{kind}: {detail}" if detail else kind)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_path(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


# --- subprocess wrappers -----------------------------------------------------


def run_git(cwd: Path, step: str, *args: str) -> str:
    argv = ["git", *args]
    result = subprocess.run(
        argv,
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise TransportBlocked(
            f"git-failed:{step}",
            f"argv={' '.join(argv)} rc={result.returncode} stderr={result.stderr.strip()[:800]}",
        )
    return result.stdout


def run_cli(
    python_cli: Path,
    scripts_dir: Path,
    step: str,
    *args: str,
) -> dict[str, object]:
    """Run a packaged CLI with scripts_dir importable for phase_artifact_core."""
    env = dict(os.environ)
    prior = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(scripts_dir) + (os.pathsep + prior if prior else "")
    argv = [sys.executable, str(python_cli), *args]
    result = subprocess.run(
        argv,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise TransportBlocked(
            f"cli-failed:{step}",
            f"argv={' '.join(argv)} rc={result.returncode} stderr={result.stderr.strip()[:800]}",
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise TransportBlocked(
            f"cli-output:{step}", f"stdout={result.stdout[:400]!r} ({exc})"
        ) from exc
    if not isinstance(payload, dict):
        raise TransportBlocked(f"cli-output:{step}", "payload is not a JSON object")
    return payload


def rev_parse(cwd: Path, expression: str, step: str = "rev-parse") -> str:
    return run_git(cwd, step, "rev-parse", expression).strip()


def cat_blob(cwd: Path, object_id: str, step: str = "cat-file-blob") -> bytes:
    result = subprocess.run(
        ["git", "cat-file", "blob", object_id],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise TransportBlocked(
            f"git-failed:{step}",
            f"oid={object_id} rc={result.returncode} stderr={result.stderr.decode(errors='replace')[:400]}",
        )
    return result.stdout


# --- CLI ---------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prototype transport experiment 1 (reproducible-evidence design).",
        epilog=(
            "Disposable prototype; produces real execution records only when run. "
            "Not a production implementation."
        ),
    )
    parser.add_argument(
        "--output", required=True,
        help="absolute output directory (created; must be absent or empty)",
    )
    parser.add_argument(
        "--source-repo", required=True,
        help="absolute compound-loop worktree root supplying the packaged publisher",
    )
    parser.add_argument(
        "--extra-payload", action="append", default=[], metavar="PATH",
        help="optional, repeatable: external file carried inside the generation",
    )
    args = parser.parse_args(argv)
    if not Path(args.output).is_absolute():
        parser.error("--output must be an absolute path")
    if not Path(args.source_repo).is_absolute():
        parser.error("--source-repo must be an absolute path")
    for raw in args.extra_payload:
        if not Path(raw).is_absolute():
            parser.error("--extra-payload must be an absolute path")
    args.argv = list(argv)
    return args


def output_root(args: argparse.Namespace) -> Path:
    root = Path(args.output).resolve()
    if root.exists():
        if not root.is_dir() or root.is_symlink():
            raise TransportBlocked("invalid-output", f"not a real directory: {root}")
        if any(root.iterdir()):
            raise TransportBlocked("invalid-output", f"not empty: {root}")
    return root


def source_repo(args: argparse.Namespace) -> Path:
    source = Path(args.source_repo).resolve(strict=True)
    if not source.is_dir():
        raise TransportBlocked("invalid-source-repo", str(source))
    for rel in (REL_PUBLISHER, REL_RUN_CLI, REL_SCHEMA_REF, REL_SPEC):
        if not (source / rel).is_file():
            raise TransportBlocked("missing-source-prerequisite", rel)
    return source


def collect_payloads(args: argparse.Namespace) -> list[tuple[str, bytes]]:
    """Validate extra payloads once and read their bytes up front."""
    payloads: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for raw in args.extra_payload:
        path = Path(raw)
        if not path.is_file():
            raise TransportBlocked("invalid-extra-payload", f"not a readable file: {path}")
        name = path.name
        if PAYLOAD_NAME_PATTERN.fullmatch(name) is None:
            raise TransportBlocked("invalid-extra-payload", f"unsupported payload basename: {name!r}")
        if name in seen:
            raise TransportBlocked("invalid-extra-payload", f"duplicate payload basename: {name}")
        seen.add(name)
        payloads.append((name, path.read_bytes()))
    return payloads


# --- fixture progress record (prose-contract fixture shape) -------------------


def progress_text(feature: str, artifact_root: str, reviewed_head_pending: str = "<pending>") -> str:
    """Fixture progress record; mirrors the packaged fixture-test helper shape.

    Seeded with one minimal append-only review_events ledger row per
    skills/release-loop/references/progress-schema.md (kind unit, ordinal 1,
    started, outcome null). It is completed by record_progress_line after real
    publisher custody exists.
    """
    lines = [
        "---",
        f"schema: {PROGRESS_SCHEMA}",
        f"feature: {feature}",
        f"artifact_root: {artifact_root}",
        "phase: implement",
        "phase_status: in-progress",
        f"started: {FIXED_TS}",
        f"updated: {FIXED_TS}",
        "branch: feat/fixture",
        "base_branch: main",
        "flags: []",
        "review_counts:",
        "  unit_passes: 0",
        "  fix_rounds: 0",
        "  final_passes: 0",
        "  standalone_passes: 0",
        "  findings_fixed: 0",
        "  findings_deferred: 0",
        f"  counting_started_at: {FIXED_TS}",
        "review_events:",
        "  - id: unit:U1:1",
        "    kind: unit",
        "    subject: U1",
        "    ordinal: 1",
        "    state: started",
        f"    reviewed_head: {reviewed_head_pending}",
        f"    result_path: {ARTIFACT_ROOT}/reviews/events/unit-U1-1.md",
        "    result_sha256: null",
        "    finding_inventory: []",
        "    outcome: null",
        "    source_review_event: null",
        "    re_review_of: null",
        "    source_adoption_path: null",
        "    source_adoption_sha256: null",
        "---",
        "",
        "## Log",
        "",
        f"- {FIXED_TS} initialize: transport prototype fixture record",
        "",
    ]
    return "\n".join(lines)


def complete_review_event(
    progress: str,
    reviewed_head: str,
    result_sha: str,
) -> str:
    """Transition the seeded started unit:U1:1 row to complete on the record."""
    replacements = {
        "    state: started\n": "    state: complete\n",
        f"    reviewed_head: <pending>\n": f"    reviewed_head: {reviewed_head}\n",
        "    result_sha256: null\n": f"    result_sha256: {result_sha}\n",
        "    outcome: null\n": f"    outcome: {REVIEW_OUTCOME}\n",
    }
    for old, new in replacements.items():
        if old not in progress:
            raise TransportBlocked("fixture-progress", f"missing placeholder row {old!r}")
        progress = progress.replace(old, new, 1)
    return progress


# --- review-result/v1 wrapper (fixture-test wrapper math, verbatim) -----------


def review_result_wrapper(event_id: str, reviewed_head: str, re_review_of: str | None) -> bytes:
    manifest = {
        "finding_inventory": REVIEW_INVENTORY,
        "outcome": REVIEW_OUTCOME,
        "schema": REVIEW_BODY_SCHEMA,
    }
    reviewer_body = (
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n" + REVIEW_TAIL
    )
    metadata = {
        "body_length": len(reviewer_body),
        "body_sha256": sha256_bytes(reviewer_body),
        "event_id": event_id,
        "finding_inventory": manifest["finding_inventory"],
        "outcome": manifest["outcome"],
        "re_review_of": re_review_of,
        "reviewed_head": reviewed_head,
        "schema": REVIEW_RESULT_SCHEMA,
    }
    return json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode() + b"\n" + reviewer_body


# --- publisher steps ----------------------------------------------------------


def run_initialization(run_cli_script: Path, scripts_dir: Path, fixture: Path) -> dict[str, object]:
    payload = run_cli(
        run_cli_script, scripts_dir, "initialize",
        "initialize",
        "--repo", str(fixture),
        "--feature", FEATURE,
    )
    expected = {"artifact_root": ARTIFACT_ROOT, "progress_path": PROGRESS_REL, "state": "new"}
    if payload != expected:
        raise TransportBlocked("initialization-result", json.dumps(payload, sort_keys=True))
    return payload


def publish_review_result(
    run_cli_script: Path,
    scripts_dir: Path,
    fixture: Path,
    reviewed_head: str,
) -> tuple[str, dict[str, object]]:
    """Create the review-result/v1 wrapper under .tmp/ and publish it through
    the packaged publisher (real journal custody)."""
    wrapper = review_result_wrapper(EVENT["id"], reviewed_head, None)
    tmp_dir = fixture / f"{ARTIFACT_ROOT}/.tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    source_path = fixture / REVIEW_RESULT_TMP_REL
    if source_path.exists() or source_path.is_symlink():
        raise TransportBlocked("publisher-source", f"tmp source exists: {REVIEW_RESULT_TMP_REL}")
    source_path.write_bytes(wrapper)
    payload = run_cli(
        run_cli_script, scripts_dir, "publish",
        "publish",
        "--repo", str(fixture),
        "--progress-path", PROGRESS_REL,
        "--source", REVIEW_RESULT_TMP_REL,
        "--target", REVIEW_RESULT_REL,
    )
    if payload.get("state") != "published":
        raise TransportBlocked("publisher-state", json.dumps(payload, sort_keys=True))
    digest = str(payload["sha256"])
    target = fixture / REVIEW_RESULT_REL
    if sha256_path(target) != digest:
        raise TransportBlocked("publisher-digest", REVIEW_RESULT_REL)
    if (fixture / REVIEW_RESULT_TMP_REL).exists():
        raise TransportBlocked("publisher-source", "tmp source must be moved, not copied")
    return digest, payload


def record_progress_line(fixture: Path, reviewed_head: str, result_sha: str) -> None:
    """Seal the completed review-event bindings into the progress record."""
    progress_path = fixture / PROGRESS_REL
    sealed = complete_review_event(
        progress_path.read_text(encoding="utf-8"), reviewed_head, result_sha
    )
    line = (
        f"- {FIXED_TS} review: unit:U1:1 complete result_sha256={result_sha} "
        f"published_target={REVIEW_RESULT_REL}\n"
    )
    progress_path.write_text(sealed + line, encoding="utf-8")


# --- git custody helpers ------------------------------------------------------


def hash_object(cwd: Path, data: bytes, step: str) -> str:
    result = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=str(cwd),
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise TransportBlocked(
            f"git-failed:{step}",
            f"rc={result.returncode} stderr={result.stderr.decode(errors='replace')[:400]}",
        )
    return result.stdout.decode().strip()


def mktree(cwd: Path, rows: list[tuple[str, str, str, str]], step: str) -> str:
    stdin = "".join(f"{mode} {kind} {oid}\t{name}\n" for mode, kind, oid, name in rows)
    result = subprocess.run(
        ["git", "mktree"],
        cwd=str(cwd),
        input=stdin,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise TransportBlocked(
            f"git-failed:{step}",
            f"rc={result.returncode} stderr={result.stderr.strip()[:400]}",
        )
    return result.stdout.strip()


def note_name(relative: str) -> str:
    return relative.replace("/", "_")


def role_hint(relative: str) -> str:
    return {
        PROGRESS_REL: "progress",
        JOURNAL_REL: "journal",
        REVIEW_RESULT_REL: "review-result",
    }.get(relative, "fixture")


def build_notes_tree(
    bare: Path,
    generation_head: str,
    members: dict[str, bytes],
    payload_digests: dict[str, str],
    manifest: dict[str, object],
) -> str:
    """Build one notes tree storing every member blob plus a note per member."""
    rows: list[tuple[str, str, str, str]] = []
    rows.append(("100644", "blob", hash_object(bare, canonical_json(manifest), "manifest"), "generation-manifest.json"))
    for name in sorted(members):
        note = {
            "schema": NOTE_SCHEMA,
            "member": name,
            "sha256": sha256_bytes(members[name]),
            "fixture_head": generation_head,
        }
        note_oid = hash_object(bare, canonical_json(note), f"note:{name}")
        # member note name flat-maps the manifest path; blob dir keeps names
        rows.append(("100644", "blob", note_oid, note_name(name) + ".note.json"))
    # member blobs live under a nested tree keyed by manifest path
    blob_rows = [
        ("100644", "blob", hash_object(bare, members[name], f"blob:{name}"), note_name(name))
        for name in sorted(members)
    ]
    blobs_tree = mktree(bare, blob_rows, "mktree-blobs")
    rows.append(("040000", "tree", blobs_tree, "members"))
    for name in sorted(payload_digests):
        receipt = {
            "schema": NOTE_SCHEMA,
            "kind": "payload-sha256-receipt",
            "member": f"payload_{name}",
            "sha256": payload_digests[name],
            "fixture_head": generation_head,
        }
        rows.append(("100644", "blob", hash_object(bare, canonical_json(receipt), f"receipt:{name}"), f"payload_{name}.sha256"))
    return mktree(bare, rows, "mktree-notes")


def update_evidence_ref(bare: Path, tree: str) -> None:
    run_git(bare, "update-evidence-ref", "update-ref", EVIDENCE_REF, tree, "0" * 40)


def fetch_evidence_ref(clone: Path, bare: Path) -> None:
    """Explicit, named fetch of the evidence ref (default clone omits it)."""
    run_git(
        clone, "fetch-evidence-ref", "fetch", str(bare),
        f"{EVIDENCE_REF}:{EVIDENCE_REF}",
    )


def read_notes_tree(clone: Path) -> str:
    return rev_parse(clone, f"{EVIDENCE_REF}^{{tree}}", "resolve-evidence-tree")


# --- restore + validation -----------------------------------------------------


def load_member_blobs(clone: Path, tree: str) -> dict[str, bytes]:
    """Read every member blob out of the fetched notes tree (flat members/)."""
    ls_text = run_git(clone, "ls-tree-members", "ls-tree", "-r", "-z", tree)
    members: dict[str, bytes] = {}
    for row in ls_text.split("\0"):
        if not row:
            continue
        meta, _, name = row.partition("\t")
        parts = meta.split()
        if len(parts) != 3 or parts[1] != "blob":
            continue
        if not name.startswith("members/"):
            continue
        flat = name[len("members/"):]
        members[flat] = cat_blob(clone, parts[2], f"cat-blob:{flat}")
    return members


def validate_members(
    manifest: dict[str, object],
    restored_member_bytes: dict[str, bytes],
) -> dict[str, bytes]:
    """Every manifest member must exist byte-identically in the fresh clone.

    Keys are flat note names (note_name(path)); manifest entries compare by
    digest and the restored key set must match exactly (no extras).
    """
    expected: dict[str, str] = {}
    for entry in manifest["members"]:  # type: ignore[index]
        expected[note_name(str(entry["path"]))] = str(entry["sha256"])
    for flat, digest in expected.items():
        if flat not in restored_member_bytes:
            raise TransportBlocked("member-missing", flat)
        observed = sha256_bytes(restored_member_bytes[flat])
        if observed != digest:
            raise TransportBlocked("member-digest-mismatch", flat)
    extra = sorted(set(restored_member_bytes) - set(expected))
    if extra:
        raise TransportBlocked("member-extra", ", ".join(extra))
    return restored_member_bytes


def assert_ref_missing(clone: Path) -> None:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", EVIDENCE_REF],
        cwd=str(clone),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode == 0:
        raise TransportBlocked("premature-evidence-ref", "evidence ref appeared without explicit fetch")


def assert_ref_present(clone: Path) -> str:
    return rev_parse(clone, EVIDENCE_REF, "verify-evidence-ref")


def validate_sealed_bindings(
    members: dict[str, bytes],
    base_head: str,
) -> dict[str, str]:
    """Wrapper math + ledger seal re-verified on restored bytes.

    The reviewed branch remains unchanged while the generation is archived.
    """
    review_bytes = members[note_name(REVIEW_RESULT_REL)]
    progress_bytes = members[note_name(PROGRESS_REL)]
    journal_bytes = members[note_name(JOURNAL_REL)]
    validate_wrapper_math(review_bytes, EVENT["id"], base_head)
    result_sha = sha256_bytes(review_bytes)
    validate_progress_seal(progress_bytes, EVENT["id"], result_sha)
    journal = json.loads(journal_bytes)
    owned = journal.get("owned") if isinstance(journal, dict) else None
    if not isinstance(owned, dict) or owned.get("reviews/events/unit-U1-1.md") != result_sha:
        raise TransportBlocked("journal-custody", "owned row missing or digest mismatch")
    return {
        "review_result_sha256": result_sha,
        "progress_sha256": sha256_bytes(progress_bytes),
        "journal_sha256": sha256_bytes(journal_bytes),
    }


def validate_wrapper_math(review_bytes: bytes, event_id: str, reviewed_head: str) -> None:
    if b"\n" not in review_bytes:
        raise TransportBlocked("wrapper-invalid", "no header line")
    header, body = review_bytes.split(b"\n", 1)
    try:
        metadata = json.loads(header)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TransportBlocked("wrapper-invalid", f"header JSON: {exc}") from exc
    required = {
        "schema", "event_id", "reviewed_head", "outcome", "finding_inventory",
        "re_review_of", "body_length", "body_sha256",
    }
    if not isinstance(metadata, dict) or set(metadata) != required:
        raise TransportBlocked("wrapper-invalid", "metadata shape")
    if metadata["schema"] != REVIEW_RESULT_SCHEMA:
        raise TransportBlocked("wrapper-invalid", f"schema {metadata['schema']}")
    if metadata["event_id"] != event_id or metadata["reviewed_head"] != reviewed_head:
        raise TransportBlocked("wrapper-identity", str(metadata.get("event_id")))
    if metadata["body_length"] != len(body) or metadata["body_sha256"] != sha256_bytes(body):
        raise TransportBlocked("wrapper-body", "length/digest mismatch")


def validate_progress_seal(progress_bytes: bytes, event_id: str, result_sha: str) -> None:
    text = progress_bytes.decode("utf-8")
    for needle in (
        f"result_sha256: {result_sha}",
        "state: complete",
        f"result_path: {REVIEW_RESULT_REL}",
        f"id: {event_id}",
    ):
        if needle not in text:
            raise TransportBlocked("progress-seal", needle)


def validate_payload_receipts(
    clone: Path,
    tree: str,
    payloads: list[tuple[str, bytes]],
    generation_head: str,
) -> None:
    for name, data in payloads:
        receipt_name = f"payload_{name}.sha256"
        oid = rev_parse(clone, f"{tree}:{receipt_name}", f"resolve-receipt:{receipt_name}")
        raw = cat_blob(clone, oid, f"cat-receipt:{receipt_name}")
        record = json.loads(raw)
        if (
            record.get("schema") != NOTE_SCHEMA
            or record.get("kind") != "payload-sha256-receipt"
            or record.get("member") != f"payload_{name}"
            or record.get("sha256") != sha256_bytes(data)
            or record.get("fixture_head") != generation_head
        ):
            raise TransportBlocked("payload-receipt", receipt_name)


# --- manifest + receipt -------------------------------------------------------


def manifest_from_tree(root: Path, label: str) -> list[dict[str, object]]:
    """Full non-git file walk of a fixture tree (stable sort, sha256 each)."""
    members: list[dict[str, object]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(root).as_posix()
        if rel == ".git" or rel.startswith(".git/"):
            continue
        data = path.read_bytes()
        members.append(
            {"path": rel, "size": len(data), "sha256": sha256_bytes(data), "origin": label}
        )
    return members


def build_manifest(
    fixture: Path,
    base_head: str,
    generation_head: str,
    published_sha: str,
    payloads: list[tuple[str, bytes]],
    publisher_payload: dict[str, object],
) -> dict[str, object]:
    members = manifest_from_tree(fixture, "fixture")
    for entry in members:
        entry["role"] = role_hint(str(entry["path"]))
    return {
        "schema": MANIFEST_SCHEMA,
        "spec": REL_SPEC,
        "reviewed_head": base_head,
        "source_repo_head": generation_head,
        "branch": BRANCH,
        "evidence_ref": EVIDENCE_REF,
        "published_review_result": {
            "path": REVIEW_RESULT_REL,
            "sha256": published_sha,
            "publisher_state": publisher_payload.get("state"),
        },
        "members": members,
        "extra_payloads": [
            {"name": name, "sha256": sha256_bytes(data), "size": len(data)}
            for name, data in payloads
        ],
    }


def write_bundle(output: Path, manifest: dict[str, object], clone: Path) -> Path:
    bundle_path = output / "evidence.bundle"
    run_git(
        clone, "bundle-create", "bundle", "create",
        str(bundle_path), EVIDENCE_REF, "--all",
    )
    return bundle_path


def verify_bundle(bundle_path: Path, scratch: Path) -> dict[str, object]:
    """Self-contained bundle (--all) verified from an unrelated empty repo:
    proves the bundle carries everything without borrowing local objects."""
    result = subprocess.run(
        ["git", "bundle", "verify", str(bundle_path)],
        cwd=str(scratch),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    return {"ok": result.returncode == 0, "output": result.stdout[-2000:]}


# --- main pipeline ------------------------------------------------------------


def dispose(path: Path) -> None:
    if path.exists() or path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


def run_flow(argv: list[str]) -> dict[str, object]:
    args = parse_args(argv)
    started_at = utc_now()
    output = output_root(args)
    source = source_repo(args)
    payloads = collect_payloads(args)
    output.mkdir(parents=True, exist_ok=True)
    scripts_dir = source / "skills/release-loop/scripts"
    run_cli_script = source / REL_RUN_CLI

    fixture = output / "fixture"
    bare = output / "bare"
    restore = output / "restore"

    # 1. Fixture repo with pinned identity, signing disabled.
    run_git(output, "fixture-init", "init", "-q", "-b", BRANCH, "fixture")
    name, email = FIXTURE_IDENTITY
    run_git(fixture, "fixture-identity", "config", "user.name", name)
    run_git(fixture, "fixture-identity-email", "config", "user.email", email)
    run_git(fixture, "fixture-gpgsign", "config", "commit.gpgsign", "false")
    run_git(fixture, "fixture-autocrlf", "config", "core.autocrlf", "false")
    run_git(fixture, "fixture-safecrlf", "config", "core.safecrlf", "false")
    (fixture / ".gitignore").write_text(".release-loop/\n", encoding="utf-8")
    (fixture / "README.md").write_text("transport experiment 1 fixture\n", encoding="utf-8")
    run_git(fixture, "fixture-add", "add", ".gitignore", "README.md")
    run_git(fixture, "fixture-commit", "commit", "-q", "-m", "fixture base")

    # 2. Existing initialization creates the scoped progress location; the
    #    record itself is then authored with a started review_events row.
    run_initialization(run_cli_script, scripts_dir, fixture)
    progress_path = fixture / PROGRESS_REL
    if not progress_path.is_file():
        # initialize creates the directory; the prototype authors the record
        # itself (fixture-shaped, per progress-schema.md).
        progress_path.write_text(progress_text(FEATURE, ARTIFACT_ROOT), encoding="utf-8")
    journal_path = fixture / JOURNAL_REL
    if not journal_path.is_file():
        # read_journal: unknown whether a missing journal is auto-created; the
        # prototype materializes the empty ownership journal defensively
        # (schema/owned/pending per phase_artifact_core.py).
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        journal_path.write_bytes(
            canonical_json({"schema": JOURNAL_SCHEMA, "owned": {}, "pending": None})
        )
    fixture_head = rev_parse(fixture, "HEAD", "fixture-head")

    # 3. Publisher custody: the review-result/v1 wrapper is created under
    #    .tmp/ and published through the packaged publisher into
    #    reviews/events/, moving the .tmp source (journal records custody).
    result_sha, publisher_payload = publish_review_result(
        run_cli_script, scripts_dir, fixture, fixture_head
    )

    # 4. Seal the completed event + observed digest into the progress record.
    record_progress_line(fixture, fixture_head, result_sha)

    base_head = fixture_head  # reviewed_head binding: pre-seal commit

    # Evidence belongs only to the separate ref; do not commit runtime receipts.
    generation_head = rev_parse(fixture, "HEAD", "fixture-head-final")
    if generation_head != base_head:
        raise TransportBlocked("reviewed-head-moved")

    # 6. Local bare remote; push the branch (source retention).
    run_git(output, "bare-init", "init", "-q", "--bare", "-b", BRANCH, "bare")
    run_git(
        fixture, "push-branch", "push", "-q", str(bare),
        f"HEAD:refs/heads/{BRANCH}",
    )

    # 7. Build the evidence notes tree on the bare remote. Members are the
    #    full generated fixture tree (excluding .git), the extra payloads, and
    #    payload sha256 receipt notes.

    def read_member(name: str) -> bytes:
        return (fixture / name).read_bytes()

    manifest = build_manifest(fixture, base_head, generation_head, result_sha, payloads, publisher_payload)
    members: dict[str, bytes] = {
        str(entry["path"]): read_member(str(entry["path"]))
        for entry in manifest["members"]  # type: ignore[index]
    }
    payload_digests = {
        entry["name"]: entry["sha256"]  # type: ignore[index]
        for entry in manifest["extra_payloads"]  # type: ignore[index]
    }
    for name, data in payloads:
        members[f"payload_{name}"] = data
        manifest["members"].append(  # type: ignore[union-attr]
            {
                "path": f"payload_{name}",
                "size": len(data),
                "sha256": sha256_bytes(data),
                "origin": "extra-payload",
                "payload_source_name": name,
            }
        )
    tree = build_notes_tree(bare, generation_head, members, payload_digests, manifest)
    update_evidence_ref(bare, tree)
    evidence_head = rev_parse(bare, EVIDENCE_REF, "evidence-ref-on-bare")
    if rev_parse(fixture, "HEAD", "unchanged-reviewed-head") != base_head:
        raise TransportBlocked("reviewed-head-moved")

    # Remove the entire original workspace before fresh-clone validation.
    dispose(fixture)
    if fixture.exists():
        raise TransportBlocked("original-workspace-remains")

    # 9. Fresh clone from the bare remote: the default clone must NOT fetch
    #    refs/notes/*; assert absence, then explicit fetch, then validate.
    run_git(output, "clone", "clone", "-q", str(bare), "restore")
    assert_ref_missing(restore)
    fetched_head = rev_parse(restore, f"refs/heads/{BRANCH}", "cloned-branch-head")
    if fetched_head != generation_head:
        raise TransportBlocked("clone-head-mismatch", f"{fetched_head} != {generation_head}")
    fetch_evidence_ref(restore, bare)
    evidence_head_in_clone = assert_ref_present(restore)
    if evidence_head_in_clone != evidence_head:
        raise TransportBlocked("evidence-ref-mismatch", evidence_head_in_clone)

    # 10. Validate every preserved byte + binding from the fresh clone.
    tree_in_clone = read_notes_tree(restore)
    if tree_in_clone != tree:
        raise TransportBlocked("evidence-tree-mismatch", tree_in_clone)
    manifest = json.loads(cat_blob(restore, f"{tree_in_clone}:generation-manifest.json"))
    tree_in_clone_blobs = load_member_blobs(restore, tree_in_clone)
    restored = validate_members(manifest, tree_in_clone_blobs)
    for mutation in ("missing-member", "altered-member"):
        changed = dict(tree_in_clone_blobs)
        key = note_name(REVIEW_RESULT_REL)
        if mutation == "missing-member":
            del changed[key]
        else:
            changed[key] += b"\nchanged"
        try:
            validate_members(manifest, changed)
        except TransportBlocked:
            pass
        else:
            raise TransportBlocked("mutation-accepted", mutation)
    validate_sealed_bindings(restored, base_head)
    tree = tree_in_clone
    validate_payload_receipts(restore, tree, payloads, generation_head)

    # 11. Extra payloads: bytes on the ref are the custody source of truth.
    for name, data in payloads:
        restored_payload = restored[note_name(f"payload_{name}")]
        if restored_payload != data:
            raise TransportBlocked("payload-bytes-mismatch", name)

    # 12. Repository-controlled durable bundle outside the disposable tree.
    scratch = output / ".verify-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    bundle_path = write_bundle(output, manifest, restore)
    bundle_check = verify_bundle(bundle_path, scratch)
    dispose(scratch)
    if not bundle_check["ok"]:
        raise TransportBlocked("bundle-verify", str(bundle_check["output"])[:400])

    # 13. Leave only durable custody material at the output root.
    manifest_path = output / "generation-manifest.json"
    manifest_path.write_bytes(canonical_json(manifest))
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "experiment": 1,
        "spec": REL_SPEC,
        "source_repo": str(source),
        "source_repo_head_at_authoring": rev_parse(source, "HEAD", "source-head"),
        "invocation_argv": list(args.argv),
        "started_at": started_at,
        "finished_at": utc_now(),
        "fixture_head": generation_head,
        "reviewed_head": base_head,
        "evidence_ref": EVIDENCE_REF,
        "evidence_ref_head": evidence_head,
        "evidence_tree": tree,
        "bundle": {"path": bundle_path.name, "verify": bundle_check["output"]},
        "members": sorted(members),
        "member_count": len(members),
        "payloads": [
            {"name": name, "size": len(data), "sha256": sha256_bytes(data)}
            for name, data in payloads
        ],
        "validation": {
            "members_validated": sorted(restored),
            "wrapper_math": "review-result/v1 header + body digest verified on restored bytes",
            "progress_seal": "review_events row sealed with published result digest",
            "journal_custody": "phase-artifact-ownership/v1 owned path validated pre-transport",
            "reviewed_head_unchanged": True,
            "original_workspace_removed_before_clone": True,
            "rejected_mutations": ["missing-member", "altered-member"],
            "payload_receipts": sorted(f"payload_{name}.sha256" for name, _ in payloads),
        },
        "non_claims": [
            "no review was performed; fixture review output is synthetic",
            "no human approval exercised or implied",
            "notes ref archives existing bytes; it does not issue authority",
            "prototype code, not production implementation",
        ],
    }
    receipt_path = output / "transport-receipt.json"
    receipt_path.write_bytes(canonical_json(receipt))

    # 14. Prune disposable worktrees; keep bundle + manifest + receipt.
    dispose(fixture)
    dispose(bare)
    dispose(restore)
    return {"receipt": receipt, "manifest_sha256": sha256_path(manifest_path)}


def main(argv: list[str] | None = None) -> int:
    try:
        result = run_flow(sys.argv[1:] if argv is None else argv)
    except TransportBlocked as exc:
        print(f"BLOCKED {exc}", file=sys.stderr)
        return 1
    receipt = result["receipt"]  # type: ignore[index]
    print(
        json.dumps(
            {
                "outcome": "transport-complete",
                "fixture_head": receipt["fixture_head"],  # type: ignore[index]
                "evidence_ref_head": receipt["evidence_ref_head"],  # type: ignore[index]
                "manifest_sha256": result["manifest_sha256"],  # type: ignore[index]
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

