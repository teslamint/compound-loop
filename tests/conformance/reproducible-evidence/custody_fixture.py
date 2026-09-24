"""Shared disposable fixtures for the U4 custody tests.

`CustodyFixture` wraps one `EventFixture` repository and adds a closed custody
profile in the repository's local Git config: a bundle root and a local bare
remote outside the worktree. `FixtureObserver` remains a labeled protocol
fixture; nothing here is a real native observation or USER approval.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import event_fixture as ef

store = ef.load("evidence_store", "evidence_store.py")

EVIDENCE_REF = "refs/notes/compound-loop-evidence"
STORE_CLI = ef.SCRIPTS / "evidence_store.py"
RESTORED = "verification/restored"
CUSTODY_BASE = Path.home() / ".cache" / "compound-loop-custody-tests"


class CustodyFixture:
    def __init__(self, human=False, profile=True):
        self.fx = ef.EventFixture(phase="plan", human=human)
        self.repo = self.fx.repo
        # The custody profile rejects temporary roots, so fixture custody lives in a
        # disposable directory outside them and is removed on close().
        CUSTODY_BASE.mkdir(parents=True, exist_ok=True)
        self.custody = Path(tempfile.mkdtemp(prefix="custody-", dir=str(CUSTODY_BASE))).resolve()
        self.bundle_root = self.custody / "bundles"
        self.bundle_root.mkdir()
        self.remote = self.custody / "remote.git"
        ef.git(self.custody, "init", "-q", "--bare", str(self.remote))
        ef.git(self.repo, "remote", "add", "custody", str(self.remote))
        if profile:
            self.configure()

    def configure(self, **overrides):
        values = {
            "bundleroot": str(self.bundle_root),
            "retentionowner": "fixture-operator",
            "supportlifetimedays": "365",
            "remote": "custody",
        }
        values.update(overrides)
        for key, value in values.items():
            if value is None:
                subprocess.run(("git", "config", "--local", "--unset", "compound-loop-evidence." + key), cwd=str(self.repo), check=False)
            else:
                ef.git(self.repo, "config", "--local", "compound-loop-evidence." + key, value)

    def close(self):
        self.fx.close()
        shutil.rmtree(str(self.custody), ignore_errors=True)

    # Events ---------------------------------------------------------------

    def completed(self, observer, approve=False):
        """One clean, complete standalone event; returns its id."""
        return self.fx.completed_event(observer, approve=approve)

    def manifest_path(self, event_id):
        return self.fx.event(event_id)["manifest_path"]

    # Store operations (in-process) -----------------------------------------

    def archive(self, event_id):
        return store.archive_generation(self.repo, ef.PROGRESS, self.manifest_path(event_id))

    def anchor(self, generation, observer):
        return asyncio.run(store.anchor_generation(self.repo, ef.PROGRESS, generation, observer))

    def export(self, generation, bundle_out=None):
        return store.export_generation(self.repo, generation, bundle_out)

    def restore(self, generation, destination=None, bundle=None):
        destination = Path(destination or (self.repo / ef.SCOPE / RESTORED))
        destination.parent.mkdir(parents=True, exist_ok=True)
        return store.restore_generation(self.repo, generation, destination, bundle)

    def custody_chain(self, event_id, observer, restored=RESTORED):
        """archive -> anchor (live observer) -> export -> restore into the scope; returns G."""
        generation = self.archive(event_id)["generation_sha256"]
        self.anchor(generation, observer)
        self.export(generation)
        self.restore(generation, self.repo / ef.SCOPE / restored)
        return generation

    def cli(self, operation, *extra):
        """Ordinary CLI; returns (exit, envelope, stderr)."""
        result = subprocess.run(
            [sys.executable, str(STORE_CLI), operation, "--repo", str(self.repo)] + list(extra),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        lines = result.stdout.splitlines()
        if len(lines) != 1:
            raise AssertionError("expected one JSON line, got " + repr(result.stdout))
        return result.returncode, json.loads(lines[0]), result.stderr

    # Observations ---------------------------------------------------------

    def ref_tip(self, repo=None):
        result = subprocess.run(
            ("git", "rev-parse", "-q", "--verify", EVIDENCE_REF), cwd=str(repo or self.repo),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        return result.stdout.strip() or None

    def ref_paths(self, oid=None):
        oid = oid or self.ref_tip()
        if oid is None:
            return []
        return sorted(ef.git(self.repo, "ls-tree", "-r", "--name-only", oid).splitlines())

    def ref_blob(self, path, oid=None):
        oid = oid or self.ref_tip()
        return subprocess.run(("git", "cat-file", "blob", oid + ":" + path), cwd=str(self.repo), stdout=subprocess.PIPE, check=True).stdout

    def anchors(self, oid=None):
        return [json.loads(self.ref_blob(path, oid)) for path in self.ref_paths(oid) if path.startswith("anchors/")]

    def head(self):
        return ef.git(self.repo, "rev-parse", "HEAD")

    def competing_commit(self, path="competitor/marker.txt", payload=b"competitor\n"):
        """Advance the evidence ref with an actual second Git writer; returns the new tip."""
        old = self.ref_tip()
        blob = subprocess.run(("git", "hash-object", "-w", "--stdin"), cwd=str(self.repo), input=payload, stdout=subprocess.PIPE, check=True).stdout.decode().strip()
        index = self.custody / "competitor.index"
        env = dict(os.environ, GIT_INDEX_FILE=str(index))
        if old:
            subprocess.run(("git", "read-tree", old), cwd=str(self.repo), env=env, check=True)
        else:
            subprocess.run(("git", "read-tree", "--empty"), cwd=str(self.repo), env=env, check=True)
        subprocess.run(("git", "update-index", "--add", "--cacheinfo", "100644," + blob + "," + path), cwd=str(self.repo), env=env, check=True)
        tree = subprocess.run(("git", "write-tree"), cwd=str(self.repo), env=env, stdout=subprocess.PIPE, check=True).stdout.decode().strip()
        index.unlink()
        parents = ("-p", old) if old else ()
        commit = subprocess.run(("git", "commit-tree", tree) + parents + ("-m", "competitor"), cwd=str(self.repo), stdout=subprocess.PIPE, check=True).stdout.decode().strip()
        ef.git(self.repo, "update-ref", EVIDENCE_REF, commit, old or "0" * 40)
        return commit
