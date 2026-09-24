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
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence_contract  # noqa: E402
from evidence_contract import ContractBlocked, event_slug  # noqa: E402
from phase_artifact_core import ArtifactBlocked  # noqa: E402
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
APPROVAL_TTL_SECONDS = 86400
ANSWER_STATES = ("observed", "declined", "unavailable")

OID = re.compile(r"^[0-9a-f]{40}$")
SUBJECT = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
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
)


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
    if isinstance(value, (list, tuple)):
        return "[]" if not value else " ".join(str(item) for item in value)
    return str(value)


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
    task = {
        "schema": TASK_SCHEMA,
        "event_id": event_id,
        "kind": event.get("kind"),
        "subject": event.get("subject"),
        "reviewed_head": event["reviewed_head"],
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha256,
    }
    task_sha256 = sha256_bytes(canonical_json(task).encode("utf-8"))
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


def _recover_pending_publish(repo, progress_path, root, diagnostic, source_key=None):
    """Settle an interrupted approval publication before anything else reads it.

    Only transactions whose scratch lives under `.tmp/approvals/` are touched, so
    a dispatch receipt pending elsewhere is never disturbed. An unmoved scratch is
    compensated, and bytes that already reached the final are finalized, so the
    adoption rules that run next can adopt the settled artifact. A scratch that no
    live pending transaction claims is dropped when the caller names it, because
    the next write must never inherit the bytes of an abandoned attempt.
    """
    _, _, state = read_journal(repo, root)
    pending = state["pending"]
    if pending is not None and pending["source"].startswith(".tmp/approvals/"):
        scratch = guard(repo, root + "/" + pending["source"], root)
        target = guard(repo, root + "/" + pending["target"], root)
        source_exists = scratch.is_file() and not scratch.is_symlink()
        target_exists = target.is_file() and not target.is_symlink()
        try:
            if source_exists and not target_exists:
                compensate(repo, progress_path)
            elif target_exists and not source_exists:
                publish(repo, progress_path, root + "/" + pending["source"], root + "/" + pending["target"])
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


def _publish_record(repo, progress_path, root, record, source_key, target_key, diagnostic):
    _recover_pending_publish(repo, progress_path, root, diagnostic, source_key=source_key)
    payload = canonical_json(record).encode("utf-8")
    scratch = guard(repo, root + "/" + source_key, root)
    if scratch.is_symlink() or (scratch.exists() and scratch.read_bytes() != payload):
        reject(diagnostic, source_key + " holds different bytes")
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(payload)
    try:
        _, digest, _ = publish(repo, progress_path, root + "/" + source_key, root + "/" + target_key)
    except ArtifactBlocked as exc:
        reject(diagnostic, target_key + ": " + str(exc))
    return digest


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
    payload = _owned_artifact(repo, root, key, event.get("approval_request_sha256"), "approval-state-conflict")
    record = _load_record(payload, key, APPROVAL_REQUEST_SCHEMA, "approval-state-conflict")
    request_sha256 = event["approval_request_sha256"]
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
    observation = await observer.observed_answer(request_sha256)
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
        digest = _publish_record(repo, progress_path, root, receipt, source_key, receipt_key, "approval-binding-mismatch")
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
    return {
        "receipt_path": root + "/" + receipt_key,
        "receipt_sha256": digest,
        "reserved_at": reserved_at,
    }, False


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
        digest = _publish_record(repo, progress_path, root, approval, source_key, approval_key, "approval-binding-mismatch")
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
    }, False


def cancel_approval(repo, progress_path, event_id, reason):
    if not isinstance(reason, str) or not reason.strip():
        raise ArgumentBlocked("cancel-approval requires a nonempty reason")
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
        if args.operation == "allocate":
            result, reused = allocate(
                repo, args.progress_path, args.kind, args.subject, args.head,
                args.re_review_of, args.source_review_event,
            )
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
