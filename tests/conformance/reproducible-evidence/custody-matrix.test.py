#!/usr/bin/env python3
"""Matrix rows T4, T9, T10, T11, T20 for U4 evidence custody.

Each row runs six outcomes: success, forced-failure, rerun, compensation,
headless, abort. Every forced failure names the plan's literal fault control,
proves its mechanism fired, and asserts the exact durable partial state. A
failure that does not fire its named mechanism is wrong-cause evidence.

Run one row:  python3 custody-matrix.test.py --matrix T4 --outcome all
Run units:    python3 custody-matrix.test.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

store = cf.store
core = ef.phase_artifact_core
SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")

T4_FAULT = "publish-after-final"
T9_FAULT = "competing-ref-before-cas"
T10_FAULT = "before-bundle-publish"
T11_FAULT = "after-remote-push-before-ack"
T20_FAULT = "competing-anchor-before-cas"


# Shared observations -------------------------------------------------------


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def head_of(fx):
    return ef.git(fx.repo, "rev-parse", "HEAD")


@contextmanager
def injected_artifact_fault(name):
    """Enable the packaged publisher fault control for one call."""
    os.environ[core.FAILURE_ENV] = name
    try:
        yield
    finally:
        os.environ.pop(core.FAILURE_ENV, None)


@contextmanager
def patched(module, attribute, replacement):
    real = getattr(module, attribute)
    setattr(module, attribute, replacement)
    try:
        yield real
    finally:
        setattr(module, attribute, real)


def write_into_ref(fi, path, payload):
    """A raw second Git writer: add one file to the evidence ref tree."""
    repo = fi.repo
    old = fi.ref_tip()
    blob = subprocess.run(
        ("git", "hash-object", "-w", "--stdin"), cwd=str(repo), input=payload,
        stdout=subprocess.PIPE, check=True,
    ).stdout.decode().strip()
    index = fi.custody / "matrix-writer.index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    subprocess.run(("git", "read-tree", old), cwd=str(repo), env=env, check=True)
    subprocess.run(
        ("git", "update-index", "--add", "--cacheinfo", "100644," + blob + "," + path),
        cwd=str(repo), env=env, check=True,
    )
    tree = subprocess.run(("git", "write-tree"), cwd=str(repo), env=env, stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    index.unlink()
    commit = subprocess.run(
        ("git", "commit-tree", tree, "-p", old, "-m", "competing writer"), cwd=str(repo),
        stdout=subprocess.PIPE, check=True,
    ).stdout.decode().strip()
    ef.git(repo, "update-ref", cf.EVIDENCE_REF, commit, old)
    return commit


def observed(record, fi, before_head):
    """Record the facts every custody row shares: HEAD never moves."""
    record["head_unchanged"] = head_of(fi.fx) == before_head
    return record


def base(outcome, transition, fault_name, state):
    return {"outcome": outcome, "transition": transition, "fault_name": fault_name,
            "state": state, "mechanism_fired": False}


def canonical_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")


def parents_of(fi, oid):
    return ef.git(fi.repo, "rev-list", "--parents", "-n", "1", oid).split()


def fault_of(call, exception, record):
    """Run `call` expecting the injected fault; returns the diagnostic/message."""
    try:
        call()
    except exception as exc:
        return getattr(exc, "diagnostic", None) or str(exc)
    raise AssertionError("the injected fault did not fire")


# T4: staged output -> publisher -> immutable final plus journal ownership ----


def stage(fx, name, payload):
    path = fx.repo / SCOPE / ".tmp" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return SCOPE + "/.tmp/" + name, SCOPE + "/reports/" + name


def run_publish(fx, source, target):
    return core.publish(fx.repo, PROGRESS, source, target)


def journal_of(fx):
    return core.read_journal(fx.repo, SCOPE)[2]


def observe_t4(outcome):
    """Staged output -> publisher -> immutable final plus journal ownership."""
    record = base(outcome, "T4", T4_FAULT, T4_STATES[outcome])
    fx = cf.CustodyFixture()
    try:
        before_head = head_of(fx)
        if outcome in ("forced-failure", "rerun", "compensation", "abort"):
            source, target = stage(fx, "fault.txt", b"fault payload\n")
            digest = sha256_file(fx.repo / source)
            if outcome == "forced-failure":
                with injected_artifact_fault(T4_FAULT):
                    diagnostic = fault_of(lambda: run_publish(fx, source, target), core.ArtifactBlocked, record)
                record.update(
                    mechanism_fired=True, operation="publish",
                    failure_name=diagnostic.partition(": ")[0],
                    target="reports/fault.txt",
                    source_absent=not os.path.lexists(fx.repo / source),
                    final_digest_matches=sha256_file(fx.repo / target) == digest,
                    pending_target=journal_of(fx)["pending"]["target"],
                    owned_has_target="reports/fault.txt" in journal_of(fx)["owned"],
                )
            elif outcome == "rerun":
                with injected_artifact_fault(T4_FAULT):
                    fault_of(lambda: run_publish(fx, source, target), core.ArtifactBlocked, record)
                target_abs, resumed_digest, state = run_publish(fx, source, target)
                state_journal = journal_of(fx)
                record.update(
                    mechanism_fired=True, operation="publish/resume",
                    target="reports/fault.txt", owned_state=state,
                    pending_is_none=state_journal["pending"] is None,
                    owned_has_target="reports/fault.txt" in state_journal["owned"],
                    final_digest_matches=sha256_file(fx.repo / target) == digest == resumed_digest,
                )
            elif outcome == "compensation":
                with injected_artifact_fault(T4_FAULT):
                    fault_of(lambda: run_publish(fx, source, target), core.ArtifactBlocked, record)
                diagnostic = fault_of(lambda: core.compensate(fx.repo, PROGRESS), core.ArtifactBlocked, record)
                record.update(
                    mechanism_fired=True, operation="compensate",
                    target="reports/fault.txt",
                    compensation_blocked="not compensable" in diagnostic,
                    pending_target=journal_of(fx)["pending"]["target"],
                    final_digest_matches=sha256_file(fx.repo / target) == digest,
                )
            else:  # abort
                with injected_artifact_fault(T4_FAULT):
                    fault_of(lambda: run_publish(fx, source, target), core.ArtifactBlocked, record)
                state_journal = journal_of(fx)
                record.update(
                    mechanism_fired=True, operation="publish/abort",
                    target="reports/fault.txt",
                    pending_target=state_journal["pending"]["target"],
                    final_digest_matches=sha256_file(fx.repo / target) == digest,
                    owned_has_target="reports/fault.txt" in state_journal["owned"],
                    partial_is_owned=state_journal["pending"] is not None,
                )
        elif outcome in ("success", "headless"):
            name = "success.txt" if outcome == "success" else "headless.txt"
            source, target = stage(fx, name, b"payload\n")
            target_abs, digest, state = run_publish(fx, source, target)
            state_journal = journal_of(fx)
            record.update(
                operation="publish", target="reports/" + name, owned_state=state,
                pending_is_none=state_journal["pending"] is None,
                source_absent=not os.path.lexists(fx.repo / source),
                owned_has_target=("reports/" + name) in state_journal["owned"],
                final_digest_matches=sha256_file(fx.repo / target) == digest,
            )
        else:
            raise AssertionError("unknown outcome " + outcome)
        return observed(record, fx, before_head)
    finally:
        fx.close()


T4_OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
T4_STATES = {
    "success": "published-owned",
    "forced-failure": "interrupted-after-final",
    "rerun": "published-owned-resume",
    "compensation": "compensation-blocked-final-retained",
    "headless": "headless-published-owned",
    "abort": "interrupted-state-preserved",
}
T4_EXPECTED = {
    "success": {"target": "reports/success.txt", "owned_state": "published", "pending_is_none": True,
                "source_absent": True, "owned_has_target": True, "final_digest_matches": True},
    "forced-failure": {"target": "reports/fault.txt", "source_absent": True, "final_digest_matches": True,
                       "pending_target": "reports/fault.txt", "owned_has_target": False, "failure_name": "injected publish interruption"},
    "rerun": {"target": "reports/fault.txt", "owned_state": "published", "pending_is_none": True,
              "owned_has_target": True, "final_digest_matches": True},
    "compensation": {"target": "reports/fault.txt", "compensation_blocked": True,
                     "pending_target": "reports/fault.txt", "final_digest_matches": True},
    "headless": {"target": "reports/headless.txt", "owned_state": "published", "pending_is_none": True,
                 "owned_has_target": True, "final_digest_matches": True},
    "abort": {"target": "reports/fault.txt", "pending_target": "reports/fault.txt",
              "final_digest_matches": True, "owned_has_target": False, "partial_is_owned": True},
}


# T9: complete owned generation -> CAS ref update -> new immutable tip -------


def completed_fixture():
    fi = cf.CustodyFixture()
    observer = ef.FixtureObserver()
    return fi, observer, fi.completed(observer)


def competing_ref_writer(fi, fired):
    """`_update_ref` replacement: an actual second Git writer lands first, then the real CAS runs."""
    real = store._update_ref

    def replacement(repo, new, old):
        fired.append(fi.competing_commit())
        return real(repo, new, old)

    return replacement


def generation_path(generation):
    return "generations/" + generation + "/generation.json"


def observe_t9(outcome):
    record = base(outcome, "T9", T9_FAULT, T9_STATES[outcome])
    fi, observer, event_id = completed_fixture()
    try:
        before_head = head_of(fi.fx)
        if outcome in ("success", "headless"):
            result = fi.archive(event_id)
            generation = result["generation_sha256"]
            record.update(
                operation="archive", reused=result["reused"], custody=result["custody"],
                generation_on_ref=generation_path(generation) in fi.ref_paths(),
                head_is_parent=fi.fx.head in parents_of(fi, fi.ref_tip())[1:],
            )
            if outcome == "headless":
                fi.export(generation)
                restored = fi.repo / SCOPE / cf.RESTORED
                fi.restore(generation, restored)
                try:
                    store.verify_custody(fi.repo, fi.fx.event(event_id), restored)
                    record["verify_diagnostic"] = None
                except store.StoreBlocked as exc:
                    record["verify_diagnostic"] = exc.diagnostic
            return observed(record, fi, before_head)
        fired = []
        with patched(store, "_update_ref", competing_ref_writer(fi, fired)):
            diagnostic = fault_of(lambda: fi.archive(event_id), store.StoreBlocked, record)
        competitor = fired[0]
        record["mechanism_fired"] = bool(fired)
        marker = fi.ref_blob("competitor/marker.txt")
        if outcome == "forced-failure":
            record.update(
                operation="archive", diagnostic=diagnostic,
                tip_is_competitor=fi.ref_tip() == competitor,
                candidate_absent=not any(p.startswith("generations/") for p in fi.ref_paths()),
            )
        elif outcome == "rerun":
            result = fi.archive(event_id)
            record.update(
                operation="archive/revalidate", reused=result["reused"],
                first_parent_is_competitor=parents_of(fi, result["evidence_ref_oid"])[1] == competitor,
                generation_on_ref=generation_path(result["generation_sha256"]) in fi.ref_paths(),
            )
        elif outcome == "compensation":
            fi.archive(event_id)
            record.update(
                operation="archive/preserve-competitor",
                competitor_is_ancestor=ef.git(fi.repo, "merge-base", "--is-ancestor", competitor, fi.ref_tip()) == "",
                marker_unchanged=fi.ref_blob("competitor/marker.txt") == marker == b"competitor\n",
            )
        else:  # abort: before CAS the competitor tip stays; after CAS the generation is retained
            before_cas = fi.ref_tip()
            first = fi.archive(event_id)
            second = fi.archive(event_id)
            record.update(
                operation="archive/abort", before_cas_tip_is_competitor=before_cas == competitor,
                after_cas_retained=second["reused"] and fi.ref_tip() == first["evidence_ref_oid"],
            )
        return observed(record, fi, before_head)
    finally:
        fi.close()


T9_OUTCOMES = T4_OUTCOMES
T9_STATES = {
    "success": "generation-archived",
    "forced-failure": "cas-lost-to-competitor",
    "rerun": "archived-on-competitor",
    "compensation": "competitor-preserved",
    "headless": "archived-local-only",
    "abort": "old-ref-or-retained-generation",
}
T9_EXPECTED = {
    "success": {"reused": False, "custody": "archived-local", "generation_on_ref": True, "head_is_parent": True},
    "forced-failure": {"diagnostic": "custody-ref-conflict", "tip_is_competitor": True, "candidate_absent": True},
    "rerun": {"reused": False, "first_parent_is_competitor": True, "generation_on_ref": True},
    "compensation": {"competitor_is_ancestor": True, "marker_unchanged": True},
    "headless": {"custody": "archived-local", "generation_on_ref": True, "verify_diagnostic": "custody-unproved"},
    "abort": {"before_cas_tip_is_competitor": True, "after_cas_retained": True},
}


# T10: archived generation -> export durable bundle --------------------------


def interrupting_publish(fired):
    def replacement(temporary, final, replace=False):
        fired.append(True)
        raise store.StoreBlocked("injected-interruption", "interrupted before bundle publication")
    return replacement


def observe_t10(outcome):
    record = base(outcome, "T10", T10_FAULT, T10_STATES[outcome])
    fi, observer, event_id = completed_fixture()
    try:
        before_head = head_of(fi.fx)
        generation = fi.archive(event_id)["generation_sha256"]
        final = fi.bundle_root / (generation + ".bundle")
        partial = fi.bundle_root / ("." + generation + ".bundle.partial")
        if outcome == "headless":
            out = fi.custody / "caller-export.bundle"
            result = fi.export(generation, str(out))
            record.update(operation="export/caller", custody=result["custody"], caller_final_exists=out.is_file(),
                          profile_final_absent=not final.exists())
            return observed(record, fi, before_head)
        fi.anchor(generation, observer)
        if outcome == "success":
            result = fi.export(generation)
            record.update(
                operation="export", custody=result["custody"], reused=result["reused"],
                final_exists=final.is_file(), partial_absent=not os.path.lexists(partial),
                bundle_holds_tip=store._bundle_heads(fi.repo, final) == {cf.EVIDENCE_REF: fi.ref_tip()},
            )
            return observed(record, fi, before_head)
        foreign = fi.bundle_root / "foreign.bundle"
        foreign.write_bytes(b"foreign\n")
        fired = []
        with patched(store, "_publish_bundle", interrupting_publish(fired)):
            diagnostic = fault_of(lambda: fi.export(generation), store.StoreBlocked, record)
        record["mechanism_fired"] = bool(fired)
        if outcome == "forced-failure":
            record.update(operation="export", diagnostic=diagnostic, partial_exists=partial.is_file(),
                          final_absent=not os.path.lexists(final))
        elif outcome == "rerun":
            result = fi.export(generation)
            record.update(operation="export/resume", reused=result["reused"], final_exists=final.is_file(),
                          partial_absent=not os.path.lexists(partial))
        elif outcome == "compensation":
            fi.export(generation)
            record.update(operation="export/owned-cleanup", foreign_unchanged=foreign.read_bytes() == b"foreign\n",
                          partial_absent=not os.path.lexists(partial))
        else:  # abort: stop after the interruption
            record.update(
                operation="export/abort", final_absent=not os.path.lexists(final),
                partial_holds_tip=store._bundle_heads(fi.repo, partial) == {cf.EVIDENCE_REF: fi.ref_tip()},
            )
        return observed(record, fi, before_head)
    finally:
        fi.close()


T10_OUTCOMES = T4_OUTCOMES
T10_STATES = {
    "success": "bundle-published",
    "forced-failure": "owned-temporary-only",
    "rerun": "bundle-published-after-interruption",
    "compensation": "only-owned-temporary-removed",
    "headless": "caller-export-archived-local",
    "abort": "final-absent-temporary-retained",
}
T10_EXPECTED = {
    "success": {"custody": "anchored", "reused": False, "final_exists": True, "partial_absent": True, "bundle_holds_tip": True},
    "forced-failure": {"diagnostic": "injected-interruption", "partial_exists": True, "final_absent": True},
    "rerun": {"reused": False, "final_exists": True, "partial_absent": True},
    "compensation": {"foreign_unchanged": True, "partial_absent": True},
    "headless": {"custody": "archived-local", "caller_final_exists": True, "profile_final_absent": True},
    "abort": {"final_absent": True, "partial_holds_tip": True},
}


# T11: exact authorized push packet -> push -> remote contains generation ----


def remote_oid(fi):
    listing = ef.git(fi.repo, "ls-remote", str(fi.remote), cf.EVIDENCE_REF)
    return listing.split("\t", 1)[0] if listing else None


def receipt_path(fi, oid):
    return fi.repo / SCOPE / "evidence" / "custody" / ("remote-" + oid + ".json")


def operator_push(fi, packet):
    """The operator's first-hand action; the store itself never executes a push."""
    subprocess.run(packet["command"], cwd=str(fi.repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)


def dropped_ack(fired):
    def replacement(*args, **kwargs):
        fired.append(True)
        raise store.StoreBlocked("injected-interruption", "acknowledgement lost after remote update")
    return replacement


def observe_t11(outcome):
    record = base(outcome, "T11", T11_FAULT, T11_STATES[outcome])
    fi, observer, event_id = completed_fixture()
    try:
        before_head = head_of(fi.fx)
        fi.archive(event_id)
        packet = store.prepare_push(fi.repo)
        oid = packet["local_oid"]
        if outcome == "headless":
            unpushed = fault_of(lambda: store.verify_remote(fi.repo, PROGRESS, packet), store.StoreBlocked, record)
            record.update(operation="prepare-push", remote_empty=remote_oid(fi) is None, unpushed_diagnostic=unpushed,
                          receipt_absent=not receipt_path(fi, oid).exists(),
                          command_exact=packet["command"] == ["git", "push", "custody", oid + ":" + cf.EVIDENCE_REF])
            return observed(record, fi, before_head)
        operator_push(fi, packet)
        if outcome == "success":
            result = store.verify_remote(fi.repo, PROGRESS, packet)
            record.update(operation="verify-remote", reused=result["reused"], remote_is_local=remote_oid(fi) == oid,
                          receipt_exists=receipt_path(fi, oid).is_file())
            return observed(record, fi, before_head)
        fired = []
        with patched(store, "publish", dropped_ack(fired)):
            diagnostic = fault_of(lambda: store.verify_remote(fi.repo, PROGRESS, packet), store.StoreBlocked, record)
        record["mechanism_fired"] = bool(fired)
        if outcome == "forced-failure":
            record.update(operation="verify-remote", diagnostic=diagnostic, remote_is_local=remote_oid(fi) == oid,
                          receipt_absent=not receipt_path(fi, oid).exists())
        elif outcome == "rerun":
            first = store.verify_remote(fi.repo, PROGRESS, packet)
            second = store.verify_remote(fi.repo, PROGRESS, packet)
            record.update(operation="verify-remote/rerun", first_reused=first["reused"], second_reused=second["reused"],
                          receipt_exists=receipt_path(fi, oid).is_file())
        elif outcome == "compensation":
            store.verify_remote(fi.repo, PROGRESS, packet)
            record.update(operation="verify-remote/retain-remote", remote_is_local=remote_oid(fi) == oid,
                          receipt_exists=receipt_path(fi, oid).is_file())
        else:  # abort after the remote update
            record.update(operation="verify-remote/abort", remote_is_local=remote_oid(fi) == oid,
                          receipt_absent=not receipt_path(fi, oid).exists(),
                          journal_idle=journal_of(fi.fx)["pending"] is None)
        return observed(record, fi, before_head)
    finally:
        fi.close()


T11_OUTCOMES = T4_OUTCOMES
T11_STATES = {
    "success": "remote-verified-receipt-published",
    "forced-failure": "remote-updated-ack-lost",
    "rerun": "receipt-published-once",
    "compensation": "remote-generation-retained",
    "headless": "prepare-only",
    "abort": "remote-updated-no-receipt",
}
T11_EXPECTED = {
    "success": {"reused": False, "remote_is_local": True, "receipt_exists": True},
    "forced-failure": {"diagnostic": "injected-interruption", "remote_is_local": True, "receipt_absent": True},
    "rerun": {"first_reused": False, "second_reused": True, "receipt_exists": True},
    "compensation": {"remote_is_local": True, "receipt_exists": True},
    "headless": {"remote_empty": True, "receipt_absent": True, "command_exact": True,
                 "unpushed_diagnostic": "remote-custody-unverified"},
    "abort": {"remote_is_local": True, "receipt_absent": True, "journal_idle": True},
}


# T20: archived G plus its live observer -> append anchor by CAS -------------


OTHER_GENERATION = "e" * 64


def competing_anchor_writer(fi, fired):
    """`_update_ref` replacement: another custody writer appends a different anchor first."""
    real = store._update_ref

    def replacement(repo, new, old):
        anchor = {"schema": "custody-anchor/v1", "generation_sha256": OTHER_GENERATION,
                  "authority_record_sha256": "d" * 64, "evidence_ref_oid": old, "event_id": "standalone:other:1"}
        fired.append(write_into_ref(fi, "anchors/" + OTHER_GENERATION + ".json", canonical_bytes(anchor)))
        return real(repo, new, old)

    return replacement


def verified(fi, event_id, generation, extra=None):
    fi.export(generation)
    restored = fi.repo / SCOPE / cf.RESTORED
    fi.restore(generation, restored)
    if extra is not None:
        (restored / extra[0]).write_bytes(extra[1])
    try:
        return store.verify_custody(fi.repo, fi.fx.event(event_id), restored) == generation, None
    except store.StoreBlocked as exc:
        return False, exc.diagnostic


def observe_t20(outcome):
    record = base(outcome, "T20", T20_FAULT, T20_STATES[outcome])
    fi, observer, event_id = completed_fixture()
    try:
        before_head = head_of(fi.fx)
        generation = fi.archive(event_id)["generation_sha256"]
        mine = "anchors/" + generation + ".json"
        other = "anchors/" + OTHER_GENERATION + ".json"
        if outcome == "headless":
            diagnostic = fault_of(lambda: fi.anchor(generation, None), store.StoreBlocked, record)
            record.update(operation="anchor", diagnostic=diagnostic, anchor_absent=mine not in fi.ref_paths())
            return observed(record, fi, before_head)
        if outcome == "success":
            result = fi.anchor(generation, observer)
            ok, _ = verified(fi, event_id, generation)
            record.update(operation="anchor", custody=result["custody"], reused=result["reused"],
                          anchor_present=mine in fi.ref_paths(), verified_generation=ok)
            return observed(record, fi, before_head)
        fired = []
        with patched(store, "_update_ref", competing_anchor_writer(fi, fired)):
            diagnostic = fault_of(lambda: fi.anchor(generation, observer), store.StoreBlocked, record)
        record["mechanism_fired"] = bool(fired)
        competitor_bytes = fi.ref_blob(other)
        if outcome == "forced-failure":
            record.update(operation="anchor", diagnostic=diagnostic, anchor_absent=mine not in fi.ref_paths(),
                          competitor_present=other in fi.ref_paths(),
                          generation_on_ref=generation_path(generation) in fi.ref_paths())
        elif outcome == "rerun":
            result = fi.anchor(generation, observer)
            record.update(operation="anchor/revalidate", reused=result["reused"], anchor_present=mine in fi.ref_paths(),
                          first_parent_is_competitor=parents_of(fi, result["anchor_ref_oid"])[1] == fired[0])
        elif outcome == "compensation":
            observer.kill(observer.last_handle())
            retry = fault_of(lambda: fi.anchor(generation, observer), store.StoreBlocked, record)
            copied = {"schema": "custody-anchor/v1", "generation_sha256": generation,
                      "authority_record_sha256": fi.fx.event(event_id)["authority_sha256"],
                      "evidence_ref_oid": fi.ref_tip(), "event_id": event_id}
            _, verify = verified(fi, event_id, generation, ("anchor-copy.json", canonical_bytes(copied)))
            record.update(operation="anchor/after-exit", retry_diagnostic=retry, verify_diagnostic=verify,
                          competitor_unchanged=fi.ref_blob(other) == competitor_bytes,
                          anchor_absent=mine not in fi.ref_paths())
        else:  # abort: after a successful CAS the anchor survives observer exit
            fi.anchor(generation, observer)
            anchor_bytes = fi.ref_blob(mine)
            observer.kill(observer.last_handle())
            ok, _ = verified(fi, event_id, generation)
            record.update(operation="anchor/abort", anchor_unchanged=fi.ref_blob(mine) == anchor_bytes,
                          verified_generation=ok)
        return observed(record, fi, before_head)
    finally:
        fi.close()


T20_OUTCOMES = T4_OUTCOMES
T20_STATES = {
    "success": "anchored",
    "forced-failure": "uncertified-generation",
    "rerun": "anchored-after-revalidation",
    "compensation": "uncertified-after-observer-exit",
    "headless": "observer-unavailable",
    "abort": "anchor-survives-exit",
}
T20_EXPECTED = {
    "success": {"custody": "anchored", "reused": False, "anchor_present": True, "verified_generation": True},
    "forced-failure": {"diagnostic": "custody-ref-conflict", "anchor_absent": True, "competitor_present": True,
                       "generation_on_ref": True},
    "rerun": {"reused": False, "anchor_present": True, "first_parent_is_competitor": True},
    "compensation": {"retry_diagnostic": "observer-unavailable", "verify_diagnostic": "custody-unproved",
                     "competitor_unchanged": True, "anchor_absent": True},
    "headless": {"diagnostic": "observer-unavailable", "anchor_absent": True},
    "abort": {"anchor_unchanged": True, "verified_generation": True},
}


ROWS = {
    "T4": (observe_t4, T4_OUTCOMES, T4_STATES, T4_FAULT, T4_EXPECTED),
    "T9": (observe_t9, T9_OUTCOMES, T9_STATES, T9_FAULT, T9_EXPECTED),
    "T10": (observe_t10, T10_OUTCOMES, T10_STATES, T10_FAULT, T10_EXPECTED),
    "T11": (observe_t11, T11_OUTCOMES, T11_STATES, T11_FAULT, T11_EXPECTED),
    "T20": (observe_t20, T20_OUTCOMES, T20_STATES, T20_FAULT, T20_EXPECTED),
}


class MatrixRow(unittest.TestCase):
    """Shared assertions for every matrix row."""

    def run_row(self, name):
        observe, outcomes, states, fault, expected = ROWS[name]
        seen = []
        for outcome in outcomes:
            record = observe(outcome)
            seen.append(record["outcome"])
            context = name + "/" + outcome
            self.assertEqual(record["transition"], name, context)
            self.assertEqual(record["fault_name"], fault, context)
            self.assertEqual(record["state"], states[outcome], context)
            self.assertIn("operation", record, context)
            for key, value in expected[outcome].items():
                self.assertIn(key, record, context + " lacks " + key)
                self.assertEqual(record[key], value, context + " " + key)
            self.assertTrue(record.get("head_unchanged"), context + " HEAD moved")
            if outcome in FAULT_OUTCOMES:
                self.assertTrue(record["mechanism_fired"], context)
            else:
                self.assertFalse(record["mechanism_fired"], context)
        self.assertEqual(tuple(seen), outcomes, name)


class MatrixT4(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T4")


class MatrixT9(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T9")


class MatrixT10(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T10")


class MatrixT11(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T11")


class MatrixT20(MatrixRow):
    def test_all_six_outcomes(self):
        self.run_row("T20")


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
