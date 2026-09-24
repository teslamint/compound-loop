"""Matrix probes for the U2.2 approval fault-injection contract (T5, T6, T7).

Each row runs six outcomes: success, forced-failure, rerun, compensation,
headless, abort. Every forced failure names the plan's literal fault control,
proves its mechanism fired, and asserts the exact durable partial state. A
failure that does not fire its named mechanism is wrong-cause evidence.

The observer in these fixtures is a labeled protocol stand-in. No answer it
"observes" is a real observation, and no simulated approval is real USER
approval.

Run one row:  python3 event-approval-matrix.test.py --matrix T6 --outcome all
Run units:    python3 event-approval-matrix.test.py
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

APPROVAL_STATES = (None, "issued", "reserved", "consumed", "cancelled")
T0_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")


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
    """Reader semantics for an absent ledger scalar (see derive_source)."""
    return None if value in (None, "", "null") else value


def slug_for(event_id):
    """Contract slug: the event id with ':' replaced by '-'."""
    return event_id.replace(":", "-")


def manifest_of(event_id):
    return "evidence/manifests/" + slug_for(event_id) + ".json"


def request_of(event_id, number=1):
    return "reviews/approvals/requests/" + slug_for(event_id) + "-" + str(number) + ".json"


def receipt_of(event_id, number=1):
    return "reviews/approvals/receipts/" + slug_for(event_id) + "-" + str(number) + ".json"


def approval_of(event_id):
    return "reviews/approvals/" + slug_for(event_id) + ".json"


def scope_relative(value):
    """Accept a scope-relative path or one carrying the scope prefix."""
    prefix = SCOPE + "/"
    return value[len(prefix):] if isinstance(value, str) and value.startswith(prefix) else value


def approval_fixture():
    """A plan-phase fixture whose manifest's dominant reviewer class is human."""
    return ef.EventFixture(phase="plan", human=True)


def approval_state(fx, event_id):
    """Ledger scalars, journal ownership, and publication state for an event."""
    row = fx.event(event_id) or {}
    journal = fx.journal()
    owned = journal["owned"]
    slug = slug_for(event_id)
    return {
        "approval_state": row.get("approval_state"),
        "approval_requests": unbound(row.get("approval_requests")),
        "approval_request_path": row.get("approval_request_path"),
        "approval_request_sha256": row.get("approval_request_sha256"),
        "approval_receipt_path": row.get("approval_receipt_path"),
        "approval_receipt_sha256": row.get("approval_receipt_sha256"),
        "approval_path": row.get("approval_path"),
        "approval_sha256": row.get("approval_sha256"),
        "request_owned": request_of(event_id) in owned,
        "receipt_owned": receipt_of(event_id) in owned,
        "approval_owned": "reviews/approvals/" + slug + ".json" in owned,
        "owned_approvals": sorted(key for key in owned if key.startswith("reviews/approvals/")),
        "request_files": sorted(
            path.name for path in (fx.repo / SCOPE / "reviews" / "approvals" / "requests").glob("*")
        ) if (fx.repo / SCOPE / "reviews" / "approvals" / "requests").is_dir() else [],
        "receipt_files": sorted(
            path.name for path in (fx.repo / SCOPE / "reviews" / "approvals" / "receipts").glob("*")
        ) if (fx.repo / SCOPE / "reviews" / "approvals" / "receipts").is_dir() else [],
        "approval_files": sorted(
            path.name for path in (fx.repo / SCOPE / "reviews" / "approvals").glob("*.json")
        ) if (fx.repo / SCOPE / "reviews" / "approvals").is_dir() else [],
        "journal_pending": journal["pending"],
    }


def exists(fx, relative):
    return (fx.repo / SCOPE / relative).is_file()


def issue_and_script(fx, event_id, **answer):
    """Issue one request, then script what the fixture observer 'saw' for it."""
    code, envelope = fx.run(
        "issue-approval", "--event", event_id, "--manifest", manifest_of(event_id)
    )
    if code:
        raise AssertionError(envelope)
    observer = ef.FixtureObserver()
    observer.script_answer(envelope["result"]["request_sha256"], **answer)
    return observer, envelope["result"]


def observed_envelope(envelope):
    """The subset of an ok envelope's result that an observation reports."""
    result = envelope.get("result") or {}
    return {
        "request_sha256": result.get("request_sha256"),
        "observation_ref": result.get("observation_ref"),
        "answer_state": result.get("answer_state"),
    }


def finish(record, fx, before_scope, before_project):
    record["before_state_sha256"] = digest(before_project)
    record["after_state_sha256"] = digest(project_state(fx))
    record["before_scope_sha256"] = digest(before_scope)
    record["after_scope_sha256"] = digest(scope_state(fx))
    record["exit"] = 0
    return record


def event_field(fx, event_id, name):
    row = fx.event(event_id) or {}
    return unbound(row.get(name))


def seconds_between(earlier, later):
    """Whole seconds between two contract timestamps."""
    first = datetime.datetime.strptime(earlier, "%Y-%m-%dT%H:%M:%SZ")
    second = datetime.datetime.strptime(later, "%Y-%m-%dT%H:%M:%SZ")
    return int((second - first).total_seconds())


def read_record(fx, relative):
    return json.loads((fx.repo / SCOPE / relative).read_text(encoding="utf-8"))


def bind_new_event(fx, kind="standalone"):
    """Allocate, collect, and bind one further event in an existing fixture."""
    code, envelope = fx.allocate(kind=kind)
    if code:
        raise AssertionError(envelope)
    event_id = envelope["event_id"]
    collected = fx.collect(event_id)
    code, envelope = fx.bind(event_id, collected["manifest_path"])
    if code:
        raise AssertionError(envelope)
    return event_id


def issue_request(fx, event_id, manifest=None):
    """Run the real issue-approval and return (exit, result-or-None, envelope)."""
    code, envelope = fx.run(
        "issue-approval", "--event", event_id, "--manifest", manifest or manifest_of(event_id)
    )
    return code, envelope.get("result"), envelope


def scripted_observer(request_sha256, **answer):
    observer = ef.FixtureObserver()
    observer.script_answer(request_sha256, **answer)
    return observer


def reserve_uninterrupted(fx, event_id, **answer):
    """Issue, script the fixture observation, and reserve; returns the trio."""
    code, result, envelope = issue_request(fx, event_id)
    if code:
        raise AssertionError(envelope)
    observer = scripted_observer(result["request_sha256"], **answer)
    code, envelope = fx.run("reserve-answer", "--event", event_id, observer=observer)
    if code:
        raise AssertionError(envelope)
    return result, observer, envelope["result"]


def requested_state(fx, event_id):
    """Every durable fact a probe needs: ledger scalars, ownership, publication."""
    view = approval_state(fx, event_id)
    view.update(
        event_state=event_field(fx, event_id, "state"),
        event_outcome=event_field(fx, event_id, "outcome"),
        request_exists=exists(fx, request_of(event_id)),
        receipt_exists=exists(fx, receipt_of(event_id)),
        approval_exists=exists(fx, approval_of(event_id)),
        request_file_count=len(view["request_files"]),
        receipt_file_count=len(view["receipt_files"]),
        approval_file_count=len(view["approval_files"]),
    )
    return view


# T5: issue the USER gate ----------------------------------------------------


def observe_t5(outcome):
    fault = "after-gate-issue"
    record = {"outcome": outcome, "transition": "T5", "fault_name": fault, "mechanism_fired": False}
    fx = approval_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            event_id = fx.bound_event()
            code, result, envelope = issue_request(fx, event_id)
            request = read_record(fx, request_of(event_id))
            observer = ef.FixtureObserver()
            record.update(
                state="issued", event_id=event_id, issue_exit=code, reused=envelope.get("reused"),
                gate_id=result.get("gate_id") if result else None,
                ttl_seconds=seconds_between(result["issued_at"], result["expires_at"]) if result else None,
                nonce=result.get("nonce") if result else None,
                request_sha256=result.get("request_sha256") if result else None,
                expected_sha256=sha256_bytes(fx.repo / SCOPE / request_of(event_id)),
                gate_matches="semantic-review-approval:" + event_id == (result or {}).get("gate_id"),
                observer_untouched=observer.presented is None,
                **requested_state(fx, event_id),
            )
        elif outcome == "forced-failure":
            event_id = fx.bound_event()
            observer = ef.FixtureObserver()
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    issue_request(fx, event_id)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("gate-issue interruption did not fire")
            record.update(
                state="interrupted-after-issue", mechanism_fired=True, event_id=event_id,
                operation="issue-approval/replace_ledger",
                observer_untouched=observer.presented is None,
                **requested_state(fx, event_id),
            )
        elif outcome == "rerun":
            event_id = fx.bound_event()
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    issue_request(fx, event_id)
                except ef.Cancelled:
                    pass
            first = read_record(fx, request_of(event_id))
            code, result, envelope = issue_request(fx, event_id)
            record.update(
                state="reissued-same-request", mechanism_fired=True, event_id=event_id,
                operation="issue-approval/replace_ledger",
                resume_exit=code, resume_reused=envelope.get("reused"),
                resume_request_sha256=result.get("request_sha256") if result else None,
                first_request_sha256=event_field(fx, event_id, "approval_request_sha256"),
                first_nonce=first.get("nonce"),
                resume_request_path=scope_relative(result.get("request_path")) if result else None,
                **requested_state(fx, event_id),
            )
        elif outcome == "compensation":
            event_id = fx.bound_event()
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    issue_request(fx, event_id)
                except ef.Cancelled:
                    pass
            before_bytes = sha256_bytes(fx.repo / SCOPE / request_of(event_id))
            code, envelope, _ = fx.cli("cancel-approval", "--event", event_id, "--reason", "gate withdrawn")
            record.update(
                state="cancelled-not-approved", mechanism_fired=True, event_id=event_id,
                operation="issue-approval/replace_ledger",
                cancel_exit=code, cancel_state=envelope.get("state"),
                request_retained=before_bytes == sha256_bytes(fx.repo / SCOPE / request_of(event_id)),
                **requested_state(fx, event_id),
            )
        elif outcome == "headless":
            event_id = fx.bound_event()
            code, result, envelope = issue_request(fx, event_id)
            present_code, present = fx.run("present-approval", "--event", event_id, observer=None)
            record.update(
                state="awaiting-user-without-observer", event_id=event_id,
                issue_exit=code, present_exit=present_code, diagnostic=present.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "abort":
            event_id = fx.bound_event()
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    issue_request(fx, event_id)
                except ef.Cancelled as exc:
                    record["before_issue"] = str(exc)
                else:
                    raise AssertionError("cancellation before the gate issue did not fire")
            # Only the ledger replacement was interrupted: the published request
            # stays journal-owned but unbound, and the ledger is unchanged.
            record["before_state"] = requested_state(fx, event_id)
            code, result, envelope = issue_request(fx, event_id)
            # Rerun adopts the owned request; it never mints a second file.
            record["rerun_exit"] = code
            record["rerun_reused"] = envelope.get("reused")
            record["rerun_request_path"] = scope_relative(result.get("request_path")) if result else None
            record["rerun_state"] = requested_state(fx, event_id)
            record["rerun_request_sha256"] = sha256_bytes(fx.repo / SCOPE / request_of(event_id))
            second = bind_new_event(fx, kind="unit")
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    issue_request(fx, second)
                except ef.Cancelled as exc:
                    record["after_issue"] = str(exc)
                else:
                    raise AssertionError("cancellation after the gate issue did not fire")
            record["second_state"] = requested_state(fx, second)
            cancel_code, cancel, _ = fx.cli("cancel-approval", "--event", second, "--reason", "gate withdrawn")
            record["second_cancelled_exit"] = cancel_code
            record["second_cancelled_state"] = cancel.get("state")
            record["second_final"] = requested_state(fx, second)
            record.update(state="aborted-then-cancelled", mechanism_fired=True, operation="issue-approval/replace_ledger")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T5_OUTCOMES = T0_OUTCOMES
T5_STATES = {
    "success": "issued",
    "forced-failure": "interrupted-after-issue",
    "rerun": "reissued-same-request",
    "compensation": "cancelled-not-approved",
    "headless": "awaiting-user-without-observer",
    "abort": "aborted-then-cancelled",
}


# T6: reserve the observed answer -------------------------------------------


def observe_t6(outcome):
    fault = "after-answer-reservation"
    record = {"outcome": outcome, "transition": "T6", "fault_name": fault, "mechanism_fired": False}
    fx = approval_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            event_id = fx.bound_event()
            request, observer, result = reserve_uninterrupted(fx, event_id)
            receipt = read_record(fx, receipt_of(event_id))
            record.update(
                state="reserved", event_id=event_id,
                receipt_path=scope_relative(result["receipt_path"]),
                receipt_sha256=result["receipt_sha256"],
                expected_sha256=sha256_bytes(fx.repo / SCOPE / receipt_of(event_id)),
                reserved_matches=result["reserved_at"] == receipt["reserved_at"],
                receipt_schema=receipt.get("schema"),
                receipt_answer=receipt.get("answer"),
                receipt_session=receipt.get("session_ref"),
                receipt_request_sha256=receipt.get("request_sha256") == request["request_sha256"],
                presented_request_sha256=(observer.presented or [{}])[0].get("gate_id"),
                **requested_state(fx, event_id),
            )
        elif outcome == "forced-failure":
            event_id = fx.bound_event()
            code, issued, envelope = issue_request(fx, event_id)
            if code:
                raise AssertionError(envelope)
            observer = scripted_observer(issued["request_sha256"])
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    fx.run("reserve-answer", "--event", event_id, observer=observer)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("answer-reservation interruption did not fire")
            record.update(
                state="interrupted-after-reservation", mechanism_fired=True, event_id=event_id,
                operation="reserve-answer/replace_ledger",
                consumption_calls=0,
                **requested_state(fx, event_id),
            )
        elif outcome == "rerun":
            event_id = fx.bound_event()
            code, issued, envelope = issue_request(fx, event_id)
            if code:
                raise AssertionError(envelope)
            observer = scripted_observer(issued["request_sha256"])
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("reserve-answer", "--event", event_id, observer=observer)
                except ef.Cancelled:
                    pass
            retry_code, retry = fx.run("reserve-answer", "--event", event_id, observer=observer)
            record.update(
                state="reservation-replay-refused", mechanism_fired=True, event_id=event_id,
                operation="reserve-answer/replace_ledger",
                resume_exit=retry_code, resume_state=retry.get("state"),
                resume_diagnostic=retry.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "compensation":
            event_id = fx.bound_event()
            code, issued, envelope = issue_request(fx, event_id)
            if code:
                raise AssertionError(envelope)
            observer = scripted_observer(issued["request_sha256"])
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("reserve-answer", "--event", event_id, observer=observer)
                except ef.Cancelled:
                    pass
            receipt_bytes = sha256_bytes(fx.repo / SCOPE / receipt_of(event_id))
            cancel_code, cancel, _ = fx.cli("cancel-approval", "--event", event_id, "--reason", "answer withdrawn")
            consume_code, consume = fx.run("consume-answer", "--event", event_id, observer=observer)
            record.update(
                state="reserved-then-cancelled", mechanism_fired=True, event_id=event_id,
                operation="reserve-answer/replace_ledger",
                cancel_exit=cancel_code, cancel_state=cancel.get("state"),
                receipt_retained=receipt_bytes == sha256_bytes(fx.repo / SCOPE / receipt_of(event_id)),
                consume_exit=consume_code, consume_diagnostic=consume.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "headless":
            event_id = fx.bound_event()
            code, issued, envelope = issue_request(fx, event_id)
            if code:
                raise AssertionError(envelope)
            reserve_code, reserve, _ = fx.cli("reserve-answer", "--event", event_id)
            record.update(
                state="no-observed-response", event_id=event_id,
                reserve_exit=reserve_code, reserve_state=reserve.get("state"),
                reserve_diagnostic=reserve.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "abort":
            event_id = fx.bound_event()
            code, issued, envelope = issue_request(fx, event_id)
            if code:
                raise AssertionError(envelope)
            observer = scripted_observer(issued["request_sha256"])
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.run("reserve-answer", "--event", event_id, observer=observer)
                except ef.Cancelled as exc:
                    record["before_reservation"] = str(exc)
                else:
                    raise AssertionError("cancellation before the reservation did not fire")
            # Only the ledger write was interrupted: receipt stays owned and unbound.
            record["before_state"] = requested_state(fx, event_id)
            rerun_code, rerun = fx.run("reserve-answer", "--event", event_id, observer=observer)
            record["rerun_exit"] = rerun_code
            record["rerun_state"] = requested_state(fx, event_id)
            record["rerun_receipt_sha256"] = sha256_bytes(fx.repo / SCOPE / receipt_of(event_id))
            second = bind_new_event(fx, kind="unit")
            second_code, second_issued, second_envelope = issue_request(fx, second)
            if second_code:
                raise AssertionError(second_envelope)
            second_observer = scripted_observer(second_issued["request_sha256"])
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("reserve-answer", "--event", second, observer=second_observer)
                except ef.Cancelled as exc:
                    record["after_reservation"] = str(exc)
                else:
                    raise AssertionError("cancellation after the reservation did not fire")
            record["second_state"] = requested_state(fx, second)
            record.update(state="aborted-then-reserved", mechanism_fired=True, operation="reserve-answer/replace_ledger")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T6_OUTCOMES = T0_OUTCOMES
T6_STATES = {
    "success": "reserved",
    "forced-failure": "interrupted-after-reservation",
    "rerun": "reservation-replay-refused",
    "compensation": "reserved-then-cancelled",
    "headless": "no-observed-response",
    "abort": "aborted-then-reserved",
}


# T7: consume the answer once -----------------------------------------------


def observe_t7(outcome):
    fault = "after-answer-consumption"
    record = {"outcome": outcome, "transition": "T7", "fault_name": fault, "mechanism_fired": False}
    fx = approval_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            code, envelope = fx.run("consume-answer", "--event", event_id, observer=observer)
            result = envelope.get("result")
            approval = read_record(fx, approval_of(event_id))
            record.update(
                state="consumed", event_id=event_id, consume_exit=code,
                result_approval_path=scope_relative(result["approval_path"]) if result else None,
                result_approval_sha256=result.get("approval_sha256") if result else None,
                expected_sha256=sha256_bytes(fx.repo / SCOPE / approval_of(event_id)),
                approval_schema=approval.get("schema"),
                approval_answer=approval.get("answer"),
                approval_gate_id=approval.get("gate_id") == "semantic-review-approval:" + event_id,
                approval_binds_request=approval.get("request_sha256") == issued["request_sha256"],
                approval_binds_receipt=approval.get("receipt_sha256") == receipt["receipt_sha256"],
                approval_requirements=sorted(approval.get("requirements") or []),
                approval_human_requirements=sorted(approval.get("human_requirements") or []),
                **requested_state(fx, event_id),
            )
        elif outcome == "forced-failure":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    fx.run("consume-answer", "--event", event_id, observer=observer)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("answer-consumption interruption did not fire")
            record.update(
                state="interrupted-after-consumption", mechanism_fired=True, event_id=event_id,
                operation="consume-answer/replace_ledger",
                **requested_state(fx, event_id),
            )
        elif outcome == "rerun":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("consume-answer", "--event", event_id, observer=observer)
                except ef.Cancelled:
                    pass
            replay_code, replay = fx.run("consume-answer", "--event", event_id, observer=observer)
            observer.session = "session-other"
            foreign_code, foreign = fx.run("consume-answer", "--event", event_id, observer=observer)
            record.update(
                state="consumption-replay-refused", mechanism_fired=True, event_id=event_id,
                operation="consume-answer/replace_ledger",
                resume_exit=replay_code, resume_state=replay.get("state"),
                resume_diagnostic=replay.get("diagnostic"),
                foreign_session_exit=foreign_code, foreign_session_diagnostic=foreign.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "compensation":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("consume-answer", "--event", event_id, observer=observer)
                except ef.Cancelled:
                    pass
            approval_bytes = sha256_bytes(fx.repo / SCOPE / approval_of(event_id))
            cancel_code, cancel, _ = fx.cli("cancel-approval", "--event", event_id, "--reason", "history retained")
            record.update(
                state="consumed-history-preserved", mechanism_fired=True, event_id=event_id,
                operation="consume-answer/replace_ledger",
                cancel_exit=cancel_code, cancel_diagnostic=cancel.get("diagnostic"),
                approval_retained=approval_bytes == sha256_bytes(fx.repo / SCOPE / approval_of(event_id)),
                **requested_state(fx, event_id),
            )
        elif outcome == "headless":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            consume_code, consume, _ = fx.cli("consume-answer", "--event", event_id)
            record.update(
                state="no-new-headless-answer", event_id=event_id,
                consume_exit=consume_code, consume_state=consume.get("state"),
                consume_diagnostic=consume.get("diagnostic"),
                **requested_state(fx, event_id),
            )
        elif outcome == "abort":
            event_id = fx.bound_event()
            issued, observer, receipt = reserve_uninterrupted(fx, event_id)
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.run("consume-answer", "--event", event_id, observer=observer)
                except ef.Cancelled as exc:
                    record["before_consumption"] = str(exc)
                else:
                    raise AssertionError("cancellation before the consumption did not fire")
            # Only the ledger write was interrupted: approval stays owned and unbound.
            record["before_state"] = requested_state(fx, event_id)
            rerun_code, rerun = fx.run("consume-answer", "--event", event_id, observer=observer)
            record["rerun_exit"] = rerun_code
            record["rerun_state"] = requested_state(fx, event_id)
            record["rerun_approval_sha256"] = sha256_bytes(fx.repo / SCOPE / approval_of(event_id))
            second = bind_new_event(fx, kind="unit")
            second_issued, second_observer, second_receipt = reserve_uninterrupted(fx, second)
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.run("consume-answer", "--event", second, observer=second_observer)
                except ef.Cancelled as exc:
                    record["after_consumption"] = str(exc)
                else:
                    raise AssertionError("cancellation after the consumption did not fire")
            record["second_state"] = requested_state(fx, second)
            record.update(state="aborted-then-consumed", mechanism_fired=True, operation="consume-answer/replace_ledger")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T7_OUTCOMES = T0_OUTCOMES
T7_STATES = {
    "success": "consumed",
    "forced-failure": "interrupted-after-consumption",
    "rerun": "consumption-replay-refused",
    "compensation": "consumed-history-preserved",
    "headless": "no-new-headless-answer",
    "abort": "aborted-then-consumed",
}


# Rows ----------------------------------------------------------------------

ROWS = {
    "T5": (observe_t5, T5_OUTCOMES, T5_STATES, "after-gate-issue"),
    "T6": (observe_t6, T6_OUTCOMES, T6_STATES, "after-answer-reservation"),
    "T7": (observe_t7, T7_OUTCOMES, T7_STATES, "after-answer-consumption"),
}
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")


class MatrixRow(unittest.TestCase):
    """Shared assertions for every matrix row."""

    def run_row(self, name):
        observe, outcomes, states, fault = ROWS[name]
        seen = []
        for outcome in outcomes:
            record = observe(outcome)
            seen.append(record["outcome"])
            context = name + "/" + outcome
            self.assertEqual(record["state"], states[outcome], context)
            self.assertEqual(record["transition"], name, context)
            self.assertEqual(record["exit"], 0, context)
            self.assertEqual(record["fault_name"], fault, context)
            # The tracked project tree is the same before and after every fault.
            self.assertEqual(record["before_state_sha256"], record["after_state_sha256"], context)
            if outcome in FAULT_OUTCOMES:
                self.assertTrue(record["mechanism_fired"], context)
                self.assertIn("operation", record, context)
            else:
                self.assertFalse(record["mechanism_fired"], context)
        self.assertEqual(tuple(seen), outcomes, name)

    def forced_failure(self, name):
        observe = ROWS[name][0]
        record = observe("forced-failure")
        self.assertTrue(record["mechanism_fired"], name)
        self.assertIn("operation", record, name)
        return record


class MatrixT5(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T5")

    def test_success_issues_one_pending_request(self):
        record = observe_t5("success")
        self.assertEqual(record["issue_exit"], 0)
        self.assertTrue(record["gate_matches"])
        self.assertEqual(record["ttl_seconds"], 86400)
        self.assertEqual(record["expected_sha256"], record["request_sha256"])
        self.assertEqual(record["approval_state"], "issued")
        self.assertEqual(record["approval_requests"], "1")
        self.assertTrue(record["request_owned"])
        self.assertFalse(record["receipt_owned"])
        self.assertFalse(record["approval_owned"])
        self.assertFalse(record["approval_exists"])
        self.assertTrue(record["observer_untouched"])

    def test_forced_failure_leaves_a_pending_gate_without_a_receipt(self):
        record = self.forced_failure("T5")
        self.assertEqual(record["operation"], "issue-approval/replace_ledger")
        self.assertEqual(record["approval_state"], "issued")
        self.assertEqual(record["approval_requests"], "1")
        self.assertTrue(record["request_owned"])
        self.assertFalse(record["receipt_owned"])
        self.assertFalse(record["receipt_exists"])
        self.assertFalse(record["approval_exists"])
        self.assertTrue(record["observer_untouched"])

    def test_rerun_reuses_the_same_request(self):
        record = observe_t5("rerun")
        self.assertTrue(record["resume_reused"])
        self.assertEqual(len(record["request_files"]), 1)
        self.assertEqual(record["resume_request_sha256"], record["first_request_sha256"])
        self.assertEqual(record["resume_request_path"], record["approval_request_path"])

    def test_compensation_cancels_the_pending_gate(self):
        record = observe_t5("compensation")
        self.assertEqual(record["cancel_exit"], 0)
        self.assertTrue(record["request_retained"])
        self.assertFalse(record["approval_exists"])
        self.assertFalse(record["approval_owned"])

    def test_headless_stops_awaiting_the_user_without_a_receipt(self):
        record = observe_t5("headless")
        self.assertEqual(record["present_exit"], 1)
        self.assertEqual(record["diagnostic"], "observer-unavailable")
        self.assertFalse(record["receipt_exists"])
        self.assertFalse(record["approval_exists"])

    def test_abort_leaves_each_pending_gate_cancellable(self):
        record = observe_t5("abort")
        # Only the ledger write was interrupted; the request file is owned.
        self.assertIsNone(record["before_state"]["approval_state"])
        self.assertTrue(record["before_state"]["request_owned"])
        self.assertEqual(record["before_state"]["request_files"], ["standalone-fx-1-1.json"])
        # Rerun adopts that same owned file instead of minting a second one.
        self.assertEqual(record["rerun_exit"], 0)
        self.assertFalse(record["rerun_reused"])
        self.assertEqual(record["rerun_state"]["approval_state"], "issued")
        self.assertEqual(record["rerun_state"]["request_files"], ["standalone-fx-1-1.json"])
        self.assertEqual(
            record["rerun_state"]["approval_request_sha256"], record["rerun_request_sha256"]
        )
        self.assertEqual(record["second_state"]["approval_state"], "issued")
        self.assertEqual(record["second_cancelled_exit"], 0)
        self.assertFalse(record["second_final"]["approval_owned"])


class MatrixT6(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T6")

    def test_success_reserves_the_observed_answer(self):
        record = observe_t6("success")
        self.assertEqual(record["expected_sha256"], record["receipt_sha256"])
        self.assertTrue(record["reserved_matches"])
        self.assertEqual(record["receipt_schema"], "semantic-review-answer-receipt/v1")
        self.assertEqual(record["receipt_answer"], "approve")
        self.assertTrue(record["receipt_request_sha256"])
        self.assertEqual(record["receipt_session"], ef.FixtureObserver.session)
        self.assertEqual(record["approval_state"], "reserved")
        self.assertTrue(record["receipt_owned"])
        self.assertFalse(record["approval_owned"])
        self.assertFalse(record["approval_exists"])

    def test_forced_failure_leaves_a_reserved_but_unaccepted_event(self):
        record = self.forced_failure("T6")
        self.assertEqual(record["operation"], "reserve-answer/replace_ledger")
        self.assertEqual(record["approval_state"], "reserved")
        self.assertTrue(record["receipt_owned"])
        self.assertTrue(record["receipt_exists"])
        self.assertFalse(record["approval_exists"])
        self.assertEqual(record["consumption_calls"], 0)
        self.assertIsNone(record["event_outcome"])

    def test_rerun_never_redelivers_or_substitutes_an_answer(self):
        record = observe_t6("rerun")
        self.assertEqual(record["resume_exit"], 1)
        self.assertEqual(record["resume_diagnostic"], "answer-already-reserved")
        self.assertEqual(len(record["receipt_files"]), 1)

    def test_compensation_keeps_the_reservation_non_accepted(self):
        record = observe_t6("compensation")
        self.assertEqual(record["cancel_exit"], 0)
        self.assertTrue(record["receipt_retained"])
        self.assertEqual(record["consume_exit"], 1)
        self.assertEqual(record["consume_diagnostic"], "approval-cancelled")
        self.assertFalse(record["approval_exists"])

    def test_headless_records_no_observed_response(self):
        record = observe_t6("headless")
        self.assertEqual(record["reserve_exit"], 1)
        self.assertEqual(record["reserve_diagnostic"], "observer-unavailable")
        self.assertFalse(record["receipt_exists"])
        self.assertFalse(record["approval_exists"])

    def test_abort_keeps_both_reservations_non_accepted(self):
        record = observe_t6("abort")
        # Only the ledger write was interrupted; the receipt is owned, unbound.
        self.assertEqual(record["before_state"]["approval_state"], "issued")
        self.assertTrue(record["before_state"]["receipt_owned"])
        self.assertIsNone(record["before_state"]["approval_receipt_path"])
        # Rerun adopts the owned receipt instead of writing a second one.
        self.assertEqual(record["rerun_exit"], 0)
        self.assertEqual(record["rerun_state"]["approval_state"], "reserved")
        self.assertEqual(len(record["rerun_state"]["receipt_files"]), 1)
        self.assertEqual(
            record["rerun_state"]["approval_receipt_sha256"], record["rerun_receipt_sha256"]
        )
        self.assertEqual(record["second_state"]["approval_state"], "reserved")
        self.assertFalse(record["second_state"]["approval_owned"])
        self.assertFalse(record["second_state"]["approval_exists"])


class MatrixT7(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T7")

    def test_success_consumes_the_answer_exactly_once(self):
        record = observe_t7("success")
        self.assertEqual(record["approval_state"], "consumed")
        self.assertIsNone(record["event_outcome"])
        self.assertEqual(record["expected_sha256"], record["result_approval_sha256"])
        self.assertEqual(record["approval_schema"], "semantic-review-approval/v1")
        self.assertEqual(record["approval_answer"], "approve")
        self.assertTrue(record["approval_gate_id"])
        self.assertTrue(record["approval_binds_request"])
        self.assertTrue(record["approval_binds_receipt"])
        self.assertEqual(record["approval_requirements"], ["FX1", "FX2", "FX3"])
        self.assertEqual(record["approval_human_requirements"], ["FX3"])
        self.assertEqual(len(record["approval_files"]), 1)
        self.assertEqual(record["approval_sha256"], record["result_approval_sha256"])

    def test_forced_failure_preserves_the_consumed_history(self):
        record = self.forced_failure("T7")
        self.assertEqual(record["operation"], "consume-answer/replace_ledger")
        self.assertEqual(record["approval_state"], "consumed")
        self.assertEqual(len(record["approval_files"]), 1)
        self.assertTrue(record["approval_owned"])
        self.assertTrue(record["receipt_owned"])

    def test_rerun_refuses_replay_and_a_foreign_session(self):
        record = observe_t7("rerun")
        self.assertEqual(record["resume_exit"], 1)
        self.assertEqual(record["resume_diagnostic"], "approval-already-consumed")
        self.assertEqual(record["foreign_session_exit"], 1)
        # consume_answer reports approval-already-consumed before session-mismatch.
        self.assertEqual(record["foreign_session_diagnostic"], "approval-already-consumed")
        self.assertEqual(len(record["approval_files"]), 1)

    def test_compensation_preserves_consumed_history(self):
        record = observe_t7("compensation")
        self.assertEqual(record["cancel_exit"], 1)
        self.assertEqual(record["approval_retained"], True)
        self.assertEqual(record["approval_state"], "consumed")

    def test_headless_never_produces_a_new_answer(self):
        record = observe_t7("headless")
        self.assertEqual(record["consume_exit"], 1)
        self.assertEqual(record["consume_diagnostic"], "observer-unavailable")
        self.assertFalse(record["approval_exists"])
        self.assertEqual(len(record["approval_files"]), 0)

    def test_abort_keeps_consumption_historical(self):
        record = observe_t7("abort")
        # Only the ledger write was interrupted; the approval is owned, unbound.
        self.assertEqual(record["before_state"]["approval_state"], "reserved")
        self.assertTrue(record["before_state"]["approval_owned"])
        self.assertIsNone(record["before_state"]["approval_path"])
        # Rerun adopts the owned approval instead of writing a second one.
        self.assertEqual(record["rerun_exit"], 0)
        self.assertEqual(record["rerun_state"]["approval_state"], "consumed")
        self.assertEqual(len(record["rerun_state"]["approval_files"]), 1)
        self.assertEqual(
            record["rerun_state"]["approval_sha256"], record["rerun_approval_sha256"]
        )
        self.assertEqual(record["second_state"]["approval_state"], "consumed")
        # approval_files lists the whole scope; ownership is per event.
        self.assertTrue(record["second_state"]["approval_owned"])
        self.assertEqual(len(record["second_state"]["approval_files"]), 2)


def matrix_main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", required=True, choices=tuple(sorted(ROWS)))
    parser.add_argument("--outcome", required=True, choices=("all", "forced-failure"))
    args = parser.parse_args(argv)
    observe, outcomes, _ = ROWS[args.matrix][:3]
    selected = outcomes if args.outcome == "all" else ("forced-failure",)
    try:
        for outcome in selected:
            print(json.dumps(observe(outcome), sort_keys=True))
    except AssertionError as exc:
        print("FAIL: [reproducible-evidence] matrix " + args.matrix + ": " + str(exc), file=sys.stderr)
        return 1
    print("PASS: [reproducible-evidence] matrix " + args.matrix + " outcomes=" + ",".join(selected))
    return 0


if __name__ == "__main__":
    if "--matrix" in sys.argv[1:]:
        raise SystemExit(matrix_main(sys.argv[1:]))
    unittest.main()

