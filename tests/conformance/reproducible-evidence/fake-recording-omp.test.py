#!/usr/bin/env python3
"""Hold the OMP agent() and handle fixtures to the recorded live prelude surface.

`recordings/omp.json` comes from a live OMP Eval kernel (`native_recording_omp.record`).
The fixtures in native-omp.test.py may expose only members the live handle has,
with the same kind and signature, and must expose every member the OMP transport
reads. A fixture member the live handle lacks lets a test pass on a call that
fails live, as `schema_mode` once did.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import native_recording as nr  # noqa: E402
import native_recording_omp as nro  # noqa: E402

# Handle members evidence_observer.OmpTransport reads.
TRANSPORT_READS = ("cancel", "done", "id", "status", "wait")


def load_fixtures():
    spec = importlib.util.spec_from_file_location("native_omp_fixtures", str(HERE / "native-omp.test.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def surface_problems(recorded, fixtures):
    problems = []
    agent = fixtures.FakeAgent(fixtures.FakeProxy())
    signature = str(inspect.signature(agent.__call__))
    if signature != recorded["agent_signature"]:
        problems.append("agent() signature " + signature + ", live " + recorded["agent_signature"])
    handle = fixtures.FakeHandle("child-1")
    fake = nro.member_kinds(type(handle), handle)
    live = recorded["handle"]
    for name in TRANSPORT_READS:
        if name not in fake:
            problems.append("handle lacks " + name)
    for name, kind in fake.items():
        if name not in live:
            problems.append("handle member never seen live: " + name)
        elif kind != live[name]:
            problems.append("handle." + name + " is " + kind + ", live " + live[name])
    return problems


class OmpSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.recording = nr.load("omp")
        self.fixtures = load_fixtures()

    def test_the_recording_names_the_members_the_transport_reads(self):
        nr.check_private(self.recording)
        self.assertLessEqual(set(TRANSPORT_READS), set(self.recording["surface"]["handle"]))

    def test_the_fixtures_match_the_live_surface(self):
        self.assertEqual(surface_problems(self.recording["surface"], self.fixtures), [])

    def test_a_fixture_member_the_live_handle_lacks_is_named(self):
        fixtures = self.fixtures

        class Drifted(fixtures.FakeHandle):
            def result(self):
                return None

        class Module(object):
            FakeAgent = fixtures.FakeAgent
            FakeProxy = fixtures.FakeProxy
            FakeHandle = Drifted

        self.assertIn("handle member never seen live: result", surface_problems(self.recording["surface"], Module))


if __name__ == "__main__":
    unittest.main()
