#!/usr/bin/env python3
"""Prove the Codex protocol fixture matches shapes from the accepted U5 live run."""

from __future__ import annotations

import datetime
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402
import native_recording as contract  # noqa: E402
import native_recording_codex as recorder  # noqa: E402


def load_codex_tests():
    path = HERE / "native-codex.test.py"
    spec = importlib.util.spec_from_file_location("native_codex_test_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


codex_tests = load_codex_tests()


class CodexRecordingTests(codex_tests.CodexBase):
    maxDiff = None

    def test_fake_matches_the_recorded_worker_and_form_shapes(self):
        live = contract.load("codex")
        decision = self.control()
        self.assertEqual((decision["state"], decision["outcome"]), ("accepted", "clean"))

        native_root = self.repo / ef.SCOPE / ".tmp" / "native"
        attempts = [path for path in native_root.glob("**/attempt-*")
                    if path.is_dir() and list(path.glob("worker-*"))]
        self.assertTrue(attempts, "the Codex controller did not leave a worker attempt")
        attempt_dir = max(attempts, key=lambda path: path.stat().st_mtime)

        self.mode(exit_after=True, response={"action": "accept", "content": {"approval": "approve"}})
        profile = codex_tests.observer_module.load_native_profile(self.repo, "codex")
        transport = codex_tests.observer_module.CodexTransport(
            profile, self.repo, attempt_dir, codex_tests.observer_module.ClientAllowance(1),
            terminal=lambda: True, ask_seconds=20)
        answer = codex_tests.run(transport.ask_user(codex_tests.UserFormTests.REQUEST, codex_tests.REVIEW))
        self.assertEqual(answer["answer_state"], "observed")

        app_server = next(attempt_dir.glob("worker-*/app-server.jsonl"))
        recorded_at = datetime.datetime.fromtimestamp(
            app_server.stat().st_mtime, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        fake_recording = recorder.extract(
            attempt_dir, client_version=codex_tests.VERSION, recorded_at=recorded_at,
            chain="fake Codex conformance run")
        contract.check_private(fake_recording)
        self.assertEqual(fake_recording["client_version"], live["client_version"])

        for stream_name, live_shapes in live["streams"].items():
            self.assertIn(stream_name, fake_recording["streams"])
            problems = contract.compare(
                contract.from_json(live_shapes),
                contract.from_json(fake_recording["streams"][stream_name]),
                required=live_shapes.keys())
            with self.subTest(stream=stream_name):
                self.assertEqual(problems, [], stream_name + ": " + "; ".join(problems))
        for role, live_flags in live["argv_flags"].items():
            with self.subTest(argv_role=role):
                self.assertEqual(fake_recording["argv_flags"][role], live_flags)


if __name__ == "__main__":
    unittest.main()
