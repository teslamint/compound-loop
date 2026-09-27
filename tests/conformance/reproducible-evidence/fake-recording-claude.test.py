#!/usr/bin/env python3
"""Hold the Claude protocol fixture to shapes recorded from a live Claude chain.

`recordings/claude.json` comes from the accepted U5 Claude chain 5. This test
runs the existing fake through ClaudeTransport and compares its captured traffic.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402
import native_recording as nr  # noqa: E402
import native_recording_claude as nrc  # noqa: E402

spec = importlib.util.spec_from_file_location("native_claude_test", str(HERE / "native-claude.test.py"))
claude_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claude_tests)


class ClaudeRecordingTests(claude_tests.ClaudeBase):
    def test_fake_transport_matches_live_client_traffic(self):
        live = nr.load("claude")
        nr.check_private(live)
        self.mode(body=ef.review_body("clean", []).decode("utf-8"),
                  response={"action": "accept", "content": {"approval": "approve"}})
        attempt = self.custody.custody / "recording-attempt"
        attempt.mkdir()
        profile = claude_tests.observer_module.load_native_profile(self.repo, "claude")
        transport = claude_tests.observer_module.ClaudeTransport(
            profile, self.repo, attempt, claude_tests.observer_module.ClientAllowance(2),
            terminal=lambda: True, worker_seconds=10, ask_seconds=10)
        session = claude_tests.observer_module.ObserverSession(transport, self.runner)
        transport.session = session

        async def exercise_transport():
            binding = {field: "x" for field in claude_tests.observer_module.BINDING_FIELDS}
            task = {"event": "e"}
            binding["task_sha256"] = claude_tests.observer_module.sha256_bytes(
                claude_tests.observer_module.canonical_bytes(task))
            created = await session.dispatch(binding)
            handle = created["worker_handle"]
            receipt = dict(binding, worker_handle=handle, native_session_ref=created["native_session_ref"])
            await session.activate_replay(handle, receipt)
            await session.start_worker(handle, task)
            result = None
            while result is None:
                result = await session.wait_worker(handle)
                if result is None:
                    await asyncio.sleep(0.05)
            answer = await transport.ask_user(claude_tests.UserFormTests.REQUEST, result["body"])
            return result, answer

        try:
            result, answer = asyncio.run(exercise_transport())
        finally:
            asyncio.run(session.close())

        self.assertIsInstance(result["body"], bytes)
        self.assertEqual(answer["answer_state"], "observed")
        fake = nrc.extract(
            attempt,
            client_version=live["client_version"],
            recorded_at=live["source"]["recorded_at"],
            chain=live["source"]["chain"],
        )
        nr.check_private(fake)
        problems = []
        for stream, recorded_stream in live["streams"].items():
            fake_stream = nr.from_json(fake["streams"][stream])
            recorded_shapes = nr.from_json(recorded_stream)
            problems.extend(
                stream + ": " + problem
                for problem in nr.compare(recorded_shapes, fake_stream, required=recorded_stream.keys())
            )
        self.assertEqual(problems, [], "recording mismatches: " + repr(problems))
        self.assertEqual(fake["argv_flags"], live["argv_flags"])


if __name__ == "__main__":
    unittest.main()
