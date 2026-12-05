#!/usr/bin/env python3
"""Complete immutable evidence generations with race-safe custody.

A generation is every journal-owned artifact one completed review event binds:
its sealed result, replay manifest and owned materials, dispatch receipt,
observer-authority record, and any USER approval records. Generations live on
`refs/notes/compound-loop-evidence`; each update is a compare-and-swap, and
archive commits keep the reviewed source commits reachable as parents.

Custody kinds:
- archived-local: the generation exists in this repository or in a
  caller-selected export. It never authorizes acceptance.
- anchored: the live minting observer re-sealed the archived authority record
  and appended `anchors/<G>.json` to the evidence ref. Only the live ref and
  the closed custody profile in the repository's local Git config are read
  when verifying custody; a copied index inside a bundle has no authority.

The ordinary CLI can archive, export, restore, and prepare transfer packets.
It has no anchor operation; `anchor_generation` needs a live observer and is
reachable only in-process. No operation pushes or fetches on its own.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence_contract import (  # noqa: E402
    OID, ContractBlocked, canonical_json, event_slug, ledger, sha256_bytes, validate_contract,
)
from phase_artifact_core import (  # noqa: E402
    AUTHORITY_PREFIX, DIRECTORY_FLAGS, ArtifactBlocked, publish, read_journal, repo_relative,
)

EVIDENCE_REF = "refs/notes/compound-loop-evidence"
GENERATION_SCHEMA = "evidence-generation/v1"
ANCHOR_SCHEMA = "custody-anchor/v1"
PACKET_SCHEMA = "custody-transfer-packet/v1"
REMOTE_RECEIPT_SCHEMA = "remote-custody-receipt/v1"
ENVELOPE_SCHEMA = "evidence-store-operation/v1"
RESTORE_CLAIM_SCHEMA = "restore-claim/v1"
PROFILE_SECTION = "compound-loop-evidence"
PROFILE_KEYS = frozenset(("bundleroot", "retentionowner", "supportlifetimedays", "remote"))
ZERO_OID = "0" * 40
EVENT_MEMBER_FIELDS = (
    "result_path", "manifest_path", "dispatch_receipt_path", "authority_path",
    "approval_request_path", "approval_receipt_path", "approval_path",
)
# Trusted host limits (plan: host limits before extraction and output collection).
MAX_BUNDLE_BYTES = 1 << 30
MAX_TOTAL_BYTES = 1 << 30
MAX_MEMBER_BYTES = 512 << 20
MAX_MEMBERS = 10000
MAX_PATH_PARTS = 32
MAX_PATH_BYTES = 1024
MAX_RECORD_BYTES = 16 << 20
RESTORE_NONCE_NAME = ".restore-claim-nonce"
RESTORE_CHUNK_BYTES = 1 << 20
STORE_IDENTITY = {
    "GIT_AUTHOR_NAME": "compound-loop evidence store",
    "GIT_AUTHOR_EMAIL": "evidence-store@compound-loop.invalid",
    "GIT_COMMITTER_NAME": "compound-loop evidence store",
    "GIT_COMMITTER_EMAIL": "evidence-store@compound-loop.invalid",
}


class StoreBlocked(ArtifactBlocked):
    """A fail-closed custody result carrying one named diagnostic."""

    def __init__(self, diagnostic, detail):
        super().__init__(diagnostic + ": " + detail)
        self.diagnostic = diagnostic


class ArgumentBlocked(RuntimeError):
    """Invalid command-line arguments."""


def reject(diagnostic, detail):
    raise StoreBlocked(diagnostic, detail)


# Git access ------------------------------------------------------------------


def _git(repo, *args, stdin=None, env=None, check=True):
    merged = dict(os.environ)
    merged.update(env or {})
    result = subprocess.run(
        ("git",) + args, cwd=str(repo), input=stdin, env=merged,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if check and result.returncode:
        reject("git-unavailable", " ".join(args[:2]) + ": " + result.stderr.decode("utf-8", "replace").strip())
    return result


def _text(repo, *args, **kwargs):
    return _git(repo, *args, **kwargs).stdout.decode("utf-8").strip()


def ref_tip(repo, ref=EVIDENCE_REF):
    result = _git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}", check=False)
    value = result.stdout.decode("utf-8").strip()
    return value if result.returncode == 0 and OID.fullmatch(value) else None


def _blob_at(repo, commit, path):
    result = _git(repo, "cat-file", "blob", commit + ":" + path, check=False)
    return result.stdout if result.returncode == 0 else None


def _tree_paths(repo, commit, prefix):
    """Map path -> (mode, type, oid, size) for every entry under `prefix` at `commit`."""
    listing = _git(repo, "ls-tree", "-r", "-l", "-z", "--full-tree", commit, "--", prefix).stdout
    entries = {}
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        meta, _, path = raw.partition(b"\t")
        mode, kind, oid, size = meta.decode("ascii").split()
        entries[path.decode("utf-8")] = (mode, kind, oid, None if size == "-" else int(size))
    return entries


def _commit_exists(repo, oid):
    return _git(repo, "cat-file", "-e", oid + "^{commit}", check=False).returncode == 0


def _write_blob(repo, payload):
    return _text(repo, "hash-object", "-w", "--stdin", stdin=payload)


def _tree_entries(repo, treeish):
    """Map every blob path in a Git tree to its exact entry metadata."""
    listing = _git(repo, "ls-tree", "-r", "-l", "-z", "--full-tree", treeish).stdout
    entries = {}
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        meta, _, path = raw.partition(b"\t")
        mode, kind, oid, size = meta.decode("ascii").split()
        entries[path.decode("utf-8")] = (mode, kind, oid, None if size == "-" else int(size))
    return entries


def _assert_tree_additions(repo, base, tree, additions, expected_prefix):
    """Reject any write-tree result other than the exact expected additions."""
    before = {} if base is None else _tree_entries(repo, base)
    after = _tree_entries(repo, tree)
    expected = set(additions)
    added = set(after) - set(before)
    changed = {path for path in set(before) & set(after) if before[path] != after[path]}
    removed = set(before) - set(after)
    mismatched = {
        path for path, oid in additions.items()
        if path not in after or after[path][:3] != ("100644", "blob", oid)
    }
    if (not expected or any(not path.startswith(expected_prefix) for path in expected)
            or added != expected or changed or removed or mismatched):
        reject("generation-invalid", "write-tree contains paths outside the expected additions")


def _commit_tree(repo, base, additions, parents, message, expected_prefix):
    """Write one commit whose tree is `base`'s tree plus `additions` {path: blob_oid}."""
    handle, index = tempfile.mkstemp(prefix="evidence-index-")
    os.close(handle)
    os.unlink(index)
    env = {"GIT_INDEX_FILE": index}
    try:
        if base is None:
            _git(repo, "read-tree", "--empty", env=env)
        else:
            _git(repo, "read-tree", base, env=env)
        records = b"".join(
            b"100644 " + oid.encode("ascii") + b"\t" + path.encode("utf-8") + b"\0"
            for path, oid in sorted(additions.items())
        )
        _git(repo, "update-index", "--add", "-z", "--index-info", stdin=records, env=env)
        tree = _text(repo, "write-tree", env=env)
        _assert_tree_additions(repo, base, tree, additions, expected_prefix)
    finally:
        if os.path.exists(index):
            os.unlink(index)
    args = ["commit-tree", "--no-gpg-sign", tree]
    for parent in parents:
        args += ["-p", parent]
    args += ["-m", message]
    return _text(repo, *args, env=STORE_IDENTITY)


def _update_ref(repo, new, old):
    """Compare-and-swap the evidence ref from `old` (None = absent) to `new`."""
    result = _git(repo, "update-ref", EVIDENCE_REF, new, old or ZERO_OID, check=False)
    if result.returncode:
        reject("custody-ref-conflict", EVIDENCE_REF + " moved before compare-and-swap; revalidate against the new tip")


# Custody profile ---------------------------------------------------------------


def _temporary_roots():
    """Resolved system temporary directories; custody under them is disposable."""
    roots = set()
    for value in (tempfile.gettempdir(), os.environ.get("TMPDIR"), os.environ.get("TEMP"),
                  os.environ.get("TMP"), "/tmp", "/var/tmp"):
        if value and os.path.isdir(value):
            roots.add(Path(value).resolve())
    return roots


def _is_temporary(path):
    resolved = Path(path).resolve()
    return any(resolved == root or root in resolved.parents for root in _temporary_roots())


def _worktree(repo):
    return Path(_text(repo, "rev-parse", "--show-toplevel")).resolve()


def load_profile(repo):
    """Read the closed operator-owned custody profile from local Git config only."""
    repo = Path(repo).resolve(strict=True)
    result = _git(repo, "config", "--local", "--null", "--get-regexp", "^" + PROFILE_SECTION + r"\.", check=False)
    if result.returncode not in (0, 1):
        reject("custody-profile-invalid", "local Git config is unreadable")
    values = {}
    for item in result.stdout.split(b"\0"):
        if not item:
            continue
        key, _, value = item.decode("utf-8").partition("\n")
        name = key[len(PROFILE_SECTION) + 1:]
        if name not in PROFILE_KEYS:
            reject("custody-profile-invalid", "unknown profile key " + key)
        if name in values:
            reject("custody-profile-invalid", "profile key " + key + " repeats")
        values[name] = value
    if not values:
        reject("custody-profile-unavailable", "no " + PROFILE_SECTION + " section in local Git config")
    missing = sorted({"bundleroot", "retentionowner", "supportlifetimedays"} - set(values))
    if missing:
        reject("custody-profile-invalid", "missing " + ", ".join(missing))
    root = values["bundleroot"]
    if not os.path.isabs(root):
        reject("custody-profile-invalid", "bundleroot must be absolute")
    info = os.lstat(root) if os.path.lexists(root) else None
    if info is None or not stat.S_ISDIR(info.st_mode):
        reject("custody-profile-invalid", "bundleroot is not an existing real directory")
    resolved = Path(root).resolve(strict=True)
    worktree = _worktree(repo)
    if resolved == worktree or worktree in resolved.parents:
        reject("custody-profile-invalid", "bundleroot is inside the producer worktree")
    if _is_temporary(resolved):
        reject("custody-profile-invalid", "bundleroot is under a temporary directory")
    if not values["retentionowner"].strip():
        reject("custody-profile-invalid", "retentionowner is empty")
    lifetime = values["supportlifetimedays"]
    if not lifetime.isdigit() or int(lifetime) < 1:
        reject("custody-profile-invalid", "supportlifetimedays must be a positive integer")
    remote = values.get("remote")
    if remote is not None:
        url = _git(repo, "remote", "get-url", remote, check=False)
        if url.returncode:
            reject("custody-profile-invalid", "remote " + remote + " is not configured")
        location = url.stdout.decode("utf-8").strip()
        local = location[len("file://"):] if location.startswith("file://") else location
        if os.path.isabs(local) and _is_temporary(local):
            reject("custody-profile-invalid", "remote " + remote + " is under a temporary directory")
    return {
        "bundle_root": str(resolved),
        "remote": remote,
        "retention_owner": values["retentionowner"],
        "support_lifetime_days": int(lifetime),
    }


# Members -------------------------------------------------------------------------


def _read_owned(repo, root, key, digest):
    """Read one journal-owned scope file without following links; bytes must match `digest`."""
    parts = PurePosixPath(key).parts
    try:
        repo_relative(key)
    except ArtifactBlocked:
        reject("generation-member-invalid", key)
    directory = os.open(str(repo), DIRECTORY_FLAGS)
    try:
        for part in PurePosixPath(root).parts + parts[:-1]:
            try:
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=directory)
            except OSError:
                reject("generation-member-invalid", key + " is not reachable without links")
            os.close(directory)
            directory = child
        try:
            handle = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory)
        except OSError:
            reject("generation-member-invalid", key + " is missing or a link")
    finally:
        os.close(directory)
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_MEMBER_BYTES:
            reject("generation-member-invalid", key + " is not a single-link regular file within limits")
        chunks = []
        while True:
            chunk = os.read(handle, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(handle)
    payload = b"".join(chunks)
    if sha256_bytes(payload) != digest:
        reject("generation-member-invalid", key + " differs from its owned digest")
    return payload


def _scope_key(root, value):
    return value[len(root) + 1:] if value.startswith(root + "/") else value


def _member_keys(root, event, manifest, owned):
    """Every scope artifact a fresh restore needs for this event.

    Besides the bound records and materials, this includes the journal-owned replay
    stage outputs under evidence/replay/<event>/. They are raw observations of the
    event; without them a fresh clone cannot hold the bytes the journal claims.
    """
    keys = set()
    replay_prefix = "evidence/replay/" + event_slug(str(event["id"])) + "/"
    keys.update(key for key in owned if key.startswith(replay_prefix))
    for field in EVENT_MEMBER_FIELDS:
        value = event.get(field)
        if value:
            keys.add(_scope_key(root, value))
    keys.add(_scope_key(root, manifest["source"]["path"]) if manifest["source"]["kind"] == "caller-requirements" else None)
    for material in manifest["materials"]["materials"]:
        if material["kind"] == "owned":
            keys.add(material["path"])
    for asset in manifest["verification"]["verification_assets"]:
        for observation in asset["observations"]:
            keys.add(observation["path"])
    for ref in manifest["verification"]["result_refs"]:
        keys.add(ref["path"])
    keys.discard(None)
    return sorted(keys)


def _source_commits(repo, event, manifest):
    commits = {str(event["reviewed_head"]), manifest["baseline"]}
    for material in manifest["materials"]["materials"]:
        selector = material.get("selector")
        if material["kind"] == "git" and isinstance(selector, str) and OID.fullmatch(selector):
            commits.add(selector)
    for oid in commits:
        if not isinstance(oid, str) or not OID.fullmatch(oid) or not _commit_exists(repo, oid):
            reject("source-commit-missing", str(oid))
    return sorted(commits)


def _complete_event(events, event_id):
    matches = [row for row in events if row.get("id") == event_id]
    if len(matches) != 1:
        reject("event-unknown", event_id)
    event = matches[0]
    if event.get("state") != "complete":
        reject("event-not-complete", event_id)
    if not event.get("authority_path") or not event.get("authority_sha256"):
        reject("authority-invalid", event_id + " has no sealed authority record")
    return event


def _generation_at(repo, commit, generation):
    path = commit + ":generations/" + generation + "/generation.json"
    size = _git(repo, "cat-file", "-s", path, check=False)
    if size.returncode:
        return None
    if int(size.stdout.decode("ascii").strip()) > MAX_RECORD_BYTES:
        reject("restore-limit-exceeded", generation + " record exceeds 16 MiB")
    payload = _blob_at(repo, commit, "generations/" + generation + "/generation.json")
    if payload is None:
        return None
    if sha256_bytes(payload) != generation:
        reject("generation-invalid", generation + " record bytes differ from its digest")
    record = json.loads(payload.decode("utf-8"))
    if not isinstance(record, dict):
        reject("generation-invalid", generation + " record is not an object")
    return record, payload


# Archive ---------------------------------------------------------------------------


def archive_generation(repo, progress_path, manifest_path):
    """Store one complete immutable generation for a completed event; returns archived-local custody."""
    repo = Path(repo).resolve(strict=True)
    root, values, events = ledger(repo, progress_path)
    if not str(manifest_path).startswith(root + "/"):
        manifest_path = root + "/" + str(manifest_path)
    try:
        checked = validate_contract(repo, progress_path, manifest_path)
    except ContractBlocked as exc:
        reject(exc.diagnostic, str(exc).partition(": ")[2])
    event = _complete_event(events, checked["event_id"])
    if (_scope_key(root, str(event.get("manifest_path"))) != _scope_key(root, checked["manifest_path"])
            or event.get("manifest_sha256") != checked["manifest_sha256"]):
        reject("manifest-unbound", checked["manifest_path"] + " is not the manifest bound to " + checked["event_id"])
    manifest = json.loads(_read_owned(repo, root, _scope_key(root, checked["manifest_path"]), checked["manifest_sha256"]).decode("utf-8"))
    _, _, state = read_journal(repo, root)
    owned = state["owned"]
    members = []
    payloads = {}
    for key in _member_keys(root, event, manifest, owned):
        digest = owned.get(key)
        if digest is None:
            reject("generation-member-invalid", key + " is not publisher-owned")
        payload = _read_owned(repo, root, key, digest)
        payloads[key] = payload
        members.append({"path": key, "sha256": digest, "size": len(payload)})
    if len(members) > MAX_MEMBERS or sum(item["size"] for item in members) > MAX_TOTAL_BYTES:
        reject("restore-limit-exceeded", "the generation exceeds the trusted host limits")
    authority_key = _scope_key(root, event["authority_path"])
    if not authority_key.startswith(AUTHORITY_PREFIX) or owned.get(authority_key) != event["authority_sha256"]:
        reject("authority-invalid", authority_key + " is not the privileged authority record")
    record = {
        "schema": GENERATION_SCHEMA,
        "event_id": event["id"],
        "feature": values["feature"],
        "reviewed_head": event["reviewed_head"],
        "manifest_path": _scope_key(root, checked["manifest_path"]),
        "manifest_sha256": checked["manifest_sha256"],
        "authority_record_sha256": event["authority_sha256"],
        "source_commits": _source_commits(repo, event, manifest),
        "members": members,
    }
    payload = canonical_json(record).encode("utf-8")
    generation = sha256_bytes(payload)
    tip = ref_tip(repo)
    result = {
        "generation_sha256": generation, "event_id": event["id"], "members": members,
        "custody": "archived-local", "evidence_ref": EVIDENCE_REF,
    }
    if tip is not None and _generation_at(repo, tip, generation) is not None:
        _verify_generation_tree(repo, tip, generation, record)
        result.update({"evidence_ref_oid": tip, "reused": True})
        return result
    additions = {"generations/" + generation + "/generation.json": _write_blob(repo, payload)}
    for key, member in payloads.items():
        additions["generations/" + generation + "/members/" + key] = _write_blob(repo, member)
    parents = ([tip] if tip else []) + [oid for oid in record["source_commits"] if oid != tip]
    commit = _commit_tree(
        repo, tip, additions, parents, "evidence generation " + generation + "\n\nevent: " + event["id"] + "\n",
        "generations/" + generation + "/",
    )
    _update_ref(repo, commit, tip)
    result.update({"evidence_ref_oid": commit, "reused": False})
    return result


def _verify_generation_tree(repo, commit, generation, record):
    prefix = "generations/" + generation + "/"
    entries = _tree_paths(repo, commit, prefix)
    expected = {prefix + "generation.json"} | {prefix + "members/" + item["path"] for item in record["members"]}
    if set(entries) != expected:
        reject("generation-invalid", generation + " tree does not hold exactly its members")
    for item in record["members"]:
        mode, kind, oid, size = entries[prefix + "members/" + item["path"]]
        if mode != "100644" or kind != "blob" or size != item["size"] or size > MAX_MEMBER_BYTES:
            reject("generation-invalid", item["path"] + " entry is not a regular blob of the recorded size")
        if _blob_sha256(repo, oid, size) != item["sha256"]:
            reject("generation-invalid", item["path"] + " bytes differ from the recorded digest")
    return entries


def _blob_sha256(repo, oid, size):
    """Hash one blob by streaming it; more bytes than `size` is an error."""
    hasher = hashlib.sha256()
    read = 0
    process = subprocess.Popen(("git", "cat-file", "blob", oid), cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            chunk = process.stdout.read(1 << 20)
            if not chunk:
                break
            read += len(chunk)
            if read > size:
                reject("generation-invalid", oid + " streams more bytes than recorded")
            hasher.update(chunk)
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()
    return hasher.hexdigest()


def _introducing_commit(repo, tip, generation):
    path = "generations/" + generation + "/generation.json"
    listing = _text(repo, "log", "--first-parent", "--format=%H", tip, "--", path).splitlines()
    if not listing:
        reject("generation-unknown", generation)
    return listing[-1]


# Anchor ----------------------------------------------------------------------------


def _anchors(repo, commit):
    anchors = {}
    for path, (mode, kind, oid, _size) in _tree_paths(repo, commit, "anchors/").items():
        payload = _git(repo, "cat-file", "blob", oid).stdout
        try:
            record = json.loads(payload.decode("utf-8"))
        except (UnicodeError, ValueError):
            reject("anchor-conflict", path + " is not a custody anchor")
        if (mode != "100644" or kind != "blob" or not isinstance(record, dict) or record.get("schema") != ANCHOR_SCHEMA
                or set(record) != {"schema", "generation_sha256", "authority_record_sha256", "evidence_ref_oid", "event_id"}
                or path != "anchors/" + str(record.get("generation_sha256")) + ".json"
                or canonical_json(record).encode("utf-8") != payload):
            reject("anchor-conflict", path + " is not a canonical custody anchor")
        anchors[path] = record
    return anchors


def _authority_binding(record):
    return {key: value for key, value in record.items() if key not in ("schema", "native_profile", "sealed_at")}


async def anchor_generation(repo, progress_path, generation, observer):
    """Append the independent authority anchor for G while its minting observer is live (native-only)."""
    if observer is None:
        reject("observer-unavailable", "anchoring requires the live minting observer")
    for name in ("owns", "is_live", "seal_authority"):
        if not callable(getattr(observer, name, None)):
            reject("observer-unavailable", "the observer lacks " + name)
    repo = Path(repo).resolve(strict=True)
    tip = ref_tip(repo)
    found = _generation_at(repo, tip, generation) if tip else None
    if found is None:
        reject("generation-unknown", generation + " is not archived on " + EVIDENCE_REF)
    record, _ = found
    _verify_generation_tree(repo, tip, generation, record)
    root, _, events = ledger(repo, progress_path)
    event = _complete_event(events, record["event_id"])
    if event["authority_sha256"] != record["authority_record_sha256"] or event["reviewed_head"] != record["reviewed_head"]:
        reject("authority-invalid", generation + " no longer matches the ledger event")
    by_sha = {}
    for item in record["members"]:
        by_sha.setdefault(item["sha256"], []).append(item["path"])
    authority_paths = [p for p in by_sha.get(record["authority_record_sha256"], []) if p.startswith(AUTHORITY_PREFIX)]
    if len(authority_paths) != 1:
        reject("authority-invalid", generation + " holds no single authority record")
    authority_payload = _blob_at(repo, tip, "generations/" + generation + "/members/" + authority_paths[0])
    authority = json.loads(authority_payload.decode("utf-8"))
    receipt_paths = [p for p in by_sha.get(authority.get("dispatch_receipt_sha256"), []) if p.startswith("reviews/dispatch/")]
    if len(receipt_paths) != 1:
        reject("authority-invalid", generation + " holds no dispatch receipt bound by its authority")
    receipt = json.loads(_blob_at(repo, tip, "generations/" + generation + "/members/" + receipt_paths[0]).decode("utf-8"))
    handle = receipt.get("worker_handle")
    task = receipt.get("task_sha256")
    if not (isinstance(handle, str) and handle and isinstance(task, str)
            and await observer.owns(handle, task) and await observer.is_live(handle)):
        reject("observer-unavailable", "the observer that minted " + record["event_id"] + " is not live; a fresh review event is required")
    binding = _authority_binding(authority)
    sealed = await observer.seal_authority(dict(binding))
    if not isinstance(sealed, dict) or _authority_binding(sealed) != binding or sealed.get("schema") != authority.get("schema") \
            or sealed.get("native_profile") != authority.get("native_profile"):
        reject("authority-invalid", "the live observer did not re-seal the archived authority record")
    anchor = {
        "schema": ANCHOR_SCHEMA,
        "generation_sha256": generation,
        "authority_record_sha256": record["authority_record_sha256"],
        "evidence_ref_oid": _introducing_commit(repo, tip, generation),
        "event_id": record["event_id"],
    }
    anchors = _anchors(repo, tip)
    path = "anchors/" + generation + ".json"
    result = {"custody": "anchored", "anchor": anchor, "generation_sha256": generation}
    if path in anchors:
        if anchors[path] != anchor:
            reject("anchor-conflict", path + " already anchors different authority")
        result.update({"anchor_ref_oid": tip, "reused": True})
        return result
    for other_path, other in anchors.items():
        if other["event_id"] == anchor["event_id"]:
            reject("anchor-conflict", record["event_id"] + " is already anchored by " + other_path)
    blob = _write_blob(repo, canonical_json(anchor).encode("utf-8"))
    commit = _commit_tree(
        repo, tip, {path: blob}, [tip], "custody anchor " + generation + "\n\nevent: " + record["event_id"] + "\n",
        path,
    )
    _update_ref(repo, commit, tip)
    result.update({"anchor_ref_oid": commit, "reused": False})
    return result


# Export ----------------------------------------------------------------------------


def _bundle_heads(repo, bundle):
    result = _git(repo, "bundle", "list-heads", str(bundle), check=False)
    if result.returncode:
        return None
    heads = {}
    for line in result.stdout.decode("utf-8").splitlines():
        oid, _, name = line.partition(" ")
        heads[name] = oid
    return heads


@contextmanager
def _bundle_scratch(bundle):
    """Fetch `bundle` into a private scratch bare repository; yields (scratch, tip).

    Every later check reads the bundle's own objects, never the live repository's.
    """
    info = os.lstat(bundle) if os.path.lexists(bundle) else None
    if info is None or not stat.S_ISREG(info.st_mode):
        reject("custody-unavailable", str(bundle) + " is not a regular bundle file")
    if info.st_size > MAX_BUNDLE_BYTES:
        reject("restore-limit-exceeded", "the bundle exceeds 1 GiB")
    scratch = Path(tempfile.mkdtemp(prefix="evidence-bundle-"))
    try:
        yield scratch, _fetch_bundle(scratch, bundle)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _bundle_holds(bundle, generation, anchor):
    """True when the bundle's own objects hold G and, when given, exactly this anchor."""
    try:
        with _bundle_scratch(bundle) as (scratch, tip):
            found = _generation_at(scratch, tip, generation)
            if found is None:
                return False, tip
            _verify_generation_tree(scratch, tip, generation, found[0])
            if anchor is not None:
                if _anchors(scratch, tip).get("anchors/" + generation + ".json") != anchor:
                    return False, tip
                origin = anchor["evidence_ref_oid"]
                if (_blob_at(scratch, origin, "generations/" + generation + "/generation.json") != found[1]
                        or _git(scratch, "merge-base", "--is-ancestor", origin, tip, check=False).returncode):
                    return False, tip
            return True, tip
    except StoreBlocked:
        return False, None


def _publish_bundle(temporary, final, replace=False):
    """Atomically publish the owned temporary bundle.

    A new final is linked exclusively. `replace` is set only for a final whose
    evidence tip is an ancestor of the live tip, so it holds a subset of it.
    """
    if replace:
        os.replace(temporary, final)
        return
    if os.path.lexists(final):
        reject("bundle-collision", str(final) + " already exists")
    os.link(temporary, final)
    os.unlink(temporary)


def export_generation(repo, generation, bundle_out=None):
    """Export the evidence ref holding G as a Git bundle; caller destinations stay archived-local."""
    repo = Path(repo).resolve(strict=True)
    tip = ref_tip(repo)
    found = _generation_at(repo, tip, generation) if tip else None
    if found is None:
        reject("generation-unknown", generation + " is not archived on " + EVIDENCE_REF)
    _verify_generation_tree(repo, tip, generation, found[0])
    if bundle_out is None:
        directory = Path(load_profile(repo)["bundle_root"])
        final = directory / (generation + ".bundle")
    else:
        final = Path(bundle_out)
        if not final.is_absolute():
            raise ArgumentBlocked("--bundle-out must be absolute")
        directory = final.parent
        info = os.lstat(directory) if os.path.lexists(directory) else None
        if info is None or not stat.S_ISDIR(info.st_mode):
            reject("bundle-destination-invalid", str(directory) + " is not an existing real directory")
        resolved = directory.resolve()
        worktree = _worktree(repo)
        if resolved == worktree or worktree in resolved.parents:
            reject("bundle-destination-invalid", "a bundle inside the producer worktree is not durable")
    legacy_temporary = directory / ("." + final.name + ".partial")
    if os.path.lexists(legacy_temporary):
        reject("bundle-collision", str(legacy_temporary) + " is not an owned temporary bundle")
    anchor = _anchors(repo, tip).get("anchors/" + generation + ".json")
    custody = "anchored" if bundle_out is None and anchor is not None else "archived-local"
    result = {"generation_sha256": generation, "bundle_path": str(final), "custody": custody}
    replace = False
    if os.path.lexists(final):
        holds, held = _bundle_holds(final, generation, anchor)
        if holds:
            result.update({"bundle_sha256": _file_sha256(final), "bundle_tip": held, "reused": True})
            return result
        # A stale export of this ref (for example one taken before anchoring) holds an
        # ancestor of the live tip; refresh it. Anything else is foreign and collides.
        if held is None or not _commit_exists(repo, held) or _git(repo, "merge-base", "--is-ancestor", held, tip, check=False).returncode:
            reject("bundle-collision", str(final) + " holds different content")
        replace = True
    temporary_dir = Path(tempfile.mkdtemp(prefix="." + final.name + ".", suffix=".partial", dir=str(directory)))
    temporary = temporary_dir / "bundle"
    try:
        _git(repo, "bundle", "create", "-q", str(temporary), EVIDENCE_REF)
        if os.path.getsize(temporary) > MAX_BUNDLE_BYTES:
            reject("restore-limit-exceeded", "the bundle exceeds 1 GiB")
        if _bundle_heads(repo, temporary) != {EVIDENCE_REF: tip}:
            reject("bundle-invalid", str(temporary) + " does not hold the evidence tip")
        if replace:
            _publish_bundle(temporary, final, replace=True)
        else:
            _publish_bundle(temporary, final)
        result.update({"bundle_sha256": _file_sha256(final), "bundle_tip": tip, "reused": False})
        return result
    finally:
        shutil.rmtree(str(temporary_dir), ignore_errors=True)


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Restore ---------------------------------------------------------------------------


def _check_member_path(path):
    pure = PurePosixPath(path)
    unsafe = path.startswith('"') or any(ord(char) <= 0x1F or ord(char) == 0x7F for char in path)
    if (unsafe or pure.is_absolute() or pure.as_posix() != path
            or any(part in ("", ".", "..") for part in path.split("/"))):
        reject("generation-invalid", "member path " + repr(path))
    if len(pure.parts) > MAX_PATH_PARTS or len(path.encode("utf-8")) > MAX_PATH_BYTES:
        reject("restore-limit-exceeded", "member path " + path[:64] + " is too deep or long")


def _fetch_bundle(scratch, bundle):
    _git(scratch, "init", "-q", "--bare", str(scratch))
    result = _git(scratch, "fetch", "-q", "--no-tags", str(bundle), "+" + EVIDENCE_REF + ":" + EVIDENCE_REF, check=False)
    if result.returncode:
        reject("generation-invalid", "the bundle cannot be fetched: " + result.stderr.decode("utf-8", "replace").strip())
    tip = ref_tip(scratch)
    if tip is None:
        reject("generation-invalid", "the bundle holds no " + EVIDENCE_REF)
    return tip


def _write_member(directory, path, oid, size, digest, repo):
    parts = path.split("/")
    fds = [os.dup(directory)]
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, 0o700, dir_fd=fds[-1])
            except FileExistsError:
                pass
            fds.append(os.open(part, DIRECTORY_FLAGS, dir_fd=fds[-1]))
        handle = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=fds[-1])
    except OSError as exc:
        for fd in fds:
            os.close(fd)
        reject("generation-invalid", path + " cannot be created: " + str(exc))
    hasher = hashlib.sha256()
    written = 0
    process = subprocess.Popen(("git", "cat-file", "blob", oid), cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            chunk = process.stdout.read(RESTORE_CHUNK_BYTES)
            if not chunk:
                break
            written += len(chunk)
            if written > size:
                reject("restore-limit-exceeded", path + " streams more bytes than recorded")
            hasher.update(chunk)
            _write_all(handle, chunk)
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()
        os.close(handle)
        for fd in fds:
            os.close(fd)
    if written != size or hasher.hexdigest() != digest:
        reject("generation-invalid", path + " restored bytes differ from the recorded digest")


def _claim_path(destination):
    return destination.parent / ("." + destination.name + ".restore-claim")


def _read_claim(destination):
    """Read a current or legacy restore claim without following a sidecar symlink."""
    path = _claim_path(destination)
    if not os.path.lexists(path):
        return None
    try:
        handle = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        reject("restore-target-foreign", str(path) + " is not a restore claim")
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096 or info.st_uid != os.geteuid():
            reject("restore-target-foreign", str(path) + " is not an owned restore claim")
        chunks = []
        remaining = 4097
        while remaining:
            chunk = os.read(handle, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
    finally:
        os.close(handle)
    if len(payload) > 4096:
        reject("restore-target-foreign", str(path) + " is not a restore claim")
    try:
        claim = json.loads(payload.decode("utf-8"))
    except (UnicodeError, ValueError):
        reject("restore-target-foreign", str(path) + " is not a restore claim")
    legacy_fields = {"schema", "generation_sha256", "destination", "device", "inode"}
    current_fields = legacy_fields | {"owner_uid", "nonce"}
    if (not isinstance(claim, dict) or set(claim) not in (legacy_fields, current_fields)
            or claim["schema"] != RESTORE_CLAIM_SCHEMA or claim["destination"] != str(destination)):
        reject("restore-target-foreign", str(path) + " is not this destination's restore claim")
    try:
        destination_info = os.lstat(destination)
    except FileNotFoundError:
        destination_info = None
    except OSError:
        reject("restore-target-foreign", str(destination) + " cannot be checked")
    # A legacy claim has no owner_uid; with its destination gone, the sidecar's
    # verified owner is the only remaining owner evidence.
    owner_uid = claim.get("owner_uid", destination_info.st_uid if destination_info else info.st_uid)
    if type(owner_uid) is not int or owner_uid != os.geteuid():
        reject("restore-target-foreign", str(path) + " is not owned by this user")
    if destination_info is not None and (
            not stat.S_ISDIR(destination_info.st_mode) or destination_info.st_uid != info.st_uid
            or destination_info.st_uid != owner_uid or destination_info.st_uid != os.geteuid()):
        reject("restore-target-foreign", str(destination) + " and its claim have different owners")
    claim["_sidecar_uid"] = info.st_uid
    return claim


def _write_all(handle, payload):
    view = memoryview(payload)
    while view:
        written = os.write(handle, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _nonce_marker_matches(directory, nonce):
    if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{64}", nonce):
        return False
    try:
        handle = os.open(
            RESTORE_NONCE_NAME, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory,
        )
    except OSError:
        return False
    try:
        info = os.fstat(handle)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_size != len(nonce)):
            return False
        return os.read(handle, len(nonce) + 1) == nonce.encode("ascii")
    finally:
        os.close(handle)


def _owned_partial(destination, claim):
    """Open `destination` only when its uid, inode, and nonce match the claim."""
    try:
        directory = os.open(str(destination), DIRECTORY_FLAGS)
    except OSError:
        return None
    opened = os.fstat(directory)
    owner_uid = claim.get("owner_uid", claim.get("_sidecar_uid"))
    if ((opened.st_dev, opened.st_ino) != (claim["device"], claim["inode"])
            or opened.st_uid != os.geteuid() or opened.st_uid != owner_uid
            or opened.st_uid != claim.get("_sidecar_uid")
            or not _nonce_marker_matches(directory, claim.get("nonce"))):
        os.close(directory)
        return None
    return directory


def _discard_owned(destination, claim):
    """Remove an interrupted restore's own destination; foreign bytes are never emptied."""
    directory = _owned_partial(destination, claim)
    if directory is None:
        reject("restore-target-foreign", str(destination) + " is not the directory its restore claim recorded")
    try:
        _empty_directory(directory)
    finally:
        os.close(directory)
    try:
        os.rmdir(str(destination))
    except OSError as exc:
        reject("restore-target-foreign", str(destination) + " changed during cleanup: " + str(exc))
    os.unlink(str(_claim_path(destination)))


def discard_restoration(destination):
    """U4 compensation for an interrupted restore: remove only the owned partial destination."""
    destination = Path(destination)
    if not destination.is_absolute():
        raise ArgumentBlocked("--destination must be absolute")
    claim = _read_claim(destination)
    if claim is None:
        reject("restore-target-foreign", str(destination) + " has no restore claim")
    if not os.path.lexists(destination):
        os.unlink(str(_claim_path(destination)))
    else:
        _discard_owned(destination, claim)
    return {"destination": str(destination), "generation_sha256": claim["generation_sha256"], "discarded": True}


def restore_generation(repo, generation, destination, bundle=None):
    """Restore G from a durable bundle into a new directory, never from the original output.

    A claim file beside the destination records its ownership until every member is
    written. A rerun for the same generation replaces its own interrupted destination;
    any other occupant blocks.
    """
    repo = Path(repo).resolve(strict=True)
    destination = Path(destination)
    if not destination.is_absolute():
        raise ArgumentBlocked("--destination must be absolute")
    claim = _read_claim(destination)
    if claim is not None and claim["generation_sha256"] != generation:
        reject("restore-target-occupied", str(destination) + " holds an interrupted restore of another generation")
    if os.path.lexists(destination) and claim is None:
        reject("restore-target-occupied", str(destination))
    parent = destination.parent
    info = os.lstat(parent) if os.path.lexists(parent) else None
    if info is None or not stat.S_ISDIR(info.st_mode):
        reject("restore-target-invalid", str(parent) + " is not an existing real directory")
    source = Path(bundle) if bundle is not None else Path(load_profile(repo)["bundle_root"]) / (generation + ".bundle")
    source_info = os.lstat(source) if os.path.lexists(source) else None
    if source_info is None or not stat.S_ISREG(source_info.st_mode):
        reject("custody-unavailable", str(source) + " is not a regular bundle file")
    if source_info.st_size > MAX_BUNDLE_BYTES:
        reject("restore-limit-exceeded", "the bundle exceeds 1 GiB")
    discarded = False
    if claim is not None:
        if os.path.lexists(destination):
            _discard_owned(destination, claim)
        else:
            os.unlink(str(_claim_path(destination)))
        discarded = True
    scratch = Path(tempfile.mkdtemp(prefix="evidence-restore-"))
    try:
        tip = _fetch_bundle(scratch, source)
        found = _generation_at(scratch, tip, generation)
        if found is None:
            reject("generation-invalid", "the bundle does not hold " + generation)
        record, payload = found
        members = record.get("members")
        if record.get("schema") != GENERATION_SCHEMA or not isinstance(members, list):
            reject("generation-invalid", generation + " is not an evidence generation")
        if len(members) > MAX_MEMBERS:
            reject("restore-limit-exceeded", "more than 10,000 members")
        total = 0
        for item in members:
            if (not isinstance(item, dict) or set(item) != {"path", "sha256", "size"}
                    or not isinstance(item["path"], str) or not isinstance(item["sha256"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["size"]) is not int):
                reject("generation-invalid", "member entry shape")
            _check_member_path(item["path"])
            if item["size"] < 0 or item["size"] > MAX_MEMBER_BYTES:
                reject("restore-limit-exceeded", item["path"] + " exceeds 512 MiB")
            total += item["size"]
        if total > MAX_TOTAL_BYTES:
            reject("restore-limit-exceeded", "the generation expands beyond 1 GiB")
        entries = _verify_tree_shape(scratch, tip, generation, members)
        os.mkdir(destination, 0o700)
        directory = os.open(str(destination), DIRECTORY_FLAGS)
        opened = os.fstat(directory)
        if opened.st_uid != os.geteuid():
            os.close(directory)
            reject("restore-target-foreign", str(destination) + " is not owned by this user")
        claimed = False
        try:
            nonce = secrets.token_hex(32)
            marker_fd = os.open(
                RESTORE_NONCE_NAME,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=directory,
            )
            try:
                _write_all(marker_fd, nonce.encode("ascii"))
            finally:
                os.close(marker_fd)
            claim_fd = os.open(str(_claim_path(destination)),
                               os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            claimed = True
            try:
                _write_all(claim_fd, canonical_json({
                    "schema": RESTORE_CLAIM_SCHEMA, "generation_sha256": generation, "destination": str(destination),
                    "device": opened.st_dev, "inode": opened.st_ino, "owner_uid": opened.st_uid, "nonce": nonce,
                }).encode("utf-8"))
            finally:
                os.close(claim_fd)
            _write_member(directory, "generation.json", _git(scratch, "rev-parse", tip + ":generations/" + generation + "/generation.json").stdout.decode().strip(),
                          len(payload), generation, scratch)
            for item in members:
                oid = entries["generations/" + generation + "/members/" + item["path"]][2]
                _write_member(directory, "members/" + item["path"], oid, item["size"], item["sha256"], scratch)
            os.unlink(RESTORE_NONCE_NAME, dir_fd=directory)
        except BaseException:
            # Empty the directory this call created through its held descriptor, then
            # remove the path only if it is still empty. A directory substituted at the
            # path (at any moment) is never emptied, and rmdir refuses to delete its bytes.
            _empty_directory(directory)
            try:
                os.rmdir(str(destination))
            except OSError:
                pass
            if claimed:
                os.unlink(str(_claim_path(destination)))
            raise
        finally:
            os.close(directory)
        os.unlink(str(_claim_path(destination)))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return {
        "generation_sha256": generation, "destination": str(destination),
        "members": record["members"], "bundle_path": str(source), "bundle_sha256": _file_sha256(source),
        "discarded_partial": discarded,
    }


def _empty_directory(directory):
    """Remove every entry under an open directory descriptor without following links.

    A subdirectory is entered only when the opened descriptor is the same inode the
    preceding stat saw; an entry replaced in between is left untouched, and the final
    rmdir of a non-empty directory fails instead of deleting foreign bytes.
    """
    for name in os.listdir(directory):
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            try:
                child = os.open(name, DIRECTORY_FLAGS, dir_fd=directory)
            except OSError:
                continue
            try:
                opened = os.fstat(child)
                if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    continue
                _empty_directory(child)
            finally:
                os.close(child)
            try:
                os.rmdir(name, dir_fd=directory)
            except OSError:
                pass
        else:
            os.unlink(name, dir_fd=directory)


def _verify_tree_shape(repo, commit, generation, members):
    prefix = "generations/" + generation + "/"
    entries = _tree_paths(repo, commit, prefix)
    expected = {prefix + "generation.json"} | {prefix + "members/" + item["path"] for item in members}
    if set(entries) != expected:
        reject("generation-invalid", generation + " tree does not hold exactly its members")
    for item in members:
        mode, kind, _oid, size = entries[prefix + "members/" + item["path"]]
        if mode != "100644" or kind != "blob" or size != item["size"]:
            reject("generation-invalid", item["path"] + " is not a regular blob of the recorded size")
    return entries


# Custody verification --------------------------------------------------------------


def verify_custody(repo, event, restored):
    """Return G when the live ref anchors this event's authority and `restored` holds G exactly.

    Only the live evidence ref and the closed profile are read; restored or
    bundled copies of an anchor carry no authority.
    """
    repo = Path(repo).resolve(strict=True)
    tip = ref_tip(repo)
    if tip is None:
        reject("custody-unproved", event["id"] + ": no independent custody anchor (no evidence ref)")
    anchors = [record for record in _anchors(repo, tip).values() if record["event_id"] == event["id"]]
    if not anchors:
        reject("custody-unproved", event["id"] + ": no independent custody anchor")
    if len(anchors) != 1:
        reject("anchor-conflict", event["id"] + " has more than one anchor")
    anchor = anchors[0]
    generation = anchor["generation_sha256"]
    if anchor["authority_record_sha256"] != event.get("authority_sha256"):
        reject("anchor-conflict", event["id"] + " anchor binds another authority record")
    found = _generation_at(repo, tip, generation)
    if found is None:
        reject("custody-unproved", generation + " is anchored but not archived")
    record, payload = found
    if (record.get("event_id") != event["id"] or record.get("reviewed_head") != event.get("reviewed_head")
            or record.get("manifest_sha256") != event.get("manifest_sha256")
            or record.get("authority_record_sha256") != event.get("authority_sha256")):
        reject("anchor-conflict", generation + " binds another event state")
    _verify_generation_tree(repo, tip, generation, record)
    origin = anchor["evidence_ref_oid"]
    if (not OID.fullmatch(origin) or _blob_at(repo, origin, "generations/" + generation + "/generation.json") != payload
            or _git(repo, "merge-base", "--is-ancestor", origin, tip, check=False).returncode):
        reject("anchor-conflict", "the anchor names no generation-containing ancestor")
    profile = load_profile(repo)
    bundle = Path(profile["bundle_root"]) / (generation + ".bundle")
    if not _bundle_holds(bundle, generation, anchor)[0]:
        reject("custody-unproved", "the profile bundle does not durably hold anchored " + generation)
    restored = Path(restored)
    _compare_restored(restored, payload, record["members"])
    return generation


def _compare_restored(restored, payload, members):
    expected = {"generation.json": (sha256_bytes(payload), len(payload))}
    expected.update({"members/" + item["path"]: (item["sha256"], item["size"]) for item in members})
    info = os.lstat(restored) if os.path.lexists(restored) else None
    if info is None or not stat.S_ISDIR(info.st_mode):
        reject("restored-mismatch", str(restored) + " is not a restored directory")
    seen = {}
    for base, dirs, files in os.walk(restored, followlinks=False):
        for name in list(dirs):
            if os.path.islink(os.path.join(base, name)):
                reject("restored-mismatch", os.path.join(base, name) + " is a link")
        for name in files:
            path = os.path.join(base, name)
            relative = Path(path).relative_to(restored).as_posix()
            entry = os.lstat(path)
            if not stat.S_ISREG(entry.st_mode):
                reject("restored-mismatch", relative + " is not a regular file")
            seen[relative] = (_file_sha256(path), entry.st_size)
    if seen != expected:
        missing = sorted(set(expected) - set(seen))
        extra = sorted(set(seen) - set(expected))
        changed = sorted(key for key in set(seen) & set(expected) if seen[key] != expected[key])
        reject("restored-mismatch", "missing " + str(missing) + " extra " + str(extra) + " changed " + str(changed))


# Transfer packets ------------------------------------------------------------------


def _packet(repo, direction):
    repo = Path(repo).resolve(strict=True)
    profile = load_profile(repo)
    remote = profile["remote"]
    if remote is None:
        reject("custody-profile-invalid", "the profile names no remote")
    url = _text(repo, "remote", "get-url", remote)
    tip = ref_tip(repo)
    if direction == "push":
        if tip is None:
            reject("generation-unknown", "no evidence ref to push")
        command = ["git", "push", remote, tip + ":" + EVIDENCE_REF]
    else:
        command = ["git", "fetch", "--no-tags", remote, EVIDENCE_REF + ":refs/remotes/" + remote + "/compound-loop-evidence"]
    return {
        "schema": PACKET_SCHEMA, "direction": direction, "remote": remote, "remote_url": url,
        "ref": EVIDENCE_REF, "local_oid": tip, "command": command,
    }


def prepare_push(repo):
    """Return the exact push packet for later first-hand consent; never executes it."""
    return _packet(repo, "push")


def prepare_fetch(repo):
    """Return the exact fetch packet for later first-hand consent; never executes it."""
    return _packet(repo, "fetch")


def verify_remote(repo, progress_path, packet):
    """Verify the remote holds exactly the packet's oid, then publish one remote-custody receipt."""
    repo = Path(repo).resolve(strict=True)
    expected = _packet(repo, "push")
    if not isinstance(packet, dict) or {k: packet.get(k) for k in expected} != expected or set(packet) != set(expected):
        reject("remote-custody-unverified", "the packet differs from the current exact push packet")
    listing = _text(repo, "ls-remote", packet["remote"], EVIDENCE_REF).splitlines()
    remote_oids = [line.split("\t", 1)[0] for line in listing if line.endswith("\t" + EVIDENCE_REF)]
    if remote_oids != [packet["local_oid"]]:
        reject("remote-custody-unverified", packet["remote"] + " does not hold " + packet["local_oid"])
    root, _, _ = ledger(repo, progress_path)
    receipt = {
        "schema": REMOTE_RECEIPT_SCHEMA, "remote": packet["remote"], "remote_url": packet["remote_url"],
        "ref": EVIDENCE_REF, "oid": packet["local_oid"],
    }
    payload = canonical_json(receipt).encode("utf-8")
    key = "evidence/custody/remote-" + packet["local_oid"] + ".json"
    _, _, state = read_journal(repo, root)
    if state["owned"].get(key) == sha256_bytes(payload):
        _read_owned(repo, root, key, sha256_bytes(payload))
        return {"receipt_path": root + "/" + key, "receipt_sha256": sha256_bytes(payload), "oid": packet["local_oid"], "reused": True}
    scratch = ".tmp/custody/remote-" + packet["local_oid"] + ".json"
    path = repo / root / scratch
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):
        os.unlink(path)
    path.write_bytes(payload)
    _, digest, _ = publish(repo, progress_path, root + "/" + scratch, root + "/" + key)
    return {"receipt_path": root + "/" + key, "receipt_sha256": digest, "oid": packet["local_oid"], "reused": False}


# CLI -------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgumentBlocked(message)


def parser():
    root = _Parser(description="Evidence generation custody (no anchor operation; that needs a live observer).")
    subs = root.add_subparsers(dest="operation", required=True)
    archive = subs.add_parser("archive")
    archive.add_argument("--repo", required=True)
    archive.add_argument("--progress-path", required=True)
    archive.add_argument("--manifest", required=True)
    export = subs.add_parser("export")
    export.add_argument("--repo", required=True)
    export.add_argument("--generation", required=True)
    export.add_argument("--bundle-out")
    restore = subs.add_parser("restore")
    restore.add_argument("--repo", required=True)
    restore.add_argument("--generation", required=True)
    restore.add_argument("--destination", required=True)
    restore.add_argument("--bundle")
    subs.add_parser("discard-restore").add_argument("--destination", required=True)
    for name in ("prepare-push", "prepare-fetch"):
        subs.add_parser(name).add_argument("--repo", required=True)
    remote = subs.add_parser("verify-remote")
    remote.add_argument("--repo", required=True)
    remote.add_argument("--progress-path", required=True)
    remote.add_argument("--packet", required=True)
    return root


def run(argv):
    operation = argv[0] if argv and not argv[0].startswith("-") else None
    try:
        args = parser().parse_args(argv)
        if getattr(args, "generation", None) is not None and not re.fullmatch(r"[0-9a-f]{64}", args.generation):
            raise ArgumentBlocked("--generation must be a SHA-256 digest")
        if args.operation == "archive":
            result = archive_generation(args.repo, args.progress_path, args.manifest)
        elif args.operation == "export":
            result = export_generation(args.repo, args.generation, args.bundle_out)
        elif args.operation == "restore":
            result = restore_generation(args.repo, args.generation, args.destination, args.bundle)
        elif args.operation == "discard-restore":
            result = discard_restoration(args.destination)
        elif args.operation == "prepare-push":
            result = prepare_push(args.repo)
        elif args.operation == "prepare-fetch":
            result = prepare_fetch(args.repo)
        else:
            reject("remote-consent-required", "verify-remote needs first-hand USER consent through a supported native path")
    except ArgumentBlocked as exc:
        return 2, {"schema": ENVELOPE_SCHEMA, "operation": operation, "state": "argument-error",
                   "diagnostic": "invalid-arguments", "detail": str(exc)}
    except ArtifactBlocked as exc:
        diagnostic, _, detail = str(exc).partition(": ")
        return 1, {"schema": ENVELOPE_SCHEMA, "operation": operation, "state": "blocked",
                   "diagnostic": diagnostic, "detail": detail}
    except (OSError, UnicodeError, ValueError) as exc:
        return 1, {"schema": ENVELOPE_SCHEMA, "operation": operation, "state": "blocked",
                   "diagnostic": "custody-io-error", "detail": str(exc)}
    return 0, {"schema": ENVELOPE_SCHEMA, "operation": operation, "state": "ok", "result": result}


def main(argv=None):
    code, payload = run(sys.argv[1:] if argv is None else argv)
    sys.stdout.write(canonical_json(payload))
    if payload["state"] != "ok":
        sys.stderr.write(payload["diagnostic"] + ": " + str(payload["detail"]) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
