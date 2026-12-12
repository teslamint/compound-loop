#!/usr/bin/env python3
"""U4 custody units: archive, anchor, restore/export/verify/profile.

Every case asserts concrete durable state (ref tips, ref tree paths, blob
bytes, anchor records, filesystem bytes, or a named StoreBlocked diagnostic).

Run all:   python3 custody.test.py
Run class: python3 custody.test.py ArchiveTests
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

store = cf.store
SCOPE = ef.SCOPE
EVENT_FIELDS = ("result_path", "manifest_path", "dispatch_receipt_path", "authority_path")


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def scope_key(value):
    return value[len(SCOPE) + 1:] if value.startswith(SCOPE + "/") else value


def generation_record(fx, generation, oid=None):
    return json.loads(fx.ref_blob("generations/" + generation + "/generation.json", oid))


def anchor_path(generation):
    return "anchors/" + generation + ".json"


@contextmanager
def patch_store(attribute, replacement):
    """Replace one evidence_store fault seam for the duration of a case."""
    real = getattr(store, attribute)
    setattr(store, attribute, replacement)
    try:
        yield real
    finally:
        setattr(store, attribute, real)


def competing_writer(fx):
    """A `_update_ref` replacement that lands a real competitor commit first."""
    real = store._update_ref
    state = {}

    def replacement(repo, new, old):
        state["tip"] = fx.competing_commit()
        return real(repo, new, old)

    return replacement, state


def commit_into_ref(fx, path, payload):
    """A raw second Git writer: add one file to the evidence ref tree."""
    repo = fx.repo
    old = fx.ref_tip()
    blob = subprocess.run(
        ("git", "hash-object", "-w", "--stdin"), cwd=str(repo), input=payload,
        stdout=subprocess.PIPE, check=True,
    ).stdout.decode().strip()
    index = fx.custody / "raw-writer.index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    subprocess.run(("git", "read-tree", old), cwd=str(repo), env=env, check=True)
    subprocess.run(("git", "update-index", "--add", "--cacheinfo", "100644," + blob + "," + path), cwd=str(repo), env=env, check=True)
    tree = subprocess.run(("git", "write-tree"), cwd=str(repo), env=env, stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    index.unlink()
    commit = subprocess.run(
        ("git", "commit-tree", tree, "-p", old, "-m", "competing anchor"), cwd=str(repo),
        stdout=subprocess.PIPE, check=True,
    ).stdout.decode().strip()
    ef.git(repo, "update-ref", cf.EVIDENCE_REF, commit, old)
    return commit


def crafted_member_bundle(fx, member_path, suffix, record_payload=None):
    """Build a bundle whose raw Git tree contains one hostile member path."""
    hostile = fx.custody / ("hostile-" + suffix)
    hostile.mkdir()
    ef.git(hostile, "init", "-q")

    def run_git(*args, input_bytes=None, env=None):
        result = subprocess.run(
            ("git",) + args, cwd=str(hostile), input=input_bytes, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", "replace"))
        return result.stdout.decode("ascii").strip()

    def hash_blob(payload):
        return run_git("hash-object", "-w", "--stdin", input_bytes=payload)

    def make_tree(entries):
        payload = b"".join(
            mode.encode("ascii") + b" " + kind.encode("ascii") + b" " + oid.encode("ascii")
            + b"\t" + name.encode("utf-8") + b"\0"
            for mode, kind, oid, name in entries
        )
        return run_git("mktree", "-z", input_bytes=payload)

    member_bytes = b"hostile member\n"
    member = {"path": member_path, "sha256": sha256_bytes(member_bytes), "size": len(member_bytes)}
    record_payload = record_payload if record_payload is not None else store.canonical_json(
        {"schema": store.GENERATION_SCHEMA, "members": [member]}
    ).encode("utf-8")
    generation = sha256_bytes(record_payload)
    tree_path = "members/" + member_path
    if member_path.startswith("/") or "//" in member_path:
        tree_path = "members/safe"
    parts = tree_path.split("/")
    members_tree = make_tree([("100644", "blob", hash_blob(member_bytes), parts[-1])])
    for name in reversed(parts[1:-1]):
        members_tree = make_tree([("040000", "tree", members_tree, name)])
    generation_tree = make_tree([
        ("100644", "blob", hash_blob(record_payload), "generation.json"),
        ("040000", "tree", members_tree, "members"),
    ])
    generations_tree = make_tree([("040000", "tree", generation_tree, generation)])
    root_tree = make_tree([("040000", "tree", generations_tree, "generations")])
    identity = dict(
        os.environ, GIT_AUTHOR_NAME="fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )
    commit = run_git("commit-tree", root_tree, "-m", "hostile member path", env=identity)
    ef.git(hostile, "update-ref", cf.EVIDENCE_REF, commit)
    bundle = fx.custody / ("hostile-" + suffix + ".bundle")
    ef.git(hostile, "bundle", "create", "-q", str(bundle), cf.EVIDENCE_REF)
    return generation, bundle


class CustodyCase(unittest.TestCase):
    """Shared fixture lifecycle for every custody unit."""

    profile = True

    def fixture(self, **kwargs):
        kwargs.setdefault("profile", self.profile)
        fx = cf.CustodyFixture(**kwargs)
        self.addCleanup(fx.close)
        return fx

    def assert_blocked(self, call, diagnostics, *args, **kwargs):
        with self.assertRaises(store.StoreBlocked) as caught:
            call(*args, **kwargs)
        one = (diagnostics,) if isinstance(diagnostics, str) else tuple(diagnostics)
        self.assertIn(caught.exception.diagnostic, one)
        return caught.exception


# Archive ------------------------------------------------------------------


class ArchiveTests(CustodyCase):
    def test_archive_holds_only_this_events_replay_outputs(self):
        """Replay outputs travel with their own event; a prefix-sharing event's outputs never do."""
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        slug = event_id.replace(":", "-")
        keys = []
        for owner in (slug, slug + "0"):
            name = owner + "-predicate.stdout"
            source = fx.repo / ef.SCOPE / ".tmp" / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(owner.encode("utf-8") + b"\n")
            key = "evidence/replay/" + owner + "/podman/predicate.stdout"
            ef.phase_artifact_core.publish(fx.repo, ef.PROGRESS, ef.SCOPE + "/.tmp/" + name, ef.SCOPE + "/" + key)
            keys.append(key)
        paths = {member["path"] for member in fx.archive(event_id)["members"]}
        self.assertIn(keys[0], paths)
        self.assertNotIn(keys[1], paths)

    def test_archive_complete_generation_state(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        head = fx.head()
        result = fx.archive(event_id)
        self.assertEqual(result["custody"], "archived-local")
        self.assertFalse(result["reused"])
        self.assertEqual(result["event_id"], event_id)
        tip = fx.ref_tip()
        self.assertEqual(result["evidence_ref_oid"], tip)
        generation = result["generation_sha256"]
        record_path = "generations/" + generation + "/generation.json"
        self.assertIn(record_path, fx.ref_paths())
        raw = fx.ref_blob(record_path)
        self.assertEqual(sha256_bytes(raw), generation)
        record = json.loads(raw)
        self.assertEqual(record["schema"], "evidence-generation/v1")
        self.assertEqual(record["event_id"], event_id)
        row = fx.fx.event(event_id)
        expected = {scope_key(row[field]) for field in EVENT_FIELDS if row.get(field)}
        paths = {member["path"] for member in record["members"]}
        self.assertLessEqual(expected, paths)
        for member in record["members"]:
            blob = fx.ref_blob("generations/" + generation + "/members/" + member["path"])
            self.assertEqual(sha256_bytes(blob), member["sha256"], member["path"])
            self.assertEqual(len(blob), member["size"], member["path"])
        self.assertEqual(fx.head(), head)

    def test_archive_commit_parents_include_reviewed_head(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        reviewed = fx.fx.event(event_id)["reviewed_head"]
        result = fx.archive(event_id)
        parents = ef.git(fx.repo, "rev-list", "--parents", "-n", "1", result["evidence_ref_oid"]).split()
        self.assertIn(reviewed, parents[1:])

    def test_identical_rerun_is_reused(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        first = fx.archive(event_id)
        rerun = fx.archive(event_id)
        self.assertTrue(rerun["reused"])
        self.assertEqual(rerun["evidence_ref_oid"], first["evidence_ref_oid"])
        self.assertEqual(fx.ref_tip(), first["evidence_ref_oid"])

    def test_second_generation_is_immutable_and_chained(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        first = fx.archive(fx.completed(observer))
        first_generation = first["generation_sha256"]
        first_blobs = {
            path: fx.ref_blob(path)
            for path in fx.ref_paths()
            if path.startswith("generations/" + first_generation + "/members/")
        }
        self.assertTrue(first_blobs)
        second = fx.archive(fx.completed(observer))
        for path, payload in first_blobs.items():
            self.assertEqual(fx.ref_blob(path), payload, path)
        parents = ef.git(fx.repo, "rev-list", "--parents", "-n", "1", second["evidence_ref_oid"]).split()
        self.assertEqual(parents[1], first["evidence_ref_oid"])

    def test_identical_member_bytes_share_one_blob(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        first = fx.archive(fx.completed(observer))
        second = fx.archive(fx.completed(observer))
        digests = {}
        for result in (first, second):
            record = generation_record(fx, result["generation_sha256"])
            for member in record["members"]:
                digests.setdefault(member["sha256"], []).append(
                    "generations/" + result["generation_sha256"] + "/members/" + member["path"]
                )
        shared = [paths for paths in digests.values() if len(paths) > 1]
        self.assertTrue(shared, "two generations share no member bytes")
        for paths in shared:
            oids = {ef.git(fx.repo, "ls-tree", fx.ref_tip(), path).split()[2] for path in paths}
            self.assertEqual(len(oids), 1, paths)

    def test_archive_ref_conflict_competitor_preserved(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        replacement, state = competing_writer(fx)
        with patch_store("_update_ref", replacement):
            self.assert_blocked(fx.archive, "custody-ref-conflict", event_id)
        self.assertEqual(fx.ref_tip(), state["tip"])
        self.assertEqual(fx.ref_blob("competitor/marker.txt", fx.ref_tip()), b"competitor\n")
        result = fx.archive(event_id)
        self.assertFalse(result["reused"])
        parents = ef.git(fx.repo, "rev-list", "--parents", "-n", "1", result["evidence_ref_oid"]).split()
        self.assertEqual(parents[1], state["tip"])

    def test_archive_started_event_blocked(self):
        fx = self.fixture()
        event_id = fx.fx.bound_event()
        self.assertEqual(fx.fx.event(event_id)["state"], "started")
        self.assert_blocked(fx.archive, "event-not-complete", event_id)
        self.assertIsNone(fx.ref_tip())

    def test_archive_altered_member_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        target = fx.repo / fx.fx.event(event_id)["result_path"]
        target.write_bytes(target.read_bytes() + b"tampered\n")
        self.assert_blocked(fx.archive, ("generation-member-invalid", "material-changed"), event_id)
        self.assertIsNone(fx.ref_tip())


    def test_archive_rejects_lf_index_info_injection_before_adding_anchor_path(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        old_generation = fx.archive(fx.completed(observer))["generation_sha256"]
        event_id = fx.completed(observer)
        fake_oid = store._write_blob(fx.repo, b"forged anchor\n")
        key = (
            "evidence/replay/" + event_id.replace(":", "-") + "/x\n100644 "
            + fake_oid + "\tanchors/" + old_generation + ".json"
        )
        replay_bytes = b"forged replay output\n"
        target = fx.repo / SCOPE / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(replay_bytes)
        journal_path = fx.repo / SCOPE / ef.phase_artifact_core.JOURNAL_NAME
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        journal["owned"][key] = sha256_bytes(replay_bytes)
        journal_path.write_text(json.dumps(journal), encoding="utf-8")
        tip = fx.ref_tip()

        with self.assertRaises(store.ArtifactBlocked):
            fx.archive(event_id)
        self.assertEqual(fx.ref_tip(), tip)
        self.assertNotIn(anchor_path(old_generation), fx.ref_paths())

    def test_cli_archive_is_archived_local_and_has_no_anchor(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        code, envelope, stderr = fx.cli("archive", "--progress-path", ef.PROGRESS, "--manifest", fx.manifest_path(event_id))
        self.assertEqual(code, 0, stderr)
        self.assertEqual(envelope["state"], "ok")
        self.assertEqual(envelope["result"]["custody"], "archived-local")
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])
        code, envelope, stderr = fx.cli("anchor")
        self.assertEqual(code, 2, stderr)
        self.assertEqual(envelope["state"], "argument-error")
        self.assertEqual(envelope["diagnostic"], "invalid-arguments")


# Anchor -------------------------------------------------------------------


class AnchorTests(CustodyCase):
    def test_live_observer_anchor_fields(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        result = fx.anchor(generation, observer)
        self.assertEqual(result["custody"], "anchored")
        self.assertFalse(result["reused"])
        self.assertIn(anchor_path(generation), fx.ref_paths())
        anchor = json.loads(fx.ref_blob(anchor_path(generation)))
        self.assertEqual(
            set(anchor),
            {"schema", "generation_sha256", "authority_record_sha256", "evidence_ref_oid", "event_id"},
        )
        self.assertEqual(anchor["schema"], "custody-anchor/v1")
        self.assertEqual(anchor["generation_sha256"], generation)
        self.assertEqual(anchor["event_id"], event_id)
        self.assertEqual(anchor, result["anchor"])
        self.assertEqual(result["anchor_ref_oid"], fx.ref_tip())
        origin = anchor["evidence_ref_oid"]
        self.assertEqual(sha256_bytes(fx.ref_blob("generations/" + generation + "/generation.json", origin)), generation)

    def test_identical_rerun_is_reused(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        first = fx.anchor(generation, observer)
        rerun = fx.anchor(generation, observer)
        self.assertTrue(rerun["reused"])
        self.assertEqual(rerun["anchor_ref_oid"], first["anchor_ref_oid"])
        self.assertEqual(fx.ref_tip(), first["anchor_ref_oid"])

    def test_absent_observer_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        tip = fx.ref_tip()
        self.assert_blocked(fx.anchor, "observer-unavailable", generation, None)
        self.assertEqual(fx.ref_tip(), tip)
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])

    def test_killed_observer_blocked_generation_survives(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        tip = fx.ref_tip()
        observer.kill(observer.last_handle())
        self.assert_blocked(fx.anchor, "observer-unavailable", generation, observer)
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])
        self.assertEqual(fx.ref_tip(), tip)
        self.assertIn("generations/" + generation + "/generation.json", fx.ref_paths())

    def test_foreign_observer_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        self.assert_blocked(fx.anchor, "observer-unavailable", generation, ef.FixtureObserver())
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])

    def test_anchor_survives_observer_exit(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        fx.anchor(generation, observer)
        before = fx.ref_blob(anchor_path(generation))
        observer.kill(observer.last_handle())
        self.assertEqual(fx.ref_blob(anchor_path(generation)), before)
        self.assertIn(anchor_path(generation), fx.ref_paths())

    def test_conflicting_anchor_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        competitor = {
            "schema": "custody-anchor/v1",
            "generation_sha256": generation,
            "authority_record_sha256": "0" * 64,
            "evidence_ref_oid": fx.ref_tip(),
            "event_id": event_id,
        }
        payload = json.dumps(competitor, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
        commit_into_ref(fx, anchor_path(generation), payload)
        self.assert_blocked(fx.anchor, "anchor-conflict", generation, observer)
        self.assertEqual(fx.ref_blob(anchor_path(generation)), payload)

    def test_anchor_cas_miss_then_retry(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        replacement, state = competing_writer(fx)
        with patch_store("_update_ref", replacement):
            self.assert_blocked(fx.anchor, "custody-ref-conflict", generation, observer)
        self.assertEqual(fx.ref_tip(), state["tip"])
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])
        result = fx.anchor(generation, observer)
        self.assertFalse(result["reused"])
        self.assertIn(anchor_path(generation), fx.ref_paths())
        parents = ef.git(fx.repo, "rev-list", "--parents", "-n", "1", result["anchor_ref_oid"]).split()
        self.assertEqual(parents[1], state["tip"])
        observer.kill(observer.last_handle())
        self.assert_blocked(fx.anchor, "observer-unavailable", generation, observer)

    def test_a_reseal_with_another_binding_blocks(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        real = observer.seal_authority

        async def reseal(binding):
            record = await real(binding)
            record["native_profile"] = "another-profile"
            return record

        observer.seal_authority = reseal
        tip = fx.ref_tip()
        self.assert_blocked(fx.anchor, "authority-invalid", generation, observer)
        self.assertEqual(fx.ref_tip(), tip)
        self.assertEqual([p for p in fx.ref_paths() if p.startswith("anchors/")], [])

    def test_another_anchor_for_the_same_event_blocks(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        other = "f" * 64
        competitor = {
            "schema": "custody-anchor/v1",
            "generation_sha256": other,
            "authority_record_sha256": fx.fx.event(event_id)["authority_sha256"],
            "evidence_ref_oid": fx.ref_tip(),
            "event_id": event_id,
        }
        payload = json.dumps(competitor, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
        commit_into_ref(fx, anchor_path(other), payload)
        self.assert_blocked(fx.anchor, "anchor-conflict", generation, observer)
        self.assertNotIn(anchor_path(generation), fx.ref_paths())
        self.assertEqual(fx.ref_blob(anchor_path(other)), payload)


# Restore / export / verify / profile --------------------------------------


class RestoreTests(CustodyCase):
    def test_full_chain_restore_without_original_scope(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.custody_chain(event_id, observer)
        record = generation_record(fx, generation)
        for member in record["members"]:
            target = fx.repo / SCOPE / member["path"]
            if target.is_file():
                target.unlink()
        shutil.rmtree(fx.repo / SCOPE / ".tmp", ignore_errors=True)
        destination = (fx.custody / "restored-copy").resolve()
        result = fx.restore(generation, destination)
        self.assertEqual(result["generation_sha256"], generation)
        self.assertEqual(result["destination"], str(destination))
        self.assertEqual(sha256_bytes((destination / "generation.json").read_bytes()), generation)
        for member in record["members"]:
            blob = (destination / "members" / member["path"]).read_bytes()
            self.assertEqual(sha256_bytes(blob), member["sha256"], member["path"])
        self.assertEqual(len([p for p in (destination / "members").rglob("*") if p.is_file()]), len(record["members"]))
        self.assertTrue(str(destination).startswith(str(fx.custody)))

    def test_restore_occupied_target_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.custody_chain(fx.completed(observer), observer)
        destination = (fx.custody / "occupied").resolve()
        destination.mkdir()
        marker = destination / "keep.txt"
        marker.write_bytes(b"keep\n")
        self.assert_blocked(fx.restore, "restore-target-occupied", generation, destination)
        self.assertEqual(marker.read_bytes(), b"keep\n")
        self.assertEqual(sorted(p.name for p in destination.iterdir()), ["keep.txt"])

    def test_discard_restore_refuses_same_inode_claim_without_nonce(self):
        fx = self.fixture(profile=False)
        destination = fx.custody / "nonce-missing"
        destination.mkdir()
        marker = destination / "keep.txt"
        marker.write_bytes(b"keep\n")
        info = os.stat(destination)
        legacy_claim = {
            "schema": store.RESTORE_CLAIM_SCHEMA,
            "generation_sha256": "a" * 64,
            "destination": str(destination),
            "device": info.st_dev,
            "inode": info.st_ino,
        }
        store._claim_path(destination).write_text(json.dumps(legacy_claim), encoding="utf-8")

        self.assert_blocked(store.discard_restoration, "restore-target-foreign", destination)
        self.assertEqual(marker.read_bytes(), b"keep\n")
        self.assertEqual((os.stat(destination).st_dev, os.stat(destination).st_ino), (info.st_dev, info.st_ino))

    def test_discard_restore_clears_a_legacy_claim_whose_destination_is_gone(self):
        fx = self.fixture(profile=False)
        destination = fx.custody / "legacy-gone"
        legacy_claim = {
            "schema": store.RESTORE_CLAIM_SCHEMA,
            "generation_sha256": "a" * 64,
            "destination": str(destination),
            "device": 1,
            "inode": 2,
        }
        store._claim_path(destination).write_text(json.dumps(legacy_claim), encoding="utf-8")

        self.assertTrue(store.discard_restoration(destination)["discarded"])
        self.assertFalse(os.path.lexists(store._claim_path(destination)))
        self.assertFalse(os.path.lexists(destination))

    def test_restore_claim_nonce_is_written_through_the_open_destination(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.archive(fx.completed(observer))["generation_sha256"]
        fx.export(generation)
        destination = fx.custody / "nonce-created"
        observed = {}

        def inspect_claim(directory, path, *rest):
            claim = json.loads(store._claim_path(destination).read_text(encoding="utf-8"))
            observed["nonce"] = claim.get("nonce")
            observed["inode"] = os.fstat(directory).st_ino
            observed["claim_inode"] = claim.get("inode")
            observed["owner_uid"] = claim.get("owner_uid")
            observed["claim_file_uid"] = os.stat(store._claim_path(destination)).st_uid
            try:
                marker_fd = os.open(
                    ".restore-claim-nonce", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory
                )
            except OSError:
                observed["marker"] = None
            else:
                try:
                    observed["marker"] = os.read(marker_fd, 128).decode("ascii")
                finally:
                    os.close(marker_fd)
            raise store.StoreBlocked("generation-invalid", "injected after claim creation")

        with patch_store("_write_member", inspect_claim):
            self.assert_blocked(fx.restore, "generation-invalid", generation, destination)
        self.assertEqual(observed["nonce"], observed["marker"])
        self.assertTrue(observed["nonce"])
        self.assertEqual(observed["inode"], observed["claim_inode"])
        self.assertEqual(observed["claim_file_uid"], os.geteuid())
        self.assertEqual(observed["owner_uid"], os.geteuid())
        self.assertIsNotNone(observed["inode"])

    def test_restore_tampered_bundle_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.custody_chain(fx.completed(observer), observer)
        bundle = fx.bundle_root / (generation + ".bundle")
        payload = bytearray(bundle.read_bytes())
        payload[-1] ^= 0xFF
        bundle.write_bytes(bytes(payload))
        destination = (fx.custody / "tampered").resolve()
        self.assert_blocked(
            fx.restore, ("generation-invalid", "bundle-invalid", "custody-unavailable"),
            generation, destination, bundle,
        )
        self.assertFalse(destination.exists())

    def test_restore_missing_generation_blocked(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.custody_chain(fx.completed(observer), observer)
        bundle = fx.bundle_root / (generation + ".bundle")
        destination = (fx.custody / "missing").resolve()
        self.assert_blocked(fx.restore, "generation-invalid", "0" * 64, destination, bundle)
        self.assertFalse(destination.exists())

    def test_restore_retries_short_member_writes(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.archive(fx.completed(observer))["generation_sha256"]
        fx.export(generation)
        record_path = "generations/" + generation + "/generation.json"
        expected = fx.ref_blob(record_path)
        destination = fx.custody / "short-write"
        real_member = store._write_member
        real_write = os.write
        shortened = []

        def write_short_once(fd, payload):
            if not shortened:
                shortened.append(True)
                return real_write(fd, bytes(payload)[:-1])
            return real_write(fd, payload)

        def short_member(directory, path, *args):
            store.os.write = write_short_once
            try:
                return real_member(directory, path, *args)
            finally:
                store.os.write = real_write

        with patch_store("_write_member", short_member):
            fx.restore(generation, destination)
        self.assertTrue(shortened)
        self.assertEqual((destination / "generation.json").read_bytes(), expected)

    def test_restore_blocks_malformed_generation_record_shapes_before_writing(self):
        fx = self.fixture(profile=False)
        malformed = (
            b"[]",
            store.canonical_json({"schema": store.GENERATION_SCHEMA, "members": [
                {"path": [], "sha256": "0" * 64, "size": 1},
            ]}).encode("utf-8"),
            store.canonical_json({"schema": store.GENERATION_SCHEMA, "members": [
                {"path": "safe/path", "sha256": [], "size": 1},
            ]}).encode("utf-8"),
            store.canonical_json({"schema": store.GENERATION_SCHEMA, "members": [
                {"path": "safe/path", "sha256": "0" * 64, "size": "1"},
            ]}).encode("utf-8"),
        )
        real_member = store._write_member
        for index, payload in enumerate(malformed):
            with self.subTest(index=index):
                generation, bundle = crafted_member_bundle(
                    fx, "safe/path", "shape-" + str(index), record_payload=payload,
                )
                destination = fx.custody / ("malformed-" + str(index))
                writes = []

                def record_write(*args):
                    writes.append(args[1])
                    return real_member(*args)

                with patch_store("_write_member", record_write):
                    self.assert_blocked(fx.restore, "generation-invalid", generation, destination, bundle)
                self.assertEqual(writes, [])
                self.assertFalse(destination.exists())

    def test_restore_rejects_handmade_tree_member_paths_before_writing(self):
        fx = self.fixture(profile=False)
        for index, member_path in enumerate(("../escape", "/abs", "a//b")):
            with self.subTest(member_path=member_path):
                generation, bundle = crafted_member_bundle(fx, member_path, str(index))
                destination = fx.custody / ("hostile-restore-" + str(index))
                self.assert_blocked(fx.restore, "generation-invalid", generation, destination, bundle)
                self.assertFalse(destination.exists())
                self.assertFalse((fx.custody / "escape").exists())

    def test_export_bundle_out_is_archived_local_after_anchor(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.custody_chain(fx.completed(observer), observer)
        out = (fx.custody / "caller.bundle").resolve()
        result = fx.export(generation, out)
        self.assertEqual(result["custody"], "archived-local")
        self.assertEqual(result["bundle_path"], str(out))
        self.assertTrue(out.is_file())
        self.assertEqual(result["bundle_tip"], fx.ref_tip())

    def test_export_profile_custody_follows_anchor(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.archive(fx.completed(observer))["generation_sha256"]
        before = fx.export(generation)
        self.assertEqual(before["custody"], "archived-local")
        (fx.bundle_root / (generation + ".bundle")).unlink()
        fx.anchor(generation, observer)
        after = fx.export(generation)
        self.assertEqual(after["custody"], "anchored")
        self.assertEqual(after["bundle_tip"], fx.ref_tip())

    def test_export_preserves_and_blocks_an_unowned_partial_collision(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        generation = fx.archive(fx.completed(observer))["generation_sha256"]
        partial = fx.bundle_root / ("." + generation + ".bundle.partial")
        partial.write_bytes(b"foreign keep\n")
        final = fx.bundle_root / (generation + ".bundle")
        self.assert_blocked(fx.export, "bundle-collision", generation)
        self.assertEqual(partial.read_bytes(), b"foreign keep\n")
        self.assertFalse(final.exists())
        partial.unlink()
        first = fx.export(generation)
        self.assertTrue(Path(first["bundle_path"]).is_file())
        final.write_bytes(b"not a bundle\n")
        self.assert_blocked(fx.export, "bundle-collision", generation)
        self.assertEqual(final.read_bytes(), b"not a bundle\n")

    def test_verify_custody_chain_and_failures(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.custody_chain(event_id, observer)
        row = fx.fx.event(event_id)
        restored = (fx.repo / SCOPE / cf.RESTORED).resolve()
        self.assertEqual(store.verify_custody(fx.repo, row, restored), generation)

        other = self.fixture()
        other_event = other.fx.bound_event()
        self.assert_blocked(
            store.verify_custody, "custody-unproved",
            other.repo, other.fx.event(other_event), (other.repo / SCOPE / cf.RESTORED).resolve(),
        )

        bundle = fx.bundle_root / (generation + ".bundle")
        bundle.unlink()
        self.assert_blocked(store.verify_custody, "custody-unproved", fx.repo, row, restored)
        fx.export(generation)

        member = next(p for p in fx.ref_paths() if p.startswith("generations/" + generation + "/members/"))
        key = member.split("/members/", 1)[1]
        path = restored / "members" / key
        path.write_bytes(path.read_bytes() + b"tampered\n")
        self.assert_blocked(store.verify_custody, "restored-mismatch", fx.repo, row, restored)

    def test_a_bundle_with_a_garbage_pack_is_not_custody(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.custody_chain(event_id, observer)
        bundle = fx.bundle_root / (generation + ".bundle")
        header = bundle.read_bytes().split(b"\n\n", 1)[0]
        bundle.write_bytes(header + b"\n\nPACK garbage, not a pack")
        restored = (fx.repo / SCOPE / cf.RESTORED).resolve()
        self.assert_blocked(store.verify_custody, "custody-unproved", fx.repo, fx.fx.event(event_id), restored)

    def test_an_oversized_generation_record_is_rejected_before_reading(self):
        fx = self.fixture()
        hostile = fx.custody / "hostile"
        ef.git(fx.custody, "init", "-q", str(hostile))
        generation = "a" * 64
        record = hostile / "generations" / generation / "generation.json"
        record.parent.mkdir(parents=True)
        record.write_bytes(b"0" * 4096)
        ef.git(hostile, "add", "-A")
        ef.git(hostile, "-c", "user.name=x", "-c", "user.email=x@x.invalid", "commit", "-q", "-m", "hostile")
        ef.git(hostile, "update-ref", cf.EVIDENCE_REF, "HEAD")
        bundle = fx.custody / "hostile.bundle"
        ef.git(hostile, "bundle", "create", "-q", str(bundle), cf.EVIDENCE_REF)
        destination = fx.custody / "hostile-restore"
        real = store.MAX_RECORD_BYTES
        store.MAX_RECORD_BYTES = 1024
        try:
            self.assert_blocked(fx.restore, "restore-limit-exceeded", generation, destination, bundle)
        finally:
            store.MAX_RECORD_BYTES = real
        self.assertFalse(destination.exists())

    def test_restore_cleanup_never_removes_a_substituted_directory(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        fx.export(generation)
        destination = fx.custody / "substituted"
        real = store._write_member

        def substitute(directory, path, *rest):
            os.rename(destination, fx.custody / "moved-away")
            destination.mkdir()
            (destination / "foreign-keep.txt").write_bytes(b"keep\n")
            raise store.StoreBlocked("generation-invalid", "injected")

        with patch_store("_write_member", substitute):
            self.assert_blocked(fx.restore, "generation-invalid", generation, destination)
        self.assertEqual((destination / "foreign-keep.txt").read_bytes(), b"keep\n")
        self.assertIs(real, store._write_member)

    def raced_cleanup(self, swap_at):
        """Fail a restore, then swap the destination at cleanup's `swap_at`-th path-based step.

        Returns (swapped, foreign file bytes or None).
        """
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        fx.export(generation)
        destination = fx.custody / "raced"
        armed, seen, swapped = [], [], []
        real_lstat, real_rmdir = os.lstat, os.rmdir

        def failing(directory, path, *rest):
            armed.append(True)
            raise store.StoreBlocked("generation-invalid", "injected")

        def swap(path):
            if armed and not swapped and str(path) == str(destination):
                seen.append(True)
                if len(seen) == swap_at:
                    swapped.append(True)
                    os.rename(destination, fx.custody / "raced-owned")
                    destination.mkdir()
                    (destination / "foreign-keep.txt").write_bytes(b"keep\n")

        def racing_lstat(path, *args, **kwargs):
            result = real_lstat(path, *args, **kwargs)
            swap(path)  # right after an identity check
            return result

        def racing_rmdir(path, *args, **kwargs):
            swap(path)  # right before a path-based removal
            return real_rmdir(path, *args, **kwargs)

        with patch_store("_write_member", failing):
            os.lstat, os.rmdir = racing_lstat, racing_rmdir
            try:
                self.assert_blocked(fx.restore, "generation-invalid", generation, destination)
            finally:
                os.lstat, os.rmdir = real_lstat, real_rmdir
        keep = destination / "foreign-keep.txt"
        return bool(swapped), keep.read_bytes() if keep.exists() else None

    def test_restore_cleanup_survives_a_substitution_after_any_identity_check(self):
        """A swap at any path-based step of cleanup never deletes the foreign directory (TOCTOU)."""
        swaps = 0
        for swap_at in (1, 2, 3):
            swapped, keep = self.raced_cleanup(swap_at)
            if swapped:
                swaps += 1
                self.assertEqual(keep, b"keep\n", "swap at path step #" + str(swap_at))
        self.assertGreaterEqual(swaps, 1)

    def test_restore_cleanup_never_descends_into_a_swapped_subdirectory(self):
        """A subdirectory replaced between cleanup's stat and open keeps its foreign bytes."""
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        fx.export(generation)
        destination = fx.custody / "raced-sub"
        foreign = fx.custody / "foreign-sub"
        foreign.mkdir()
        (foreign / "foreign-keep.txt").write_bytes(b"keep\n")
        armed, swapped = [], []
        real_open = os.open

        def failing(directory, path, *rest):
            os.mkdir("members", 0o700, dir_fd=directory)
            armed.append(True)
            raise store.StoreBlocked("generation-invalid", "injected")

        def racing_open(path, flags, *args, **kwargs):
            if armed and not swapped and path == "members" and kwargs.get("dir_fd") is not None:
                swapped.append(True)
                os.rename(destination / "members", fx.custody / "owned-members")
                os.rename(foreign, destination / "members")
            return real_open(path, flags, *args, **kwargs)

        with patch_store("_write_member", failing):
            os.open = racing_open
            try:
                self.assert_blocked(fx.restore, "generation-invalid", generation, destination)
            finally:
                os.open = real_open
        self.assertTrue(swapped)
        self.assertEqual((destination / "members" / "foreign-keep.txt").read_bytes(), b"keep\n")

    def test_a_symlinked_temporary_bundle_is_never_written_through(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        foreign = fx.custody / "foreign-target"
        foreign.write_bytes(b"foreign\n")
        partial = fx.bundle_root / ("." + generation + ".bundle.partial")
        os.symlink(foreign, partial)
        self.assert_blocked(fx.export, "bundle-collision", generation)
        self.assertEqual(foreign.read_bytes(), b"foreign\n")
        self.assertTrue(os.path.islink(partial))
        self.assertFalse((fx.bundle_root / (generation + ".bundle")).exists())

    def test_a_pre_anchor_profile_bundle_is_refreshed_after_anchoring(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.archive(event_id)["generation_sha256"]
        self.assertEqual(fx.export(generation)["custody"], "archived-local")
        fx.anchor(generation, observer)
        result = fx.export(generation)
        self.assertEqual((result["custody"], result["reused"], result["bundle_tip"]), ("anchored", False, fx.ref_tip()))
        restored = (fx.repo / SCOPE / cf.RESTORED)
        fx.restore(generation, restored)
        self.assertEqual(store.verify_custody(fx.repo, fx.fx.event(event_id), restored.resolve()), generation)

    def test_a_sufficient_bundle_is_reused_after_the_ref_moves(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.custody_chain(event_id, observer)
        before = (fx.bundle_root / (generation + ".bundle")).read_bytes()
        fx.competing_commit()
        result = fx.export(generation)
        self.assertTrue(result["reused"])
        self.assertEqual((fx.bundle_root / (generation + ".bundle")).read_bytes(), before)

    def test_verify_custody_copied_anchor_has_no_authority(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        event_id = fx.completed(observer)
        generation = fx.custody_chain(event_id, observer)
        row = fx.fx.event(event_id)
        clone = (fx.custody / "clone").resolve()
        subprocess.run(("git", "clone", "-q", "--no-local", str(fx.repo), str(clone)), check=True)
        ef.git(clone, "fetch", "-q", str(fx.repo), cf.EVIDENCE_REF + ":refs/copied/evidence")
        copied = subprocess.run(
            ("git", "cat-file", "blob", "refs/copied/evidence:" + anchor_path(generation)),
            cwd=str(clone), stdout=subprocess.PIPE, check=True,
        ).stdout
        self.assertEqual(copied, fx.ref_blob(anchor_path(generation)))
        self.assertIsNone(fx.ref_tip(clone))
        self.assert_blocked(
            store.verify_custody, "custody-unproved",
            clone, row, (clone / SCOPE / cf.RESTORED).resolve(),
        )

    def test_profile_missing_section(self):
        fx = self.fixture(profile=False)
        self.assert_blocked(store.load_profile, "custody-profile-unavailable", fx.repo)

    def test_profile_unknown_key_invalid(self):
        fx = self.fixture()
        ef.git(fx.repo, "config", "--local", "compound-loop-evidence.extrakey", "x")
        self.assert_blocked(store.load_profile, "custody-profile-invalid", fx.repo)

    def test_profile_bundleroot_inside_worktree_invalid(self):
        fx = self.fixture()
        inside = fx.repo / "inside-bundles"
        inside.mkdir()
        fx.configure(bundleroot=str(inside))
        self.assert_blocked(store.load_profile, "custody-profile-invalid", fx.repo)

    def test_profile_temporary_bundleroot_invalid(self):
        """A bundle root under the system temporary directory is disposable, not custody."""
        fx = self.fixture()
        temporary = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(temporary), True)
        for root in (temporary, Path("/tmp").resolve()):
            fx.configure(bundleroot=str(root))
            error = self.assert_blocked(store.load_profile, "custody-profile-invalid", fx.repo)
            self.assertIn("temporary", str(error))

    def test_profile_temporary_remote_invalid(self):
        """A custody remote whose local path is temporary cannot certify either."""
        fx = self.fixture()
        temporary = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(temporary), True)
        remote = temporary / "remote.git"
        ef.git(temporary, "init", "-q", "--bare", str(remote))
        ef.git(fx.repo, "remote", "set-url", "custody", str(remote))
        error = self.assert_blocked(store.load_profile, "custody-profile-invalid", fx.repo)
        self.assertIn("temporary", str(error))

    def test_profile_relative_bundleroot_invalid(self):
        fx = self.fixture()
        fx.configure(bundleroot="relative/bundles")
        self.assert_blocked(store.load_profile, "custody-profile-invalid", fx.repo)

    def test_prepare_push_never_executes(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        fx.archive(fx.completed(observer))
        packet = store.prepare_push(fx.repo)
        tip = fx.ref_tip()
        self.assertEqual(packet["schema"], "custody-transfer-packet/v1")
        self.assertEqual(packet["direction"], "push")
        self.assertEqual(packet["remote"], "custody")
        self.assertEqual(packet["ref"], cf.EVIDENCE_REF)
        self.assertEqual(packet["local_oid"], tip)
        self.assertEqual(packet["command"], ["git", "push", "custody", tip + ":" + cf.EVIDENCE_REF])
        self.assertEqual(ef.git(fx.remote, "for-each-ref", "--format=%(refname) %(objectname)"), "")

    def test_verify_remote_cli_requires_consent_before_ls_remote(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        fx.archive(fx.completed(observer))
        packet_path = fx.custody / "push-packet.json"
        packet_path.write_text(json.dumps(store.prepare_push(fx.repo)), encoding="utf-8")
        real_git = store._git
        remote_calls = []

        def track_remote(repo, *args, **kwargs):
            if args[:1] == ("ls-remote",):
                remote_calls.append(args)
            return real_git(repo, *args, **kwargs)

        with patch_store("_git", track_remote):
            code, envelope = store.run([
                "verify-remote", "--repo", str(fx.repo), "--progress-path", ef.PROGRESS,
                "--packet", str(packet_path),
            ])
        self.assertEqual((code, envelope["state"], envelope["diagnostic"]),
                         (1, "blocked", "remote-consent-required"), envelope)
        self.assertEqual(remote_calls, [])

    def test_prepare_fetch_packet_schema(self):
        fx = self.fixture()
        observer = ef.FixtureObserver()
        fx.archive(fx.completed(observer))
        packet = store.prepare_fetch(fx.repo)
        self.assertEqual(packet["schema"], "custody-transfer-packet/v1")
        self.assertEqual(packet["direction"], "fetch")
        self.assertEqual(packet["remote"], "custody")
        self.assertEqual(packet["ref"], cf.EVIDENCE_REF)
        self.assertEqual(packet["local_oid"], fx.ref_tip())
        self.assertEqual(packet["command"][0:2], ["git", "fetch"])


if __name__ == "__main__":
    unittest.main()
