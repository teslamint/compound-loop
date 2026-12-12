"""Matrix probes for the U2.1 fault-injection contract (T0, T2, T14, T18).

Each row runs six outcomes: success, forced-failure, rerun, compensation,
headless, abort. Every forced failure names the plan's literal fault control,
proves its mechanism fired, and asserts the exact durable partial state. A
failure that does not fire its named mechanism is wrong-cause evidence.

Run one row:  python3 event-matrix.test.py --matrix T18 --outcome all
Run units:    python3 event-matrix.test.py
"""

from __future__ import annotations

import argparse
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


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def scope_entries(fx):
    return fx.scope_entries()


def scope_state(fx):
    """Digest of every owned scope artifact plus HEAD; ignores nothing else."""
    root = fx.repo / ef.SCOPE
    files = {}
    if root.exists():
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            files[relative] = None if path.is_dir() else sha256_bytes(path)
    return {
        "head": ef.git(fx.repo, "rev-parse", "HEAD"),
        "ledger": sha256_bytes(fx.repo / ef.PROGRESS) if (fx.repo / ef.PROGRESS).exists() else None,
        "scope": files,
    }


def sha256_bytes(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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


def initialize_review(fx):
    return ef.initializer.initialize(fx.repo, None, phase="review", subject=ef.FEATURE)


def review_fixture(initialize=True):
    return ef.EventFixture(phase="review", initialize=initialize)


def blocked_reason(envelope):
    return envelope.get("diagnostic", "") + ": " + str(envelope.get("detail"))


def unbound(value):
    """Reader semantics for an absent ledger scalar (see derive_source)."""
    return None if value in (None, "", "null") else value


# Review-phase fixtures carry no plan, so every event's requirements source is
# the owned caller-requirements record. collect_contract re-derives that source
# from the ledger and the owned scope file, so the record must be published
# before collect.
CALLER_SOURCE = "tests/check.sh"


def publish_caller_requirements(fx, event_id):
    """Publish the owned caller-requirements/v1 record a review event needs."""
    payload = {
        "schema": "caller-requirements/v1",
        "event_id": event_id,
        "requirements": [{
            "id": "REQ1",
            "source_ref": "reviewed-head:" + CALLER_SOURCE,
            "source_sha256": ef.sha256((fx.repo / CALLER_SOURCE).read_bytes()),
            "layer": "integration",
            "owner": "U1",
            "required_reviewer_class": "independent-agent",
        }],
    }
    slug = event_id.replace(":", "-")
    source = fx.write(ef.SCOPE + "/.tmp/caller-requirements-" + slug + ".json",
                      ef.contract.canonical_json(payload))
    ef.phase_artifact_core.publish(
        fx.repo, ef.PROGRESS, source.relative_to(fx.repo).as_posix(),
        ef.SCOPE + "/evidence/caller-requirements/" + slug + ".json",
    )


def allocate_and_publish(fx, kind="standalone"):
    """Allocate one event and publish the caller record its collect will need."""
    code, envelope = fx.allocate(kind=kind)
    if code:
        raise AssertionError(envelope)
    event_id = envelope["event_id"]
    publish_caller_requirements(fx, event_id)
    return event_id


def finish(record, fx, before_scope, before_project):
    record["before_state_sha256"] = digest(before_project)
    record["after_state_sha256"] = digest(project_state(fx))
    record["before_scope_sha256"] = digest(before_scope)
    record["after_scope_sha256"] = digest(scope_state(fx))
    record["exit"] = 0
    return record


# T0: initialization reservation --------------------------------------------


def observe_t0(outcome):
    fault = "after-owned-directory"
    record = {"outcome": outcome, "transition": "T0", "fault_name": fault, "mechanism_fired": False}
    fx = review_fixture(initialize=False)
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            progress, state = initialize_review(fx)
            record.update(state=state, ledger_exists=progress.exists(), operation="initialize")
        elif outcome == "forced-failure":
            try:
                with interrupting_before(ef.initializer, "replace_ledger"):
                    initialize_review(fx)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("ledger publication interruption did not fire")
            root = fx.repo / ef.SCOPE
            record.update(
                state="interrupted-before-ledger", mechanism_fired=True, operation="initialize/replace_ledger",
                scope_exists=root.is_dir(), scope_entries=scope_entries(fx),
                ledger_exists=(fx.repo / ef.PROGRESS).exists(),
            )
        elif outcome == "rerun":
            try:
                with interrupting_before(ef.initializer, "replace_ledger"):
                    initialize_review(fx)
            except ef.Cancelled:
                pass
            _, state = initialize_review(fx)
            fx.write(ef.SCOPE + "/foreign.txt", "not owned\n")
            try:
                initialize_review(fx)
            except ef.initializer.Blocked as exc:
                collision = str(exc)
            else:
                raise AssertionError("a foreign scope entry did not block initialization")
            record.update(
                state="new-then-collision", mechanism_fired=True, resumed_state=state,
                operation="initialize/replace_ledger",
                collision=collision.partition(":")[0],
            )
        elif outcome == "compensation":
            try:
                with interrupting_before(ef.initializer, "replace_ledger"):
                    initialize_review(fx)
            except ef.Cancelled:
                pass
            released = ef.initializer.release_reservation(fx.repo, ef.SCOPE)
            record.update(state="released", mechanism_fired=True, operation="release-reservation", released=released)
            try:
                ef.initializer.release_reservation(fx.repo, ef.SCOPE)
            except ef.initializer.Blocked as exc:
                record["second_release"] = str(exc).partition(":")[0]
            else:
                raise AssertionError("releasing an absent reservation did not block")
            record["scope_exists"] = (fx.repo / ef.SCOPE).exists()
        elif outcome == "headless":
            progress, _ = initialize_review(fx)
            _, values, events = ef.contract.ledger(fx.repo, ef.PROGRESS)
            record.update(
                state="review-initialized", operation="initialize/review",
                ledger_exists=progress.exists(),
                phase=values.get("phase"), plan=unbound(values.get("plan")),
                design_approved=unbound(values.get("design_approved")),
                ship_approved=unbound(values.get("ship_approved")),
                raw_scalars={key: values.get(key) for key in ("plan", "design_approved", "ship_approved")},
                event_count=len(events),
            )
        elif outcome == "abort":
            with interrupting_before(ef.initializer, "make_scope_directory"):
                try:
                    initialize_review(fx)
                except ef.Cancelled as exc:
                    record["before_create"] = str(exc)
                else:
                    raise AssertionError("cancellation before create did not fire")
            record["absent_after_before_create"] = not (fx.repo / ef.SCOPE).exists()
            with interrupting_after(ef.initializer, "make_scope_directory"):
                try:
                    initialize_review(fx)
                except ef.Cancelled as exc:
                    record["after_create"] = str(exc)
                else:
                    raise AssertionError("cancellation after create did not fire")
            record["empty_after_create"] = scope_entries(fx) == []
            record["released"] = ef.initializer.release_reservation(fx.repo, ef.SCOPE)
            record["absent_after_cleanup"] = not (fx.repo / ef.SCOPE).exists()
            record.update(state="aborted-then-cleaned", mechanism_fired=True, operation="make_scope_directory/cancel")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T0_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T0_STATES = {
    "success": "new",
    "forced-failure": "interrupted-before-ledger",
    "rerun": "new-then-collision",
    "compensation": "released",
    "headless": "review-initialized",
    "abort": "aborted-then-cleaned",
}


# T2: event reservation ------------------------------------------------------


def reserve(fx):
    code, envelope = fx.allocate()
    if code:
        raise AssertionError(envelope)
    return envelope["event_id"]


def observe_t2(outcome):
    fault = "after-event-reservation"
    record = {"outcome": outcome, "transition": "T2", "fault_name": fault, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            event_id = reserve(fx)
            record.update(
                state="reserved", operation="allocate", event_id=event_id,
                event_state=event_field(fx, event_id, "state"),
                ordinal=event_field(fx, event_id, "ordinal"),
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
                result_path=event_field(fx, event_id, "result_path"),
            )
        elif outcome == "forced-failure":
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    fx.allocate()
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("reservation interruption did not fire")
            rows = fx.event_rows()
            record.update(
                state="interrupted-after-reservation", mechanism_fired=True,
                operation="allocate/replace_ledger", row_count=len(rows),
                event_state=rows[0].get("state") if rows else None,
                ordinal=rows[0].get("ordinal") if rows else None,
                dispatch_attempts=rows[0].get("dispatch_attempts") if rows else None,
                dispatch_receipt_path=rows[0].get("dispatch_receipt_path") if rows else None,
                result_sha256=rows[0].get("result_sha256") if rows else None,
            )
        elif outcome == "rerun":
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    fx.allocate()
            except ef.Cancelled:
                pass
            event_id = reserve(fx)
            code, envelope = fx.allocate()
            record.update(
                state="reserved-after-rerun", mechanism_fired=True, event_id=event_id,
                operation="allocate/replace_ledger",
                rerun_event_id=envelope.get("event_id"), rerun_reused=envelope.get("reused"),
                rerun_exit=code, row_count=len(fx.event_rows()),
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
            )
        elif outcome == "compensation":
            try:
                with interrupting_after(ef.events, "replace_ledger"):
                    fx.allocate()
            except ef.Cancelled:
                pass
            rows = fx.event_rows()
            journal = fx.journal()
            record.update(
                state="started-event-retained", mechanism_fired=True,
                operation="allocate/replace_ledger", row_count=len(rows),
                event_state=rows[0].get("state") if rows else None,
                invented_states=sorted({row.get("state") for row in rows} - {"started"}),
                journal_owned=sorted(journal["owned"]), journal_pending=journal["pending"],
                log_has_allocation="review-event: allocate" in fx.ledger_bytes().decode("utf-8"),
            )
        elif outcome == "headless":
            event_id = reserve(fx)
            code, envelope = fx.run("dispatch", "--event", event_id)
            record.update(
                state="reserved-without-observer", event_id=event_id, dispatch_exit=code,
                dispatch_diagnostic=envelope.get("diagnostic"),
                dispatch_receipt_path=event_field(fx, event_id, "dispatch_receipt_path"),
                journal_owned=sorted(fx.journal()["owned"]),
            )
        elif outcome == "abort":
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.allocate()
                except ef.Cancelled as exc:
                    record["before_reservation"] = str(exc)
                else:
                    raise AssertionError("cancellation before reservation did not fire")
            record["rows_after_before_reservation"] = len(fx.event_rows())
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.allocate()
                except ef.Cancelled as exc:
                    record["after_reservation"] = str(exc)
                else:
                    raise AssertionError("cancellation after reservation did not fire")
            rows = fx.event_rows()
            record.update(
                state="aborted-then-reserved", mechanism_fired=True, operation="allocate/replace_ledger",
                rows_after_after_reservation=len(rows),
                event_state=rows[0].get("state") if rows else None,
                ordinal=rows[0].get("ordinal") if rows else None,
                dispatch_attempts=rows[0].get("dispatch_attempts") if rows else None,
            )
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T2_OUTCOMES = T0_OUTCOMES
T2_STATES = {
    "success": "reserved",
    "forced-failure": "interrupted-after-reservation",
    "rerun": "reserved-after-rerun",
    "compensation": "started-event-retained",
    "headless": "reserved-without-observer",
    "abort": "aborted-then-reserved",
}


def event_field(fx, event_id, name):
    row = fx.event(event_id)
    if row is None:
        raise AssertionError("event row is absent: " + event_id)
    return row.get(name)


# T14: manifest binding ------------------------------------------------------


def observe_t14(outcome):
    fault = "before-manifest-binding-replace"
    record = {"outcome": outcome, "transition": "T14", "fault_name": fault, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        if outcome == "success":
            event_id = reserve(fx)
            publish_caller_requirements(fx, event_id)
            collected = fx.collect(event_id)
            code, envelope = fx.bind(event_id, collected["manifest_path"])
            record.update(
                state="bound", operation="bind-manifest", exit_code=code, bound=envelope.get("result"),
                event_manifest=event_field(fx, event_id, "manifest_path"),
                event_manifest_sha256=event_field(fx, event_id, "manifest_sha256"),
                event_source_inventory_sha256=event_field(fx, event_id, "source_inventory_sha256"),
                claimed_manifest=collected["manifest_sha256"],
            )
            record["event_manifest_sha256_matches"] = record["event_manifest_sha256"] == collected["manifest_sha256"]
        elif outcome == "forced-failure":
            event_id = reserve(fx)
            publish_caller_requirements(fx, event_id)
            collected = fx.collect(event_id)
            try:
                with interrupting_before(ef.events, "replace_ledger"):
                    fx.bind(event_id, collected["manifest_path"])
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("binding interruption did not fire")
            observer = ef.FixtureObserver()
            dispatch_code, dispatch = fx.dispatch(event_id, observer)
            journal = fx.journal()
            record.update(
                state="interrupted-before-binding", mechanism_fired=True, event_id=event_id,
                operation="bind-manifest/replace_ledger",
                manifest_path=event_field(fx, event_id, "manifest_path"),
                manifest_sha256=event_field(fx, event_id, "manifest_sha256"),
                source_inventory_sha256=event_field(fx, event_id, "source_inventory_sha256"),
                owned_manifests=sorted(key for key in journal["owned"] if "evidence/manifests/" in key),
                dispatch_exit=dispatch_code, dispatch_diagnostic=dispatch.get("diagnostic"),
                dispatched=len(observer.dispatched),
            )
        elif outcome == "rerun":
            event_id = reserve(fx)
            publish_caller_requirements(fx, event_id)
            collected = fx.collect(event_id)
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.bind(event_id, collected["manifest_path"])
                except ef.Cancelled:
                    pass
            code, envelope = fx.bind(event_id, collected["manifest_path"])
            other_code, other = fx.allocate(kind="unit")
            if other_code:
                raise AssertionError(other)
            publish_caller_requirements(fx, other["event_id"])
            foreign = fx.collect(other["event_id"])["manifest_path"]
            conflict_code, conflict = fx.bind(event_id, foreign)
            record.update(
                state="bound-then-conflict", mechanism_fired=True, event_id=event_id,
                operation="bind-manifest/replace_ledger",
                resume_exit=code, resume_reused=envelope.get("reused"),
                manifest_path=event_field(fx, event_id, "manifest_path"),
                conflict_exit=conflict_code, conflict=conflict.get("diagnostic"),
                foreign_event=other["event_id"],
            )
        elif outcome == "compensation":
            event_id = reserve(fx)
            publish_caller_requirements(fx, event_id)
            collected = fx.collect(event_id)
            own = fx.repo / collected["manifest_path"]
            before_bytes = sha256_bytes(own)
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.bind(event_id, collected["manifest_path"])
                except ef.Cancelled:
                    pass
            after_bytes = sha256_bytes(own)
            observer = ef.FixtureObserver()
            dispatch_code, dispatch = fx.dispatch(event_id, observer)
            record.update(
                state="unbound-with-manifest-retained", mechanism_fired=True,
                operation="bind-manifest/replace_ledger",
                manifest_retained=before_bytes == after_bytes, manifest_sha256=after_bytes,
                manifest_path=event_field(fx, event_id, "manifest_path"),
                dispatch_exit=dispatch_code, dispatch_diagnostic=dispatch.get("diagnostic"),
                dispatched=len(observer.dispatched),
            )
        elif outcome == "headless":
            event_id = reserve(fx)
            publish_caller_requirements(fx, event_id)
            collected = fx.collect(event_id)
            code, envelope = fx.bind(event_id, collected["manifest_path"])
            record.update(
                state="bound-without-observer", event_id=event_id, bind_exit=code, reused=envelope.get("reused"),
                manifest_path=event_field(fx, event_id, "manifest_path"),
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
                dispatch_receipt_path=event_field(fx, event_id, "dispatch_receipt_path"),
                dispatch_receipt_sha256=event_field(fx, event_id, "dispatch_receipt_sha256"),
                observer_planted=False,
            )
        elif outcome == "abort":
            first = reserve(fx)
            publish_caller_requirements(fx, first)
            first_manifest = fx.collect(first)["manifest_path"]
            with interrupting_before(ef.events, "replace_ledger"):
                try:
                    fx.bind(first, first_manifest)
                except ef.Cancelled as exc:
                    record["before_binding"] = str(exc)
                else:
                    raise AssertionError("cancellation before binding did not fire")
            record["first_binding"] = {
                key: event_field(fx, first, key)
                for key in ("manifest_path", "manifest_sha256", "source_inventory_sha256")
            }
            first_resume = fx.bind(first, first_manifest)[0]
            if first_resume:
                raise AssertionError("resuming an owned binding must succeed")
            second_code, second_envelope = fx.allocate(kind="unit")
            if second_code:
                raise AssertionError(second_envelope)
            second = second_envelope["event_id"]
            publish_caller_requirements(fx, second)
            second_manifest = fx.collect(second)["manifest_path"]
            with interrupting_after(ef.events, "replace_ledger"):
                try:
                    fx.bind(second, second_manifest)
                except ef.Cancelled as exc:
                    record["after_binding"] = str(exc)
                else:
                    raise AssertionError("cancellation after binding did not fire")
            record["second_binding"] = {
                key: event_field(fx, second, key)
                for key in ("manifest_path", "manifest_sha256", "source_inventory_sha256")
            }
            record.update(state="aborted-then-bound", mechanism_fired=True, operation="bind-manifest/replace_ledger")
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T14_OUTCOMES = T0_OUTCOMES
T14_STATES = {
    "success": "bound",
    "forced-failure": "interrupted-before-binding",
    "rerun": "bound-then-conflict",
    "compensation": "unbound-with-manifest-retained",
    "headless": "bound-without-observer",
    "abort": "aborted-then-bound",
}


# T18: dispatch binding and capability arming --------------------------------


class AbortingObserver(ef.FixtureObserver):
    """Fixture observer whose first capability arm raises a cancellation."""

    def __init__(self):
        super().__init__()
        self.aborts = 0

    async def activate_replay(self, worker_handle, receipt):
        if self.aborts == 0:
            self.aborts += 1
            raise ef.Cancelled("interrupted after the binding replace")
        return await super().activate_replay(worker_handle, receipt)


def dispatch_key(event_id, attempt):
    """Contract receipt path: event-slug is the event id with ':' replaced by '-'."""
    return "reviews/dispatch/" + event_id.replace(":", "-") + "-" + str(attempt) + ".json"


def dispatch_state(fx, event_id, expected_key):
    journal = fx.journal()
    return {
        "dispatch_attempts": event_field(fx, event_id, "dispatch_attempts"),
        "dispatch_receipt_path": event_field(fx, event_id, "dispatch_receipt_path"),
        "receipt_owned": expected_key in journal["owned"],
        "journal_pending": journal["pending"],
    }


def observe_t18(outcome):
    fault = "before-dispatch-binding-replace"
    record = {"outcome": outcome, "transition": "T18", "fault_name": fault, "mechanism_fired": False}
    fx = review_fixture()
    try:
        before_project = project_state(fx)
        before_scope = scope_state(fx)
        code, envelope = fx.allocate()
        if code:
            raise AssertionError(envelope)
        event_id = envelope["event_id"]
        publish_caller_requirements(fx, event_id)
        collected = fx.collect(event_id)
        code, envelope = fx.bind(event_id, collected["manifest_path"])
        if code:
            raise AssertionError(envelope)
        expected_key = dispatch_key(event_id, 1)
        if outcome == "success":
            observer = ef.FixtureObserver()
            code, envelope = fx.dispatch(event_id, observer)
            result = envelope.get("result") or {}
            state = dispatch_state(fx, event_id, expected_key)
            record.update(
                state="receipt-bound-and-armed", event_id=event_id, dispatch_exit=code,
                attempt=result.get("attempt"), native_session_ref=result.get("native_session_ref"),
                receipt_sha256=event_field(fx, event_id, "dispatch_receipt_sha256"),
                armed=list(observer.armed), revoked=list(observer.revoked),
                dispatch_calls=len(observer.dispatched), submissions=observer.submissions,
                worker_live="worker-1" in observer.live,
                expected_key=expected_key,
                **state,
            )
        elif outcome == "forced-failure":
            observer = ef.FixtureObserver()
            try:
                with interrupting_after(ef.events, "publish"):
                    fx.dispatch(event_id, observer)
            except ef.Cancelled as exc:
                record["cancelled"] = str(exc)
            else:
                raise AssertionError("dispatch publication interruption did not fire")
            state = dispatch_state(fx, event_id, expected_key)
            record.update(
                state="interrupted-before-binding", mechanism_fired=True, event_id=event_id,
                operation="dispatch/publish",
                armed=list(observer.armed), revoked=list(observer.revoked),
                dispatch_calls=len(observer.dispatched),
                worker_live="worker-1" in observer.live,
                **state,
            )
        elif outcome == "rerun":
            observer = ef.FixtureObserver()
            with interrupting_after(ef.events, "publish"):
                try:
                    fx.dispatch(event_id, observer)
                except ef.Cancelled:
                    pass
            code, envelope = fx.dispatch(event_id, observer)
            result = envelope.get("result") or {}
            state = dispatch_state(fx, event_id, expected_key)
            record.update(
                state="reused-interrupted-receipt", mechanism_fired=True, event_id=event_id,
                operation="dispatch/publish", resume_exit=code, resume_reused=envelope.get("reused"),
                expected_key=expected_key,
                attempt=result.get("attempt"), native_session_ref=result.get("native_session_ref"),
                armed=list(observer.armed), revoked=list(observer.revoked),
                dispatch_calls=len(observer.dispatched),
                **state,
            )
        elif outcome == "compensation":
            # Same observer resumes, and the interrupted worker has died: the
            # observer owns worker-1 but it is no longer live, so the contract
            # revokes it, retains its receipt, and redispatches a fresh worker.
            observer = ef.FixtureObserver()
            with interrupting_after(ef.events, "publish"):
                try:
                    fx.dispatch(event_id, observer)
                except ef.Cancelled:
                    pass
            stale_path = fx.repo / ef.SCOPE / expected_key
            stale_bytes = stale_path.read_bytes() if stale_path.is_file() else None
            stale_live = "worker-1" in observer.live
            observer.kill("worker-1")
            code, envelope = fx.dispatch(event_id, observer)
            result = envelope.get("result") or {}
            journal = fx.journal()
            fresh_key = dispatch_key(event_id, 2)
            record.update(
                state="revoked-then-redispatched", mechanism_fired=True, event_id=event_id,
                operation="dispatch/publish", exit_code=code, attempt=result.get("attempt"),
                native_session_ref=result.get("native_session_ref"),
                stale_key=expected_key, stale_receipt_retained=expected_key in journal["owned"],
                stale_receipt_unchanged=stale_bytes is not None and stale_path.read_bytes() == stale_bytes,
                stale_worker_live_before_resume=stale_live,
                fresh_key=fresh_key,
                fresh_receipt_owned=fresh_key in journal["owned"],
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
                dispatch_receipt_path=event_field(fx, event_id, "dispatch_receipt_path"),
                revoked=list(observer.revoked), armed=list(observer.armed),
                dispatch_calls=len(observer.dispatched),
            )
        elif outcome == "compensation-process-loss":
            # Process loss: the resume happens under a brand-new observer that
            # never dispatched worker-1. It must not revoke a handle it does not
            # own for this task; the interrupted attempt is still retained and
            # attempt 2 proceeds under the new observer.
            interrupted = ef.FixtureObserver()
            with interrupting_after(ef.events, "publish"):
                try:
                    fx.dispatch(event_id, interrupted)
                except ef.Cancelled:
                    pass
            stale_path = fx.repo / ef.SCOPE / expected_key
            stale_bytes = stale_path.read_bytes() if stale_path.is_file() else None
            observer = ef.FixtureObserver()
            code, envelope = fx.dispatch(event_id, observer)
            result = envelope.get("result") or {}
            journal = fx.journal()
            fresh_key = dispatch_key(event_id, 2)
            record.update(
                state="revoked-then-redispatched", mechanism_fired=True, event_id=event_id,
                operation="dispatch/publish", exit_code=code, attempt=result.get("attempt"),
                stale_key=expected_key, stale_receipt_retained=expected_key in journal["owned"],
                stale_receipt_unchanged=stale_bytes is not None and stale_path.read_bytes() == stale_bytes,
                fresh_key=fresh_key,
                fresh_receipt_owned=fresh_key in journal["owned"],
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
                dispatch_receipt_path=event_field(fx, event_id, "dispatch_receipt_path"),
                revoked=list(observer.revoked), armed=list(observer.armed),
                dispatch_calls=len(observer.dispatched),
            )
        elif outcome == "headless":
            code, envelope = fx.dispatch(event_id, None)
            journal = fx.journal()
            record.update(
                state="missing-observer", event_id=event_id, dispatch_exit=code,
                diagnostic=envelope.get("diagnostic"),
                dispatch_attempts=event_field(fx, event_id, "dispatch_attempts"),
                dispatch_receipt_path=event_field(fx, event_id, "dispatch_receipt_path"),
                dispatch_receipts=sorted(key for key in journal["owned"] if key.startswith("reviews/dispatch/")),
                journal_pending=journal["pending"],
            )
        elif outcome == "abort":
            observer = ef.FixtureObserver()
            with interrupting_before(ef.events, "publish"):
                try:
                    fx.dispatch(event_id, observer)
                except ef.Cancelled as exc:
                    record["before_binding"] = str(exc)
                else:
                    raise AssertionError("cancellation before publication did not fire")
            record["before_binding_state"] = dict(
                dispatch_state(fx, event_id, expected_key),
                armed=list(observer.armed), revoked=list(observer.revoked),
                dispatch_calls=len(observer.dispatched),
                worker_live="worker-1" in observer.live,
            )
            aborter = AbortingObserver()
            try:
                fx.dispatch(event_id, aborter)
            except ef.Cancelled as exc:
                record["after_binding"] = str(exc)
            else:
                raise AssertionError("cancellation after the binding replace did not fire")
            handle = "worker-" + str(len(aborter.dispatched))
            record["after_binding_state"] = dict(
                dispatch_state(fx, event_id, expected_key),
                armed=list(aborter.armed), dispatch_calls=len(aborter.dispatched),
                worker_live=handle in aborter.live,
            )
            code, envelope = fx.dispatch(event_id, aborter)
            record.update(
                state="aborted-then-rearmed", mechanism_fired=True, event_id=event_id,
                operation="dispatch/activate_replay", resume_exit=code,
                resume_reused=envelope.get("reused"), handle=handle,
                rearmed=list(aborter.armed), resume_dispatch_calls=len(aborter.dispatched),
            )
        else:
            raise AssertionError("unknown outcome " + outcome)
        return finish(record, fx, before_scope, before_project)
    finally:
        fx.close()


T18_OUTCOMES = T0_OUTCOMES
T18_STATES = {
    "success": "receipt-bound-and-armed",
    "forced-failure": "interrupted-before-binding",
    "rerun": "reused-interrupted-receipt",
    "compensation": "revoked-then-redispatched",
    "headless": "missing-observer",
    "abort": "aborted-then-rearmed",
}


# Rows ----------------------------------------------------------------------

ROWS = {
    "T0": (observe_t0, T0_OUTCOMES, T0_STATES, "after-owned-directory"),
    "T2": (observe_t2, T2_OUTCOMES, T2_STATES, "after-event-reservation"),
    "T14": (observe_t14, T14_OUTCOMES, T14_STATES, "before-manifest-binding-replace"),
    "T18": (observe_t18, T18_OUTCOMES, T18_STATES, "before-dispatch-binding-replace"),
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


class MatrixT0(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T0")

    def test_success_reserves_a_new_scope(self):
        record = observe_t0("success")
        self.assertEqual(record["state"], "new")
        self.assertTrue(record["ledger_exists"])
        self.assertEqual(record["operation"], "initialize")

    def test_forced_failure_leaves_an_empty_reserved_scope(self):
        record = self.forced_failure("T0")
        self.assertIn("interrupted before replace_ledger", record["cancelled"])
        self.assertTrue(record["scope_exists"])
        self.assertEqual(record["scope_entries"], [])
        self.assertFalse(record["ledger_exists"])

    def test_rerun_resumes_then_blocks_a_collision(self):
        record = observe_t0("rerun")
        self.assertEqual(record["resumed_state"], "new")
        self.assertEqual(record["collision"], "artifact scope collision")

    def test_compensation_releases_then_refuses_an_absent_scope(self):
        record = observe_t0("compensation")
        self.assertEqual(record["released"], {"scope": ef.SCOPE, "state": "released"})
        self.assertEqual(record["second_release"], "artifact scope collision")
        self.assertFalse(record["scope_exists"])

    def test_headless_review_initialization_writes_no_approval(self):
        record = observe_t0("headless")
        self.assertTrue(record["ledger_exists"])
        self.assertEqual(record["phase"], "review")
        self.assertIsNone(record["plan"])
        self.assertIsNone(record["design_approved"])
        self.assertIsNone(record["ship_approved"])
        self.assertEqual(record["event_count"], 0)

    def test_abort_before_and_after_directory_creation(self):
        record = observe_t0("abort")
        self.assertTrue(record["absent_after_before_create"])
        self.assertTrue(record["empty_after_create"])
        self.assertTrue(record["absent_after_cleanup"])
        self.assertIn("interrupted after make_scope_directory", record["after_create"])


class MatrixT2(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T2")

    def test_success_starts_exactly_one_event(self):
        record = observe_t2("success")
        self.assertEqual(record["event_id"], "standalone:fx:1")
        self.assertEqual(record["event_state"], "started")
        self.assertEqual(record["ordinal"], "1")
        self.assertEqual(record["dispatch_attempts"], "0")
        self.assertTrue(record["result_path"].endswith("/reviews/events/standalone-fx-1.md"))

    def test_forced_failure_keeps_the_reservation_but_not_the_log(self):
        record = self.forced_failure("T2")
        self.assertIn("interrupted after replace_ledger", record["cancelled"])
        self.assertEqual(record["row_count"], 1)
        self.assertEqual(record["event_state"], "started")
        self.assertEqual(record["ordinal"], "1")
        self.assertEqual(record["dispatch_attempts"], "0")
        self.assertIsNone(record["dispatch_receipt_path"])
        self.assertIsNone(record["result_sha256"])

    def test_rerun_reuses_the_single_started_row(self):
        record = observe_t2("rerun")
        self.assertEqual(record["rerun_event_id"], record["event_id"])
        self.assertIs(record["rerun_reused"], True)
        self.assertEqual(record["rerun_exit"], 0)
        self.assertEqual(record["row_count"], 1)
        self.assertEqual(record["dispatch_attempts"], "0")

    def test_compensation_keeps_the_started_event_without_inventing_a_state(self):
        record = observe_t2("compensation")
        self.assertEqual(record["row_count"], 1)
        self.assertEqual(record["event_state"], "started")
        self.assertEqual(record["invented_states"], [])
        self.assertEqual(record["journal_owned"], [])
        self.assertIsNone(record["journal_pending"])
        self.assertTrue(record["log_has_allocation"])

    def test_headless_reservation_needs_no_observer(self):
        record = observe_t2("headless")
        self.assertEqual(record["dispatch_exit"], 1)
        self.assertEqual(record["dispatch_diagnostic"], "observer-unavailable")
        self.assertIsNone(record["dispatch_receipt_path"])
        self.assertEqual(record["journal_owned"], [])

    def test_abort_before_the_reservation_writes_nothing(self):
        record = observe_t2("abort")
        self.assertEqual(record["rows_after_before_reservation"], 0)
        self.assertEqual(record["rows_after_after_reservation"], 1)
        self.assertEqual(record["event_state"], "started")
        self.assertEqual(record["ordinal"], "1")
        self.assertEqual(record["dispatch_attempts"], "0")


class MatrixT14(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T14")

    def test_success_records_the_collected_manifest_digest(self):
        record = observe_t14("success")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["event_manifest"], record["bound"]["manifest_path"])
        self.assertEqual(record["claimed_manifest"], record["event_manifest_sha256"])
        self.assertEqual(record["event_manifest_sha256"], record["bound"]["manifest_sha256"])
        self.assertEqual(record["event_source_inventory_sha256"], record["bound"]["source_inventory_sha256"])

    def test_forced_failure_leaves_the_event_unbound_but_the_manifest_owned(self):
        record = self.forced_failure("T14")
        self.assertIn("interrupted before replace_ledger", record["cancelled"])
        self.assertIsNone(record["manifest_path"])
        self.assertIsNone(record["manifest_sha256"])
        self.assertIsNone(record["source_inventory_sha256"])
        self.assertEqual(len(record["owned_manifests"]), 1)
        self.assertTrue(record["owned_manifests"][0].startswith("evidence/manifests/"))
        self.assertEqual(record["dispatch_exit"], 1)
        self.assertEqual(record["dispatch_diagnostic"], "event-unbound")
        self.assertEqual(record["dispatched"], 0)

    def test_rerun_resumes_then_refuses_a_foreign_manifest(self):
        record = observe_t14("rerun")
        self.assertEqual(record["resume_exit"], 0)
        self.assertIs(record["resume_reused"], False)
        self.assertEqual(record["manifest_path"], "evidence/manifests/standalone-fx-1.json")
        self.assertEqual(record["conflict_exit"], 1)
        self.assertEqual(record["conflict"], "manifest-binding-conflict")
        self.assertEqual(record["foreign_event"], "unit:fx:1")

    def test_compensation_retains_the_owned_manifest_bytes(self):
        record = observe_t14("compensation")
        self.assertTrue(record["manifest_retained"])
        self.assertIsNone(record["manifest_path"])
        self.assertEqual(record["dispatch_diagnostic"], "event-unbound")
        self.assertEqual(record["dispatched"], 0)

    def test_headless_binding_does_not_touch_dispatch_fields(self):
        record = observe_t14("headless")
        self.assertEqual(record["bind_exit"], 0)
        self.assertEqual(record["manifest_path"], "evidence/manifests/standalone-fx-1.json")
        self.assertEqual(record["dispatch_attempts"], "0")
        self.assertIsNone(record["dispatch_receipt_path"])
        self.assertIsNone(record["dispatch_receipt_sha256"])

    def test_abort_before_and_after_the_binding_replace(self):
        record = observe_t14("abort")
        self.assertEqual(record["first_binding"], {"manifest_path": None, "manifest_sha256": None, "source_inventory_sha256": None})
        second = record["second_binding"]
        self.assertEqual(second["manifest_path"], "evidence/manifests/unit-fx-1.json")
        self.assertEqual(len(second["manifest_sha256"]), 64)
        self.assertEqual(len(second["source_inventory_sha256"]), 64)


class MatrixT18(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T18")

    def test_success_binds_the_receipt_and_arms_without_submitting(self):
        record = observe_t18("success")
        self.assertEqual(record["dispatch_exit"], 0)
        self.assertEqual(record["attempt"], 1)
        self.assertEqual(record["native_session_ref"], "session-1")
        self.assertEqual(record["dispatch_attempts"], "1")
        self.assertEqual(record["dispatch_receipt_path"], record["expected_key"])
        self.assertTrue(record["receipt_owned"])
        self.assertIsNone(record["journal_pending"])
        self.assertEqual(record["armed"], ["worker-1"])
        self.assertEqual(record["revoked"], [])
        self.assertEqual(record["dispatch_calls"], 1)
        self.assertEqual(record["submissions"], 0)
        self.assertTrue(record["worker_live"])

    def test_forced_failure_owns_the_receipt_before_the_ledger_binds_it(self):
        record = self.forced_failure("T18")
        self.assertIn("interrupted after publish", record["cancelled"])
        self.assertTrue(record["receipt_owned"])
        self.assertIsNone(record["journal_pending"])
        self.assertEqual(record["dispatch_attempts"], "0")
        self.assertIsNone(record["dispatch_receipt_path"])
        self.assertEqual(record["armed"], [])
        self.assertEqual(record["revoked"], [])
        self.assertEqual(record["dispatch_calls"], 1)
        self.assertTrue(record["worker_live"])

    def test_rerun_reuses_the_interrupted_receipt(self):
        record = observe_t18("rerun")
        self.assertEqual(record["resume_exit"], 0)
        self.assertIs(record["resume_reused"], False)
        self.assertEqual(record["attempt"], 1)
        self.assertEqual(record["dispatch_attempts"], "1")
        self.assertEqual(record["dispatch_receipt_path"], record["expected_key"])
        self.assertTrue(record["receipt_owned"])
        self.assertEqual(record["armed"], ["worker-1"])
        self.assertEqual(record["revoked"], [])
        self.assertEqual(record["dispatch_calls"], 1)
        self.assertEqual(record["native_session_ref"], "session-1")

    def test_compensation_revokes_the_dead_owned_worker_then_redispatches(self):
        record = observe_t18("compensation")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["attempt"], 2)
        self.assertEqual(record["revoked"], ["worker-1"])
        self.assertEqual(record["armed"], ["worker-2"])
        self.assertEqual(record["native_session_ref"], "session-2")
        self.assertEqual(record["dispatch_calls"], 2)
        self.assertTrue(record["stale_worker_live_before_resume"])
        self.assertTrue(record["stale_receipt_retained"])
        self.assertTrue(record["stale_receipt_unchanged"])
        self.assertTrue(record["fresh_receipt_owned"])
        self.assertEqual(record["dispatch_attempts"], "2")
        self.assertEqual(record["dispatch_receipt_path"], record["fresh_key"])

    def test_compensation_with_a_fresh_observer_revokes_nothing_and_still_redispatches(self):
        # Process loss: a new observer never owned the interrupted worker, so it
        # must not revoke it; the stale attempt is retained and attempt 2 runs.
        record = observe_t18("compensation-process-loss")
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["attempt"], 2)
        self.assertEqual(record["revoked"], [])
        self.assertEqual(record["armed"], ["worker-1"])
        self.assertTrue(record["stale_receipt_retained"])
        self.assertTrue(record["stale_receipt_unchanged"])
        self.assertTrue(record["fresh_receipt_owned"])
        self.assertEqual(record["dispatch_attempts"], "2")
        self.assertEqual(record["dispatch_receipt_path"], record["fresh_key"])

    def test_headless_dispatch_requires_an_observer(self):
        record = observe_t18("headless")
        self.assertEqual(record["dispatch_exit"], 1)
        self.assertEqual(record["diagnostic"], "observer-unavailable")
        self.assertEqual(record["dispatch_attempts"], "0")
        self.assertIsNone(record["dispatch_receipt_path"])
        self.assertEqual(record["dispatch_receipts"], [])
        self.assertIsNone(record["journal_pending"])

    def test_abort_before_and_after_the_binding_replace(self):
        record = observe_t18("abort")
        before = record["before_binding_state"]
        self.assertFalse(before["receipt_owned"])
        self.assertEqual(before["dispatch_attempts"], "0")
        self.assertIsNone(before["dispatch_receipt_path"])
        self.assertEqual(before["armed"], [])
        self.assertEqual(before["revoked"], [])
        self.assertEqual(before["dispatch_calls"], 1)
        after = record["after_binding_state"]
        self.assertTrue(after["receipt_owned"])
        self.assertEqual(after["dispatch_attempts"], "1")
        self.assertEqual(after["dispatch_receipt_path"], dispatch_key("standalone:fx:1", 1))
        self.assertEqual(after["armed"], [])
        self.assertEqual(after["dispatch_calls"], 1)
        self.assertEqual(record["resume_exit"], 0)
        self.assertIs(record["resume_reused"], True)
        self.assertEqual(record["rearmed"], [record["handle"]])
        self.assertEqual(record["resume_dispatch_calls"], 1)


# Driver --------------------------------------------------------------------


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


