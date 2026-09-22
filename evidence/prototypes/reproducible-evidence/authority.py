#!/usr/bin/env python3
"""Bounded experiment: sealed review results bind approval to reviewer, baseline, and manifest spec experiment 3 (docs/specs/2026-09-22-reproducible-evidence-design.md lines 205-223, 256-283).

PROTOTYPE-ONLY. Disposable planning evidence; not production code.

Gap stated up front (roadmap P2 row "Review re-review verification must be
executable rather than manual ledger editing" and retro T2): NO packaged
production review-event CLI exists. The event-row adapter below mirrors the
test-harness ReviewFixture (scripts/test-run-artifact-integrity.sh:1507) and is
labeled PROTOTYPE-ONLY; a production plan must include a packaging unit (a real
packaged allocator/verifier), never this parallel fixture path.

Review results and scoped challenge copies use the real packaged publisher.
The prototype writes its own experimental observations separately.
No live ledger or production gate is modified.

Human authenticity belongs to the trusted orchestrator's actual USER interaction.
The verifier receives its receipt digest through a separate trusted channel.
Never compute that trust value from the submitted approval file.
This program checks bindings, not human identity or a malicious orchestrator.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "prototype-review-authority/v1"
FEATURE = "review-authority-prototype"
PLAN_REL = "docs/plans/%s.md" % FEATURE
LEDGER_REL = ".release-loop/runs/%s/progress.md" % FEATURE
LEDGER_FEATURE = FEATURE
RESULT_REL = ".release-loop/runs/%s/reviews/events/unit-%s-1.md" % (FEATURE, FEATURE)
MANIFEST_EVIDENCE_REL = ".release-loop/runs/%s/evidence/challenge-manifest.json" % FEATURE
APPROVAL_EVIDENCE_REL = ".release-loop/runs/%s/evidence/approval-record.json" % FEATURE
GATE_ID = "prototype-review-authority"
FIXTURE_NAME = "prototype.fixture"
FIXTURE_EMAIL = "prototype.fixture@example.invalid"

CLI_RELEASE = "skills/release-loop/scripts/run-artifact-integrity.py"
CLI_IMPLEMENT = "skills/implementing/scripts/phase-artifact-integrity.py"
CORE_RELEASE = "skills/release-loop/scripts/phase_artifact_core.py"
CORE_IMPLEMENT = "skills/implementing/scripts/phase_artifact_core.py"
HARNESS = "scripts/test-run-artifact-integrity.sh"
REVIEWING = "skills/reviewing/SKILL.md"
PROGRESS_SCHEMA = "skills/release-loop/references/progress-schema.md"
SPEC = "docs/specs/2026-09-22-reproducible-evidence-design.md"

RESULT_HEADER_SCHEMA = "review-result/v1"
BODY_HEADER_SCHEMA = "review-body/v1"
RECEIPT_SCHEMA = "prototype-gate-receipt/v1"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_path(path):
    return sha256_bytes(Path(path).read_bytes())


def canonical_digest(value):
    return sha256_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def now_text():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class VerifyRejected(Exception):
    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


def run(command, cwd=None, check=True):
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    if check and result.returncode:
        raise VerifyRejected("subprocess-failed", "%s -> %s" % (command, result.stderr.strip() or result.stdout.strip()))
    return result


def publish_command(source_repo):
    return [sys.executable, str(Path(source_repo) / CLI_RELEASE)]


# --- fixture repository (disposable, under --output) ------------------------

def git_args(repo, *args):
    return ["git", "-C", str(repo)] + list(args)


def build_fixture_repo(output, source_repo):
    fixture = output / "fixture-repo"
    fixture.mkdir(parents=True)
    config = [
        ("user.name", FIXTURE_NAME),
        ("user.email", FIXTURE_EMAIL),
        ("commit.gpgsign", "false"),
        ("core.autocrlf", "false"),
        ("core.safecrlf", "false"),
    ]
    run(git_args(fixture, "init", "-q"))
    for key, value in config:
        run(git_args(fixture, "config", key, value))
    fixture.joinpath(".gitignore").write_text(".release-loop/\n", encoding="utf-8")
    fixture.joinpath("README.md").write_text("reproducible-evidence fixture\n", encoding="utf-8")
    run(git_args(fixture, "add", ".gitignore", "README.md"))
    run(git_args(fixture, "commit", "-qm", "fixture baseline"))
    baseline = run(git_args(fixture, "rev-parse", "HEAD")).stdout.strip()
    plan_text = (
        "---\n"
        "schema: plan/v1\n"
        "title: Review authority prototype\n"
        "type: feat\n"
        "status: approved\n"
        "required_reviewer_class: human\n"
        'requirement_references: ["issue:37/AC5","issue:37/AC6"]\n'
        "---\n"
        "\n"
        "# Review authority prototype\n"
        "\n"
        "Fixture plan binding a human-class review gate to sealed evidence.\n"
    )
    fixture.joinpath(PLAN_REL).parent.mkdir(parents=True, exist_ok=True)
    fixture.joinpath(PLAN_REL).write_text(plan_text, encoding="utf-8")
    run(git_args(fixture, "add", PLAN_REL))
    run(git_args(fixture, "commit", "-qm", "fixture approved plan"))
    head = run(git_args(fixture, "rev-parse", "HEAD")).stdout.strip()
    run(git_args(fixture, "checkout", "-qb", "feat/" + FEATURE))
    return fixture, baseline, head


# --- PROTOTYPE-ONLY event adapter (mirrors harness ReviewFixture:1507) ------

def allocate_event(ledger_values, kind, subject, ordinal, reviewed_head, body):
    """PROTOTYPE-ONLY adapter over the fixture ledger (production equivalent missing)."""
    body_digest = sha256_bytes(body)
    result_path = ".release-loop/runs/%s/reviews/events/%s-%s-%s.md" % (LEDGER_FEATURE, kind, subject, ordinal)
    return {
        "id": "%s:%s:%s" % (kind, subject, ordinal),
        "kind": kind,
        "subject": subject,
        "ordinal": ordinal,
        "state": "complete",
        "reviewed_head": reviewed_head,
        "result_path": result_path,
        "result_sha256": None,
        "outcome": "clean",
        "finding_inventory": [],
        "source_review_event": None,
        "re_review_of": None,
        "source_adoption_path": None,
        "source_adoption_sha256": None,
    }, body, body_digest


def wrapper_bytes(event, reviewed_head, body):
    header = {
        "schema": RESULT_HEADER_SCHEMA,
        "event_id": event["id"],
        "reviewed_head": reviewed_head,
        "outcome": "clean",
        "finding_inventory": [],
        "re_review_of": None,
        "body_length": len(body),
        "body_sha256": sha256_bytes(body),
    }
    return (json.dumps(header, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8") + body


def persist_event_row(fixture, event, body):
    """PROTOTYPE-ONLY fixture-ledger append (harness mode; live ledgers forbidden)."""
    ledger = fixture / LEDGER_REL
    text = ledger.read_text(encoding="utf-8")
    row = dict(event)
    row["result_sha256"] = sha256_bytes(wrapper_bytes(event, event["reviewed_head"], body))
    compact = json.dumps([row], sort_keys=False, separators=(",", ":"))
    if "review_events: []" not in text:
        raise VerifyRejected("adapter-state", "fixture ledger missing empty review_events")
    ledger.write_text(text.replace("review_events: []", "review_events: " + compact, 1), encoding="utf-8")


def publish_through_real_cli(source_repo, fixture, progress_rel, stage_rel, target_rel):
    stage = fixture / stage_rel
    stage.parent.mkdir(parents=True, exist_ok=True)
    command = publish_command(source_repo) + [
        "publish",
        "--repo", str(fixture),
        "--progress-path", progress_rel,
        "--source", stage_rel,
        "--target", target_rel,
    ]
    result = run(command, check=False)
    if result.returncode:
        return None, result.stderr.strip() or result.stdout.strip()
    return json.loads(result.stdout), None


def read_event_row(fixture):
    ledger = fixture / LEDGER_REL
    text = ledger.read_text(encoding="utf-8")
    match = re.search(r"review_events: (\[.*\])\n", text)
    if not match:
        raise VerifyRejected("review-event-integrity", "fixture ledger events unreadable")
    return json.loads(match.group(1))[0]


# --- challenge manifest (spec lines 205-223 canonical fields) ---------------

def build_manifest(baseline, head, event, result_digest, requirements, gate, references):
    return {
        "schema": "prototype-review-manifest/v1",
        "experiment": 3,
        "unit": FEATURE,
        "review_event": {
            "event_id": event["id"],
            "kind": event["kind"],
            "subject": event["subject"],
            "ordinal": event["ordinal"],
            "reviewed_head": reviewed_head_field(event),
            "result_path": event["result_path"],
            "result_sha256": result_digest,
        },
        "baseline_sha256": baseline,
        "head_sha256": head,
        "changed_verification_asset_paths": [PLAN_REL, RESULT_REL],
        "requirement_references": references,
        "required_reviewer_class": requirements,
        "approval_artifact_reference": {
            "schema": RECEIPT_SCHEMA,
            "gate_id": gate["gate_id"],
            "nonce": gate["nonce"],
            "gate_issued_at": gate["gate_issued_at"],
        },
    }


def reviewed_head_field(event):
    return event["reviewed_head"]


# --- gate receipt verification (spec: reviewer class + first-hand binding) --

CLASS_RANK = {"agent": 1, "human": 2}


def verify_binding(manifest, approval, trusted_observation_sha256):
    digest = canonical_digest(manifest)
    if approval.get("schema") != RECEIPT_SCHEMA:
        raise VerifyRejected("approval-forged", "wrong receipt schema")
    if approval.get("fixture") is True or approval.get("fixture") == "true":
        raise VerifyRejected("approval-forged", "synthetic fixture receipt never passes")
    if approval.get("answer") != "approved":
        raise VerifyRejected("approval-cancelled", "gate answer not approved")
    if approval.get("gate_id") != manifest["approval_artifact_reference"]["gate_id"]:
        raise VerifyRejected("approval-forged", "gate id mismatch")
    if approval.get("nonce") != manifest["approval_artifact_reference"]["nonce"]:
        raise VerifyRejected("approval-forged", "issued nonce mismatch")
    if approval.get("request_sha256") != digest:
        raise VerifyRejected("approval-replay-changed-manifest", "receipt binds a different manifest")
    issued = manifest["approval_artifact_reference"]["gate_issued_at"]
    answered = approval.get("answer_at", "")
    if not answered or answered < issued:
        raise VerifyRejected("approval-stale", "answered before gate issue")
    session = approval.get("session", "")
    if not session or not session.startswith("observed:"):
        raise VerifyRejected("approval-unobserved", "session lacks observed-interaction marker")
    if not approval.get("reviewer"):
        raise VerifyRejected("approval-forged", "no reviewer recorded")
    recorded = approval.get("reviewer_class")
    required = manifest["required_reviewer_class"]
    if recorded not in CLASS_RANK or required not in CLASS_RANK:
        raise VerifyRejected("reviewer-class-invalid", "unknown reviewer class %r" % (recorded,))
    if CLASS_RANK[recorded] < CLASS_RANK[required]:
        raise VerifyRejected("reviewer-class-downgrade", "recorded %s < required %s" % (recorded, required))
    # Trust arrives from the orchestrator's observed interaction, never this file.
    # The independent verifier obtains this value from that separate trust channel.
    if not trusted_observation_sha256 or canonical_digest(approval) != trusted_observation_sha256:
        raise VerifyRejected("approval-unobserved", "no matching independently observed response")


def committed_contract(fixture, head):
    plan = run(git_args(fixture, "show", "%s:%s" % (head, PLAN_REL))).stdout
    classes = re.findall(r"^required_reviewer_class: (human|agent)$", plan, re.MULTILINE)
    references = re.findall(r"^requirement_references: (.+)$", plan, re.MULTILINE)
    if len(classes) != 1 or len(references) != 1:
        raise VerifyRejected("contract-invalid", "missing committed review contract")
    return classes[0], json.loads(references[0])


def verify_evidence(manifest, fixture, approval):
    event = read_event_row(fixture)
    required_class, required_references = committed_contract(fixture, event["reviewed_head"])
    if manifest["required_reviewer_class"] != required_class:
        raise VerifyRejected("reviewer-class-downgrade", "manifest differs from committed contract")
    if manifest["requirement_references"] != required_references:
        raise VerifyRejected("requirement-set-mismatch", "manifest differs from committed requirements")
    baseline = run(git_args(fixture, "rev-parse", event["reviewed_head"] + "^")).stdout.strip()
    if manifest["baseline_sha256"] != baseline:
        raise VerifyRejected("wrong-baseline", "manifest differs from reviewed source baseline")
    if event["id"] != manifest["review_event"]["event_id"]:
        raise VerifyRejected("review-event-conflict", "event id %r" % event["id"])
    if manifest["head_sha256"] != event["reviewed_head"]:
        raise VerifyRejected("wrong-baseline", "manifest head differs from reviewed source")
    if manifest["review_event"]["result_path"] != RESULT_REL or event["result_path"] != RESULT_REL:
        raise VerifyRejected("review-event-conflict", "result path substitution")
    journal = json.loads((fixture / Path(LEDGER_REL).parent / ".phase-artifact-ownership.json").read_text(encoding="utf-8"))
    challenge_path = fixture / MANIFEST_EVIDENCE_REL
    challenge_key = challenge_path.relative_to(fixture / Path(LEDGER_REL).parent).as_posix()
    if not challenge_path.is_file():
        raise VerifyRejected("challenge-integrity", "published challenge missing")
    challenge_digest = sha256_path(challenge_path)
    if journal.get("pending") is not None or journal.get("owned", {}).get(challenge_key) != challenge_digest:
        raise VerifyRejected("challenge-integrity", "published challenge unowned or altered")
    if canonical_digest(manifest) != challenge_digest:
        raise VerifyRejected("challenge-integrity", "candidate differs from published challenge")
    result_path = fixture / manifest["review_event"]["result_path"]
    if not result_path.is_file():
        raise VerifyRejected("evidence-missing", manifest["review_event"]["result_path"])
    wrapper = result_path.read_bytes()
    digest = sha256_bytes(wrapper)
    if digest != manifest["review_event"]["result_sha256"]:
        raise VerifyRejected("evidence-digest-mismatch", "manifest digest %s" % manifest["review_event"]["result_sha256"][:12])
    if digest != event["result_sha256"]:
        raise VerifyRejected("review-event-integrity", "published digest %s" % digest[:12])
    owned_key = result_path.relative_to(fixture / Path(LEDGER_REL).parent).as_posix()
    if journal.get("pending") is not None or journal.get("owned", {}).get(owned_key) != digest:
        raise VerifyRejected("evidence-unowned", "publisher journal does not own these bytes")
    header = json.loads(wrapper.split(b"\n", 1)[0].decode("utf-8"))
    if header.get("schema") != RESULT_HEADER_SCHEMA:
        raise VerifyRejected("review-event-integrity", "wrapper schema %r" % header.get("schema"))
    if header.get("event_id") != manifest["review_event"]["event_id"]:
        raise VerifyRejected("review-event-conflict", "wrapper event id %r" % header.get("event_id"))
    if header.get("reviewed_head") != manifest["head_sha256"] or event["reviewed_head"] != manifest["head_sha256"]:
        raise VerifyRejected("wrong-baseline", "reviewed head %r" % header.get("reviewed_head"))
    if header.get("outcome") != "clean":
        raise VerifyRejected("review-event-integrity", "outcome %r" % header.get("outcome"))
    body = wrapper.split(b"\n", 1)[1]
    body_header = json.loads(body.split(b"\n", 1)[0].decode("utf-8"))
    if body_header.get("schema") != BODY_HEADER_SCHEMA:
        raise VerifyRejected("review-event-integrity", "body schema %r" % body_header.get("schema"))
    if len(body) != header["body_length"] or sha256_bytes(body) != header["body_sha256"]:
        raise VerifyRejected("evidence-digest-mismatch", "wrapper body binding")
    if manifest["baseline_sha256"] == manifest["head_sha256"]:
        raise VerifyRejected("wrong-baseline", "baseline equals head")


# --- prepare mode -----------------------------------------------------------

def prepare(args):
    output = args.output.resolve()
    source_repo = args.source_repo.resolve(strict=True)
    if output.exists() and any(output.iterdir()):
        raise SystemExit("--output must be an empty directory: %s" % output)
    output.mkdir(parents=True, exist_ok=True)
    requirements = args.requirements if args.requirements else "human"
    if requirements not in CLASS_RANK or requirements != "human":
        raise SystemExit("--requirements must be human (downgrade handled by verify probes)")
    fixture, baseline, head = build_fixture_repo(output, source_repo)
    init = run(publish_command(source_repo)[:1] + [str(source_repo / CLI_IMPLEMENT), "initialize", "--repo", str(fixture), "--plan", PLAN_REL], check=False)
    if init.returncode:
        raise SystemExit("packaged initialize failed: %s" % init.stderr.strip())
    event, body, _ = allocate_event({}, "unit", FEATURE, 1, head, b"")
    body_document = (
        json.dumps({"schema": BODY_HEADER_SCHEMA, "outcome": "clean", "finding_inventory": []}, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    wrapper = wrapper_bytes(event, head, body_document)
    stage_rel = "%s/.tmp/review-result.tmp" % LEDGER_REL.replace("/progress.md", "")
    handle = fixture / stage_rel
    handle.parent.mkdir(parents=True, exist_ok=True)
    handle.write_bytes(wrapper)
    published, error = publish_through_real_cli(source_repo, fixture, LEDGER_REL, stage_rel, event["result_path"])
    if published is None:
        raise SystemExit("packaged publish failed: %s" % error)
    assert published["state"] == "published", published
    persist_event_row(fixture, event, body_document)
    gate = {
        "gate_id": GATE_ID,
        "gate_issued_at": now_text(),
        "nonce": secrets.token_hex(16),
        "session": None,
        "request_sha256": None,
        "reserved_at": now_text(),
        "reviewer_class": "human",
        "reviewer": None,
        "answer": None,
        "answer_at": None,
        "fixture": False,
    }
    requirements, references = committed_contract(fixture, head)
    manifest = build_manifest(baseline, head, event, published["sha256"], requirements, gate, references)
    manifest_digest = canonical_digest(manifest)
    gate["request_sha256"] = manifest_digest
    challenge = {"manifest": manifest, "gate": gate}
    output.joinpath("challenge.json").write_text(json.dumps(challenge, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    stage_manifest = "evidence/%s/challenge-manifest.tmp" % FEATURE
    stage_rel_manifest = LEDGER_REL.replace("progress.md", "") + ".tmp/challenge-manifest.tmp"
    manifest_stage = fixture / stage_rel_manifest
    manifest_stage.parent.mkdir(parents=True, exist_ok=True)
    manifest_stage.write_bytes(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    evidence, error = publish_through_real_cli(source_repo, fixture, LEDGER_REL, stage_rel_manifest, MANIFEST_EVIDENCE_REL)
    if evidence is None:
        raise SystemExit("packaged manifest publish failed: %s" % error)
    provenance = {}
    spec_digest = sha256_path(Path(__file__).resolve().parents[3] / "docs/specs/2026-09-22-reproducible-evidence-design.md")
    for label, relative, source_value in (
        ("run-artifact-integrity", CLI_RELEASE, "source"),
        ("phase-artifact-core-release", CORE_RELEASE, "source"),
        ("phase-artifact-integrity", CLI_IMPLEMENT, "source"),
        ("phase-artifact-core-implement", CORE_IMPLEMENT, "source"),
        ("review-fixture-harness", HARNESS, "source"),
        ("reviewing-skill", REVIEWING, "source"),
        ("progress-schema", PROGRESS_SCHEMA, "source"),
        ("spec", None, "local"),
    ):
        provenance[label] = spec_digest if source_value == "local" else sha256_path(source_repo / relative)
    run_record = {
        "schema": SCHEMA,
        "kind": "prepare",
        "output": str(output),
        "source_repo": str(source_repo),
        "fixture_repo": str(fixture),
        "baseline": baseline,
        "head": head,
        "ledger": LEDGER_REL,
        "plan": PLAN_REL,
        "plan_sha256": sha256_path(fixture / PLAN_REL),
        "result": {"path": event["result_path"], "sha256": published["sha256"]},
        "manifest_evidence": {"path": MANIFEST_EVIDENCE_REL, "sha256": evidence["sha256"]},
        "manifest_path": str(output / "challenge.json"),
        "manifest_sha256": manifest_digest,
        "gate_id": GATE_ID,
        "nonce": gate["nonce"],
        "gate_issued_at": gate["gate_issued_at"],
        "required_reviewer_class": requirements,
        "publisher_cli_sha256": provenance["run-artifact-integrity"],
        "provenance": provenance,
    }
    output.joinpath("prepare.json").write_text(json.dumps(run_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "challenge": json.dumps(manifest, sort_keys=True, separators=(",", ":")),
        "gate_id": GATE_ID,
        "nonce": gate["nonce"],
        "gate_issued_at": gate["gate_issued_at"],
        "manifest_sha256": manifest_digest,
        "challenge_path": str(output / "challenge.json"),
        "baseline": baseline,
        "head": head,
        "result_path": event["result_path"],
        "publisher_state": published["state"],
    }, indent=2, sort_keys=True))
    print("\nOnly a directly observed user answer can supply the trusted receipt digest.")
    print("Obtain that digest independently from the orchestrator, not the approval file.")
    print("This prototype checks binding; it does not authenticate a human by itself.")


# --- verify mode ------------------------------------------------------------

def restore(snapshot):
    for path, data in snapshot:
        Path(path).write_bytes(data)


def snapshot_result_and_ledger(fixture):
    result = fixture / RESULT_REL
    ledger = fixture / LEDGER_REL
    return [(result, result.read_bytes()), (ledger, ledger.read_text(encoding="utf-8").encode("utf-8"))]


def probe(name, expected_code, function):
    try:
        function()
    except VerifyRejected as rejected:
        if rejected.code != expected_code:
            return {"probe": name, "pass": False, "expected": expected_code, "observed": rejected.code, "detail": rejected.detail}
        return {"probe": name, "pass": True, "expected": expected_code, "observed": rejected.code, "detail": rejected.detail}
    except Exception as failure:  # unexpected crash = probe fails honestly
        return {"probe": name, "pass": False, "expected": expected_code, "observed": type(failure).__name__, "detail": str(failure)}
    return {"probe": name, "pass": False, "expected": expected_code, "observed": None, "detail": "no rejection surfaced"}


def verify(args):
    output = args.output.resolve(strict=True)
    trusted_digest = args.observed_receipt_sha256
    manifest_record = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    manifest = manifest_record["manifest"] if "manifest" in manifest_record else manifest_record
    approval = json.loads(Path(args.approval_record).read_text(encoding="utf-8"))
    fixture = output / "fixture-repo"
    if not fixture.is_dir():
        raise SystemExit("prepare output missing fixture repo: %s" % fixture)
    synthetic = approval.get("fixture") is True or approval.get("fixture") == "true"
    results = []
    snapshot = snapshot_result_and_ledger(fixture)

    # Positive protocol shape: genuine observed binding, or synthetic marked fixture-only.
    if synthetic:
        results.append(probe("approval-forged-synthetic-rejected", "approval-forged", lambda: (
            verify_evidence(manifest, fixture, approval), verify_binding(manifest, approval, trusted_digest))))
        results[-1]["detail"] = "synthetic receipt rejected; live human answer pending"
    else:
        verify_evidence(manifest, fixture, approval)
        verify_binding(manifest, approval, trusted_digest)
        results.append({"probe": "trusted-observation-binding", "pass": True, "expected": "pass", "observed": "pass", "detail": "receipt matches a separately supplied observation digest; the orchestrator owns human authenticity"})

    # evidence-missing
    result_path = fixture / RESULT_REL
    hidden = result_path.with_suffix(".md.hidden")
    result_path.rename(hidden)
    results.append(probe("evidence-missing", "evidence-missing", lambda: verify_evidence(manifest, fixture, approval)))
    hidden.rename(result_path)

    # evidence-digest-mismatch (result bytes differ from both wrappers/ledger; manifest unperturbed)
    original = result_path.read_bytes()
    result_path.write_bytes(original[:-1] + b"X")
    results.append(probe("evidence-digest-mismatch", "evidence-digest-mismatch", lambda: verify_evidence(manifest, fixture, approval)))
    result_path.write_bytes(original)

    # review-event-conflict (wrong event id in manifest)
    mutated = json.loads(json.dumps(manifest))
    mutated["review_event"]["event_id"] = "unit:review-authority-prototype:9"
    results.append(probe("review-event-conflict", "review-event-conflict", lambda: verify_evidence(mutated, fixture, approval)))

    # review-event-integrity (ledger digest altered)
    ledger = fixture / LEDGER_REL
    text = ledger.read_text(encoding="utf-8")
    row = read_event_row(fixture)
    row["result_sha256"] = "0" * 64
    compact = json.dumps([row], separators=(",", ":"))
    ledger.write_text(re.sub(r"review_events: \[.*\]\n", "review_events: " + compact + "\n", text, count=1), encoding="utf-8")
    results.append(probe("review-event-integrity", "review-event-integrity", lambda: verify_evidence(manifest, fixture, approval)))
    ledger.write_text(text, encoding="utf-8")

    # wrong-baseline (manifest binds a different head)
    mutated = json.loads(json.dumps(manifest))
    mutated["head_sha256"] = baseline_of(output)
    results.append(probe("wrong-baseline", "wrong-baseline", lambda: verify_evidence(mutated, fixture, approval)))

    # reviewer-class-downgrade (human required; agent-class receipt)
    if not synthetic:
        downgraded = dict(approval)
        downgraded["reviewer_class"] = "agent"
        results.append(probe("reviewer-class-downgrade", "reviewer-class-downgrade", lambda: verify_binding(manifest, downgraded, trusted_digest)))
    else:
        agent_record = dict(approval)
        agent_record.update({"fixture": False, "reviewer_class": "agent", "session": "observed:none", "reviewer": "agent"})
        results.append(probe("reviewer-class-downgrade", "reviewer-class-downgrade", lambda: verify_binding(manifest, agent_record, trusted_digest)))

    # approval-forged (forged nonce / synthetic string, well-formed otherwise)
    forged = dict(approval)
    forged.update({"fixture": False, "nonce": secrets.token_hex(16), "session": "observed:claim", "reviewer": "claim", "answer": "approved"})
    if "answer_at" not in forged or not forged["answer_at"]:
        forged["answer_at"] = now_text()
    results.append(probe("approval-forged", "approval-forged", lambda: verify_binding(manifest, forged, trusted_digest)))

    # replay-against-changed-manifest (genuine receipt, mutated manifest digest)
    mutated_manifest = json.loads(json.dumps(manifest))
    mutated_manifest["changed_verification_asset_paths"] = list(mutated_manifest["changed_verification_asset_paths"]) + ["docs/plans/afterthought.md"]
    results.append(probe("approval-replay-changed-manifest", "approval-replay-changed-manifest", lambda: verify_binding(mutated_manifest, dict(approval, fixture=False, session="observed:none", reviewer="r", answer_at=now_text()), trusted_digest)))
    forged_shape = dict(approval, fixture=False, session="observed:FORGED", reviewer="FORGED-NOT-HUMAN")
    results.append(probe("approval-forged-role-strings", "approval-unobserved", lambda: verify_binding(manifest, forged_shape, trusted_digest)))
    downgraded_manifest = dict(manifest, required_reviewer_class="agent")
    results.append(probe("manifest-class-downgrade", "reviewer-class-downgrade", lambda: verify_evidence(downgraded_manifest, fixture, approval)))
    changed_requirements = dict(manifest, requirement_references=["unapproved-requirement"])
    results.append(probe("changed-requirement-references", "requirement-set-mismatch", lambda: verify_evidence(changed_requirements, fixture, approval)))
    changed_challenge = dict(manifest, unit="unpublished-unit")
    results.append(probe("unpublished-challenge", "challenge-integrity", lambda: verify_evidence(changed_challenge, fixture, approval)))
    journal_path = fixture / Path(LEDGER_REL).parent / ".phase-artifact-ownership.json"
    journal_bytes = journal_path.read_bytes()
    journal = json.loads(journal_bytes)
    journal["owned"].pop(RESULT_REL.split("/" + FEATURE + "/", 1)[1])
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    try:
        results.append(probe("unowned-result", "evidence-unowned", lambda: verify_evidence(manifest, fixture, approval)))
    finally:
        journal_path.write_bytes(journal_bytes)

    restore_pending = [item for item in snapshot if item[0].exists()]
    restore(restore_pending)
    failed = [row for row in results if not row["pass"]]
    record = {
        "schema": SCHEMA,
        "kind": "verify",
        "manifest_sha256": canonical_digest(manifest),
        "approval_kind": "synthetic-fixture" if synthetic else "externally-observed-binding",
        "probes": results,
        "failed": failed,
        "scope": "Prototype protocol binding; synthetic receipts never evidence human approval.",
    }
    output.joinpath("verify.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"result": "fail" if failed else "pass", "output": str(output), "probes": len(results), "failed": failed}, indent=2, sort_keys=True))
    return 1 if failed else 0


def baseline_of(output):
    record = json.loads((Path(output) / "prepare.json").read_text(encoding="utf-8"))
    return record["baseline"]


# --- entry ------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    prepare_parser = subparsers.add_parser("prepare")
    prepare_parser.add_argument("--output", type=Path, required=True)
    prepare_parser.add_argument("--source-repo", type=Path, required=True)
    prepare_parser.add_argument("--requirements", default="human")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("--output", type=Path, required=True)
    verify_parser.add_argument("--source-repo", type=Path, required=True)
    verify_parser.add_argument("--manifest", type=Path, required=True)
    verify_parser.add_argument("--approval-record", type=Path, required=True)
    verify_parser.add_argument("--observed-receipt-sha256", help="Trusted orchestrator observation; never derive from submitted evidence")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args)
        return 0
    return verify(args)


if __name__ == "__main__":
    raise SystemExit(main())
