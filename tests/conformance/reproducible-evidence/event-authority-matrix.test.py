#!/usr/bin/env python3
"""Matrix rows T8, T15, T16, T17 for the review-event authority operations.

Each row runs six outcomes: success, forced-failure, rerun, compensation,
headless, abort. Every forced failure names the plan's literal fault control,
proves its mechanism fired, and asserts the exact durable partial state. A
failure that does not fire its named mechanism is wrong-cause evidence.

Run one row:  python3 event-authority-matrix.test.py --matrix T17 --outcome all
Run units:    python3 event-authority-matrix.test.py
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS
FEATURE = ef.FEATURE

FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")
RESTORED = "verification/restored"


# Project and scope state ---------------------------------------------------


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def sha256_bytes(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def scope_state(fx):
    """Digest of every owned scope artifact plus HEAD; ignores nothing else."""
    root = fx.repo / SCOPE
    files = {}
    if root.exists():
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            files[relative] = None if path.is_dir() else sha256_bytes(path)
    return {
        "head": ef.git(fx.repo, "rev-parse", "HEAD"),
        "ledger": sha256_bytes(fx.repo / PROGRESS) if (fx.repo / PROGRESS).exists() else None,
        "scope": files,
    }


def project_state(fx):
    untracked = ef.git(fx.repo, "ls-files", "-co", "--exclude-standard")
    return {
        "head": ef.git(fx.repo, "rev-parse", "HEAD"),
        "files": hashlib.sha256(untracked.encode()).hexdigest(),
        "status": ef.git(fx.repo, "status", "--porcelain"),
    }


@contextmanager
def interrupting_before(module, attribute):
    """Replace a module seam with a caller that raises before the real one."""
    real = getattr(module, attribute)

    def interrupted(*args, **kwargs):
        raise ef.Cancelled("interrupted before " + attribute)

    setattr(module, attribute, interrupted)
    try:
        yield
    finally:
        setattr(module, attribute, real)


@contextmanager
def interrupting_after(module, attribute):
    """Replace a module seam with a caller that runs the real one, then raises."""
    real = getattr(module, attribute)

    def interrupted(*args, **kwargs):
        result = real(*args, **kwargs)
        raise ef.Cancelled("interrupted after " + attribute)

    setattr(module, attribute, interrupted)
    try:
        yield
    finally:
        setattr(module, attribute, real)


def unbound(value):
    """Reader semantics for an absent ledger scalar."""
    return None if value in (None, "", "null") else value


def slug_for(event_id):
    """Contract slug: the event id with ':' replaced by '-'."""
    return event_id.replace(":", "-")


def exists(fx, relative):
    return (fx.repo / SCOPE / relative).is_file()


def read_bytes(fx, relative):
    return (fx.repo / SCOPE / relative).read_bytes()


# Ledger sections -----------------------------------------------------------


def ledger_text(fx):
    return (fx.repo / PROGRESS).read_text(encoding="utf-8")


def _scalar(value):
    """Contract ledger scalars are canonical JSON; older scalars stay bare."""
    if value == "null":
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _sections(text):
    body = text.split("---", 2)[1]
    sections = {}
    current = None
    for line in body.splitlines():
        if not line:
            continue
        if not line.startswith(" "):
            key, _, value = line.partition(":")
            current = key.strip()
            sections[current] = {"inline": value.strip(), "lines": []}
            continue
        if current is not None:
            sections[current]["lines"].append(line)
    return sections


def counts_of(fx):
    """Re-derived review_counts scalars as Python values."""
    lines = _sections(ledger_text(fx)).get("review_counts", {"lines": []})["lines"]
    values = {}
    for line in lines:
        key, _, value = line.strip().partition(":")
        values[key.strip()] = _scalar(value.strip())
    return values


def dispositions_of(fx):
    """Current finding_dispositions rows, values decoded from canonical JSON."""
    section = _sections(ledger_text(fx)).get("finding_dispositions", {"inline": "", "lines": []})
    if section["inline"] not in ("", "[]"):
        raise AssertionError("finding_dispositions is neither inline-empty nor a block list")
    rows = []
    for line in section["lines"]:
        if line.startswith("  - "):
            rows.append({})
            key, _, value = line[4:].partition(":")
            rows[-1][key.strip()] = _scalar(value.strip())
            continue
        if line.startswith("    ") and rows:
            key, _, value = line[4:].partition(":")
            rows[-1][key.strip()] = _scalar(value.strip())
    return rows


def gate_of(fx):
    """Stored review_gate block as a plain dict."""
    lines = _sections(ledger_text(fx)).get("review_gate", {"lines": []})["lines"]
    values = {}
    for line in lines:
        key, _, value = line.strip().partition(":")
        values[key.strip()] = _scalar(value.strip())
    return values


def disposition_for(fx, fingerprint):
    matches = [row for row in dispositions_of(fx) if row.get("fingerprint") == fingerprint]
    return matches[0] if len(matches) == 1 else None


def inventory_of(fx, event_id):
    value = unbound((fx.event(event_id) or {}).get("finding_inventory"))
    return json.loads(value) if isinstance(value, str) else (value or [])


def authority_state(fx, event_id):
    """Ledger authority scalars plus journal ownership of the authority record."""
    row = fx.event(event_id) or {}
    owned = fx.journal()["owned"]
    return {
        "authority_path": unbound(row.get("authority_path")),
        "authority_sha256": unbound(row.get("authority_sha256")),
        "authority_owned": unbound(row.get("authority_path")) in owned,
    }


def reviewed_state(fx, event_id):
    """Every durable fact an authority probe needs for one event."""
    row = fx.event(event_id) or {}
    return dict(
        event_state=unbound(row.get("state")),
        event_outcome=unbound(row.get("outcome")),
        result_sha256=unbound(row.get("result_sha256")),
        result_path=unbound(row.get("result_path")),
        finding_inventory=inventory_of(fx, event_id),
        counts=counts_of(fx),
        dispositions=dispositions_of(fx),
        gate=gate_of(fx),
        **authority_state(fx, event_id),
    )


def result_digest(fx, event_id):
    """Digest of the event's published result bytes (None when absent)."""
    relative = unbound((fx.event(event_id) or {}).get("result_path"))
    if not relative:
        return None
    path = fx.repo / SCOPE / (relative[len(SCOPE) + 1:] if relative.startswith(SCOPE + "/") else relative)
    return sha256_bytes(path) if path.is_file() else None


def authority_file(fx, event_id):
    """Absolute path of the published authority record, or None."""
    relative = unbound((fx.event(event_id) or {}).get("authority_path"))
    return (fx.repo / SCOPE / relative) if relative else None


# Fixture-driven operations -------------------------------------------------


def result_relative(fx, event_id):
    """The event's ledger result path as a scope-relative path, or None."""
    value = unbound((fx.event(event_id) or {}).get("result_path"))
    if not value:
        return None
    return value[len(SCOPE) + 1:] if value.startswith(SCOPE + "/") else value


def authority_relative(fx, event_id):
    """Published authority record location; ledger-bound value or the contract candidate."""
    value = unbound((fx.event(event_id) or {}).get("authority_path"))
    return value if value else "authority/" + slug_for(event_id) + ".json"


def tmp_body_source(fx, event_id, body):
    """Write an in-scope '.tmp/' body source that is not the event's published result."""
    path = fx.write(SCOPE + "/.tmp/probe-" + slug_for(event_id) + ".md", body.decode("utf-8"))
    return path.relative_to(fx.repo / SCOPE).as_posix()


def allocated_bound(fx, kind="standalone", subject=None, re_review_of=None):
    """Allocate, collect, and bind one event; returns its id."""
    extra = ("--re-review-of", re_review_of) if re_review_of else ()
    code, envelope = fx.allocate(kind, subject or FEATURE, None, *extra)
    if code:
        raise AssertionError(envelope)
    event_id = envelope["event_id"]
    code, envelope = fx.bind(event_id, fx.collect(event_id)["manifest_path"])
    if code:
        raise AssertionError(envelope)
    return event_id


def dispatched(fx, event_id, observer, human=False):
    """Dispatch one bound event to the fixture observer; returns its id."""
    code, envelope = fx.dispatch(event_id, observer)
    if code:
        raise AssertionError(envelope)
    if human:
        fx.approve(event_id, observer)
    return event_id


def stage_body(fx, event_id, observer, body):
    """Write the owned body source and record what the fixture worker returned."""
    source = fx.write(SCOPE + "/.tmp/body-" + slug_for(event_id) + ".md", body.decode("utf-8"))
    handle = observer.last_handle()
    observer.return_body(handle, body)
    observer.record_run(handle)
    return source.relative_to(fx.repo / SCOPE).as_posix(), handle, (observer.runs or {}).get(handle)


def complete_run(fx, event_id, observer, source=None):
    """Run complete in process; source None exercises the adoption path."""
    extra = ("--event", event_id) + (("--body-source", source) if source else ())
    return fx.run("complete", *extra, observer=observer)


def sealed_event(fx, observer, outcome="clean", inventory=(), kind="standalone",
                 subject=None, re_review_of=None, human=False, body_tail=b"Reviewer notes.\n"):
    """Allocate, bind, dispatch, optionally approve, and complete one event.

    Returns (event_id, worker_handle, run_observation).
    """
    event_id = dispatched(fx, allocated_bound(fx, kind, subject, re_review_of), observer, human)
    source, handle, observation = stage_body(fx, event_id, observer, ef.review_body(outcome, inventory, body_tail))
    code, envelope = complete_run(fx, event_id, observer, source)
    if code:
        raise AssertionError(envelope)
    return event_id, handle, observation


def cli_run(fx, operation, *extra):
    """Ordinary no-observer transport, run in process so module seams apply."""
    return fx.run(operation, *extra)


def defer_run(fx, event_id, fingerprint, reason="Deferred pending an owning issue."):
    return cli_run(fx, "defer", "--event", event_id, "--fingerprint", fingerprint, "--reason", reason)


def re_review_run(fx, event_id, adoption=None):
    extra = ("--legacy-adoption", adoption) if adoption else ()
    return cli_run(fx, "verify-re-review", "--event", event_id, *extra)


def gate_run(fx, operation, event_id, restored=RESTORED):
    return cli_run(fx, operation, "--event", event_id, "--restored", restored)


def re_review_pair(fx, observer, source_inventory=(ef.finding("FX1", "P1"), ef.finding("FX2", "P2")),
                   new_inventory=(), kind="standalone"):
    """A completed source event plus its completed re-review event."""
    dispatch_kind = "unit" if kind == "unit" else "standalone"
    source = sealed_event(fx, observer, outcome="actionable", inventory=list(source_inventory),
                          kind=dispatch_kind, subject=FEATURE)[0]
    event_id = dispatched(fx, allocated_bound(fx, kind, FEATURE, source), observer)
    outcome = "clean" if not new_inventory else "actionable"
    body_source = stage_body(fx, event_id, observer, ef.review_body(outcome, list(new_inventory)))[0]
    code, envelope = complete_run(fx, event_id, observer, body_source)
    if code:
        raise AssertionError(envelope)
    return source, event_id


def restore_dir(fx, *event_ids):
    """Copy every bound artifact of each event into the restored generation."""
    for event_id in event_ids:
        fx.restore(event_id, RESTORED)
    return RESTORED


def finish(record, fx, before_scope, before_project):
    record["before_state_sha256"] = digest(before_project)
    record["after_state_sha256"] = digest(project_state(fx))
    record["before_scope_sha256"] = digest(before_scope)
    record["after_scope_sha256"] = digest(scope_state(fx))
    record["exit"] = 0
    return record


def review_fixture(human=False):
    """A plan-phase fixture; the committed plan is the requirements source."""
    return ef.EventFixture(phase="plan", human=human)


def run_record(observer, handle):
    """Synchronous view of what the fixture recorded for one worker handle."""
    return (observer.runs or {}).get(handle)


def wrapper_manifest(fx, event_id):
    """The published review-body manifest line, decoded, or None."""
    relative = result_relative(fx, event_id)
    if relative is None or not exists(fx, relative):
        return None
    return json.loads(read_bytes(fx, relative).split(b"\n", 1)[0].decode("utf-8"))


def authority_record(fx, event_id):
    """The published observer authority record, decoded, or None."""
    path = authority_file(fx, event_id)
    return json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else None


# T8: owned sealed result to immutable completed event -----------------------


T8_FAULT = "before-event-replace"


def observe_t8(outcome):
    record = {"outcome": outcome, "transition": "T8", "fault_name": T8_FAULT, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            observer = ef.FixtureObserver()
            event_id, handle, _ = sealed_event(fx, observer)
            row = fx.event(event_id)
            record.update(
                state="complete", operation="complete", event_id=event_id, handle=handle,
                row_state=unbound(row["state"]), outcome_value=unbound(row["outcome"]),
                result_sha256=unbound(row["result_sha256"]), result_digest=result_digest(fx, event_id),
                result_relative=result_relative(fx, event_id), manifest=wrapper_manifest(fx, event_id),
                inventory=inventory_of(fx, event_id), counts=counts_of(fx),
                stage_results_sha256=run_record(observer, handle)["stage_results_sha256"],
                **authority_state(fx, event_id),
            )
            record["digest_matches"] = record["result_sha256"] == record["result_digest"]
            record["authority_sealed"] = (authority_record(fx, event_id) or {}).get("schema")
        elif outcome == "forced-failure":
            observer = ef.FixtureObserver()
            event_id = dispatched(fx, allocated_bound(fx), observer, False)
            source = stage_body(fx, event_id, observer, ef.review_body("clean", ()))[0]
            before = fx.ledger_bytes()
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    complete_run(fx, event_id, observer, source)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("the completion interruption did not fire")
            row = fx.event(event_id)
            record.update(
                state="interrupted-before-replace", mechanism_fired=True, event_id=event_id,
                operation="complete/replace_ledger",
                row_state=unbound(row["state"]), row_result_sha256=unbound(row["result_sha256"]),
                row_outcome=unbound(row["outcome"]), row_authority_path=unbound(row["authority_path"]),
                result_published=exists(fx, result_relative(fx, event_id)),
                result_digest=result_digest(fx, event_id), manifest=wrapper_manifest(fx, event_id),
                ledger_unchanged=fx.ledger_bytes() == before,
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
        elif outcome == "rerun":
            observer = ef.FixtureObserver()
            event_id = dispatched(fx, allocated_bound(fx), observer, False)
            source = stage_body(fx, event_id, observer, ef.review_body("clean", ()))[0]
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    complete_run(fx, event_id, observer, source)
                except ef.Cancelled:
                    pass
            interrupted_digest = result_digest(fx, event_id)
            first_code, first = complete_run(fx, event_id, observer, source)
            second_code, second = complete_run(fx, event_id, observer, source)
            advanced_run = complete_run(fx, event_id, observer, None)
            record.update(
                state="completed-once", mechanism_fired=True, event_id=event_id,
                operation="complete/replace_ledger",
                interrupted_digest=interrupted_digest, first_exit=first_code, first_reused=first.get("reused"),
                second_exit=second_code, second_reused=second.get("reused"),
                advanced_exit=advanced_run[0], advanced_reused=advanced_run[1].get("reused"),
                result_sha256=unbound(fx.event(event_id)["result_sha256"]),
                result_digest=result_digest(fx, event_id),
                inventory=inventory_of(fx, event_id), counts=counts_of(fx),
                **authority_state(fx, event_id),
            )
            record["digest_matches"] = record["result_sha256"] == record["result_digest"]
            record["digest_stable"] = record["interrupted_digest"] == record["result_digest"]
        elif outcome == "compensation":
            observer = ef.FixtureObserver()
            event_id = dispatched(fx, allocated_bound(fx), observer, False)
            source = stage_body(fx, event_id, observer, ef.review_body("clean", ()))[0]
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    complete_run(fx, event_id, observer, source)
                except ef.Cancelled:
                    pass
            sealed_digest = result_digest(fx, event_id)
            other = stage_body(fx, event_id, observer, ef.review_body("actionable", (ef.finding("FX9"),)))[0]
            conflict_code, conflict = complete_run(fx, event_id, observer, other)
            row = fx.event(event_id)
            record.update(
                state="started-retained", mechanism_fired=True, event_id=event_id,
                operation="complete/replace_ledger",
                conflict_exit=conflict_code, conflict=conflict.get("diagnostic"),
                conflict_detail=conflict.get("detail"),
                row_state=unbound(row["state"]), row_result_sha256=unbound(row["result_sha256"]),
                sealed_digest=sealed_digest, result_digest=result_digest(fx, event_id),
                invented_state=unbound(row["state"]) in ("failed", "aborted"),
                inventory=inventory_of(fx, event_id), counts=counts_of(fx),
                dispositions=dispositions_of(fx),
                **authority_state(fx, event_id),
            )
            record["result_bytes_retained"] = record["sealed_digest"] == record["result_digest"]
        elif outcome == "headless":
            human = review_fixture(human=True)
            try:
                event_id, _, _ = sealed_event(human, ef.FixtureObserver())
                gate_code, gate = gate_run(human, "set-gate", event_id)
                row = human.event(event_id)
                record.update(
                    state="human-clean-blocked", operation="set-gate", event_id=event_id,
                    row_state=unbound(row["state"]), row_outcome=unbound(row["outcome"]),
                    approval_state=unbound(row["approval_state"]),
                    gate_exit=gate_code, gate_diagnostic=gate.get("diagnostic"),
                    gate_detail=gate.get("detail"), gate=gate_of(human),
                    dispositions=dispositions_of(human), counts=counts_of(human),
                )
            finally:
                human.close()
        elif outcome == "abort":
            observer = ef.FixtureObserver()
            first = dispatched(fx, allocated_bound(fx), observer, False)
            source = stage_body(fx, first, observer, ef.review_body("clean", ()))[0]
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    complete_run(fx, first, observer, source)
                except ef.Cancelled as exc:
                    record["before_replace"] = str(exc)
                else:
                    raise AssertionError("cancellation before the replace did not fire")
            first_row = fx.event(first)
            record["first_row"] = {
                key: unbound(first_row[key]) for key in ("state", "result_sha256", "outcome")
            }
            record["first_resume_exit"] = complete_run(fx, first, observer, source)[0]
            second = dispatched(fx, allocated_bound(fx), observer, False)
            second_source = stage_body(fx, second, observer, ef.review_body("clean", ()))[0]
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    complete_run(fx, second, observer, second_source)
            except ef.Cancelled as exc:
                record["after_replace"] = str(exc)
            else:
                raise AssertionError("cancellation after the replace did not fire")
            second_row = fx.event(second)
            record.update(
                state="aborted-then-complete", mechanism_fired=True, event_id=second,
                operation="complete/replace_ledger",
                second_row_state=unbound(second_row["state"]), second_row_outcome=unbound(second_row["outcome"]),
                second_result_sha256=unbound(second_row["result_sha256"]),
                second_result_digest=result_digest(fx, second),
                first_final_state=unbound(fx.event(first)["state"]),
                inventory=inventory_of(fx, second), counts=counts_of(fx),
            )
            record["second_digest_matches"] = record["second_result_sha256"] == record["second_result_digest"]
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T8_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T8_STATES = {
    "success": "complete",
    "forced-failure": "interrupted-before-replace",
    "rerun": "completed-once",
    "compensation": "started-retained",
    "headless": "human-clean-blocked",
    "abort": "aborted-then-complete",
}


# T15: defer authoritative finding dispositions ------------------------------

T15_FAULT = "before-defer-replace"
T15_REASON = "Deferred pending an owning issue."


def observe_t15(outcome):
    record = {"outcome": outcome, "transition": "T15", "fault_name": T15_FAULT, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        actionable = (ef.finding("FX1", "P1"), ef.finding("FX2", "P2"))
        if outcome == "success":
            event_id, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable", inventory=actionable)
            code, envelope = defer_run(fx, event_id, "FX2")
            record.update(
                state="deferred", operation="defer", event_id=event_id, exit_code=code,
                deferred=envelope.get("result"), dispositions=dispositions_of(fx), counts=counts_of(fx),
                row=disposition_for(fx, "FX2"),
            )
            record["status"] = (record["row"] or {}).get("status")
            record["resolved_by"] = (record["row"] or {}).get("resolved_by")
        elif outcome == "forced-failure":
            event_id, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable", inventory=actionable)
            before_ledger = fx.ledger_bytes()
            before_dispositions = dispositions_of(fx)
            before_counts = counts_of(fx)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    defer_run(fx, event_id, "FX2")
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("the deferral interruption did not fire")
            record.update(
                state="interrupted-before-replace", mechanism_fired=True, event_id=event_id,
                operation="defer/replace_ledger",
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                dispositions_unchanged=dispositions_of(fx) == before_dispositions,
                counts_unchanged=counts_of(fx) == before_counts,
                dispositions=dispositions_of(fx), counts=counts_of(fx),
                row=disposition_for(fx, "FX2"), inventory=inventory_of(fx, event_id),
            )
        elif outcome == "rerun":
            event_id, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable", inventory=actionable)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    defer_run(fx, event_id, "FX2")
            except ef.Cancelled:
                pass
            else:
                raise AssertionError("the deferral interruption did not fire")
            record["interrupted_row"] = disposition_for(fx, "FX2")
            first_code, first = defer_run(fx, event_id, "FX2")
            second_code, second = defer_run(fx, event_id, "FX2")
            third_code, third = defer_run(fx, event_id, "FX2", "A different reason entirely.")
            record.update(
                state="deferred-once", mechanism_fired=True, event_id=event_id,
                operation="defer/replace_ledger",
                first_exit=first_code, first_reused=first.get("reused"),
                second_exit=second_code, second_reused=second.get("reused"),
                third_exit=third_code, third=third.get("diagnostic"), third_detail=third.get("detail"),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
            record["deferred_rows"] = [row for row in record["dispositions"] if row.get("status") == "deferred"]
        elif outcome == "compensation":
            event_id, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable", inventory=actionable)
            defer_run(fx, event_id, "FX2")
            before_ledger = fx.ledger_bytes()
            before_dispositions = dispositions_of(fx)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    defer_run(fx, event_id, "FX1", T15_REASON)
            except ef.Cancelled:
                pass
            else:
                raise AssertionError("the deferral interruption did not fire")
            record["ledger_bytes_retained"] = fx.ledger_bytes() == before_ledger
            record["source_finding_retained"] = any(row["fingerprint"] == "FX1" for row in inventory_of(fx, event_id))
            record["fx1_row_absent"] = disposition_for(fx, "FX1") is None
            code, envelope = None, {}
            conflicting = defer_run(fx, event_id, "FX2", "A different reason entirely.")
            record.update(
                state="prior-ledger-retained", mechanism_fired=True, event_id=event_id,
                operation="defer/replace_ledger",
                first_exit=code, first_diagnostic=envelope.get("diagnostic"),
                conflict_exit=conflicting[0], conflict=conflicting[1].get("diagnostic"),
                conflict_detail=conflicting[1].get("detail"),
                ledger_retained=before_dispositions == dispositions_of(fx),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
                inventory=inventory_of(fx, event_id),
            )
            record["first_reason_retained"] = (disposition_for(fx, "FX2") or {}).get("rationale")
        elif outcome == "headless":
            event_id, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="clean",
                                          inventory=(ef.finding("FX1", "P2"),))
            code, envelope = defer_run(fx, event_id, "FX1")
            gate_code, gate = gate_run(fx, "set-gate", event_id)
            record.update(
                state="deferred-actionable", operation="defer", event_id=event_id,
                exit_code=code, deferred=envelope.get("result"),
                gate_exit=gate_code, gate_diagnostic=gate.get("diagnostic"), gate_detail=gate.get("detail"),
                row=disposition_for(fx, "FX1"), gate=gate_of(fx),
                counts=counts_of(fx), dispositions=dispositions_of(fx),
            )
            record["status"] = (record["row"] or {}).get("status")
        elif outcome == "abort":
            first, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable", inventory=actionable)
            before_ledger = fx.ledger_bytes()
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    defer_run(fx, first, "FX2")
            except ef.Cancelled as exc:
                record["before_defer"] = str(exc)
            else:
                raise AssertionError("cancellation before the deferral replace did not fire")
            record["first_row_absent"] = disposition_for(fx, "FX2") is None
            record["first_ledger_unchanged"] = fx.ledger_bytes() == before_ledger
            record["first_resume_exit"] = defer_run(fx, first, "FX2")[0]
            second, _, _ = sealed_event(fx, ef.FixtureObserver(), outcome="actionable",
                                        inventory=(ef.finding("FX3", "P3"),))
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    defer_run(fx, second, "FX3")
            except ef.Cancelled as exc:
                record["after_defer"] = str(exc)
            else:
                raise AssertionError("cancellation after the deferral replace did not fire")
            record.update(
                state="aborted-then-deferred", mechanism_fired=True, event_id=second,
                operation="defer/replace_ledger",
                first_row=disposition_for(fx, "FX2"), second_row=disposition_for(fx, "FX3"),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
            record["second_status"] = (record["second_row"] or {}).get("status")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T15_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T15_STATES = {
    "success": "deferred",
    "forced-failure": "interrupted-before-replace",
    "rerun": "deferred-once",
    "compensation": "prior-ledger-retained",
    "headless": "deferred-actionable",
    "abort": "aborted-then-deferred",
}


# T16: verify a re-review's immutable fix evidence ---------------------------

T16_FAULT = "before-fixed-replace"
T16_SOURCE_FINDINGS = (ef.finding("FX1", "P1"), ef.finding("FX2", "P2"))


def zero_authority_digest(fx, event_id):
    """Rewrite one ledger row's authority_sha256 to a literal zero digest.

    The published authority file stays untouched, so a failure after this is
    attributable to the ledger binding rather than to a missing artifact.
    """
    zeroed = json.dumps("0" * 64)
    text = ledger_text(fx)
    lines = text.split("\n")
    inside = False
    replaced = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not inside:
            if stripped == "- id: " + event_id:
                inside = True
            continue
        if stripped.startswith("authority_sha256:"):
            lines[index] = "    authority_sha256: " + zeroed
            replaced = True
            break
        if stripped.startswith("- id:"):
            break
    if not replaced:
        raise AssertionError("no authority_sha256 line found for " + event_id)
    fx.write(PROGRESS, "\n".join(lines))
    return zeroed


def observe_t16(outcome):
    record = {"outcome": outcome, "transition": "T16", "fault_name": T16_FAULT, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        observer = ef.FixtureObserver()
        if outcome == "success":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            code, envelope = re_review_run(fx, event_id)
            result = envelope.get("result") or {}
            record.update(
                state="fixed", operation="verify-re-review", event_id=event_id, source_event=source,
                exit_code=code, result=result,
                fixed_fingerprints=result.get("fixed_fingerprints"),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
                source_inventory=inventory_of(fx, source), inventory=inventory_of(fx, event_id),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        elif outcome == "forced-failure":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            before_ledger = fx.ledger_bytes()
            before_dispositions = dispositions_of(fx)
            before_counts = counts_of(fx)
            before_digest = result_digest(fx, event_id)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    re_review_run(fx, event_id)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("the fix-verification interruption did not fire")
            record.update(
                state="interrupted-before-replace", mechanism_fired=True, event_id=event_id,
                source_event=source, operation="verify-re-review/replace_ledger",
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                dispositions_unchanged=dispositions_of(fx) == before_dispositions,
                counts_unchanged=counts_of(fx) == before_counts,
                result_unchanged=result_digest(fx, event_id) == before_digest,
                dispositions=dispositions_of(fx), counts=counts_of(fx),
                inventory=inventory_of(fx, event_id), source_inventory=inventory_of(fx, source),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        elif outcome == "rerun":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    re_review_run(fx, event_id)
            except ef.Cancelled:
                pass
            else:
                raise AssertionError("the re-review interruption did not fire")
            record["interrupted_fixed_rows"] = [row for row in dispositions_of(fx) if row.get("status") == "fixed"]
            first_code, first = re_review_run(fx, event_id)
            second_code, second = re_review_run(fx, event_id)
            record.update(
                state="fixed-once", mechanism_fired=True, event_id=event_id, source_event=source,
                operation="verify-re-review/replace_ledger",
                first_exit=first_code, first=first.get("result"),
                second_exit=second_code, second_reused=second.get("reused"), second=second.get("result"),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
                source_inventory=inventory_of(fx, source),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        elif outcome == "compensation":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            before_digest = result_digest(fx, event_id)
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    re_review_run(fx, event_id)
                except ef.Cancelled:
                    pass
            record.update(
                state="re-review-immutable", mechanism_fired=True, event_id=event_id, source_event=source,
                operation="verify-re-review/replace_ledger",
                result_unchanged=result_digest(fx, event_id) == before_digest,
                source_inventory=inventory_of(fx, source), inventory=inventory_of(fx, event_id),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        elif outcome == "headless":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            record["zeroed_authority_sha256"] = zero_authority_digest(fx, event_id)
            code, envelope = re_review_run(fx, event_id)
            record.update(
                state="authority-invalid", operation="verify-re-review", event_id=event_id, source_event=source,
                exit_code=code, diagnostic=envelope.get("diagnostic"), detail=envelope.get("detail"),
                row_authority_sha256=unbound(fx.event(event_id)["authority_sha256"]),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        elif outcome == "abort":
            source, event_id = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    re_review_run(fx, event_id)
            except ef.Cancelled as exc:
                record["before_fixed"] = str(exc)
            else:
                raise AssertionError("cancellation before the fixed replace did not fire")
            record["first_dispositions"] = dispositions_of(fx)
            record["first_rows_absent"] = record["first_dispositions"] == []
            record["first_resume_exit"] = re_review_run(fx, event_id)[0]
            record["first_resume_fixed"] = sorted(
                row["fingerprint"] for row in dispositions_of(fx) if row.get("status") == "fixed"
            )
            second_source, second_event = re_review_pair(fx, observer, T16_SOURCE_FINDINGS)
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    re_review_run(fx, second_event)
            except ef.Cancelled as exc:
                record["after_fixed"] = str(exc)
            else:
                raise AssertionError("cancellation after the fixed replace did not fire")
            record.update(
                state="aborted-then-fixed", mechanism_fired=True, event_id=second_event,
                source_event=second_source, operation="verify-re-review/replace_ledger",
                second_rows=sorted(
                    row["fingerprint"] for row in dispositions_of(fx) if row.get("status") == "fixed"
                ),
                second_resume_exit=re_review_run(fx, second_event)[0],
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
            record["fixed_rows"] = [row for row in record["dispositions"] if row.get("status") == "fixed"]
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T16_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T16_STATES = {
    "success": "fixed",
    "forced-failure": "interrupted-before-replace",
    "rerun": "fixed-once",
    "compensation": "re-review-immutable",
    "headless": "authority-invalid",
    "abort": "aborted-then-fixed",
}


# T17: the review gate is fail-closed on independent custody -----------------

T17_FAULT = "before-gate-replace"


@contextmanager
def counting_replace(module):
    """Count replace_ledger calls; the real writer still runs."""
    real = getattr(module, "replace_ledger")
    calls = []

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    setattr(module, "replace_ledger", counted)
    try:
        yield calls
    finally:
        setattr(module, "replace_ledger", real)


def human_fixture():
    """A plan-phase fixture whose plan carries a USER-gated row."""
    return ef.EventFixture(phase="plan", human=True)


def human_clean_event(fx, observer, approve=True, restore=True):
    """A completed human-class clean event; approval and restore are optional.

    Approval, when requested, is consumed before completion so the event's
    authority carries a consumed USER approval.
    """
    event_id, handle, _ = sealed_event(fx, observer, human=approve)
    if restore:
        fx.restore(event_id, RESTORED)
    return event_id, handle


def observe_t17(outcome):
    record = {"outcome": outcome, "transition": "T17", "fault_name": T17_FAULT, "mechanism_fired": False}
    fx = human_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        observer = ef.FixtureObserver()
        if outcome == "success":
            event_id, _ = human_clean_event(fx, observer)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            with counting_replace(ef.events) as calls:
                set_code, set_envelope = gate_run(fx, "set-gate", event_id)
                verify_code, verify_envelope = gate_run(fx, "verify-gate", event_id)
            record.update(
                state="custody-unproved", operation="set-gate", event_id=event_id,
                set_exit=set_code, set_diagnostic=set_envelope.get("diagnostic"),
                set_detail=set_envelope.get("detail"),
                verify_exit=verify_code, verify_diagnostic=verify_envelope.get("diagnostic"),
                verify_detail=verify_envelope.get("detail"),
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
                approval_state=unbound(fx.event(event_id)["approval_state"]),
                result_relative=result_relative(fx, event_id),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
        elif outcome == "forced-failure":
            event_id, _ = human_clean_event(fx, observer)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            with counting_replace(ef.events) as calls:
                try:
                    with interrupting_before(ef.events, "replace_ledger"):
                        code, envelope = gate_run(fx, "set-gate", event_id)
                except ef.Cancelled as exc:
                    record["cancelled"] = str(exc)
                    code, envelope = None, {}
                else:
                    record["cancelled"] = None
            record.update(
                state="no-ledger-write", operation="set-gate", event_id=event_id,
                exit_code=code, diagnostic=envelope.get("diagnostic"), detail=envelope.get("detail"),
                fault_never_reached=record["cancelled"] is None,
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
            )
        elif outcome == "rerun":
            event_id, _ = human_clean_event(fx, observer)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            with counting_replace(ef.events) as calls:
                set_code, set_envelope = gate_run(fx, "set-gate", event_id)
                verify_code, verify_envelope = gate_run(fx, "verify-gate", event_id)
                again_code, again_envelope = gate_run(fx, "set-gate", event_id)
            record.update(
                state="no-ledger-write", operation="set-gate", event_id=event_id,
                set_exit=set_code, set_diagnostic=set_envelope.get("diagnostic"),
                verify_exit=verify_code, verify_diagnostic=verify_envelope.get("diagnostic"),
                again_exit=again_code, again_diagnostic=again_envelope.get("diagnostic"),
                diagnostics_agree=len({
                    set_envelope.get("diagnostic"), verify_envelope.get("diagnostic"),
                    again_envelope.get("diagnostic"),
                }) == 1,
                reused=any(envelope.get("reused") for envelope in (set_envelope, verify_envelope, again_envelope)),
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
            )
        elif outcome == "compensation":
            event_id, _ = human_clean_event(fx, observer)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            set_code, set_envelope = gate_run(fx, "set-gate", event_id)
            with counting_replace(ef.events) as calls:
                verify_code, verify_envelope = gate_run(fx, "verify-gate", event_id)
            record.update(
                state="prior-gate-retained", operation="set-gate", event_id=event_id,
                set_exit=set_code, set_diagnostic=set_envelope.get("diagnostic"),
                verify_exit=verify_code, verify_diagnostic=verify_envelope.get("diagnostic"),
                diagnostics_agree=set_envelope.get("diagnostic") == verify_envelope.get("diagnostic"),
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
            )
        elif outcome == "headless":
            event_id, _ = human_clean_event(fx, observer, approve=False, restore=False)
            row = fx.event(event_id)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            with counting_replace(ef.events) as calls:
                code, envelope = gate_run(fx, "set-gate", event_id, restored="verification/absent")
            record.update(
                state="approval-required", operation="set-gate", event_id=event_id,
                exit_code=code, diagnostic=envelope.get("diagnostic"), detail=envelope.get("detail"),
                approval_state=unbound(row["approval_state"]),
                approval_requests=unbound(row["approval_requests"]),
                restored="verification/absent",
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
            )
        elif outcome == "abort":
            event_id, _ = human_clean_event(fx, observer)
            before_gate = gate_of(fx)
            before_ledger = fx.ledger_bytes()
            with counting_replace(ef.events) as calls:
                try:
                    with interrupting_after(ef.events, "replace_ledger"):
                        first_code, first = gate_run(fx, "set-gate", event_id)
                except ef.Cancelled as exc:
                    record["after_gate"] = str(exc)
                    first_code, first = None, {}
                else:
                    record["after_gate"] = None
            record.update(
                state="no-ledger-write", operation="set-gate", event_id=event_id,
                first_exit=first_code, first_diagnostic=first.get("diagnostic"),
                fault_never_reached=record["after_gate"] is None,
                gate=gate_of(fx), gate_unchanged=gate_of(fx) == before_gate,
                ledger_unchanged=fx.ledger_bytes() == before_ledger,
                replace_ledger_calls=len(calls),
                dispositions=dispositions_of(fx), counts=counts_of(fx),
            )
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T17_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T17_STATES = {
    "success": "custody-unproved",
    "forced-failure": "no-ledger-write",
    "rerun": "no-ledger-write",
    "compensation": "prior-gate-retained",
    "headless": "approval-required",
    "abort": "no-ledger-write",
}


# __REST__

# T17 cannot fire its fault in U2.3: set-gate fails closed with custody-unproved
# before any ledger replacement (docs/deviations/2026-09-24-review-gate-custody-fail-closed.md).
ROWS = {
    "T8": (observe_t8, T8_OUTCOMES, T8_STATES, T8_FAULT, True),
    "T15": (observe_t15, T15_OUTCOMES, T15_STATES, T15_FAULT, True),
    "T16": (observe_t16, T16_OUTCOMES, T16_STATES, T16_FAULT, True),
    "T17": (observe_t17, T17_OUTCOMES, T17_STATES, T17_FAULT, False),
}


NO_GATE = {"event_id": None, "head": None}
BOTH_FIXED = ["FX1", "FX2"]
# Outcome-specific observable facts. Each row asserts its own durable state, so an
# outcome that falls through to another outcome's branch fails here.
EXPECTED = {
    "T8": {
        "success": {"row_state": "complete", "outcome_value": "clean", "digest_matches": True,
                    "authority_owned": True, "authority_sealed": "observer-authority/v1"},
        "forced-failure": {"row_state": "started", "row_outcome": None, "row_authority_path": None,
                           "result_published": True, "ledger_unchanged": True},
        "rerun": {"first_exit": 0, "first_reused": False, "second_reused": True, "advanced_reused": True,
                  "digest_matches": True, "digest_stable": True, "authority_owned": True},
        "compensation": {"conflict": "review-event-conflict", "conflict_exit": 1, "row_state": "started",
                         "invented_state": False, "result_bytes_retained": True, "authority_owned": False},
        "headless": {"gate_diagnostic": "approval-required", "gate_exit": 1, "row_state": "complete",
                     "row_outcome": "clean", "gate": NO_GATE},
        "abort": {"first_final_state": "complete", "second_row_state": "complete", "second_digest_matches": True,
                  "first_row": {"outcome": None, "result_sha256": None, "state": "started"}},
    },
    "T15": {
        "success": {"status": "deferred", "resolved_by": "standalone:fx:1"},
        "forced-failure": {"ledger_unchanged": True, "dispositions_unchanged": True, "counts_unchanged": True, "row": None},
        "rerun": {"interrupted_row": None, "first_exit": 0, "first_reused": False, "second_reused": True,
                  "third": "disposition-conflict", "third_exit": 1},
        "compensation": {"ledger_bytes_retained": True, "source_finding_retained": True, "fx1_row_absent": True,
                         "conflict": "disposition-conflict", "conflict_exit": 1,
                         "first_reason_retained": "Deferred pending an owning issue."},
        "headless": {"status": "deferred", "gate_diagnostic": "finding-actionable", "gate_exit": 1, "gate": NO_GATE},
        "abort": {"first_row_absent": True, "first_ledger_unchanged": True, "first_resume_exit": 0,
                  "second_status": "deferred"},
    },
    "T16": {
        "success": {"fixed_fingerprints": BOTH_FIXED},
        "forced-failure": {"fixed_rows": [], "ledger_unchanged": True, "dispositions_unchanged": True,
                           "counts_unchanged": True, "result_unchanged": True},
        "rerun": {"interrupted_fixed_rows": [], "first_exit": 0, "second_exit": 0, "second_reused": True},
        "compensation": {"fixed_rows": [], "result_unchanged": True},
        "headless": {"diagnostic": "authority-invalid", "exit_code": 1, "fixed_rows": []},
        "abort": {"first_rows_absent": True, "first_resume_fixed": BOTH_FIXED, "second_rows": BOTH_FIXED},
    },
    "T17": {
        "success": {"set_diagnostic": "custody-unproved", "verify_diagnostic": "custody-unproved",
                    "approval_state": "consumed", "gate": NO_GATE},
        "forced-failure": {"diagnostic": "custody-unproved", "fault_never_reached": True, "gate": NO_GATE},
        "rerun": {"set_diagnostic": "custody-unproved", "again_diagnostic": "custody-unproved",
                  "verify_diagnostic": "custody-unproved", "gate": NO_GATE},
        "compensation": {"set_diagnostic": "custody-unproved", "verify_diagnostic": "custody-unproved", "gate": NO_GATE},
        "headless": {"diagnostic": "approval-required", "approval_state": None, "gate": NO_GATE},
        "abort": {"first_diagnostic": "custody-unproved", "fault_never_reached": True, "gate": NO_GATE},
    },
}
T17_EVERY_OUTCOME = {"gate_unchanged": True, "ledger_unchanged": True, "replace_ledger_calls": 0}

class MatrixRow(unittest.TestCase):
    """Shared assertions for every matrix row."""

    def run_row(self, name):
        observe, outcomes, states, fault, fires = ROWS[name]
        seen = []
        for outcome in outcomes:
            record = observe(outcome)
            seen.append(record["outcome"])
            context = name + "/" + outcome
            self.assertEqual(record["state"], states[outcome], context)
            self.assertEqual(record["transition"], name, context)
            self.assertEqual(record["fault_name"], fault, context)
            self.assertIn("operation", record, context)
            wanted = dict(EXPECTED[name][outcome])
            if name == "T17":
                wanted.update(T17_EVERY_OUTCOME)
            for key, value in wanted.items():
                self.assertIn(key, record, context + " lacks " + key)
                self.assertEqual(record[key], value, context + " " + key)
            if name == "T16" and outcome in ("success", "rerun", "abort"):
                self.assertEqual([row["fingerprint"] for row in record["fixed_rows"]], BOTH_FIXED, context)
            if fires and outcome in FAULT_OUTCOMES:
                self.assertTrue(record["mechanism_fired"], context)
            else:
                self.assertFalse(record["mechanism_fired"], context)
        self.assertEqual(tuple(seen), outcomes, name)


class MatrixT8(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T8")


class MatrixT15(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T15")


class MatrixT16(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T16")


class MatrixT17(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T17")


def matrix_main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", required=True, choices=tuple(sorted(ROWS)))
    parser.add_argument("--outcome", required=True, choices=("all", "forced-failure"))
    args = parser.parse_args(argv)
    observe, outcomes = ROWS[args.matrix][:2]
    selected = outcomes if args.outcome == "all" else ("forced-failure",)
    try:
        for outcome in selected:
            print(json.dumps(observe(outcome), sort_keys=True, default=str))
    except AssertionError as exc:
        print("FAIL: [reproducible-evidence] matrix " + args.matrix + ": " + str(exc), file=sys.stderr)
        return 1
    print("PASS: [reproducible-evidence] matrix " + args.matrix + " outcomes=" + ",".join(selected))
    return 0


if __name__ == "__main__":
    if "--matrix" in sys.argv[1:]:
        raise SystemExit(matrix_main(sys.argv[1:]))
    unittest.main()
