#!/usr/bin/env python3
"""Publisher hardening regressions (U4 step 1-2).

Each case reproduces a path-replacement, alias, or namespace attack against the
packaged phase-artifact publisher in a disposable repository and asserts where
bytes actually land. Both distributed publisher copies must stay identical.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

core = ef.phase_artifact_core
SCOPE = ef.SCOPE
PROGRESS = ef.PROGRESS


class PublisherHardening(unittest.TestCase):
    def setUp(self):
        self.fx = ef.EventFixture(phase="plan")
        self.addCleanup(self.fx.close)
        self._outside = tempfile.TemporaryDirectory()
        self.addCleanup(self._outside.cleanup)
        self.outside = Path(self._outside.name).resolve()
        self.scope = self.fx.repo / SCOPE

    def stage(self, name="a.txt", payload=b"payload\n"):
        path = self.scope / ".tmp" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return SCOPE + "/.tmp/" + name

    def publish(self, source, target, **kwargs):
        return core.publish(self.fx.repo, PROGRESS, source, SCOPE + "/" + target, **kwargs)

    def journal(self):
        return core.read_journal(self.fx.repo, SCOPE)[2]

    def swap_after(self, attribute, action, when=lambda *args: True):
        """Run `action` once, right after the first matching call of the module attribute returns."""
        real = getattr(core, attribute)
        fired = []

        def wrapped(*args, **kwargs):
            result = real(*args, **kwargs)
            if not fired and when(*args):
                fired.append(True)
                action()
            return result

        setattr(core, attribute, wrapped)
        self.addCleanup(setattr, core, attribute, real)
        return fired

    def test_distributed_copies_are_identical(self):
        other = ef.ROOT / "skills" / "release-loop" / "scripts" / "phase_artifact_core.py"
        self.assertEqual((ef.SCRIPTS / "phase_artifact_core.py").read_bytes(), other.read_bytes())

    def test_artifact_keys_reject_git_index_control_characters_and_quotes(self):
        for codepoint in (*range(32), 127):
            value = "reports/a" + chr(codepoint) + "b"
            with self.subTest(codepoint=codepoint):
                with self.assertRaises(core.ArtifactBlocked):
                    core.canonical_artifact_key(value, "target")
                with self.assertRaises(core.ArtifactBlocked):
                    core.repo_relative(value)
        with self.assertRaises(core.ArtifactBlocked):
            core.canonical_artifact_key('"reports/a.txt', "target")

    def test_publication_rejects_lf_and_tab_target_keys(self):
        source = self.stage()
        before = self.journal()
        for separator in ("\n", "\t"):
            with self.subTest(separator=repr(separator)):
                with self.assertRaises(core.ArtifactBlocked):
                    self.publish(source, "reports/a" + separator + "b.txt")
                self.assertEqual(self.journal(), before)

    def test_directory_swapped_for_symlink_mid_publish_cannot_redirect_the_final(self):
        (self.scope / "reports").mkdir(parents=True)
        source = self.stage()

        def swap():
            os.rename(self.scope / "reports", self.scope / "reports.moved")
            os.symlink(self.outside, self.scope / "reports")

        fired = self.swap_after("write_journal", swap)
        try:
            self.publish(source, "reports/a.txt")
        except core.ArtifactBlocked:
            pass
        self.assertTrue(fired)
        self.assertEqual(sorted(os.listdir(self.outside)), [])

    def test_scratch_directory_swapped_mid_publish_cannot_move_foreign_bytes(self):
        source = self.stage(payload=b"owned\n")
        foreign = self.outside / "a.txt"
        foreign.write_bytes(b"owned\n")

        def swap():
            os.rename(self.scope / ".tmp", self.scope / ".tmp.moved")
            os.symlink(self.outside, self.scope / ".tmp")

        fired = self.swap_after("write_journal", swap)
        try:
            self.publish(source, "reports/a.txt")
        except core.ArtifactBlocked:
            pass
        self.assertTrue(fired)
        self.assertEqual(foreign.read_bytes(), b"owned\n")
        self.assertTrue(foreign.exists())

    def test_hardlinked_source_is_rejected_before_any_write(self):
        source = self.stage(payload=b"shared\n")
        os.link(self.scope / ".tmp" / "a.txt", self.outside / "alias.txt")
        before = self.journal()
        with self.assertRaises(core.ArtifactBlocked) as caught:
            self.publish(source, "reports/a.txt")
        self.assertIn("artifact source", str(caught.exception))
        self.assertFalse((self.scope / "reports" / "a.txt").exists())
        self.assertEqual(self.journal(), before)

    def test_fifo_source_is_rejected(self):
        (self.scope / ".tmp").mkdir(parents=True, exist_ok=True)
        os.mkfifo(self.scope / ".tmp" / "pipe")
        with self.assertRaises(core.ArtifactBlocked):
            self.publish(SCOPE + "/.tmp/pipe", "reports/pipe")
        self.assertFalse((self.scope / "reports" / "pipe").exists())

    def test_ordinary_publication_cannot_write_the_authority_namespace(self):
        source = self.stage(payload=b"{}\n")
        with self.assertRaises(core.ArtifactBlocked) as caught:
            self.publish(source, "reviews/authority/forged.json")
        self.assertIn("reserved authority target", str(caught.exception))
        self.assertFalse((self.scope / "reviews" / "authority").exists())
        self.assertIsNone(self.journal()["pending"])

    def test_ordinary_cli_cannot_write_the_authority_namespace(self):
        source = self.stage(payload=b"{}\n")
        result = subprocess.run(
            [sys.executable, str(ef.INIT_CLI), "publish", "--repo", str(self.fx.repo), "--progress-path", PROGRESS,
             "--source", source, "--target", SCOPE + "/reviews/authority/forged.json"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.scope / "reviews" / "authority" / "forged.json").exists())

    def test_privileged_publication_writes_the_authority_namespace(self):
        source = self.stage(payload=b"{}\n")
        target, digest, state = self.publish(source, "reviews/authority/sealed.json", privileged=True)
        self.assertEqual(state, "published")
        self.assertEqual(target.read_bytes(), b"{}\n")
        self.assertEqual(self.journal()["owned"]["reviews/authority/sealed.json"], digest)

    def test_compensation_cannot_be_redirected_to_foreign_bytes(self):
        source = self.stage(payload=b"owned\n")
        os.environ[core.FAILURE_ENV] = "publish-after-prepare"
        try:
            with self.assertRaises(core.ArtifactBlocked):
                self.publish(source, "reports/a.txt")
        finally:
            os.environ.pop(core.FAILURE_ENV, None)
        foreign = self.outside / "a.txt"
        foreign.write_bytes(b"owned\n")

        def swap():
            os.rename(self.scope / ".tmp", self.scope / ".tmp.moved")
            os.symlink(self.outside, self.scope / ".tmp")

        fired = self.swap_after("regular_digest", swap, when=lambda directory, name, *rest: name == "a.txt")
        try:
            core.compensate(self.fx.repo, PROGRESS)
        except core.ArtifactBlocked:
            pass
        self.assertTrue(fired)
        self.assertEqual(foreign.read_bytes(), b"owned\n")

    def test_a_case_variant_of_the_authority_namespace_is_reserved(self):
        source = self.stage(payload=b"{}\n")
        with self.assertRaises(core.ArtifactBlocked) as caught:
            self.publish(source, "reviews/Authority/forged.json")
        self.assertIn("reserved authority target", str(caught.exception))
        self.assertFalse((self.scope / "reviews").exists())

    def test_a_pending_final_recovers_after_its_scratch_directory_is_removed(self):
        (self.scope / ".tmp" / "sub").mkdir(parents=True)
        (self.scope / ".tmp" / "sub" / "a.txt").write_bytes(b"moved\n")
        source = SCOPE + "/.tmp/sub/a.txt"
        os.environ[core.FAILURE_ENV] = "publish-after-final"
        try:
            with self.assertRaises(core.ArtifactBlocked):
                self.publish(source, "reports/a.txt")
        finally:
            os.environ.pop(core.FAILURE_ENV, None)
        shutil.rmtree(self.scope / ".tmp" / "sub")
        _, digest, state = self.publish(source, "reports/a.txt")
        self.assertEqual(state, "published")
        self.assertEqual(self.journal(), {"schema": core.JOURNAL_SCHEMA, "owned": {"reports/a.txt": digest}, "pending": None})

    def test_existing_recovery_semantics_are_preserved(self):
        source = self.stage(payload=b"resumed\n")
        os.environ[core.FAILURE_ENV] = "publish-after-final"
        try:
            with self.assertRaises(core.ArtifactBlocked):
                self.publish(source, "reports/a.txt")
        finally:
            os.environ.pop(core.FAILURE_ENV, None)
        pending = self.journal()["pending"]
        self.assertEqual(pending["target"], "reports/a.txt")
        self.assertFalse((self.scope / ".tmp" / "a.txt").exists())
        _, digest, state = self.publish(source, "reports/a.txt")
        self.assertEqual(state, "published")
        self.assertEqual(self.journal(), {"schema": core.JOURNAL_SCHEMA, "owned": {"reports/a.txt": digest}, "pending": None})

    def test_tracked_target_is_still_rejected(self):
        tracked = self.fx.repo / "tracked" / "t.txt"
        tracked.parent.mkdir()
        tracked.write_bytes(b"t\n")
        ef.git(self.fx.repo, "add", "-f", "tracked/t.txt")
        source = self.stage()
        with self.assertRaises(core.ArtifactBlocked):
            core.publish(self.fx.repo, PROGRESS, source, "tracked/t.txt")
        self.assertEqual(tracked.read_bytes(), b"t\n")


if __name__ == "__main__":
    unittest.main()
