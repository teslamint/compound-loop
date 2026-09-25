#!/usr/bin/env python3
"""T3 replay matrix: six real-engine outcomes around after-scratch-write."""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

BOUNDARY_PATH = HERE / "engine-boundary.test.py"
BOUNDARY_SPEC = importlib.util.spec_from_file_location("engine_boundary_tests", BOUNDARY_PATH)
boundary = importlib.util.module_from_spec(BOUNDARY_SPEC)
BOUNDARY_SPEC.loader.exec_module(boundary)
runner = boundary.runner
FAULT = "after-scratch-write"
OUTCOMES = ("success", "forced-failure", "rerun", "compensation", "headless", "abort")
FAULT_OUTCOMES = ("forced-failure", "rerun", "compensation", "abort")
MATRIX_ARGS = {"outcome": "all", "fault": ""}


def base(outcome, event_id, engine):
    return {"outcome": outcome, "transition": "T3", "fault_name": FAULT,
            "event_id": event_id, "engine": engine, "mechanism_fired": False}


@contextmanager
def patch(module, attribute, replacement):
    original = getattr(module, attribute)
    setattr(module, attribute, replacement)
    try:
        yield original
    finally:
        setattr(module, attribute, original)


def engine_call(engine, *args):
    return boundary.engine_command(engine, *args)


def matching_resources(engine, prefix):
    containers, volumes = boundary.resources(engine)
    return ([name for name in containers if name.startswith(prefix)],
            [name for name in volumes if name.startswith(prefix)])


def clean_event_resources(fixture):
    profile = runner.load_profile(fixture.repo)
    remaining = []
    for engine in boundary.ENGINES:
        resolved = runner.resolve_engine(profile, engine)
        prefix = boundary.owned_prefix(fixture, engine)
        containers, volumes = matching_resources(engine, prefix)
        remaining.extend(runner.clean_owned(resolved["executable"], engine, resolved["context"],
                                            containers + volumes))
    return remaining


def observe(outcome, engine):
    # Headless replay runs a human-class event with no USER approval: replay is
    # allowed, and nothing about the run consumes or implies that approval.
    fixture = boundary.ReplayFixture(human=(outcome == "headless"))
    record = base(outcome, fixture.event_id, engine)
    record["owned_prefixes"] = [boundary.owned_prefix(fixture, name) for name in boundary.ENGINES]
    event_slug = fixture.event_id.replace(":", "-")
    prefix = boundary.owned_prefix(fixture, engine)
    unrelated = "compound-replay-unrelated-" + uuid.uuid4().hex
    profile = runner.load_profile(fixture.repo)
    resolved = runner.resolve_engine(profile, engine)
    output = fixture.repo / ef.SCOPE / "evidence" / "replay" / event_slug / engine / "execution.stdout"
    try:
        if outcome in ("success", "headless"):
            result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, engine)
            record.update(operation="run", state=result["state"], exit=result["exit"],
                          nonaccepted="accepted" not in result)
            row = fixture.fx.event(fixture.event_id)
            record["event_started"] = row["state"] == "started"
            if outcome == "headless":
                manifest = ef.json.loads((fixture.repo / fixture.manifest).read_bytes())
                record.update(required_class=manifest["required_reviewer_class"],
                              approval_state=row["approval_state"], approval_path=row["approval_path"])
        else:
            fired = []

            def kill_after_write(stage):
                fired.append(stage)
                raise KeyboardInterrupt("injected T3 interruption")

            with patch(runner, "_after_scratch_write", kill_after_write):
                result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, engine)
            containers, volumes = matching_resources(engine, prefix)
            record.update(operation="run/interrupted", state=result["state"],
                          diagnostic=result.get("diagnostic"), partial_output_retained=output.is_file(),
                          event_started=fixture.fx.event(fixture.event_id)["state"] == "started",
                          nonaccepted="accepted" not in result,
                          owned_leftover_present=bool(containers or volumes))
            record["mechanism_fired"] = fired == ["execution"]
            if outcome == "rerun":
                stale = prefix + "stale-" + uuid.uuid4().hex
                subprocess.run(engine_call(engine, "volume", "create", stale), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
                record["stale_before"] = stale in boundary.resources(engine)[1]
                rerun = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, engine)
                record.update(operation="rerun", rerun_state=rerun["state"], rerun_exit=rerun["exit"],
                              stale_removed=stale not in boundary.resources(engine)[1])
            elif outcome == "compensation":
                stale = prefix + "stale-" + uuid.uuid4().hex
                subprocess.run(engine_call(engine, "volume", "create", stale), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
                unrelated_created = subprocess.run(engine_call(engine, "volume", "create", unrelated),
                                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                   check=True).stdout.strip()
                leftovers = clean_event_resources(fixture)
                record.update(operation="cleanup-owned", owned_cleanup_complete=not leftovers,
                              stale_removed=stale not in boundary.resources(engine)[1],
                              partial_still_present=output.is_file(),
                              unrelated_preserved=unrelated_created in boundary.resources(engine)[1])
            elif outcome == "abort":
                leftovers = clean_event_resources(fixture)
                record.update(operation="abort/cleanup", owned_cleanup_complete=not leftovers)
        containers, volumes = matching_resources(engine, prefix)
        record["resources_clean"] = not containers and not volumes
        return record
    finally:
        if unrelated in boundary.resources(engine)[1]:
            subprocess.run(engine_call(engine, "volume", "rm", unrelated), text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        clean_event_resources(fixture)
        fixture.close()


STATES = {
    "success": "observed",
    "forced-failure": "blocked",
    "rerun": "blocked",
    "compensation": "blocked",
    "headless": "observed",
    "abort": "blocked",
}
EXPECTED = {
    "success": {"state": "observed", "exit": 0, "nonaccepted": True, "event_started": True,
                "resources_clean": True},
    "forced-failure": {"state": "blocked", "diagnostic": "replay-interrupted",
                        "partial_output_retained": True, "event_started": True,
                        "nonaccepted": True, "owned_leftover_present": True, "resources_clean": False},
    "rerun": {"state": "blocked", "diagnostic": "replay-interrupted", "partial_output_retained": True,
              "event_started": True, "nonaccepted": True, "owned_leftover_present": True,
              "stale_before": True, "rerun_state": "observed", "rerun_exit": 0,
              "stale_removed": True, "resources_clean": True},
    "compensation": {"state": "blocked", "diagnostic": "replay-interrupted", "partial_output_retained": True,
                     "event_started": True, "nonaccepted": True, "owned_leftover_present": True,
                     "owned_cleanup_complete": True, "stale_removed": True,
                     "partial_still_present": True, "unrelated_preserved": True, "resources_clean": True},
    "headless": {"state": "observed", "exit": 0, "nonaccepted": True, "event_started": True,
                 "resources_clean": True, "required_class": "human", "approval_state": None,
                 "approval_path": None},
    "abort": {"state": "blocked", "diagnostic": "replay-interrupted", "partial_output_retained": True,
              "event_started": True, "nonaccepted": True, "owned_leftover_present": True,
              "owned_cleanup_complete": True, "resources_clean": True},
}


class ReplayMatrixTests(unittest.TestCase):
    def test_t3_each_real_engine_records_six_explicit_outcomes(self):
        self.assertIn(MATRIX_ARGS["fault"], ("", FAULT))
        outcomes = OUTCOMES if MATRIX_ARGS["outcome"] == "all" else (MATRIX_ARGS["outcome"],)
        event_prefixes = set()
        for engine in boundary.ENGINES:
            for outcome in outcomes:
                record = observe(outcome, engine)
                event_prefixes.update(record["owned_prefixes"])
                context = "T3 " + engine + " " + outcome
                self.assertEqual(record["outcome"], outcome, context)
                self.assertEqual(record["transition"], "T3", context)
                self.assertEqual(record["fault_name"], FAULT, context)
                self.assertEqual(record["state"], STATES[outcome], context)
                for key, value in EXPECTED[outcome].items():
                    self.assertIn(key, record, context + " lacks " + key)
                    self.assertEqual(record[key], value, context + " " + key)
                if outcome in FAULT_OUTCOMES:
                    self.assertTrue(record["mechanism_fired"], context)
                else:
                    self.assertFalse(record["mechanism_fired"], context)
        for engine in boundary.ENGINES:
            containers, volumes = boundary.resources(engine)
            leaked = [name for name in containers + volumes
                      if any(name.startswith(prefix) for prefix in event_prefixes)]
            self.assertFalse(leaked, "T3 left " + engine + " replay resources " + repr(leaked))


if __name__ == "__main__":
    selector = argparse.ArgumentParser()
    selector.add_argument("--matrix", choices=("T3",), required=True)
    selector.add_argument("--outcome", choices=("all",) + OUTCOMES, default="all")
    selector.add_argument("--fault", default="")
    selected = selector.parse_args()
    MATRIX_ARGS.update({"outcome": selected.outcome, "fault": selected.fault})
    unittest.main(argv=[sys.argv[0]])
