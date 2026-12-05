#!/usr/bin/env python3
"""Allocate review events, bind their replay manifest, and dispatch the reviewer.

This is the single enforced writer for `review_events` rows in the phase ledger.
Every mutation goes through one whole-file atomic replace (`replace_ledger`) and
refreshes `updated:` plus one Log line in the same write. Reads of the ledger go
through `evidence_contract.ledger`, so the row parser and the row writer share
one shape.

Stdout is exactly one canonical review-event-operation/v1 line. Failures are
fail-closed: a blocked operation prints the line and returns 1, an argument
error returns 2, and no traceback ever reaches stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence_contract  # noqa: E402
import evidence_store  # noqa: E402
from evidence_contract import ContractBlocked, event_slug  # noqa: E402
from phase_artifact_core import AUTHORITY_PREFIX, ArtifactBlocked  # noqa: E402
from phase_artifact_core import compensate  # noqa: E402
from phase_artifact_core import guard  # noqa: E402
from phase_artifact_core import publish  # noqa: E402
from phase_artifact_core import read_journal  # noqa: E402

ENVELOPE_SCHEMA = "review-event-operation/v1"
TASK_SCHEMA = "review-task/v1"
RECEIPT_SCHEMA = "review-dispatch-receipt/v1"
APPROVAL_REQUEST_SCHEMA = "semantic-review-approval-request/v1"
ANSWER_RECEIPT_SCHEMA = "semantic-review-answer-receipt/v1"
APPROVAL_SCHEMA = "semantic-review-approval/v1"
REPLAY_RESULT_SCHEMA = "replay-result/v1"
REPLAY_STAGE_NAMES = ("setup", "execution", "predicate", "cleanup")
REPLAY_RESULT_FIELDS = frozenset((
    "schema", "event_id", "claim_id", "source_revision", "material_digests", "comparison_domain",
    "stages", "outcome", "reason", "run_state", "verifier", "observed_at",
))
APPROVAL_TTL_SECONDS = 3600
ANSWER_STATES = ("observed", "declined", "unavailable")

OID = re.compile(r"^[0-9a-f]{40}$")
SUBJECT = re.compile(r"^[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*$")
ROW_LINE = re.compile(r"^  - id: (\S+)\s*$")
FIELD_LINE = re.compile(r"^    ([a-z0-9_]+):\s*(.*?)\s*$")

KINDS = ("unit", "fix", "final", "standalone")
SOURCE_KINDS = frozenset(("unit", "final", "standalone"))

# Canonical row field order. Fields not listed here keep their parsed order.
ROW_ORDER = (
    "id", "kind", "subject", "ordinal", "state", "reviewed_head", "result_path", "result_sha256",
    "outcome", "finding_inventory", "source_review_event", "re_review_of", "source_adoption_path",
    "source_adoption_sha256", "requirements_source", "manifest_path", "manifest_sha256",
    "source_inventory_sha256", "dispatch_attempts", "dispatch_receipt_path", "dispatch_receipt_sha256",
    "approval_state", "approval_requests", "approval_request_path", "approval_request_sha256",
    "approval_receipt_path", "approval_receipt_sha256", "approval_path", "approval_sha256",
    "authority_path", "authority_sha256",
)

# Canonical field order of one `finding_dispositions` row.
DISPOSITION_ORDER = ("fingerprint", "severity", "status", "introduced_by", "resolved_by", "rationale")

# Canonical field order of the `review_counts` and `review_gate` blocks.
REVIEW_COUNT_ORDER = (
    "completeness", "counting_started_at", "unit_passes", "fix_rounds", "final_passes",
    "standalone_passes", "findings_fixed", "findings_deferred",
)
DERIVED_COUNT_KEYS = ("unit_passes", "fix_rounds", "final_passes", "standalone_passes", "findings_fixed", "findings_deferred")

# The exact binding keys every observer-authority record must carry.
AUTHORITY_SCHEMA = "observer-authority/v1"
AUTHORITY_BINDING_KEYS = (
    "event_id", "reviewed_head", "manifest_sha256", "source_inventory_sha256", "required_reviewer_class",
    "worker_handle", "native_session_ref", "dispatch_receipt_sha256", "returned_body_sha256", "stage_results_sha256",
    "approval_request_sha256", "approval_receipt_sha256", "approval_sha256",
)
LEGACY_ADOPTION_SCHEMA = "review-legacy-source-adoption/v1"
BODY_OUTCOMES = ("clean", "actionable", "blocked")
FINDING_SEVERITIES = ("P0", "P1", "P2", "P3")
FINDING_SOURCES = ("structured", "review-body", "outside-diff")


class Blocked(RuntimeError):
    """A fail-closed operation result carrying one named diagnostic."""

    def __init__(self, diagnostic, detail):
        super().__init__(diagnostic + ": " + detail)
        self.diagnostic = diagnostic
        self.detail = detail


class ArgumentBlocked(RuntimeError):
    """An argument error; the envelope reports state argument-error."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgumentBlocked("invalid arguments: " + message)

    def print_help(self, file=None):
        raise ArgumentBlocked("invalid arguments: help is not an operation envelope")

    def exit(self, status=0, message=None):
        raise ArgumentBlocked("invalid arguments: " + (message or "the parser refused these arguments"))


def reject(diagnostic, detail):
    raise Blocked(diagnostic, detail)


# Module seams --------------------------------------------------------------


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def replace_ledger(path, text):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(str(temporary), str(path))


APPROVAL_LOCK_TIMEOUT_SECONDS = 5.0
APPROVAL_LOCK_POLL_SECONDS = 0.01


def _lock_monotonic():
    return time.monotonic()


def _lock_sleep(seconds):
    time.sleep(seconds)


def _approval_lock_directory(repo):
    try:
        result = subprocess.run(
            ("git", "rev-parse", "--git-common-dir"),
            cwd=str(repo),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        reject("approval-lock-invalid", "git common directory: " + str(exc))
    if result.returncode != 0 or not result.stdout.strip():
        reject("approval-lock-invalid", "git common directory is unavailable")
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = repo / common
    try:
        common = common.resolve(strict=True)
        common_stat = common.stat()
    except OSError as exc:
        reject("approval-lock-invalid", "git common directory: " + str(exc))
    if (not stat.S_ISDIR(common_stat.st_mode)
            or common_stat.st_uid != os.geteuid()
            or common_stat.st_mode & 0o022):
        reject("approval-lock-invalid", str(common) + " is not a private repository-owned directory")

    parent = common / "compound-loop"
    try:
        os.mkdir(str(parent), 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        reject("approval-lock-invalid", str(parent) + ": " + str(exc))
    try:
        parent_stat = os.lstat(str(parent))
    except OSError as exc:
        reject("approval-lock-invalid", str(parent) + ": " + str(exc))
    if (not stat.S_ISDIR(parent_stat.st_mode)
            or parent_stat.st_uid != os.geteuid()
            or parent_stat.st_mode & 0o077):
        reject("approval-lock-invalid", str(parent) + " is not a private user-owned directory")
    return parent / ("review-event-locks-" + str(os.geteuid()))


@contextmanager
def _approval_transition_lock(repo, progress_path):
    progress_path = evidence_contract.repo_relative(progress_path).as_posix()
    identity = (str(repo.resolve(strict=True)) + "\0" + progress_path).encode("utf-8")
    lock_name = "compound-loop-review-event-" + sha256_bytes(identity) + ".lock"
    directory = _approval_lock_directory(repo)
    try:
        os.mkdir(str(directory), 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        reject("approval-lock-invalid", str(directory) + ": " + str(exc))
    try:
        directory_stat = os.lstat(str(directory))
    except OSError as exc:
        reject("approval-lock-invalid", str(directory) + ": " + str(exc))
    if (not stat.S_ISDIR(directory_stat.st_mode)
            or directory_stat.st_uid != os.geteuid()
            or directory_stat.st_mode & 0o077):
        reject("approval-lock-invalid", str(directory) + " is not a private user-owned directory")

    lock_path = directory / lock_name
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        reject("approval-lock-invalid", "O_NOFOLLOW is unavailable")
    flags = os.O_CREAT | os.O_RDWR | nofollow | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(str(lock_path), flags, 0o600)
    except OSError as exc:
        reject("approval-lock-invalid", str(lock_path) + ": " + str(exc))
    locked = False
    try:
        lock_stat = os.fstat(descriptor)
        if (not stat.S_ISREG(lock_stat.st_mode)
                or lock_stat.st_uid != os.geteuid()
                or lock_stat.st_mode & 0o077):
            reject("approval-lock-invalid", str(lock_path) + " is not a private user-owned file")
        deadline = _lock_monotonic() + APPROVAL_LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    reject("approval-lock-unavailable", lock_name + ": " + str(exc))
                remaining = deadline - _lock_monotonic()
                if remaining <= 0:
                    reject("approval-lock-timeout", lock_name)
                _lock_sleep(min(APPROVAL_LOCK_POLL_SECONDS, remaining))
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            locked = False
    finally:
        if locked:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


# Ledger row text surgery ---------------------------------------------------


def _events_span(text):
    if not text.startswith("---\n"):
        reject("progress-invalid", "review_events section missing")
    closing = text.find("\n---\n", 4)
    if closing == -1:
        reject("progress-invalid", "review_events section missing")
    match = re.search(r"(?m)^review_events:", text[:closing])
    if match is None:
        reject("progress-invalid", "review_events section missing")
    newline = text.find("\n", match.end())
    if newline == -1 or newline > closing:
        reject("progress-invalid", "review_events section unterminated")
    body_start = newline + 1
    end = closing
    cursor = body_start
    for line in text[body_start:closing].splitlines(keepends=True):
        if line.strip() and not line.startswith(" "):
            end = cursor
            break
        cursor += len(line)
    return match.start(), body_start, end


def _split_rows(body):
    rows = []
    current = None
    for line in body.splitlines(keepends=True):
        if ROW_LINE.match(line):
            if current is not None:
                rows.append(current)
            current = line
        elif current is not None:
            current += line
        elif line.strip():
            reject("progress-invalid", "unexpected content in review_events")
    if current is not None:
        rows.append(current)
    return rows


def _row_id(row_text):
    match = ROW_LINE.match(row_text.split("\n", 1)[0])
    return match.group(1) if match else None


def _parse_row(row_text):
    row = {"id": _row_id(row_text)}
    for line in row_text.splitlines():
        match = FIELD_LINE.match(line)
        if match:
            row[match.group(1)] = None if match.group(2) == "null" else match.group(2)
    return row


def _render_value(value):
    if value is None:
        return "null"
    if isinstance(value, (list, tuple, dict)):
        return canonical_json(value).rstrip("\n")
    return str(value)


def _field_json(row, key, default):
    """Parse one JSON-valued row field, tolerating an absent or null value."""
    value = row.get(key)
    if value is None or value == "null":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        reject("progress-invalid", key + " is not JSON")


def _render_row(row):
    ordered = [key for key in ROW_ORDER if key in row]
    ordered += sorted(key for key in row if key not in ROW_ORDER)
    lines = ["  - id: " + str(row["id"]) + "\n"]
    for key in ordered:
        if key == "id":
            continue
        lines.append("    " + key + ": " + _render_value(row[key]) + "\n")
    return "".join(lines)


def _rewrite_rows(text, transform):
    start, body_start, end = _events_span(text)
    body = "".join(transform(_split_rows(text[body_start:end])))
    header = "review_events:" + (" []" if not body else "")
    return text[:start] + header + "\n" + body + text[end:]


def _update_row(text, event_id, updates):
    seen = []

    def transform(rows):
        for row in rows:
            if _row_id(row) != event_id:
                seen.append(None)
                yield row
                continue
            parsed = _parse_row(row)
            parsed.update(updates)
            seen.append(event_id)
            yield _render_row(parsed)

    rewritten = _rewrite_rows(text, transform)
    if event_id not in seen:
        reject("progress-invalid", "review event row " + event_id + " is absent from the ledger text")
    return rewritten


def _append_row(text, row):
    def transform(rows):
        return rows + [_render_row(row)]

    return _rewrite_rows(text, transform)


def _refresh(text, operation, event_id, detail, timestamp):
    text = re.sub(r"(?m)^updated: .*$", "updated: " + timestamp, text, count=1)
    log_line = "- " + timestamp + " review-event: " + operation + " " + event_id
    if detail:
        log_line += " " + detail
    return text.rstrip("\n") + "\n" + log_line + "\n"


def _write_ledger(repo, progress_path, transform, operation, event_id, detail, timestamp):
    path = repo / progress_path
    text = path.read_text(encoding="utf-8")
    text = transform(text)
    text = _refresh(text, operation, event_id, detail, timestamp)
    replace_ledger(path, text)


# Ledger reads --------------------------------------------------------------


def _load(repo, progress_path):
    try:
        return evidence_contract.ledger(repo, progress_path)
    except ContractBlocked as exc:
        reject(str(exc).partition(": ")[0], str(exc).partition(": ")[2])


def _event(events, event_id):
    matches = [event for event in events if event.get("id") == event_id]
    if not matches:
        reject("event-unknown", event_id)
    if len(matches) != 1:
        reject("review-event-conflict", event_id)
    return matches[0]


def _fresh_row(event_id, kind, subject, ordinal, head, result_path, re_review_of, source_review_event, requirements_source):
    return {
        "id": event_id,
        "kind": kind,
        "subject": subject,
        "ordinal": ordinal,
        "state": "started",
        "reviewed_head": head,
        "result_path": result_path,
        "result_sha256": None,
        "outcome": None,
        "finding_inventory": [],
        "source_review_event": source_review_event,
        "re_review_of": re_review_of,
        "source_adoption_path": None,
        "source_adoption_sha256": None,
        "requirements_source": requirements_source,
        "manifest_path": None,
        "manifest_sha256": None,
        "source_inventory_sha256": None,
        "dispatch_attempts": 0,
        "dispatch_receipt_path": None,
        "dispatch_receipt_sha256": None,
        "approval_state": None,
        "approval_requests": 0,
        "approval_request_path": None,
        "approval_request_sha256": None,
        "approval_receipt_path": None,
        "approval_receipt_sha256": None,
        "approval_path": None,
        "approval_sha256": None,
        "authority_path": None,
        "authority_sha256": None,
    }


# Operations ----------------------------------------------------------------


def git_head(repo):
    result = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    value = result.stdout.strip()
    if result.returncode or not OID.fullmatch(value):
        reject("progress-invalid", "current HEAD is unavailable")
    return value


def _ordinal_of(event):
    value = event.get("ordinal")
    try:
        ordinal = int(value)
    except (TypeError, ValueError):
        reject("progress-invalid", "review event ordinal is not an integer")
    if ordinal < 1:
        reject("progress-invalid", "review event ordinal is not positive")
    return ordinal


def allocate(repo, progress_path, kind, subject, head, re_review_of, source_review_event):
    if kind not in KINDS:
        raise ArgumentBlocked("unknown review event kind " + str(kind))
    if not SUBJECT.fullmatch(subject or ""):
        raise ArgumentBlocked("invalid review event subject " + str(subject))
    if not OID.fullmatch(head or ""):
        raise ArgumentBlocked("reviewed head must be a full 40-hex object ID")
    current = git_head(repo)
    if head != current:
        reject("stale-head", "reviewed head " + head + " is not current HEAD " + current)
    root, values, events = _load(repo, progress_path)
    unbound = [str(event.get("id")) for event in events if event.get("requirements_source") is None]
    if unbound:
        # A bound row would make the whole ledger unreadable to the unbound verify-re-review
        # commands, while this verifier refuses the unbound rows: their findings could never
        # become fixed. Finish an unbound run with its own commands.
        reject("progress-invalid", "ledger holds unbound event rows " + ",".join(unbound) + "; a bound row cannot join them")
    siblings = [event for event in events if event.get("kind") == kind and event.get("subject") == subject]
    ordinals = sorted(_ordinal_of(event) for event in siblings)
    if ordinals != list(range(1, len(ordinals) + 1)):
        reject("ordinal-gap", kind + ":" + subject)
    started = [event for event in siblings if event.get("state") == "started"]
    if started:
        if len(started) != 1:
            reject("review-event-conflict", kind + ":" + subject)
        event = started[0]
        if (event.get("reviewed_head") != head or event.get("re_review_of") != re_review_of
                or event.get("source_review_event") != source_review_event):
            reject("review-event-conflict", event["id"])
        return {
            "event_id": event["id"],
            "ordinal": _ordinal_of(event),
            "reviewed_head": head,
            "result_path": event["result_path"],
        }, True
    ordinal = len(siblings) + 1
    if re_review_of is not None:
        if kind not in SOURCE_KINDS:
            reject("re-review-source-mismatch", "only source review kinds may re-review")
        source = _event(events, re_review_of)
        if (source.get("state") != "complete" or source.get("kind") != kind
                or source.get("subject") != subject or _ordinal_of(source) != ordinal - 1):
            reject("re-review-source-mismatch", re_review_of)
    if kind == "fix":
        source = _event(events, source_review_event) if isinstance(source_review_event, str) else None
        if source is None or source.get("state") != "complete":
            reject("fix-source-mismatch", str(source_review_event))
    elif source_review_event is not None:
        reject("fix-source-mismatch", "a non-fix event carries a fix source")
    event_id = kind + ":" + subject + ":" + str(ordinal)
    result_path = root + "/reviews/events/" + kind + "-" + subject + "-" + str(ordinal) + ".md"
    plan = values.get("plan")
    requirements_source = "caller-requirements" if plan in (None, "", "null") else "plan"
    row = _fresh_row(
        event_id, kind, subject, ordinal, head, result_path, re_review_of, source_review_event, requirements_source,
    )
    timestamp = now()
    _write_ledger(
        repo, progress_path, lambda text: _append_row(text, row), "allocate", event_id, kind + ":" + subject, timestamp,
    )
    return {"event_id": event_id, "ordinal": ordinal, "reviewed_head": head, "result_path": result_path}, False


def bind_requirements(repo, progress_path, event_id, requirement_values):
    if not requirement_values:
        raise ArgumentBlocked("bind-requirements needs at least one --requirement")
    root, values, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "started":
        reject("event-not-started", event_id)
    if values.get("plan") not in (None, "", "null") or event.get("requirements_source") != "caller-requirements":
        reject("source-contract-ambiguous", event_id + " is not an unplanned caller-requirements event")
    if any(event.get(field) is not None for field in ("manifest_path", "manifest_sha256", "source_inventory_sha256")):
        reject("caller-requirements-binding-late", event_id + " already binds a manifest")
    if str(event.get("dispatch_attempts") or "0") != "0" or event.get("dispatch_receipt_path") is not None:
        reject("caller-requirements-binding-late", event_id + " has already been dispatched")

    rows = []
    for value in requirement_values:
        if not isinstance(value, str):
            raise ArgumentBlocked("--requirement must be ID=<JSON object>")
        ident, separator, selector = value.partition("=")
        if not separator or not evidence_contract.CLAIM_ID.fullmatch(ident):
            raise ArgumentBlocked("--requirement has an invalid claim ID")
        try:
            selector_record = json.loads(selector)
        except json.JSONDecodeError:
            raise ArgumentBlocked("--requirement must include a JSON object")
        if not isinstance(selector_record, dict):
            raise ArgumentBlocked("--requirement must include a JSON object")
        selector_fields = {"source_ref", "layer", "owner", "required_reviewer_class"}
        missing_fields = sorted(selector_fields - set(selector_record))
        if missing_fields:
            raise ArgumentBlocked("--requirement is missing " + ", ".join(missing_fields))
        unknown_fields = sorted(set(selector_record) - selector_fields)
        if unknown_fields:
            raise ArgumentBlocked("--requirement has unknown fields " + ", ".join(unknown_fields))
        source_ref = selector_record["source_ref"]
        layer = selector_record["layer"]
        owner = selector_record["owner"]
        reviewer_class = selector_record["required_reviewer_class"]
        if not isinstance(source_ref, str) or not source_ref.startswith("reviewed-head:"):
            raise ArgumentBlocked("--requirement source_ref must use reviewed-head:<path>")
        if not isinstance(layer, str) or layer not in evidence_contract.LAYERS:
            raise ArgumentBlocked("--requirement layer must be unit, integration, or end-to-end")
        if (not isinstance(owner, str) or not owner.strip() or "\n" in owner or "\r" in owner):
            raise ArgumentBlocked("--requirement owner must be a non-empty single-line string")
        owner = owner.strip()
        if not isinstance(reviewer_class, str) or reviewer_class not in evidence_contract.CLASSES:
            raise ArgumentBlocked("--requirement required_reviewer_class must be independent-agent or human")
        source_path = source_ref[len("reviewed-head:"):]
        try:
            source_path = evidence_contract.repo_relative(source_path).as_posix()
        except ArtifactBlocked as exc:
            reject("material-path-invalid", str(exc))
        if not source_path:
            raise ArgumentBlocked("--requirement needs a reviewed-head source path")
        payload = evidence_contract.blob_bytes(repo, event["reviewed_head"], source_path)
        if payload is None:
            reject("source-contract-missing", source_path + " is absent at " + event["reviewed_head"])
        try:
            statement = payload.decode("utf-8")
        except UnicodeError:
            reject("caller-requirements-invalid", source_path + " is not strict UTF-8")
        if not statement.strip():
            reject("caller-requirements-invalid", source_path + " is empty")
        rows.append({
            "id": ident,
            "source_ref": "reviewed-head:" + source_path,
            "source_sha256": sha256_bytes(payload),
            "layer": layer,
            "owner": owner,
            "required_reviewer_class": reviewer_class,
        })
    identifiers = [row["id"] for row in rows]
    if len(set(identifiers)) != len(identifiers):
        reject("caller-requirements-invalid", "rows repeat an ID")
    rows.sort(key=lambda row: row["id"])

    record = {"schema": "caller-requirements/v1", "event_id": event_id, "requirements": rows}
    target_key = "evidence/caller-requirements/" + event_slug(event_id) + ".json"
    source_key = ".tmp/caller-requirements/" + event_slug(event_id) + ".json"
    payload = canonical_json(record).encode("utf-8")
    digest = sha256_bytes(payload)
    _recover_pending_publish(
        repo, progress_path, root, "caller-requirements-conflict",
        source_key=source_key, prefix=".tmp/caller-requirements/",
    )
    target = guard(repo, root + "/" + target_key, root)
    if target.exists() or target.is_symlink():
        if target.is_symlink() or not target.is_file():
            reject("caller-requirements-conflict", target_key + " is not a regular file")
        if target.read_bytes() != payload:
            reject("caller-requirements-conflict", target_key + " already holds different bytes")
        _, _, journal = read_journal(repo, root)
        if journal["owned"].get(target_key) != digest:
            reject("caller-requirements-not-owned", target_key)
        return {"requirements_path": target_key, "requirements_sha256": digest}, True
    published = _publish_record(
        repo, progress_path, root, record, source_key, target_key, "caller-requirements-conflict",
    )
    return {"requirements_path": target_key, "requirements_sha256": published}, False


def bind_manifest(repo, progress_path, event_id, manifest):
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "started":
        reject("event-not-started", event_id)
    candidate = manifest if manifest == root or manifest.startswith(root + "/") else root + "/" + manifest
    try:
        checked = evidence_contract.validate_contract(repo, progress_path, candidate)
    except ArtifactBlocked as exc:
        reject("manifest-invalid", str(exc))
    if checked["event_id"] != event_id:
        reject("manifest-binding-conflict", event_id + " cannot bind the manifest of " + str(checked["event_id"]))
    normalized = checked["manifest_path"]
    manifest_path = normalized[len(root) + 1:] if normalized.startswith(root + "/") else normalized
    manifest_sha256 = checked["manifest_sha256"]
    source_inventory_sha256 = checked["source_inventory_sha256"]
    bound = (event.get("manifest_path"), event.get("manifest_sha256"), event.get("source_inventory_sha256"))
    if bound != (None, None, None):
        if bound == (manifest_path, manifest_sha256, source_inventory_sha256):
            return {
                "manifest_path": manifest_path,
                "manifest_sha256": manifest_sha256,
                "source_inventory_sha256": source_inventory_sha256,
            }, True
        reject("manifest-binding-conflict", event_id)
    timestamp = now()
    _write_ledger(
        repo, progress_path,
        lambda text: _update_row(text, event_id, {
            "manifest_path": manifest_path,
            "manifest_sha256": manifest_sha256,
            "source_inventory_sha256": source_inventory_sha256,
        }),
        "bind-manifest", event_id, manifest_path, timestamp,
    )
    return {
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha256,
        "source_inventory_sha256": source_inventory_sha256,
    }, False


# Dispatch ------------------------------------------------------------------


def _receipt_key(slug, attempt):
    return "reviews/dispatch/" + slug + "-" + str(attempt) + ".json"


def _scratch_key(slug, attempt):
    return ".tmp/dispatch/" + slug + "-" + str(attempt) + ".json"


def _attempt_of(event):
    value = event.get("dispatch_attempts")
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        reject("progress-invalid", "dispatch_attempts is not an integer")


def _owned_receipt(repo, root, key):
    _, _, state = read_journal(repo, root)
    digest = state["owned"].get(key)
    path = guard(repo, root + "/" + key, root)
    if digest is None or path.is_symlink() or not path.is_file():
        return None
    payload = path.read_bytes()
    if sha256_bytes(payload) != digest:
        reject("dispatch-conflict", key + " differs from its owned digest")
    return payload, digest


def _receipt_record(payload, key):
    try:
        record = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        reject("dispatch-conflict", key + " is not JSON")
    if not isinstance(record, dict) or record.get("schema") != RECEIPT_SCHEMA:
        reject("dispatch-conflict", key + " has an unknown receipt schema")
    if record.get("attempt") != int(key.rsplit("-", 1)[1].split(".")[0]):
        reject("dispatch-conflict", key + " names a different attempt")
    return record


def _binding_matches(record, binding):
    return all(record.get(field) == binding[field] for field in (
        "event_id", "reviewed_head", "manifest_path", "manifest_sha256", "source_inventory_sha256", "task_sha256",
    ))


OBSERVER_METHODS = ("dispatch", "is_live", "owns", "activate_replay", "revoke")


def _check_observer(observer, *names):
    for name in names:
        if not callable(getattr(observer, name, None)):
            reject("observer-unavailable", "observer offers no " + name)


def _validate_observation(observation):
    if not isinstance(observation, dict):
        reject("dispatch-observation-invalid", "observation is not a mapping")
    handle = observation.get("worker_handle")
    session_ref = observation.get("native_session_ref")
    excluded = observation.get("excluded_producer_handles")
    if observation.get("fresh_context") is not True:
        reject("dispatch-observation-invalid", "the reviewer worker was not started in a fresh context")
    if not isinstance(handle, str) or not handle or not isinstance(session_ref, str) or not session_ref:
        reject("dispatch-observation-invalid", "worker handle and native session reference are required")
    if not isinstance(excluded, list) or any(not isinstance(item, str) for item in excluded):
        reject("dispatch-observation-invalid", "excluded_producer_handles must be a list of strings")
    if handle in excluded:
        reject("dispatch-observation-invalid", "the reviewer worker is an excluded producer")
    return handle, session_ref, excluded


async def _is_live(observer, handle):
    _check_observer(observer, "is_live")
    return bool(await observer.is_live(handle))


async def _owns(observer, handle, task_sha256):
    _check_observer(observer, "owns")
    return bool(await observer.owns(handle, task_sha256))


async def _revoke(observer, handle):
    _check_observer(observer, "revoke")
    await observer.revoke(handle)


async def _revoke_owned(observer, handle, task_sha256):
    """Revoke only a worker this observer owns for this exact task.

    A handle named solely by caller-controlled bytes is never revoked. Revoking
    an unowned handle would kill whichever event actually owns that live worker;
    an unowned receipt is retained as a failed attempt instead.
    """
    if not isinstance(handle, str) or not handle:
        return False
    if not await _owns(observer, handle, task_sha256):
        return False
    await _revoke(observer, handle)
    return True


async def _recover_scratch(repo, progress_path, root, observer, source_key, key):
    """Reconcile an interrupted attempt so a rerun is never permanently blocked.

    A leftover scratch at `.tmp/dispatch/<slug>-<n>.json` means the previous run
    stopped between the scratch write and publication. Either the publish
    transaction is still pending (compensate it, or finalize a publish that
    already moved the bytes) or it never started (drop the scratch). In both
    cases a worker this observer owns for the abandoned task is revoked before
    the slot is reused; a handle only named by untrusted bytes is not revoked.
    """
    scratch = guard(repo, root + "/" + source_key, root)
    _, _, state = read_journal(repo, root)
    pending = state["pending"]
    if pending is not None and pending["source"] == source_key and pending["target"] == key:
        target = guard(repo, root + "/" + key, root)
        source_exists = scratch.is_file() and not scratch.is_symlink()
        target_exists = target.is_file() and not target.is_symlink()
        try:
            if source_exists and not target_exists:
                compensate(repo, progress_path)
            elif target_exists and not source_exists:
                publish(repo, progress_path, root + "/" + source_key, root + "/" + key)
        except ArtifactBlocked as exc:
            reject("dispatch-conflict", key + ": " + str(exc))
    payload = None
    if scratch.exists() or scratch.is_symlink():
        if scratch.is_symlink() or not scratch.is_file():
            reject("dispatch-conflict", source_key + " is not a regular file")
        payload = scratch.read_bytes()
        scratch.unlink()
    if payload is None:
        return
    try:
        stale = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        stale = None
    handle = stale.get("worker_handle") if isinstance(stale, dict) else None
    task_sha256 = stale.get("task_sha256") if isinstance(stale, dict) else None
    if isinstance(task_sha256, str) and task_sha256:
        await _revoke_owned(observer, handle, task_sha256)


def review_task(event, repo, root):
    """The event-derived task a dispatched reviewer receives; its digest binds the receipt.

    manifest_path stays scope-relative (the ledger contract); a native worker may run
    outside the event repository, so the task also names both absolute locations.
    """
    repository = Path(repo).resolve()
    return {
        "schema": TASK_SCHEMA,
        "event_id": event["id"],
        "kind": event.get("kind"),
        "subject": event.get("subject"),
        "reviewed_head": event["reviewed_head"],
        "repository": str(repository),
        "manifest_path": event["manifest_path"],
        "manifest_file": str(repository / root / event["manifest_path"]),
        "manifest_sha256": event["manifest_sha256"],
    }


async def dispatch(repo, progress_path, event_id, observer):
    if observer is None:
        reject("observer-unavailable", "dispatch requires a worker observer")
    _check_observer(observer, *OBSERVER_METHODS)
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "started":
        reject("event-not-started", event_id)
    if (event.get("manifest_path") is None or event.get("manifest_sha256") is None
            or event.get("source_inventory_sha256") is None):
        reject("event-unbound", event_id)
    slug = event_slug(event_id)
    manifest_path = event["manifest_path"]
    manifest_sha256 = event["manifest_sha256"]
    source_inventory_sha256 = event["source_inventory_sha256"]
    task_sha256 = sha256_bytes(canonical_json(review_task(event, repo, root)).encode("utf-8"))
    binding = {
        "event_id": event_id,
        "reviewed_head": event["reviewed_head"],
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha256,
        "source_inventory_sha256": source_inventory_sha256,
        "task_sha256": task_sha256,
    }
    attempt = _attempt_of(event)
    bound_path = event.get("dispatch_receipt_path")
    bound_sha = event.get("dispatch_receipt_sha256")
    if bound_path is None and bound_sha is None:
        pass
    elif bound_path is None or bound_sha is None:
        reject("dispatch-conflict", event_id + " binds a partial dispatch receipt")
    else:
        existing = _owned_receipt(repo, root, bound_path)
        if existing is None or existing[1] != bound_sha:
            reject("dispatch-conflict", bound_path)
        record = _receipt_record(existing[0], bound_path)
        if not _binding_matches(record, binding):
            reject("dispatch-conflict", bound_path + " no longer matches the event binding")
        handle = record.get("worker_handle")
        if (isinstance(handle, str) and handle
                and handle not in record.get("excluded_producer_handles", [])
                and await _owns(observer, handle, task_sha256)
                and await _is_live(observer, handle)):
            await observer.activate_replay(handle, record)
            return {
                "dispatch_path": root + "/" + bound_path,
                "dispatch_sha256": bound_sha,
                "attempt": attempt,
                "native_session_ref": record.get("native_session_ref"),
            }, True
        await _revoke_owned(observer, handle, task_sha256)

    attempt = attempt + 1
    key = _receipt_key(slug, attempt)
    await _recover_scratch(repo, progress_path, root, observer, _scratch_key(slug, attempt), key)
    interrupted = _owned_receipt(repo, root, key)
    if interrupted is None:
        stray = guard(repo, root + "/" + key, root)
        if stray.exists() or stray.is_symlink():
            reject("dispatch-conflict", key + " is not an owned dispatch receipt")
    else:
        payload, digest = interrupted
        record = _receipt_record(payload, key)
        handle = record.get("worker_handle")
        if (isinstance(handle, str) and handle
                and handle not in record.get("excluded_producer_handles", [])
                and await _owns(observer, handle, task_sha256)
                and await _is_live(observer, handle)
                and _binding_matches(record, binding)):
            timestamp = now()
            _write_ledger(
                repo, progress_path,
                lambda text: _update_row(text, event_id, {
                    "dispatch_attempts": attempt,
                    "dispatch_receipt_path": key,
                    "dispatch_receipt_sha256": digest,
                }),
                "dispatch", event_id, "attempt " + str(attempt) + " reused interrupted receipt", timestamp,
            )
            await observer.activate_replay(handle, record)
            return {
                "dispatch_path": root + "/" + key,
                "dispatch_sha256": digest,
                "attempt": attempt,
                "native_session_ref": record.get("native_session_ref"),
            }, False
        await _revoke_owned(observer, handle, task_sha256)
        timestamp = now()
        _write_ledger(
            repo, progress_path,
            lambda text: _update_row(text, event_id, {"dispatch_attempts": attempt}),
            "dispatch", event_id, "attempt " + str(attempt) + " revoked", timestamp,
        )
        attempt = attempt + 1
        key = _receipt_key(slug, attempt)
        await _recover_scratch(repo, progress_path, root, observer, _scratch_key(slug, attempt), key)
        if _owned_receipt(repo, root, key) is not None:
            reject("dispatch-conflict", key + " already exists")
        stray = guard(repo, root + "/" + key, root)
        if stray.exists() or stray.is_symlink():
            reject("dispatch-conflict", key + " already exists")

    observation = await observer.dispatch(binding)
    handle = observation.get("worker_handle") if isinstance(observation, dict) else None
    try:
        handle, session_ref, excluded = _validate_observation(observation)
    except Blocked:
        await _revoke_owned(observer, handle, task_sha256)
        raise
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "event_id": event_id,
        "attempt": attempt,
        "reviewed_head": event["reviewed_head"],
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha256,
        "source_inventory_sha256": source_inventory_sha256,
        "task_sha256": task_sha256,
        "worker_handle": handle,
        "native_session_ref": session_ref,
        "excluded_producer_handles": excluded,
    }
    payload = canonical_json(receipt).encode("utf-8")
    source_key = _scratch_key(slug, attempt)
    scratch = guard(repo, root + "/" + source_key, root)
    if scratch.is_symlink() or (scratch.exists() and scratch.read_bytes() != payload):
        reject("dispatch-conflict", "dispatch scratch holds different bytes")
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(payload)
    try:
        _, digest, _ = publish(repo, progress_path, root + "/" + source_key, root + "/" + key)
    except ArtifactBlocked as exc:
        reject("dispatch-conflict", key + ": " + str(exc))
    timestamp = now()
    _write_ledger(
        repo, progress_path,
        lambda text: _update_row(text, event_id, {
            "dispatch_attempts": attempt,
            "dispatch_receipt_path": key,
            "dispatch_receipt_sha256": digest,
        }),
        "dispatch", event_id, "attempt " + str(attempt), timestamp,
    )
    await observer.activate_replay(handle, receipt)
    return {
        "dispatch_path": root + "/" + key,
        "dispatch_sha256": digest,
        "attempt": attempt,
        "native_session_ref": session_ref,
    }, False


# Approval ------------------------------------------------------------------


def _stamp(value):
    if not isinstance(value, str):
        reject("progress-invalid", "a canonical timestamp is missing")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        reject("progress-invalid", "timestamp " + value + " is not canonical")


def _fmt_stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _requests_of(event):
    value = event.get("approval_requests")
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        reject("progress-invalid", "approval_requests is not an integer")


def _approval_context(repo, progress_path, event_id):
    """Load one started, bound event whose manifest requires a human reviewer.

    The row carries no reviewer class, so the class comes from the same contract
    validation that bind-manifest used. Every approval operation revalidates the
    bound manifest, so a request can never outlive its own evidence.
    """
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "started":
        reject("event-not-started", event_id)
    if (event.get("manifest_path") is None or event.get("manifest_sha256") is None
            or event.get("source_inventory_sha256") is None):
        reject("event-unbound", event_id)
    key = event["manifest_path"]
    candidate = key if key.startswith(root + "/") else root + "/" + key
    try:
        checked = evidence_contract.validate_contract(repo, progress_path, candidate)
    except ArtifactBlocked as exc:
        reject("manifest-invalid", str(exc))
    if checked["event_id"] != event_id:
        reject("manifest-binding-conflict", event_id + " cannot use the manifest of " + str(checked["event_id"]))
    if checked["required_reviewer_class"] != "human":
        reject("approval-not-required", event_id)
    return root, event, checked


def _owned_artifact(repo, root, key, digest, diagnostic):
    """Read one scope artifact that the journal owns with the recorded digest."""
    if not isinstance(key, str) or not key:
        reject(diagnostic, "no scope artifact is bound")
    if not isinstance(digest, str) or not digest:
        reject(diagnostic, key + " has no recorded digest")
    _, _, state = read_journal(repo, root)
    if state["owned"].get(key) != digest:
        reject(diagnostic, key + " is not owned with the recorded digest")
    path = guard(repo, root + "/" + key, root)
    if path.is_symlink() or not path.is_file():
        reject(diagnostic, key + " is not a regular owned file")
    payload = path.read_bytes()
    if sha256_bytes(payload) != digest:
        reject(diagnostic, key + " differs from its recorded digest")
    return payload


def _load_record(payload, key, schema, diagnostic):
    try:
        record = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        reject(diagnostic, key + " is not JSON")
    if not isinstance(record, dict) or record.get("schema") != schema:
        reject(diagnostic, key + " has an unknown schema")
    return record


def _owned_candidate(repo, root, key, diagnostic):
    _, _, state = read_journal(repo, root)
    digest = state["owned"].get(key)
    if digest is None:
        return None
    return _owned_artifact(repo, root, key, digest, diagnostic), digest


def _recover_pending_publish(repo, progress_path, root, diagnostic, source_key=None, prefix=".tmp/approvals/"):
    """Settle an interrupted publication of this operation family before anything else reads it.

    Only transactions whose scratch lives under `prefix` are touched, so a
    publication pending for another family is never disturbed. An unmoved scratch is
    compensated, and bytes that already reached the final are finalized, so the
    adoption rules that run next can adopt the settled artifact. A scratch that no
    live pending transaction claims is dropped when the caller names it, because
    the next write must never inherit the bytes of an abandoned attempt.
    """
    _, _, state = read_journal(repo, root)
    pending = state["pending"]
    if pending is not None and pending["source"].startswith(prefix):
        scratch = guard(repo, root + "/" + pending["source"], root)
        target = guard(repo, root + "/" + pending["target"], root)
        source_exists = scratch.is_file() and not scratch.is_symlink()
        target_exists = target.is_file() and not target.is_symlink()
        try:
            if source_exists and not target_exists:
                compensate(repo, progress_path)
            elif target_exists and not source_exists:
                publish(repo, progress_path, root + "/" + pending["source"], root + "/" + pending["target"],
                        privileged=pending["target"].startswith(AUTHORITY_PREFIX))
            else:
                reject(diagnostic, pending["target"] + ": inconsistent pending transaction")
        except ArtifactBlocked as exc:
            reject(diagnostic, pending["target"] + ": " + str(exc))
        return
    if source_key is not None and pending is None:
        scratch = guard(repo, root + "/" + source_key, root)
        if scratch.exists() or scratch.is_symlink():
            if scratch.is_symlink() or not scratch.is_file():
                reject(diagnostic, source_key + " is not a regular file")
            scratch.unlink()


def _publish_payload(repo, progress_path, root, payload, source_key, target_key, diagnostic):
    prefix = source_key.rsplit("/", 1)[0] + "/"
    _recover_pending_publish(repo, progress_path, root, diagnostic, source_key=source_key, prefix=prefix)
    scratch = guard(repo, root + "/" + source_key, root)
    if scratch.is_symlink() or (scratch.exists() and scratch.read_bytes() != payload):
        reject(diagnostic, source_key + " holds different bytes")
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(payload)
    try:
        _, digest, _ = publish(repo, progress_path, root + "/" + source_key, root + "/" + target_key,
                               privileged=target_key.startswith(AUTHORITY_PREFIX))
    except ArtifactBlocked as exc:
        reject(diagnostic, target_key + ": " + str(exc))
    return digest


def _publish_record(repo, progress_path, root, record, source_key, target_key, diagnostic):
    payload = canonical_json(record).encode("utf-8")
    return _publish_payload(repo, progress_path, root, payload, source_key, target_key, diagnostic)


def _request_fields(record, key, root, digest):
    """The result fields of an issue-approval, bound to the ledger's own digest.

    The digest is taken from the single write the record came from, so the result
    can never disagree with what the ledger recorded for the same bytes.
    """
    return {
        "gate_id": record["gate_id"],
        "issued_at": record["issued_at"],
        "expires_at": record["expires_at"],
        "nonce": record["nonce"],
        "request_sha256": digest,
        "request_path": root + "/" + key,
    }


def issue_approval(repo, progress_path, event_id, manifest):
    root, event, _checked = _approval_context(repo, progress_path, event_id)
    _recover_pending_publish(repo, progress_path, root, "approval-state-conflict")
    bound = event["manifest_path"]
    candidate = manifest if manifest == root or manifest.startswith(root + "/") else root + "/" + manifest
    normalized = candidate[len(root) + 1:] if candidate.startswith(root + "/") else candidate
    if normalized != bound:
        reject("manifest-binding-conflict", event_id + " binds " + bound + ", not " + str(manifest))
    state = event.get("approval_state")
    if state in ("reserved", "consumed"):
        reject("approval-state-conflict", event_id + " already has an " + state + " request")
    slug = event_slug(event_id)
    if state == "issued":
        key = event["approval_request_path"]
        payload = _owned_artifact(repo, root, key, event.get("approval_request_sha256"), "approval-state-conflict")
        record = _load_record(payload, key, APPROVAL_REQUEST_SCHEMA, "approval-state-conflict")
        if _stamp(now()) < _stamp(record["expires_at"]):
            return _request_fields(record, key, root, event["approval_request_sha256"]), True
        detail = "expired request " + str(key) + " superseded"
    else:
        detail = event_id
    request_number = _requests_of(event) + 1
    human_requirements = sorted(
        claim["id"] for claim in _checked_claims(repo, progress_path, root, bound)
        if claim["required_reviewer_class"] == "human"
    )
    key = "reviews/approvals/requests/" + slug + "-" + str(request_number) + ".json"
    owned = _owned_candidate(repo, root, key, "approval-state-conflict")
    adopted = False
    if owned is not None:
        payload, digest = owned
        try:
            prior = json.loads(payload.decode("utf-8"))
            issued = _stamp(prior["issued_at"])
            expires = _stamp(prior["expires_at"])
        except (UnicodeError, ValueError, TypeError, KeyError, Blocked):
            prior = None
        if (isinstance(prior, dict)
                and payload == canonical_json(prior).encode("utf-8")
                and all(prior.get(field) == value for field, value in (
                    ("schema", APPROVAL_REQUEST_SCHEMA),
                    ("gate_id", "semantic-review-approval:" + event_id),
                    ("event_id", event_id),
                    ("reviewed_head", event["reviewed_head"]),
                    ("manifest_path", bound),
                    ("manifest_sha256", event["manifest_sha256"]),
                    ("source_inventory_sha256", event["source_inventory_sha256"]),
                    ("requirements", list(_checked["requirements"])),
                    ("human_requirements", human_requirements),
                ))
                and isinstance(prior.get("nonce"), str) and prior["nonce"]
                and expires - issued == timedelta(seconds=APPROVAL_TTL_SECONDS)
                and _stamp(now()) < expires):
            record = prior
            adopted = True
            detail = "adopted owned request " + key
        else:
            request_number += 1
            key = "reviews/approvals/requests/" + slug + "-" + str(request_number) + ".json"
            detail = "owned request superseded: " + key
    if not adopted:
        issued_at = now()
        record = {
            "schema": APPROVAL_REQUEST_SCHEMA,
            "gate_id": "semantic-review-approval:" + event_id,
            "event_id": event_id,
            "reviewed_head": event["reviewed_head"],
            "manifest_path": bound,
            "manifest_sha256": event["manifest_sha256"],
            "source_inventory_sha256": event["source_inventory_sha256"],
            "requirements": list(_checked["requirements"]),
            "human_requirements": human_requirements,
            "issued_at": issued_at,
            "expires_at": _fmt_stamp(_stamp(issued_at) + timedelta(seconds=APPROVAL_TTL_SECONDS)),
            "nonce": secrets.token_hex(16),
        }
        source_key = ".tmp/approvals/requests/" + slug + "-" + str(request_number) + ".json"
        digest = _publish_record(repo, progress_path, root, record, source_key, key, "approval-state-conflict")
    timestamp = now()
    _write_ledger(
        repo, progress_path,
        lambda text: _update_row(text, event_id, {
            "approval_state": "issued",
            "approval_requests": request_number,
            "approval_request_path": key,
            "approval_request_sha256": digest,
        }),
        "issue-approval", event_id, detail, timestamp,
    )
    return _request_fields(record, key, root, digest), False


def _checked_claims(repo, progress_path, root, manifest_key):
    """The manifest's claim inventory, read from the validated owned bytes."""
    _, _, state = read_journal(repo, root)
    payload = _owned_artifact(repo, root, manifest_key, state["owned"].get(manifest_key), "manifest-invalid")
    record = _load_record(payload, manifest_key, "replay-manifest/v1", "manifest-invalid")
    return record["claim_inventory"]["claims"]


async def present_approval(repo, progress_path, event_id, observer):
    _check_observer(observer, "present_user")
    root, event, _checked = _approval_context(repo, progress_path, event_id)
    if event.get("approval_state") != "issued":
        reject("approval-state-conflict", event_id)
    key = event["approval_request_path"]
    payload = _owned_artifact(repo, root, key, event.get("approval_request_sha256"), "approval-state-conflict")
    record = _load_record(payload, key, APPROVAL_REQUEST_SCHEMA, "approval-state-conflict")
    if _stamp(now()) >= _stamp(record["expires_at"]):
        reject("approval-expired", key)
    request_sha256 = event["approval_request_sha256"]
    observation = await observer.present_user(record)
    if not isinstance(observation, dict):
        reject("answer-unresolved", "the presentation returned no observation mapping")
    if observation.get("request_sha256") != request_sha256:
        reject("observation-mismatch", str(observation.get("request_sha256")))
    if observation.get("answer_state") is None:
        reject("answer-unresolved", "the observation carries no answer state")
    answer_state = observation["answer_state"]
    if answer_state not in ANSWER_STATES:
        reject("answer-unknown", str(answer_state))
    observation_ref = observation.get("observation_ref")
    if not isinstance(observation_ref, str) or not observation_ref:
        reject("answer-unresolved", "the observation carries no reference")
    timestamp = now()
    _write_ledger(
        repo, progress_path, lambda text: text, "present-approval", event_id,
        answer_state + " " + observation_ref, timestamp,
    )
    return {
        "request_sha256": request_sha256,
        "observation_ref": observation_ref,
        "answer_state": answer_state,
    }, False


async def reserve_answer(repo, progress_path, event_id, observer):
    _check_observer(observer, "observed_answer")
    with _approval_transition_lock(repo, progress_path):
        root, event, _checked = _approval_context(repo, progress_path, event_id)
        _recover_pending_publish(repo, progress_path, root, "approval-binding-mismatch")
        state = event.get("approval_state")
        if state == "reserved":
            reject("answer-already-reserved", str(event.get("approval_receipt_path")))
        if state == "consumed":
            reject("approval-already-consumed", str(event.get("approval_path")))
        if state == "cancelled":
            reject("approval-cancelled", str(event.get("approval_request_path")))
        if state != "issued":
            reject("approval-state-conflict", event_id)
        initial_key = event["approval_request_path"]
        request_sha256 = event["approval_request_sha256"]
        payload = _owned_artifact(
            repo, root, initial_key, request_sha256, "approval-state-conflict",
        )
        initial_record = _load_record(
            payload, initial_key, APPROVAL_REQUEST_SCHEMA, "approval-state-conflict",
        )
        if _stamp(now()) >= _stamp(initial_record["expires_at"]):
            reject("approval-expired", initial_key)

    observation = await observer.observed_answer(request_sha256)
    with _approval_transition_lock(repo, progress_path):
        root, event, _checked = _approval_context(repo, progress_path, event_id)
        _recover_pending_publish(repo, progress_path, root, "approval-binding-mismatch")
        state = event.get("approval_state")
        if state == "reserved":
            reject("answer-already-reserved", str(event.get("approval_receipt_path")))
        if state == "consumed":
            reject("approval-already-consumed", str(event.get("approval_path")))
        if state == "cancelled":
            reject("approval-cancelled", str(event.get("approval_request_path")))
        if state != "issued":
            reject("approval-state-conflict", event_id)
        key = event["approval_request_path"]
        if key != initial_key or event.get("approval_request_sha256") != request_sha256:
            reject("approval-binding-mismatch", event_id + " changed during answer observation")
        payload = _owned_artifact(
            repo, root, key, event.get("approval_request_sha256"), "approval-state-conflict",
        )
        record = _load_record(payload, key, APPROVAL_REQUEST_SCHEMA, "approval-state-conflict")
        if _stamp(now()) >= _stamp(record["expires_at"]):
            reject("approval-expired", key)
        slug = event_slug(event_id)
        number = _requests_of(event)
        receipt_key = "reviews/approvals/receipts/" + slug + "-" + str(number) + ".json"
        owned = _owned_candidate(repo, root, receipt_key, "approval-binding-mismatch")
        if owned is not None:
            payload, digest = owned
            receipt = _load_record(payload, receipt_key, ANSWER_RECEIPT_SCHEMA, "approval-binding-mismatch")
            if payload != canonical_json(receipt).encode("utf-8"):
                reject("approval-binding-mismatch", receipt_key + " is not canonical JSON")
        if (owned is not None and
                (not isinstance(observation, dict)
                 or observation.get("request_sha256") != request_sha256
                 or observation.get("answer_state") != "observed"
                 or observation.get("answer") != "approve"
                 or observation.get("observation_ref") != receipt.get("observation_ref")
                 or observation.get("session_ref") != receipt.get("session_ref")
                 or observation.get("observed_at") != receipt.get("observed_at"))):
            reject("approval-binding-mismatch", receipt_key + " no longer binds the live answer")
        if not isinstance(observation, dict):
            reject("observation-missing", request_sha256)
        if observation.get("request_sha256") != request_sha256:
            reject("observation-mismatch", str(observation.get("request_sha256")))
        answer_state = observation.get("answer_state")
        if answer_state == "declined" or observation.get("answer") == "reject":
            reject("approval-declined", request_sha256)
        if answer_state == "unavailable":
            reject("observation-missing", request_sha256)
        if answer_state not in ANSWER_STATES:
            reject("answer-unknown", str(answer_state))
        answer = observation.get("answer")
        if answer not in ("approve", "reject"):
            reject("answer-unknown", str(answer))
        observed_at = observation.get("observed_at")
        try:
            _stamp(observed_at)
        except Blocked:
            reject("observation-mismatch", "the observation carries no canonical time")
        if _stamp(observed_at) < _stamp(record["issued_at"]):
            reject("observation-mismatch", "the observation predates the request")
        observation_ref = observation.get("observation_ref")
        session_ref = observation.get("session_ref")
        if not isinstance(observation_ref, str) or not observation_ref:
            reject("observation-mismatch", "the observation carries no reference")
        if not isinstance(session_ref, str) or not session_ref:
            reject("observation-mismatch", "the observation carries no session reference")
        if owned is not None:
            if any(receipt.get(field) != value for field, value in (
                ("event_id", event_id),
                ("request_sha256", request_sha256),
                ("nonce", record["nonce"]),
                ("answer", "approve"),
                ("observation_ref", observation_ref),
                ("session_ref", session_ref),
                ("observed_at", observed_at),
            )):
                reject("approval-binding-mismatch", receipt_key + " no longer binds the live answer")
            reserved_at = receipt.get("reserved_at")
            try:
                _stamp(reserved_at)
            except Blocked:
                reject("approval-binding-mismatch", receipt_key + " has no valid reservation time")
        else:
            reserved_at = now()
            receipt = {
                "schema": ANSWER_RECEIPT_SCHEMA,
                "event_id": event_id,
                "request_sha256": request_sha256,
                "nonce": record["nonce"],
                "answer": answer,
                "observation_ref": observation_ref,
                "session_ref": session_ref,
                "observed_at": observed_at,
                "reserved_at": reserved_at,
            }
            source_key = ".tmp/approvals/receipts/" + slug + "-" + str(number) + ".json"
            digest = _publish_record(
                repo, progress_path, root, receipt, source_key, receipt_key, "approval-binding-mismatch",
            )
        timestamp = now()
        _write_ledger(
            repo, progress_path,
            lambda text: _update_row(text, event_id, {
                "approval_state": "reserved",
                "approval_receipt_path": receipt_key,
                "approval_receipt_sha256": digest,
            }),
            "reserve-answer", event_id, receipt_key, timestamp,
        )
        reservation_request_sha256 = event["approval_request_sha256"]
    recorder = getattr(observer, "record_approval_reservation", None)
    if callable(recorder):
        await recorder(reservation_request_sha256, digest, receipt)
    return {
        "receipt_path": root + "/" + receipt_key,
        "receipt_sha256": digest,
        "reserved_at": reserved_at,
    }, False


def _finish_consuming_answer(repo, progress_path, event_id, initial_event, request, receipt, session_ref):
    with _approval_transition_lock(repo, progress_path):
        root, event, checked = _approval_context(repo, progress_path, event_id)
        state = event.get("approval_state")
        if state == "cancelled":
            reject("approval-cancelled", str(event.get("approval_request_path")))
        if state == "consumed":
            reject("approval-already-consumed", str(event.get("approval_path")))
        if state != "reserved":
            reject("approval-state-conflict", event_id)
        for field in (
            "approval_request_path", "approval_request_sha256",
            "approval_receipt_path", "approval_receipt_sha256",
        ):
            if event.get(field) != initial_event.get(field):
                reject("approval-binding-mismatch", event_id + " changed " + field)

        request_key = event["approval_request_path"]
        request_payload = _owned_artifact(
            repo, root, request_key, event.get("approval_request_sha256"), "approval-binding-mismatch",
        )
        current_request = _load_record(request_payload, request_key, APPROVAL_REQUEST_SCHEMA, "approval-binding-mismatch")
        if current_request != request or request.get("requirements") != list(checked["requirements"]):
            reject("approval-binding-mismatch", request_key + " changed during answer consumption")
        if _stamp(now()) >= _stamp(request["expires_at"]):
            reject("approval-expired", request_key)

        receipt_key = event["approval_receipt_path"]
        receipt_payload = _owned_artifact(
            repo, root, receipt_key, event.get("approval_receipt_sha256"), "approval-binding-mismatch",
        )
        current_receipt = _load_record(receipt_payload, receipt_key, ANSWER_RECEIPT_SCHEMA, "approval-binding-mismatch")
        if current_receipt != receipt:
            reject("approval-binding-mismatch", receipt_key + " changed during answer consumption")

        slug = event_slug(event_id)
        approval_key = "reviews/approvals/" + slug + ".json"
        owned = _owned_candidate(repo, root, approval_key, "approval-binding-mismatch")
        if owned is not None:
            payload, digest = owned
            approval = _load_record(payload, approval_key, APPROVAL_SCHEMA, "approval-binding-mismatch")
            if payload != canonical_json(approval).encode("utf-8"):
                reject("approval-binding-mismatch", approval_key + " is not canonical JSON")
            if any(approval.get(field) != value for field, value in (
                ("event_id", event_id),
                ("gate_id", request["gate_id"]),
                ("request_sha256", event["approval_request_sha256"]),
                ("receipt_sha256", event["approval_receipt_sha256"]),
                ("manifest_sha256", event["manifest_sha256"]),
                ("source_inventory_sha256", event["source_inventory_sha256"]),
                ("requirements", list(request["requirements"])),
                ("human_requirements", list(request["human_requirements"])),
                ("answer", "approve"),
                ("observation_ref", receipt["observation_ref"]),
                ("session_ref", session_ref),
            )):
                reject("approval-binding-mismatch", approval_key + " no longer binds the reserved answer")
            consumed_at = approval.get("consumed_at")
            try:
                _stamp(consumed_at)
            except Blocked:
                reject("approval-binding-mismatch", approval_key + " has no valid consumption time")
        else:
            consumed_at = now()
            approval = {
                "schema": APPROVAL_SCHEMA,
                "event_id": event_id,
                "gate_id": request["gate_id"],
                "request_sha256": event["approval_request_sha256"],
                "receipt_sha256": event["approval_receipt_sha256"],
                "manifest_sha256": event["manifest_sha256"],
                "source_inventory_sha256": event["source_inventory_sha256"],
                "requirements": list(request["requirements"]),
                "human_requirements": list(request["human_requirements"]),
                "answer": "approve",
                "observation_ref": receipt["observation_ref"],
                "session_ref": session_ref,
                "consumed_at": consumed_at,
            }
            source_key = ".tmp/approvals/" + slug + ".json"
            digest = _publish_record(
                repo, progress_path, root, approval, source_key, approval_key, "approval-binding-mismatch",
            )
        timestamp = now()
        _write_ledger(
            repo, progress_path,
            lambda text: _update_row(text, event_id, {
                "approval_state": "consumed",
                "approval_path": approval_key,
                "approval_sha256": digest,
            }),
            "consume-answer", event_id, approval_key, timestamp,
        )
        return {
            "approval_path": root + "/" + approval_key,
            "approval_sha256": digest,
            "consumed_at": consumed_at,
        }, approval


async def consume_answer(repo, progress_path, event_id, observer):
    _check_observer(observer, "current_session", "observed_answer")
    root, event, checked = _approval_context(repo, progress_path, event_id)
    _recover_pending_publish(repo, progress_path, root, "approval-binding-mismatch")
    state = event.get("approval_state")
    if state == "consumed":
        reject("approval-already-consumed", str(event.get("approval_path")))
    if state == "cancelled":
        reject("approval-cancelled", str(event.get("approval_request_path")))
    if state != "reserved":
        reject("approval-state-conflict", event_id)
    request_key = event["approval_request_path"]
    request_payload = _owned_artifact(
        repo, root, request_key, event.get("approval_request_sha256"), "approval-binding-mismatch",
    )
    request = _load_record(request_payload, request_key, APPROVAL_REQUEST_SCHEMA, "approval-binding-mismatch")
    receipt_key = event["approval_receipt_path"]
    receipt_payload = _owned_artifact(
        repo, root, receipt_key, event.get("approval_receipt_sha256"), "approval-binding-mismatch",
    )
    receipt = _load_record(receipt_payload, receipt_key, ANSWER_RECEIPT_SCHEMA, "approval-binding-mismatch")
    if (receipt.get("event_id") != event_id or receipt.get("request_sha256") != event.get("approval_request_sha256")
            or receipt.get("nonce") != request.get("nonce")):
        reject("approval-binding-mismatch", receipt_key + " does not bind the issued request")
    for field, expected in (
        ("reviewed_head", event["reviewed_head"]),
        ("manifest_path", event["manifest_path"]),
        ("manifest_sha256", event["manifest_sha256"]),
        ("source_inventory_sha256", event["source_inventory_sha256"]),
        ("event_id", event_id),
    ):
        if request.get(field) != expected:
            reject("approval-binding-mismatch", request_key + " no longer binds " + field)
    if request.get("requirements") != list(checked["requirements"]):
        reject("approval-binding-mismatch", request_key + " no longer binds requirements")
    if _stamp(now()) >= _stamp(request["expires_at"]):
        reject("approval-expired", request_key)
    session_ref = receipt.get("session_ref")
    if await observer.current_session() != session_ref:
        reject("session-mismatch", str(session_ref))
    observation = await observer.observed_answer(event["approval_request_sha256"])
    if (not isinstance(observation, dict) or observation.get("observation_ref") != receipt.get("observation_ref")
            or observation.get("answer") != "approve" or observation.get("answer_state") != "observed"):
        reject("observation-mismatch", str(event.get("approval_request_sha256")))
    result, approval = _finish_consuming_answer(
        repo, progress_path, event_id, event, request, receipt, session_ref,
    )
    recorder = getattr(observer, "record_approval_consumption", None)
    if callable(recorder):
        await recorder(event["approval_request_sha256"], result["approval_sha256"], approval)
    return result, False


def cancel_approval(repo, progress_path, event_id, reason):
    if not isinstance(reason, str) or not reason.strip():
        raise ArgumentBlocked("cancel-approval requires a nonempty reason")
    with _approval_transition_lock(repo, progress_path):
        root, event, _checked = _approval_context(repo, progress_path, event_id)
        state = event.get("approval_state")
        if state == "consumed":
            reject("approval-already-consumed", str(event.get("approval_path")))
        approval_key = "reviews/approvals/" + event_slug(event_id) + ".json"
        if _owned_candidate(repo, root, approval_key, "approval-binding-mismatch") is not None:
            reject("approval-already-consumed", approval_key)
        if state == "cancelled":
            return {
                "cancelled_request_sha256": event.get("approval_request_sha256"),
                "reason": reason,
            }, True
        if state not in ("issued", "reserved"):
            reject("approval-state-conflict", event_id)
        timestamp = now()
        _write_ledger(
            repo, progress_path,
            lambda text: _update_row(text, event_id, {"approval_state": "cancelled"}),
            "cancel-approval", event_id, reason, timestamp,
        )
        return {
            "cancelled_request_sha256": event.get("approval_request_sha256"),
            "reason": reason,
        }, False


# Completion, dispositions, and gates (U2.3) ---------------------------------


def _block_span(text, key):
    """The [start, end) span of one top-level frontmatter block, header included."""
    if not text.startswith("---\n"):
        reject("progress-invalid", key + " section missing")
    closing = text.find("\n---\n", 4)
    if closing == -1:
        reject("progress-invalid", key + " section missing")
    match = re.search(r"(?m)^" + re.escape(key) + r":[^\n]*\n", text[:closing + 1])
    if match is None:
        reject("progress-invalid", key + " section missing")
    end = match.end()
    for line in text[match.end():closing + 1].splitlines(keepends=True):
        if line.strip() and not line.startswith(" "):
            break
        end += len(line)
    return match.start(), match.end(), end


def _scalar(raw):
    """Read one block value: canonical JSON when it parses, else the raw token."""
    if raw == "null":
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _dispositions_of(text):
    _, body_start, end = _block_span(text, "finding_dispositions")
    rows = []
    for line in text[body_start:end].splitlines():
        if not line.strip():
            continue
        match = re.match(r"^  - ([a-z_]+):\s*(.*?)\s*$", line) or re.match(r"^    ([a-z_]+):\s*(.*?)\s*$", line)
        if match is None:
            reject("progress-invalid", "unexpected content in finding_dispositions")
        if line.startswith("  - "):
            rows.append({})
        if not rows:
            reject("progress-invalid", "finding_dispositions row without a leading item")
        rows[-1][match.group(1)] = _scalar(match.group(2))
    by_fingerprint = {}
    for row in rows:
        if set(row) != set(DISPOSITION_ORDER) or row["fingerprint"] in by_fingerprint:
            reject("progress-invalid", "finding_dispositions row is malformed or duplicated")
        by_fingerprint[row["fingerprint"]] = row
    return by_fingerprint


def _render_dispositions(by_fingerprint):
    if not by_fingerprint:
        return "finding_dispositions: []\n"
    lines = ["finding_dispositions:\n"]
    for fingerprint in sorted(by_fingerprint):
        row = by_fingerprint[fingerprint]
        for index, key in enumerate(DISPOSITION_ORDER):
            lines.append(("  - " if index == 0 else "    ") + key + ": " + json.dumps(row[key], ensure_ascii=True) + "\n")
    return "".join(lines)


def _rows_of(text):
    _, body_start, end = _events_span(text)
    return [_parse_row(row) for row in _split_rows(text[body_start:end])]


def _derived_counts(rows, dispositions):
    complete = [row for row in rows if row.get("state") == "complete"]
    return {
        "unit_passes": sum(row.get("kind") == "unit" for row in complete),
        "fix_rounds": sum(row.get("kind") == "fix" for row in complete),
        "final_passes": sum(row.get("kind") == "final" for row in complete),
        "standalone_passes": sum(row.get("kind") == "standalone" for row in complete),
        "findings_fixed": sum(row["status"] == "fixed" for row in dispositions.values()),
        "findings_deferred": sum(row["status"] == "deferred" for row in dispositions.values()),
    }


def _commit_text(text, updates=None, dispositions=None):
    """Apply one registry transition and re-derive review_counts in the same text."""
    for event_id, fields in (updates or {}).items():
        text = _update_row(text, event_id, fields)
    if dispositions is not None:
        start, _, end = _block_span(text, "finding_dispositions")
        text = text[:start] + _render_dispositions(dispositions) + text[end:]
    counts = _derived_counts(_rows_of(text), _dispositions_of(text))
    start, body_start, end = _block_span(text, "review_counts")
    kept = {}
    for line in text[body_start:end].splitlines():
        match = re.match(r"^  (completeness|counting_started_at):\s*(.*?)\s*$", line)
        if match:
            kept[match.group(1)] = match.group(2)
    if set(kept) != {"completeness", "counting_started_at"}:
        reject("progress-invalid", "review_counts lacks completeness or counting_started_at")
    block = "review_counts:\n" + "".join(
        "  " + key + ": " + (kept[key] if key in kept else str(counts[key])) + "\n" for key in REVIEW_COUNT_ORDER
    )
    return text[:start] + block + text[end:]


def _ledger_text(repo, progress_path):
    return (repo / progress_path).read_text(encoding="utf-8")


def _scope_key(root, relative):
    if not isinstance(relative, str) or not relative:
        reject("progress-invalid", "missing scope path")
    return relative[len(root) + 1:] if relative.startswith(root + "/") else relative


def _frontmatter_safe(value):
    """Ledger readers split the frontmatter on the first `---`, so stored text must not contain it."""
    return "---" not in value and "\n" not in value and "\r" not in value


def _check_inventory(inventory, diagnostic, label):
    if not isinstance(inventory, list):
        reject(diagnostic, label + " inventory is not a list")
    seen = set()
    for row in inventory:
        if not isinstance(row, dict) or set(row) != {"fingerprint", "severity", "source"}:
            reject(diagnostic, label + " inventory row has the wrong fields")
        if not isinstance(row["fingerprint"], str) or not row["fingerprint"]:
            reject(diagnostic, label + " inventory row has no fingerprint")
        if not _frontmatter_safe(row["fingerprint"]):
            reject(diagnostic, label + " fingerprint cannot be stored in the ledger frontmatter")
        if row["severity"] not in FINDING_SEVERITIES or row["source"] not in FINDING_SOURCES:
            reject(diagnostic, label + " inventory row has an unknown severity or source")
        if row["fingerprint"] in seen:
            reject(diagnostic, label + " inventory repeats " + row["fingerprint"])
        seen.add(row["fingerprint"])


def _body_manifest(body, diagnostic):
    first = body.split(b"\n", 1)[0]

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    try:
        manifest = json.loads(first.decode("utf-8"), object_pairs_hook=unique_object)
    except (UnicodeError, ValueError):
        reject(diagnostic, "reviewer body has no unambiguous review-body/v1 manifest line")
    if not isinstance(manifest, dict) or set(manifest) != {"schema", "outcome", "finding_inventory"} or manifest["schema"] != "review-body/v1":
        reject(diagnostic, "reviewer body manifest is not review-body/v1")
    if first != canonical_json(manifest).encode("utf-8")[:-1]:
        reject(diagnostic, "reviewer body manifest line is not canonical JSON")
    if manifest["outcome"] not in BODY_OUTCOMES:
        reject(diagnostic, "reviewer body outcome " + str(manifest["outcome"]) + " is unknown")
    _check_inventory(manifest["finding_inventory"], diagnostic, "reviewer body")
    return manifest


def _wrapper(event, body):
    manifest = _body_manifest(body, "review-body-invalid")
    metadata = {
        "body_length": len(body),
        "body_sha256": sha256_bytes(body),
        "event_id": event["id"],
        "finding_inventory": manifest["finding_inventory"],
        "outcome": manifest["outcome"],
        "re_review_of": event.get("re_review_of"),
        "reviewed_head": event["reviewed_head"],
        "schema": "review-result/v1",
    }
    return canonical_json(metadata).encode("utf-8") + body, metadata


def _parse_wrapper(event, payload, diagnostic):
    event_id = str(event["id"])
    if b"\n" not in payload:
        reject(diagnostic, "review result wrapper invalid: " + event_id)
    header, body = payload.split(b"\n", 1)
    try:
        metadata = json.loads(header.decode("utf-8"))
    except (UnicodeError, ValueError):
        reject(diagnostic, "review result wrapper invalid: " + event_id)
    required = {"schema", "event_id", "reviewed_head", "outcome", "finding_inventory", "re_review_of", "body_length", "body_sha256"}
    if not isinstance(metadata, dict) or set(metadata) != required or metadata["schema"] != "review-result/v1":
        reject(diagnostic, "review result wrapper invalid: " + event_id)
    if metadata["event_id"] != event_id or metadata["reviewed_head"] != event["reviewed_head"]:
        reject(diagnostic, "review result wrapper identity mismatch: " + event_id)
    if metadata["re_review_of"] != event.get("re_review_of"):
        reject(diagnostic, "review result wrapper re-review mismatch: " + event_id)
    if metadata["body_length"] != len(body) or metadata["body_sha256"] != sha256_bytes(body):
        reject(diagnostic, "review result wrapper body mismatch: " + event_id)
    manifest = _body_manifest(body, diagnostic)
    if metadata["outcome"] != manifest["outcome"] or metadata["finding_inventory"] != manifest["finding_inventory"]:
        reject(diagnostic, "review result wrapper manifest mismatch: " + event_id)
    return metadata, body


def _verify_result(repo, root, event):
    """Validate a complete event's immutable result; returns (metadata, body, payload)."""
    event_id = str(event["id"])
    try:
        path = guard(repo, event["result_path"], root)
    except ArtifactBlocked as exc:
        reject("review-event-integrity", "completed review result path invalid: " + str(exc))
    if path.is_symlink() or not path.is_file():
        reject("review-event-integrity", "completed review result missing: " + event_id)
    payload = path.read_bytes()
    if sha256_bytes(payload) != event.get("result_sha256"):
        reject("review-event-integrity", "completed review digest mismatch: " + event_id)
    metadata, body = _parse_wrapper(event, payload, "review-event-integrity")
    if metadata["outcome"] != event.get("outcome") or metadata["finding_inventory"] != _field_json(event, "finding_inventory", []):
        reject("review-event-integrity", "review result ledger mismatch: " + event_id)
    return metadata, body, payload


def _manifest_checked(repo, progress_path, root, event):
    key = event.get("manifest_path")
    if key is None or event.get("manifest_sha256") is None or event.get("source_inventory_sha256") is None:
        reject("event-unbound", str(event["id"]))
    try:
        checked = evidence_contract.validate_contract(repo, progress_path, key if key.startswith(root + "/") else root + "/" + key)
    except ArtifactBlocked as exc:
        reject("manifest-invalid", str(exc))
    if checked["event_id"] != event["id"] or checked["manifest_sha256"] != event["manifest_sha256"]:
        reject("manifest-binding-conflict", str(event["id"]) + " no longer matches its bound manifest")
    return checked


def _approval_binding(event):
    if event.get("approval_state") != "consumed":
        return {"approval_request_sha256": None, "approval_receipt_sha256": None, "approval_sha256": None}
    return {
        "approval_request_sha256": event.get("approval_request_sha256"),
        "approval_receipt_sha256": event.get("approval_receipt_sha256"),
        "approval_sha256": event.get("approval_sha256"),
    }



def _consumed_approval_chain(repo, progress_path, root, event, checked, authority):
    """Require the journal-owned request, receipt, and approval to form one consumed chain."""
    event_id = str(event["id"])
    number = _requests_of(event)
    slug = event_slug(event_id)
    request_key = "reviews/approvals/requests/" + slug + "-" + str(number) + ".json"
    receipt_key = "reviews/approvals/receipts/" + slug + "-" + str(number) + ".json"
    approval_key = "reviews/approvals/" + slug + ".json"
    if (event.get("approval_state") != "consumed" or number < 1
            or event.get("approval_request_path") != request_key
            or event.get("approval_receipt_path") != receipt_key
            or event.get("approval_path") != approval_key):
        reject("approval-required", event_id + " has no canonical consumed approval path")

    claim_rows = _checked_claims(repo, progress_path, root, event["manifest_path"])
    human_requirements = sorted(
        claim["id"] for claim in claim_rows if claim["required_reviewer_class"] == "human"
    )
    expected_request = {
        "schema": APPROVAL_REQUEST_SCHEMA,
        "gate_id": "semantic-review-approval:" + event_id,
        "event_id": event_id,
        "reviewed_head": event["reviewed_head"],
        "manifest_path": event["manifest_path"],
        "manifest_sha256": event["manifest_sha256"],
        "source_inventory_sha256": event["source_inventory_sha256"],
        "requirements": list(checked["requirements"]),
        "human_requirements": human_requirements,
    }
    request_payload = _owned_artifact(
        repo, root, request_key, event.get("approval_request_sha256"), "approval-required",
    )
    request = _load_record(request_payload, request_key, APPROVAL_REQUEST_SCHEMA, "approval-required")
    request_fields = set(expected_request) | {"issued_at", "expires_at", "nonce"}
    if (set(request) != request_fields or request_payload != canonical_json(request).encode("utf-8")
            or any(request.get(key) != value for key, value in expected_request.items())
            or not isinstance(request.get("nonce"), str) or not request["nonce"]):
        reject("approval-required", request_key + " does not bind the event's human requirements")
    try:
        issued = _stamp(request["issued_at"])
        expires = _stamp(request["expires_at"])
        if expires - issued != timedelta(seconds=APPROVAL_TTL_SECONDS):
            raise Blocked("approval-required", "request expiry differs from its issued time")
    except Blocked:
        reject("approval-required", request_key + " has invalid request times")
    if _stamp(now()) >= expires:
        reject("approval-expired", request_key)

    receipt_payload = _owned_artifact(
        repo, root, receipt_key, event.get("approval_receipt_sha256"), "approval-required",
    )
    receipt = _load_record(receipt_payload, receipt_key, ANSWER_RECEIPT_SCHEMA, "approval-required")
    if (set(receipt) != {
            "schema", "event_id", "request_sha256", "nonce", "answer", "observation_ref",
            "session_ref", "observed_at", "reserved_at",
        } or receipt_payload != canonical_json(receipt).encode("utf-8")
            or any(receipt.get(key) != value for key, value in (
                ("event_id", event_id),
                ("request_sha256", event["approval_request_sha256"]),
                ("nonce", request["nonce"]),
                ("answer", "approve"),
            ))
            or not isinstance(receipt.get("observation_ref"), str) or not receipt["observation_ref"]
            or not isinstance(receipt.get("session_ref"), str) or not receipt["session_ref"]):
        reject("approval-required", receipt_key + " does not bind the consumed request")
    try:
        observed = _stamp(receipt["observed_at"])
        reserved = _stamp(receipt["reserved_at"])
        if observed < issued or reserved >= expires:
            raise Blocked("approval-required", "receipt times fall outside the request")
    except Blocked:
        reject("approval-required", receipt_key + " has invalid answer times")

    approval_payload = _owned_artifact(
        repo, root, approval_key, event.get("approval_sha256"), "approval-required",
    )
    approval = _load_record(approval_payload, approval_key, APPROVAL_SCHEMA, "approval-required")
    if (set(approval) != {
            "schema", "event_id", "gate_id", "request_sha256", "receipt_sha256",
            "manifest_sha256", "source_inventory_sha256", "requirements", "human_requirements",
            "answer", "observation_ref", "session_ref", "consumed_at",
        } or approval_payload != canonical_json(approval).encode("utf-8")
            or any(approval.get(key) != value for key, value in (
                ("event_id", event_id),
                ("gate_id", request["gate_id"]),
                ("request_sha256", event["approval_request_sha256"]),
                ("receipt_sha256", event["approval_receipt_sha256"]),
                ("manifest_sha256", event["manifest_sha256"]),
                ("source_inventory_sha256", event["source_inventory_sha256"]),
                ("requirements", request["requirements"]),
                ("human_requirements", request["human_requirements"]),
                ("answer", "approve"),
                ("observation_ref", receipt["observation_ref"]),
                ("session_ref", receipt["session_ref"]),
            ))):
        reject("approval-required", approval_key + " does not bind the consumed receipt")
    try:
        consumed = _stamp(approval["consumed_at"])
        if consumed < reserved or consumed >= expires:
            raise Blocked("approval-required", "consumption time falls outside the request")
    except Blocked:
        reject("approval-required", approval_key + " has an invalid consumption time")
    if authority is not None:
        for field, digest in (
            ("approval_request_sha256", event["approval_request_sha256"]),
            ("approval_receipt_sha256", event["approval_receipt_sha256"]),
            ("approval_sha256", event["approval_sha256"]),
        ):
            if authority.get(field) != digest:
                reject("approval-required", "authority does not bind " + field)
    return [
        (request_key, event["approval_request_sha256"]),
        (receipt_key, event["approval_receipt_sha256"]),
        (approval_key, event["approval_sha256"]),
    ]


def _authority_class_checks(repo, progress_path, root, event, checked, authority):
    reviewer_class = checked["required_reviewer_class"]
    if authority.get("required_reviewer_class") != reviewer_class:
        reject("authority-invalid", "the authority record binds another reviewer class")
    if reviewer_class == "human":
        return _consumed_approval_chain(repo, progress_path, root, event, checked, authority)
    if any(event.get(field) is not None for field in (
            "approval_request_sha256", "approval_receipt_sha256", "approval_sha256")):
        reject("approval-required", event["id"] + " has an approval without a human requirement")
    return []

def _check_authority(record, binding):
    if not isinstance(record, dict) or record.get("schema") != AUTHORITY_SCHEMA:
        reject("authority-invalid", "the authority record is not observer-authority/v1")
    if set(record) != set(AUTHORITY_BINDING_KEYS) | {"schema", "native_profile", "sealed_at"}:
        reject("authority-invalid", "the authority record has unexpected or missing fields")
    for key in AUTHORITY_BINDING_KEYS:
        if record[key] != binding[key]:
            reject("authority-invalid", "the authority record does not bind " + key)
    if not isinstance(record["native_profile"], str) or not record["native_profile"]:
        reject("authority-invalid", "the authority record names no native profile")
    try:
        _stamp(record["sealed_at"])
    except Blocked:
        reject("authority-invalid", "the authority record has no canonical seal time")


def _verified_authority(repo, root, event, body):
    """Read a complete event's owned authority record and check its ledger bindings."""
    key = event.get("authority_path")
    payload = _owned_artifact(repo, root, key, event.get("authority_sha256"), "authority-invalid")
    record = _load_record(payload, str(key), AUTHORITY_SCHEMA, "authority-invalid")
    if payload != canonical_json(record).encode("utf-8"):
        reject("authority-invalid", str(key) + " is not canonical JSON")
    for field, expected in (
        ("event_id", event["id"]),
        ("reviewed_head", event["reviewed_head"]),
        ("manifest_sha256", event.get("manifest_sha256")),
        ("source_inventory_sha256", event.get("source_inventory_sha256")),
        ("dispatch_receipt_sha256", event.get("dispatch_receipt_sha256")),
        ("returned_body_sha256", sha256_bytes(body)),
    ):
        if record.get(field) != expected:
            reject("authority-invalid", str(key) + " does not bind " + field)
    return record


def _replay_manifest_data(repo, root, event):
    manifest_key = _scope_key(root, event.get("manifest_path"))
    payload = _owned_artifact(
        repo, root, manifest_key, event.get("manifest_sha256"), "replay-result-invalid",
    )
    manifest = _load_record(payload, manifest_key, "replay-manifest/v1", "replay-result-invalid")
    if payload != canonical_json(manifest).encode("utf-8"):
        reject("replay-result-invalid", manifest_key + " is not canonical JSON")
    materials = manifest.get("materials", {}).get("materials")
    claims = manifest.get("claim_inventory", {}).get("claims")
    if not isinstance(materials, list) or not isinstance(claims, list):
        reject("replay-result-invalid", manifest_key + " has no materials or claim inventory")
    material_digests = sorted(
        ({
            "kind": item["kind"],
            "path": item["path"],
            "role": item["role"],
            "sha256": item["sha256"],
        } for item in materials),
        key=lambda item: (item["kind"], item["path"], item["role"], item["sha256"]),
    )
    claim_ids = sorted(claim["id"] for claim in claims) or ["event"]
    if (manifest.get("event_id") != event["id"] or manifest.get("head") != event["reviewed_head"]
            or manifest.get("requirements") != [claim["id"] for claim in claims]):
        reject("replay-result-invalid", manifest_key + " no longer binds this event")
    return manifest, material_digests, claim_ids


def _validate_stage_tree(value):
    if isinstance(value, dict):
        if "argv" in value:
            argv = value["argv"]
            if not isinstance(argv, list) or any(not isinstance(arg, str) for arg in argv):
                reject("replay-result-invalid", "a stage argv is not a string list")
            absolute = re.compile(r"(?<![A-Za-z0-9._>-])/(?:[^/\s,:=]+/)*[^/\s,:=]*")
            if any(absolute.search(arg) for arg in argv):
                reject("replay-result-invalid", "a stage argv retains a host path")
        if "exit" in value and value["exit"] is not None and (
                not isinstance(value["exit"], int) or isinstance(value["exit"], bool)):
            reject("replay-result-invalid", "a stage exit is not an integer or null")
        if "duration_ms" in value and (
                not isinstance(value["duration_ms"], int) or isinstance(value["duration_ms"], bool)
                or value["duration_ms"] < 0):
            reject("replay-result-invalid", "a stage duration is invalid")
        if "truncated" in value and not isinstance(value["truncated"], bool):
            reject("replay-result-invalid", "a stage truncation flag is invalid")
        if "timed_out" in value and not isinstance(value["timed_out"], bool):
            reject("replay-result-invalid", "a stage timeout flag is invalid")
        for nested in value.values():
            _validate_stage_tree(nested)
    elif isinstance(value, list):
        for nested in value:
            _validate_stage_tree(nested)


def _stage_results_digest(stages):
    if not isinstance(stages, dict) or set(stages) != set(REPLAY_STAGE_NAMES):
        reject("replay-result-invalid", "stage observations do not contain the four replay stages")
    required = {"argv", "exit", "duration_ms", "stdout_sha256", "stderr_sha256", "truncated", "timed_out"}
    for name in REPLAY_STAGE_NAMES:
        stage_record = stages[name]
        if not isinstance(stage_record, dict) or not required.issubset(stage_record):
            reject("replay-result-invalid", name + " has no bounded stage record")
        for field in ("stdout_sha256", "stderr_sha256"):
            if not isinstance(stage_record[field], str) or not re.fullmatch(r"[0-9a-f]{64}", stage_record[field]):
                reject("replay-result-invalid", name + " has an invalid " + field)
        _validate_stage_tree(stage_record)
    return sha256_bytes(canonical_json(stages).encode("utf-8"))


def _replay_summary(run_state, diagnostic, stages):
    if run_state not in ("observed", "blocked"):
        reject("replay-result-invalid", "run state is not observed or blocked")
    predicate_exit = stages["predicate"].get("exit")
    if run_state == "blocked":
        if not isinstance(diagnostic, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", diagnostic):
            # The runner's generic failure path reports raw exception text; keep the
            # run blocked under a named reason so an honest blocked review can seal.
            return "blocked", "replay-failed"
        return "blocked", diagnostic
    if predicate_exit is None:
        reject("replay-result-invalid", "an observed run has no predicate exit")
    if predicate_exit != 0:
        return "blocked", "replay-predicate-failed"
    for name in ("setup", "execution", "cleanup"):
        stage_record = stages[name]
        if stage_record["exit"] is None or stage_record["exit"] != 0:
            reject("replay-result-invalid", "an observed run has an incomplete or failed " + name + " stage")
        if stage_record["truncated"] or stage_record["timed_out"]:
            reject("replay-result-invalid", "an observed run has bounded output or timeout in " + name)
        if stage_record.get("remaining"):
            reject("replay-result-invalid", "an observed run leaves " + name + " resources")
    return "accepted", None


def _result_key(event, claim_id):
    return "evidence/replay/" + event_slug(str(event["id"])) + "/" + claim_id + ".json"


def _publish_replay_results(repo, progress_path, root, event, run, metadata):
    manifest, material_digests, claim_ids = _replay_manifest_data(repo, root, event)
    stages = run.get("observations") if isinstance(run, dict) else None
    stage_digest = _stage_results_digest(stages)
    if run.get("stage_results_sha256") != stage_digest:
        reject("replay-result-invalid", "observed stages differ from the observer's digest")
    outcome, reason = _replay_summary(run.get("state"), run.get("diagnostic"), stages)
    if metadata["outcome"] == "clean" and run["state"] == "blocked":
        reject("replay-outcome-mismatch", event["id"] + " has a blocked replay and clean review")
    if metadata["outcome"] == "clean" and stages["predicate"]["exit"] != 0:
        reject("replay-predicate-failed", event["id"] + " has a nonzero predicate exit")
    verifier = run.get("verifier")
    if (not isinstance(verifier, dict) or not isinstance(verifier.get("native_profile"), str)
            or not verifier["native_profile"] or not isinstance(verifier.get("engine"), dict)):
        reject("run-observation-invalid", "the worker replay has no verifier provenance")
    try:
        _stamp(run.get("observed_at"))
    except Blocked:
        reject("run-observation-invalid", "the worker replay has no canonical observation time")
    _recover_pending_publish(repo, progress_path, root, "replay-result-invalid", prefix=".tmp/replay-results/")
    for claim_id in claim_ids:
        key = _result_key(event, claim_id)
        record = {
            "schema": REPLAY_RESULT_SCHEMA,
            "event_id": event["id"],
            "claim_id": claim_id,
            "source_revision": manifest["head"],
            "material_digests": material_digests,
            "comparison_domain": "behavioral-predicate",
            "stages": stages,
            "outcome": outcome,
            "reason": reason,
            "run_state": run["state"],
            "verifier": verifier,
            "observed_at": run["observed_at"],
        }
        payload = canonical_json(record).encode("utf-8")
        owned = _owned_candidate(repo, root, key, "replay-result-invalid")
        if owned is not None:
            if owned[0] != payload:
                reject("replay-result-invalid", key + " is already owned with different bytes")
            digest = owned[1]
        else:
            source_key = ".tmp/replay-results/" + event_slug(str(event["id"])) + "/" + claim_id + ".json"
            digest = _publish_record(repo, progress_path, root, record, source_key, key, "replay-result-invalid")
    return stage_digest


def _verified_replay_results(repo, root, event, authority):
    manifest, material_digests, claim_ids = _replay_manifest_data(repo, root, event)
    stage_digest = None
    bound = []
    for claim_id in claim_ids:
        key = _result_key(event, claim_id)
        owned = _owned_candidate(repo, root, key, "replay-result-invalid")
        if owned is None:
            reject("replay-result-invalid", key + " is not journal-owned")
        payload = owned[0]
        record = _load_record(payload, key, REPLAY_RESULT_SCHEMA, "replay-result-invalid")
        if payload != canonical_json(record).encode("utf-8"):
            reject("replay-result-invalid", key + " is not canonical JSON")
        if set(record) != REPLAY_RESULT_FIELDS:
            reject("replay-result-invalid", key + " has unexpected or missing fields")
        if any(record.get(field) != value for field, value in (
                ("event_id", event["id"]),
                ("claim_id", claim_id),
                ("source_revision", manifest["head"]),
                ("material_digests", material_digests),
                ("comparison_domain", "behavioral-predicate"))):
            reject("replay-result-invalid", key + " differs from the bound manifest")
        digest = _stage_results_digest(record["stages"])
        if stage_digest is not None and digest != stage_digest:
            reject("replay-result-invalid", "per-claim stage records differ")
        stage_digest = digest
        expected_outcome, expected_reason = _replay_summary(
            record["run_state"], record["reason"], record["stages"],
        )
        if record["outcome"] != expected_outcome or record["reason"] != expected_reason:
            reject("replay-result-invalid", key + " outcome does not match its stages")
        verifier = record["verifier"]
        if (not isinstance(verifier, dict) or not isinstance(verifier.get("native_profile"), str)
                or not verifier["native_profile"] or not isinstance(verifier.get("engine"), dict)):
            reject("replay-result-invalid", key + " has no verifier provenance")
        try:
            _stamp(record["observed_at"])
        except (KeyError, Blocked):
            reject("replay-result-invalid", key + " has no canonical observation time")
        bound.append((key, owned[1]))
    if stage_digest is None or authority.get("stage_results_sha256") != stage_digest:
        reject("replay-result-invalid", event["id"] + " authority differs from owned stage bytes")
    return stage_digest, bound


def _read_body_source(repo, root, body_source):
    parts = body_source.split("/")
    if body_source.startswith("/") or ".." in parts or not body_source.startswith(".tmp/") or len(parts) < 2:
        raise ArgumentBlocked("--body-source must be a scope-relative path under .tmp/")
    try:
        path = guard(repo, root + "/" + body_source, root + "/.tmp")
    except ArtifactBlocked as exc:
        raise ArgumentBlocked("--body-source is outside the scope .tmp: " + str(exc))
    if path.is_symlink() or not path.is_file():
        reject("body-source-required", body_source + " is not a regular file")
    return path.read_bytes()


COMPLETE_METHODS = ("returned_body", "run_observation", "seal_authority", "owns", "is_live")


def _complete_fields(event, result_sha256, metadata):
    return {
        "result_path": event["result_path"],
        "result_sha256": result_sha256,
        "outcome": metadata["outcome"],
        "finding_inventory": metadata["finding_inventory"],
    }


async def complete(repo, progress_path, event_id, body_source, observer):
    if observer is None:
        reject("observer-unavailable", "complete requires the live worker observer")
    _check_observer(observer, *COMPLETE_METHODS)
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    source_body = _read_body_source(repo, root, body_source) if body_source is not None else None
    if event.get("state") == "complete":
        metadata, body, _ = _verify_result(repo, root, event)
        if source_body is not None and source_body != body:
            reject("review-event-conflict", event_id + " is complete with different reviewer bytes")
        checked = _manifest_checked(repo, progress_path, root, event)
        authority = _verified_authority(repo, root, event, body)
        if event.get("approval_state") == "consumed":
            # The fresh path seals an approval binding only when one exists; reuse
            # rechecks that chain and nothing the fresh path did not require.
            _authority_class_checks(repo, progress_path, root, event, checked, authority)
        _verified_replay_results(repo, root, event, authority)
        return _complete_fields(event, event["result_sha256"], metadata), True
    if event.get("state") != "started":
        reject("event-not-started", event_id)
    checked = _manifest_checked(repo, progress_path, root, event)
    receipt_key = event.get("dispatch_receipt_path")
    receipt_payload = _owned_artifact(repo, root, receipt_key, event.get("dispatch_receipt_sha256"), "worker-unavailable")
    receipt = _receipt_record(receipt_payload, receipt_key)
    handle = receipt.get("worker_handle")
    task_sha256 = receipt.get("task_sha256")
    if not (isinstance(handle, str) and handle and isinstance(task_sha256, str)
            and await _owns(observer, handle, task_sha256) and await _is_live(observer, handle)):
        reject("worker-unavailable", event_id + " has no live worker owned by this observer")
    slug = event_slug(event_id)
    result_key = _scope_key(root, event["result_path"])
    result_source = ".tmp/review-results/" + slug + ".md"
    _recover_pending_publish(repo, progress_path, root, "review-event-conflict", prefix=".tmp/review-results/")
    returned = await observer.returned_body(handle)
    owned = _owned_candidate(repo, root, result_key, "review-event-conflict")
    if owned is not None:
        metadata, body = _parse_wrapper(event, owned[0], "review-event-conflict")
        if source_body is not None and source_body != body:
            reject("review-event-conflict", result_key + " already seals different reviewer bytes")
        result_sha256 = owned[1]
    else:
        if source_body is None:
            reject("body-source-required", event_id + " has no sealed result yet")
        body = source_body
    if returned is None:
        reject("body-unobserved", "the worker returned no body through its observed channel")
    if not isinstance(returned, (bytes, bytearray)) or bytes(returned) != body:
        reject("body-mismatch", "the reviewer bytes differ from what the worker returned")
    if owned is None:
        wrapper, metadata = _wrapper(event, body)
        result_sha256 = _publish_payload(repo, progress_path, root, wrapper, result_source, result_key, "review-event-conflict")
    run = await observer.run_observation(handle)
    if (not isinstance(run, dict) or run.get("state") not in ("observed", "blocked")
            or not isinstance(run.get("engine_invocation"), str)
            or (run["state"] == "observed" and not run["engine_invocation"])
            or not isinstance(run.get("stage_results_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", run["stage_results_sha256"])
            or not isinstance(run.get("observations"), dict)):
        reject("run-observation-missing", "the worker's replay run was not observed")
    stage_digest = _publish_replay_results(
        repo, progress_path, root, event, run, metadata,
    )
    binding = {
        "event_id": event_id,
        "reviewed_head": event["reviewed_head"],
        "manifest_sha256": event["manifest_sha256"],
        "source_inventory_sha256": event["source_inventory_sha256"],
        "required_reviewer_class": checked["required_reviewer_class"],
        "worker_handle": handle,
        "native_session_ref": receipt.get("native_session_ref"),
        "dispatch_receipt_sha256": event["dispatch_receipt_sha256"],
        "returned_body_sha256": sha256_bytes(body),
        "stage_results_sha256": stage_digest,
    }
    binding.update(_approval_binding(event))
    authority_key = "reviews/authority/" + slug + ".json"
    _recover_pending_publish(repo, progress_path, root, "authority-invalid", prefix=".tmp/authority/")
    owned_authority = _owned_candidate(repo, root, authority_key, "authority-invalid")
    if owned_authority is not None:
        # An owned record may come from any caller of the ordinary publisher, so it is
        # adopted only when this live observer re-seals the same record (seal time aside).
        owned_record = _load_record(owned_authority[0], authority_key, AUTHORITY_SCHEMA, "authority-invalid")
        if owned_authority[0] != canonical_json(owned_record).encode("utf-8"):
            reject("authority-invalid", authority_key + " is not canonical JSON")
        _check_authority(owned_record, binding)
        record = await observer.seal_authority(dict(binding))
        _check_authority(record, binding)
        if {k: v for k, v in owned_record.items() if k != "sealed_at"} != {k: v for k, v in record.items() if k != "sealed_at"}:
            reject("authority-invalid", authority_key + " was not sealed by this observer for this binding")
        authority_sha256 = owned_authority[1]
    else:
        record = await observer.seal_authority(dict(binding))
        _check_authority(record, binding)
        authority_sha256 = _publish_record(
            repo, progress_path, root, record, ".tmp/authority/" + slug + ".json", authority_key, "authority-invalid",
        )
    updates = {event_id: {
        "state": "complete",
        "result_sha256": result_sha256,
        "outcome": metadata["outcome"],
        "finding_inventory": metadata["finding_inventory"],
        "authority_path": authority_key,
        "authority_sha256": authority_sha256,
    }}
    _write_ledger(
        repo, progress_path, lambda text: _commit_text(text, updates=updates),
        "complete", event_id, metadata["outcome"] + " " + result_key, now(),
    )
    return _complete_fields(event, result_sha256, metadata), False


def _legacy_source(repo, root, source, adoption_key):
    """Validate one publisher-owned review-legacy-source-adoption/v1 for `source`."""
    _, _, state = read_journal(repo, root)
    payload = _owned_artifact(repo, root, adoption_key, state["owned"].get(adoption_key), "legacy-adoption-invalid")
    adoption = _load_record(payload, adoption_key, LEGACY_ADOPTION_SCHEMA, "legacy-adoption-invalid")
    source_outcome = source.get("outcome")
    source_inventory = _field_json(source, "finding_inventory", [])
    if source_outcome not in BODY_OUTCOMES:
        reject("legacy-adoption-invalid", str(source["id"]) + " has no recorded legacy outcome")
    _check_inventory(source_inventory, "legacy-adoption-invalid", "legacy source")
    expected = {
        "schema": LEGACY_ADOPTION_SCHEMA,
        "source_event": source["id"],
        "result_path": source["result_path"],
        "result_sha256": source.get("result_sha256"),
        "reviewed_head": source["reviewed_head"],
        "outcome": source_outcome,
        "finding_inventory": source_inventory,
    }
    if adoption != expected:
        reject("legacy-adoption-invalid", adoption_key + " does not match source metadata for " + str(source["id"]))
    _check_inventory(adoption["finding_inventory"], "legacy-adoption-invalid", "legacy adoption")
    try:
        result = guard(repo, source["result_path"], root)
    except ArtifactBlocked as exc:
        reject("legacy-adoption-invalid", str(exc))
    if result.is_symlink() or not result.is_file() or sha256_bytes(result.read_bytes()) != source.get("result_sha256"):
        reject("legacy-adoption-invalid", "the legacy result bytes changed")
    return adoption, sha256_bytes(payload)


def _source_inventory(repo, root, source, legacy_key):
    """The sealed inventory of a re-review source, from its wrapper or its one legacy adoption.

    A valid review-result/v1 wrapper always wins. Any caller of the ordinary
    publisher can own an adoption file, so an adoption is consulted only for a
    source whose immutable result is not a valid wrapper (a pre-wrapper result).
    """
    try:
        metadata, _, _ = _verify_result(repo, root, source)
    except Blocked as wrapper_error:
        bound = source.get("source_adoption_path")
        if legacy_key is None and bound is None:
            raise wrapper_error
        if legacy_key is not None and bound is not None and bound != legacy_key:
            reject("legacy-adoption-invalid", str(source["id"]) + " already binds another adoption")
        adoption, digest = _legacy_source(repo, root, source, legacy_key or bound)
        if bound is not None:
            if digest != source.get("source_adoption_sha256"):
                reject("legacy-adoption-invalid", bound + " differs from its recorded digest")
            return adoption["finding_inventory"], None
        return adoption["finding_inventory"], {"source_adoption_path": legacy_key, "source_adoption_sha256": digest}
    if legacy_key is not None:
        reject("legacy-adoption-invalid", str(source["id"]) + " has a valid sealed wrapper; an adoption cannot replace it")
    return metadata["finding_inventory"], None


def verify_re_review(repo, progress_path, event_id, legacy_adoption):
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("subject") == "external-cli":
        reject("external-cli-unsupported", "standalone:external-cli chains need a packaged verifier: " + event_id)
    if event.get("state") != "complete":
        reject("event-not-complete", event_id)
    source_id = event.get("re_review_of")
    if event.get("kind") not in SOURCE_KINDS or not source_id:
        reject("re-review-source-mismatch", event_id + " is not an explicit verifying re-review")
    source = _event(events, source_id)
    if (source.get("state") != "complete" or source.get("kind") != event.get("kind")
            or source.get("subject") != event.get("subject") or _ordinal_of(source) + 1 != _ordinal_of(event)):
        reject("re-review-source-mismatch", source_id + " is not the sequential source of " + event_id)
    metadata, body, _ = _verify_result(repo, root, event)
    checked = _manifest_checked(repo, progress_path, root, event)
    authority = _verified_authority(repo, root, event, body)
    _authority_class_checks(repo, progress_path, root, event, checked, authority)
    _verified_replay_results(repo, root, event, authority)
    key = None
    if legacy_adoption is not None:
        parts = legacy_adoption.split("/")
        if legacy_adoption.startswith("/") or ".." in parts:
            raise ArgumentBlocked("--legacy-adoption must be scope-relative")
        key = _scope_key(root, legacy_adoption)
    inventory, adoption_fields = _source_inventory(repo, root, source, key)
    current = {row["fingerprint"] for row in metadata["finding_inventory"]}
    for row in inventory:
        if row["fingerprint"] in current:
            reject("finding-still-present", row["fingerprint"])
    text = _ledger_text(repo, progress_path)
    dispositions = _dispositions_of(text)
    fixed = sorted(row["fingerprint"] for row in inventory)
    applied = all(
        dispositions.get(fp, {}).get("status") == "fixed" and dispositions[fp].get("resolved_by") == event_id for fp in fixed
    )
    if applied and adoption_fields is None:
        return {
            "source_event": source_id,
            "fixed_fingerprints": fixed,
            "derived_counts": _derived_counts(_rows_of(text), dispositions),
        }, True
    for row in inventory:
        prior = dispositions.get(row["fingerprint"])
        dispositions[row["fingerprint"]] = {
            "fingerprint": row["fingerprint"],
            "severity": row["severity"],
            "status": "fixed",
            "introduced_by": prior["introduced_by"] if prior else source_id,
            "resolved_by": event_id,
            "rationale": None,
        }
    updates = {source_id: adoption_fields} if adoption_fields else None
    _write_ledger(
        repo, progress_path, lambda text: _commit_text(text, updates=updates, dispositions=dispositions),
        "verify-re-review", event_id, "fixed " + ",".join(fixed) if fixed else "fixed none", now(),
    )
    after = _ledger_text(repo, progress_path)
    return {
        "source_event": source_id,
        "fixed_fingerprints": fixed,
        "derived_counts": _derived_counts(_rows_of(after), _dispositions_of(after)),
    }, False


def defer(repo, progress_path, event_id, fingerprint, reason):
    if not isinstance(reason, str) or not reason.strip():
        raise ArgumentBlocked("defer requires a nonempty reason")
    if not isinstance(fingerprint, str) or not fingerprint:
        raise ArgumentBlocked("defer requires a fingerprint")
    if not _frontmatter_safe(reason) or not _frontmatter_safe(fingerprint):
        raise ArgumentBlocked("defer text cannot contain '---' or a line break")
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "complete":
        reject("event-not-complete", event_id)
    if event.get("kind") == "fix":
        reject("re-review-source-mismatch", "a fix event cannot change a disposition")
    sealed = None
    for candidate in events:
        if candidate.get("state") != "complete":
            continue
        for row in _field_json(candidate, "finding_inventory", []):
            if isinstance(row, dict) and row.get("fingerprint") == fingerprint:
                _verify_result(repo, root, candidate)
                sealed = (row, candidate["id"])
                break
        if sealed is not None:
            break
    if sealed is None:
        reject("finding-unknown", fingerprint)
    row, introduced_by = sealed
    text = _ledger_text(repo, progress_path)
    dispositions = _dispositions_of(text)
    current = dispositions.get(fingerprint)
    wanted = {
        "fingerprint": fingerprint,
        "severity": row["severity"],
        "status": "deferred",
        "introduced_by": current["introduced_by"] if current else introduced_by,
        "resolved_by": event_id,
        "rationale": reason,
    }
    result = {"fingerprint": fingerprint, "status": "deferred", "original_severity": row["severity"]}
    if current is not None:
        if current["status"] == "fixed":
            reject("finding-fixed-terminal", fingerprint)
        if current != wanted:
            reject("disposition-conflict", fingerprint + " already has a different deferral")
        result["derived_counts"] = _derived_counts(_rows_of(text), dispositions)
        return result, True
    dispositions[fingerprint] = wanted
    _write_ledger(
        repo, progress_path, lambda text: _commit_text(text, dispositions=dispositions),
        "defer", event_id, fingerprint, now(),
    )
    after = _ledger_text(repo, progress_path)
    result["derived_counts"] = _derived_counts(_rows_of(after), _dispositions_of(after))
    return result, False


def _acceptance_checks(repo, progress_path, event_id, restored, head=None):
    """Every current prerequisite for accepting one exact event, except custody.

    Final and standalone events also need an unchanged reviewed HEAD; a unit or fix
    event reviewed an earlier head by design and never becomes a phase gate. `head`
    replaces the current HEAD only for a caller that proved HEAD is the verified
    approval commit of that reviewed head.
    """
    parts = restored.split("/")
    if not restored or restored.startswith("/") or ".." in parts or "." in parts or "" in parts:
        raise ArgumentBlocked("--restored must be a scope-relative directory")
    root, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") != "complete":
        reject("event-not-complete", event_id)
    metadata, body, _ = _verify_result(repo, root, event)
    if metadata["outcome"] != "clean":
        reject("gate-not-clean", event_id + " sealed " + metadata["outcome"])
    head = git_head(repo) if head is None else head
    if event.get("kind") in ("final", "standalone") and event["reviewed_head"] != head:
        reject("stale-head", event_id + " reviewed " + event["reviewed_head"] + ", HEAD is " + head)
    dispositions = _dispositions_of(_ledger_text(repo, progress_path))
    for row in sorted(metadata["finding_inventory"], key=lambda item: item["fingerprint"]):
        disposition = dispositions.get(row["fingerprint"])
        if disposition is None:
            reject("finding-actionable", row["fingerprint"] + " lacks a terminal disposition")
        if disposition["severity"] != row["severity"]:
            reject("finding-actionable", row["fingerprint"] + " disposition severity differs")
        if disposition["status"] == "fixed":
            continue
        if row["severity"] == "P3" and disposition["status"] == "deferred" and disposition.get("rationale"):
            continue
        reject("finding-actionable", row["fingerprint"] + " is " + row["severity"] + " and not fixed")
    checked = _manifest_checked(repo, progress_path, root, event)
    authority = _verified_authority(repo, root, event, body)
    approval_bound = _authority_class_checks(repo, progress_path, root, event, checked, authority)
    _stage_digest, replay_bound = _verified_replay_results(repo, root, event, authority)
    bound = [
        (_scope_key(root, event["result_path"]), event["result_sha256"]),
        (event["manifest_path"], event["manifest_sha256"]),
        (event["dispatch_receipt_path"], event["dispatch_receipt_sha256"]),
        (event["authority_path"], event["authority_sha256"]),
    ]
    bound.extend(approval_bound)
    bound.extend(replay_bound)
    for key, digest in bound:
        try:
            copy = guard(repo, root + "/" + restored + "/members/" + key, root)
        except ArtifactBlocked as exc:
            reject("restored-mismatch", str(exc))
        if copy.is_symlink() or not copy.is_file() or sha256_bytes(copy.read_bytes()) != digest:
            reject("restored-mismatch", restored + "/members/" + key + " does not restore the bound bytes")
    return root, event, head


def _gate_checks(repo, progress_path, event_id, restored):
    """The acceptance checks for a phase gate, which only a final or standalone event can hold."""
    _, _, events = _load(repo, progress_path)
    event = _event(events, event_id)
    if event.get("state") == "complete" and event.get("kind") not in ("final", "standalone"):
        reject("gate-kind-invalid", event_id + " is a " + str(event.get("kind")) + " event")
    return _acceptance_checks(repo, progress_path, event_id, restored)


def decide(repo, progress_path, event_id, restored, head=None):
    """The consumer decision for one exact event: every current prerequisite plus custody.

    Returns the accepted result; any failure raises Blocked with its named diagnostic.
    """
    root, event, _ = _acceptance_checks(repo, progress_path, event_id, restored, head)
    generation = _require_custody(repo, root, event, restored)
    return {"event_id": event_id, "generation_sha256": generation, "reviewed_head": event["reviewed_head"]}


# Plan approval -------------------------------------------------------------


def _body_seal(text):
    """The canonical extraction of validate-plan-frontmatter.py::compute_body_seal."""
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "planning" / "scripts" / "validate-plan-frontmatter.py"
    spec = importlib.util.spec_from_file_location("validate_plan_frontmatter", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.compute_body_seal(text)


def _approved_text(draft, seal):
    """The authorized transition: status draft -> approved plus body_seal, nothing else."""
    if not draft.startswith("---\n") or "\n---\n" not in draft[4:]:
        reject("plan-not-draft", "the plan has no frontmatter")
    end = draft.index("\n---\n", 3)
    lines = draft[4:end].split("\n")
    if lines.count("status: draft") != 1 or any(line.startswith(("status:", "body_seal:")) for line in lines
                                                 if line != "status: draft"):
        reject("plan-not-draft", "the reviewed plan frontmatter is not one plain status: draft without body_seal")
    index = lines.index("status: draft")
    lines[index:index + 1] = ["status: approved", "body_seal: " + seal]
    return "---\n" + "\n".join(lines) + draft[end:]


def _commit_approval(repo, plan, event_id, seal):
    """Commit only the plan path; other working-tree changes stay uncommitted."""
    result = subprocess.run(
        ("git", "commit", "-q", "--only", "-m", "docs(plan): approve " + plan,
         "-m", "Approval-event: " + event_id + "\nBody-seal: " + seal, "--", plan),
        cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode:
        reject("plan-commit-failed", result.stderr.decode("utf-8", "replace").strip())


def approve_plan(repo, progress_path, event_id, restored):
    """Commit the approved status and body_seal for the exact accepted draft body.

    The event must be the accepted standalone review of the plan the ledger binds,
    with a consumed USER approval. Rerun after an interruption commits only the same
    authorized transition; rerun after the commit writes nothing.
    """
    root, values, events = _load(repo, progress_path)
    event = _event(events, event_id)
    plan = values.get("plan")
    if plan in (None, "", "null"):
        reject("plan-approval-unbound", "the ledger binds no plan")
    reviewed = event.get("reviewed_head")
    draft_bytes = evidence_contract.blob_bytes(repo, reviewed, plan) if reviewed else None
    if draft_bytes is None:
        reject("plan-approval-unbound", plan + " is absent at the reviewed head")
    draft = draft_bytes.decode("utf-8")
    seal = _body_seal(draft)
    approved = _approved_text(draft, seal)
    head = git_head(repo)
    committed = False
    if head != reviewed:
        parent = subprocess.run(("git", "rev-parse", "--verify", "-q", head + "^"), cwd=str(repo),
                                stdout=subprocess.PIPE, check=False).stdout.decode().strip()
        changed = subprocess.run(("git", "diff", "--name-only", reviewed, head), cwd=str(repo),
                                 stdout=subprocess.PIPE, check=False).stdout.decode().split()
        committed = (parent == reviewed and changed == [plan]
                     and evidence_contract.blob_bytes(repo, head, plan) == approved.encode("utf-8"))
    if event.get("kind") != "standalone":
        reject("plan-approval-kind", event_id + " is a " + str(event.get("kind")) + " event")
    # A committed transition is reused only after the reviewed draft passes the full
    # decision again; the HEAD exception covers only that verified approval commit.
    decide(repo, progress_path, event_id, restored, reviewed if committed else None)
    key = event["manifest_path"]
    checked = evidence_contract.validate_contract(repo, progress_path, key if key.startswith(root + "/") else root + "/" + key)
    if checked["required_reviewer_class"] != "human":
        reject("plan-approval-required", event_id + " binds no USER approval requirement")
    if event.get("requirements_source") != "plan":
        # validate_contract proved the manifest source is the ledger's plan at the reviewed head.
        reject("plan-approval-unbound", event_id + " does not bind the reviewed draft of " + plan)
    if committed:
        return {"event_id": event_id, "plan": plan, "commit": head, "body_seal": seal}, True
    target = repo / plan
    current = target.read_bytes()
    if current == draft_bytes:
        temporary = target.with_name("." + target.name + ".approve.tmp")
        temporary.write_bytes(approved.encode("utf-8"))
        os.replace(str(temporary), str(target))
    elif current != approved.encode("utf-8"):
        reject("plan-transition-conflict", plan + " differs from both the reviewed draft and its authorized approval")
    _commit_approval(repo, plan, event_id, seal)
    return {"event_id": event_id, "plan": plan, "commit": git_head(repo), "body_seal": seal}, False


def _require_custody(repo, root, event, restored):
    """Acceptance needs the independent custody anchor for the restored generation.

    Local restored copies and owned authority files are not their own trust root
    (plan: Durable custody and invalidation). evidence_store reads the anchor from
    the live evidence ref and the closed custody profile only.
    """
    try:
        return evidence_store.verify_custody(repo, event, repo / root / restored)
    except evidence_store.StoreBlocked as exc:
        reject(exc.diagnostic, str(exc).partition(": ")[2])


def _stored_gate(text):
    start, body_start, end = _block_span(text, "review_gate")
    values = {}
    for line in text[body_start:end].splitlines():
        match = re.match(r"^  (event_id|head):\s*(.*?)\s*$", line)
        if match:
            values[match.group(1)] = None if match.group(2) == "null" else match.group(2)
    if set(values) != {"event_id", "head"}:
        reject("progress-invalid", "review_gate lacks event_id or head")
    return values


def _gate_text(text, event_id, head):
    start, _, end = _block_span(text, "review_gate")
    return text[:start] + "review_gate:\n  event_id: " + event_id + "\n  head: " + head + "\n" + text[end:]


def set_gate(repo, progress_path, event_id, restored):
    root, event, head = _gate_checks(repo, progress_path, event_id, restored)
    generation = _require_custody(repo, root, event, restored)
    result = {"event_id": event_id, "head": head, "generation_sha256": generation}
    if _stored_gate(_ledger_text(repo, progress_path)) == {"event_id": event_id, "head": head}:
        return result, True
    _write_ledger(
        repo, progress_path, lambda text: _gate_text(text, event_id, head),
        "set-gate", event_id, head + " " + generation, now(),
    )
    return result, False


def verify_gate(repo, progress_path, event_id, restored):
    root, event, head = _gate_checks(repo, progress_path, event_id, restored)
    generation = _require_custody(repo, root, event, restored)
    if _stored_gate(_ledger_text(repo, progress_path)) != {"event_id": event_id, "head": head}:
        reject("gate-absent", event_id + " is not the persisted review_gate for HEAD " + head)
    return {"event_id": event_id, "head": head, "generation_sha256": generation}, True


# CLI -----------------------------------------------------------------------


def parser():
    root = Parser(description=__doc__)
    subs = root.add_subparsers(dest="operation", required=True)
    allocate_parser = subs.add_parser("allocate")
    allocate_parser.add_argument("--repo", required=True)
    allocate_parser.add_argument("--progress-path", required=True)
    allocate_parser.add_argument("--kind", required=True)
    allocate_parser.add_argument("--subject", required=True)
    allocate_parser.add_argument("--head", required=True)
    allocate_parser.add_argument("--re-review-of")
    allocate_parser.add_argument("--source-review-event")
    requirements_parser = subs.add_parser("bind-requirements")
    requirements_parser.add_argument("--repo", required=True)
    requirements_parser.add_argument("--progress-path", required=True)
    requirements_parser.add_argument("--event", required=True)
    requirements_parser.add_argument("--requirement", action="append", required=True)
    bind_parser = subs.add_parser("bind-manifest")
    bind_parser.add_argument("--repo", required=True)
    bind_parser.add_argument("--progress-path", required=True)
    bind_parser.add_argument("--event", required=True)
    bind_parser.add_argument("--manifest", required=True)
    dispatch_parser = subs.add_parser("dispatch")
    dispatch_parser.add_argument("--repo", required=True)
    dispatch_parser.add_argument("--progress-path", required=True)
    dispatch_parser.add_argument("--event", required=True)
    issue_parser = subs.add_parser("issue-approval")
    issue_parser.add_argument("--repo", required=True)
    issue_parser.add_argument("--progress-path", required=True)
    issue_parser.add_argument("--event", required=True)
    issue_parser.add_argument("--manifest", required=True)
    for name in ("present-approval", "reserve-answer", "consume-answer"):
        approval_parser = subs.add_parser(name)
        approval_parser.add_argument("--repo", required=True)
        approval_parser.add_argument("--progress-path", required=True)
        approval_parser.add_argument("--event", required=True)
    cancel_parser = subs.add_parser("cancel-approval")
    cancel_parser.add_argument("--repo", required=True)
    cancel_parser.add_argument("--progress-path", required=True)
    cancel_parser.add_argument("--event", required=True)
    cancel_parser.add_argument("--reason", required=True)
    complete_parser = subs.add_parser("complete")
    complete_parser.add_argument("--repo", required=True)
    complete_parser.add_argument("--progress-path", required=True)
    complete_parser.add_argument("--event", required=True)
    complete_parser.add_argument("--body-source")
    rereview_parser = subs.add_parser("verify-re-review")
    rereview_parser.add_argument("--repo", required=True)
    rereview_parser.add_argument("--progress-path", required=True)
    rereview_parser.add_argument("--event", required=True)
    rereview_parser.add_argument("--legacy-adoption")
    defer_parser = subs.add_parser("defer")
    defer_parser.add_argument("--repo", required=True)
    defer_parser.add_argument("--progress-path", required=True)
    defer_parser.add_argument("--event", required=True)
    defer_parser.add_argument("--fingerprint", required=True)
    defer_parser.add_argument("--reason", required=True)
    for name in ("set-gate", "verify-gate"):
        gate_parser = subs.add_parser(name)
        gate_parser.add_argument("--repo", required=True)
        gate_parser.add_argument("--progress-path", required=True)
        gate_parser.add_argument("--event", required=True)
        gate_parser.add_argument("--restored", required=True)
    approve_parser = subs.add_parser("approve-plan")
    approve_parser.add_argument("--repo", required=True)
    approve_parser.add_argument("--progress-path", required=True)
    approve_parser.add_argument("--event", required=True)
    approve_parser.add_argument("--restored", required=True)
    return root


def _flag(argv, name):
    for index, token in enumerate(argv):
        if token == name and index + 1 < len(argv):
            return argv[index + 1]
        if token.startswith(name + "="):
            return token[len(name) + 1:]
    return None


def _operation_of(argv):
    if not argv:
        return None
    first = argv[0]
    if not first.startswith("-") or first in ("-h", "--help"):
        return first
    return None


def _envelope(operation, state, progress_path, event_id, reused, result, diagnostic=None, detail=None):
    payload = {
        "schema": ENVELOPE_SCHEMA,
        "operation": operation,
        "state": state,
        "progress_path": progress_path,
        "event_id": event_id,
        "reused": reused,
        "result": result,
    }
    if state != "ok":
        payload["diagnostic"] = diagnostic
        payload["detail"] = detail
    return payload


async def invoke(argv, observer=None):
    operation = _operation_of(argv)
    progress_path = _flag(argv, "--progress-path")
    event_id = _flag(argv, "--event")
    try:
        args = parser().parse_args(argv)
        repo = Path(args.repo).resolve(strict=True)
        args.progress_path = evidence_contract.repo_relative(args.progress_path).as_posix()
        progress_path = args.progress_path
        if args.operation == "allocate":
            result, reused = allocate(
                repo, args.progress_path, args.kind, args.subject, args.head,
                args.re_review_of, args.source_review_event,
            )
        elif args.operation == "bind-requirements":
            result, reused = bind_requirements(repo, args.progress_path, args.event, args.requirement)
        elif args.operation == "bind-manifest":
            result, reused = bind_manifest(repo, args.progress_path, args.event, args.manifest)
        elif args.operation == "dispatch":
            result, reused = await dispatch(repo, args.progress_path, args.event, observer)
        elif args.operation == "issue-approval":
            result, reused = issue_approval(repo, args.progress_path, args.event, args.manifest)
        elif args.operation == "present-approval":
            result, reused = await present_approval(repo, args.progress_path, args.event, observer)
        elif args.operation == "reserve-answer":
            result, reused = await reserve_answer(repo, args.progress_path, args.event, observer)
        elif args.operation == "consume-answer":
            result, reused = await consume_answer(repo, args.progress_path, args.event, observer)
        elif args.operation == "cancel-approval":
            result, reused = cancel_approval(repo, args.progress_path, args.event, args.reason)
        elif args.operation == "complete":
            result, reused = await complete(repo, args.progress_path, args.event, args.body_source, observer)
        elif args.operation == "verify-re-review":
            result, reused = verify_re_review(repo, args.progress_path, args.event, args.legacy_adoption)
        elif args.operation == "defer":
            result, reused = defer(repo, args.progress_path, args.event, args.fingerprint, args.reason)
        elif args.operation == "set-gate":
            result, reused = set_gate(repo, args.progress_path, args.event, args.restored)
        elif args.operation == "verify-gate":
            result, reused = verify_gate(repo, args.progress_path, args.event, args.restored)
        elif args.operation == "approve-plan":
            result, reused = approve_plan(repo, args.progress_path, args.event, args.restored)
        else:
            raise ArgumentBlocked("unknown operation " + str(operation))
    except ArgumentBlocked as exc:
        return 2, _envelope(operation, "argument-error", progress_path, event_id, False, None, "invalid-arguments", str(exc))
    except (Blocked, ArtifactBlocked) as exc:
        diagnostic, _, detail = str(exc).partition(": ")
        return 1, _envelope(operation, "blocked", progress_path, event_id, False, None, diagnostic, detail)
    except (OSError, UnicodeError) as exc:
        return 1, _envelope(operation, "blocked", progress_path, event_id, False, None, "progress-invalid", str(exc))
    except (KeyError, ValueError, TypeError) as exc:
        return 1, _envelope(operation, "blocked", progress_path, event_id, False, None, "progress-invalid", str(exc))
    event = result.get("event_id", event_id)
    return 0, _envelope(operation, "ok", progress_path, event, reused, result)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    code, payload = asyncio.run(invoke(argv))
    sys.stdout.write(canonical_json(payload))
    if payload["state"] != "ok":
        sys.stderr.write(payload["diagnostic"] + ": " + str(payload["detail"]) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
