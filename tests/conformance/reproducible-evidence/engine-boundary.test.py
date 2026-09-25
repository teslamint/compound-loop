#!/usr/bin/env python3
"""Real-engine boundary tests for bounded replay (Podman and Docker)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

runner = ef.load("evidence_runner", "evidence_runner.py")

PODMAN_IMAGE = "sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221"
DOCKER_CONTEXT = "colima-compound-loop-replay"
DOCKER_IMAGE = "sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77"
ENGINES = ("podman", "docker")
RESULT_KEYS = {"state", "generation", "observations", "provenance", "exit", "stdout_ref", "stderr_ref"}

RECIPE = "#!/bin/sh\nset -eu\nprintf 'recipe-ran\\n'\n"
PREDICATE = "#!/bin/sh\nset -eu\nif [ \"$(cat /inputs/control-0)\" = yes ]; then\n  printf 'predicate=yes\\n'\n  exit 0\nfi\nprintf 'predicate=no\\n'\nexit 7\n"


def engine_command(engine, *args):
    if engine == "podman":
        return ["podman"] + list(args)
    return ["docker", "--context", DOCKER_CONTEXT] + list(args)


def resources(engine):
    containers = subprocess.run(engine_command(engine, "ps", "-a", "--format", "{{.Names}}"), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout.split()
    volumes = subprocess.run(engine_command(engine, "volume", "ls", "--format", "{{.Name}}"), text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout.split()
    return containers, volumes


def owned_prefix(fixture, engine):
    return runner._resource_prefix(fixture.scope, fixture.event_id, engine)


class ReplayFixture(object):
    def __init__(self, control="yes", recipe=RECIPE, predicate=PREDICATE, human=False, with_predicate=True):
        cache = Path.home() / ".cache" / "compound-loop-custody-tests"
        cache.mkdir(parents=True, exist_ok=True)
        previous_tmpdir = tempfile.tempdir
        tempfile.tempdir = str(cache)
        try:
            self.fx = ef.EventFixture(human=human)
        finally:
            tempfile.tempdir = previous_tmpdir
        self.repo = self.fx.repo
        self.configure_profile()
        self.with_predicate = with_predicate
        self.event_id = self._new_manifest(control, recipe, predicate)

    def configure_profile(self):
        for key, value in (("podmanimage", PODMAN_IMAGE), ("dockercontext", DOCKER_CONTEXT),
                           ("dockerimage", DOCKER_IMAGE)):
            ef.git(self.repo, "config", "--local", "compound-loop-replay." + key, value)

    def _new_manifest(self, control, recipe, predicate):
        code, event = self.fx.allocate()
        if code:
            raise AssertionError(event)
        event_id = event["event_id"]
        files = {
            ".tmp/recipe.sh": recipe,
            ".tmp/predicate.sh": predicate,
            ".tmp/control.txt": control + "\n",
        }
        for relative, content in files.items():
            self.fx.write(ef.SCOPE + "/" + relative, content)
        materials = [
            {"path": ef.SCOPE + "/.tmp/recipe.sh", "role": "recipe"},
            {"path": ef.SCOPE + "/.tmp/control.txt", "role": "control"},
        ]
        if self.with_predicate:
            materials.append({"path": ef.SCOPE + "/.tmp/predicate.sh", "role": "predicate"})
        collected = ef.contract.collect_contract(self.repo, ef.PROGRESS, event_id,
                                                environment=ef.ENVIRONMENT, materials=materials)
        code, bound = self.fx.bind(event_id, collected["manifest_path"])
        if code:
            raise AssertionError(bound)
        return event_id

    @property
    def scope(self):
        return self.repo / ef.SCOPE

    @property
    def manifest(self):
        return ef.SCOPE + "/" + self.fx.event(self.event_id)["manifest_path"]

    def add_changed_control_event(self):
        self.event_id = self._new_manifest("no", RECIPE, PREDICATE)
        return self.event_id

    def close(self):
        self.fx.close()


class EngineBoundaryTests(unittest.TestCase):
    def assert_no_acceptance(self, result):
        self.assertNotIn("accepted", result)
        self.assertNotIn("accepted", result.values())
        self.assertEqual(set(result), RESULT_KEYS | ({"diagnostic"} if result["state"] == "blocked" else set()))
        self.assertEqual(set(result["observations"]), {"setup", "execution", "predicate", "cleanup"})

    def assert_no_run_resources(self, fixture):
        for engine in ENGINES:
            containers, volumes = resources(engine)
            prefix = owned_prefix(fixture, engine)
            self.assertFalse([name for name in containers if name.startswith(prefix)], engine + " containers")
            self.assertFalse([name for name in volumes if name.startswith(prefix)], engine + " volumes")

    def replay(self, fixture, engine, **kwargs):
        return runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, engine, **kwargs)

    def test_same_declared_recipe_is_repeatable_and_causal_control_changes_predicate(self):
        for engine in ENGINES:
            fixture = ReplayFixture()
            try:
                first = self.replay(fixture, engine)
                second = self.replay(fixture, engine)
                self.assertEqual(first["state"], "observed", first)
                self.assertEqual(second["state"], "observed", second)
                self.assertEqual(first["exit"], 0)
                self.assertEqual(second["exit"], first["exit"])
                checks = first["observations"]["setup"]["checks"]
                self.assertEqual(set(checks), set(ENGINES))
                self.assertTrue(all(all(engine_checks.values()) for engine_checks in checks.values()))
                self.assertEqual(first["provenance"]["layers"], second["provenance"]["layers"])
                changed_fixture = ReplayFixture(control="no")
                try:
                    changed = self.replay(changed_fixture, engine)
                    self.assertEqual(changed["state"], "observed", changed)
                    self.assertEqual(changed["exit"], 7)
                    self.assertNotEqual(changed["exit"], first["exit"])
                    self.assertEqual(first["provenance"]["layers"], changed["provenance"]["layers"])
                    self.assert_no_acceptance(first)
                    self.assert_no_acceptance(second)
                    self.assert_no_acceptance(changed)
                    self.assert_no_run_resources(changed_fixture)
                finally:
                    changed_fixture.close()
            finally:
                fixture.close()

    def test_closed_engine_profile_rejects_unknown_key(self):
        fixture = ReplayFixture()
        try:
            ef.git(fixture.repo, "config", "--local", "compound-loop-replay.unknown", "value")
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(result["diagnostic"], "engine-profile-invalid")
            self.assert_no_acceptance(result)
            self.assert_no_run_resources(fixture)
        finally:
            fixture.close()

    def test_missing_image_blocks_without_acceptance(self):
        fixture = ReplayFixture()
        try:
            ef.git(fixture.repo, "config", "--local", "compound-loop-replay.podmanimage",
                   "sha256:" + "0" * 64)
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(result["diagnostic"], "engine-unavailable")
            self.assert_no_acceptance(result)
            self.assert_no_run_resources(fixture)
        finally:
            fixture.close()

    def test_recipe_timeout_is_bounded_and_cleans_owned_resources(self):
        fixture = ReplayFixture(recipe=RECIPE + "sleep 5\n")
        previous = runner.STAGE_DEADLINE_SECONDS
        runner.STAGE_DEADLINE_SECONDS = 1
        try:
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(result["diagnostic"], "stage-timeout")
            self.assertTrue(result["observations"]["execution"]["timed_out"])
            self.assert_no_acceptance(result)
            self.assert_no_run_resources(fixture)
        finally:
            runner.STAGE_DEADLINE_SECONDS = previous
            fixture.close()

    def test_recipe_stdout_overflow_is_bounded_and_cleans_owned_resources(self):
        recipe = RECIPE + "python3 -c \"import sys; sys.stdout.write('x' * 1048577)\"\n"
        fixture = ReplayFixture(recipe=recipe)
        try:
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(result["diagnostic"], "output-limit-exceeded")
            self.assertTrue(result["observations"]["execution"]["truncated"])
            self.assert_no_acceptance(result)
            self.assert_no_run_resources(fixture)
        finally:
            fixture.close()

    def test_setup_failure_is_reported_without_running_recipe(self):
        fixture = ReplayFixture()
        previous = runner.SEED_SCRIPT
        runner.SEED_SCRIPT = "raise RuntimeError('intentional seed failure')\n"
        try:
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(result["diagnostic"], "setup-failed")
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
            self.assert_no_run_resources(fixture)
        finally:
            runner.SEED_SCRIPT = previous
            fixture.close()

    def test_cli_validate_emits_one_versioned_json_line(self):
        fixture = ReplayFixture()
        try:
            cli = Path(__file__).resolve().parents[3] / "skills" / "implementing" / "scripts" / "replay-evidence.py"
            result = subprocess.run([sys.executable, str(cli), "validate", "--repo", str(fixture.repo),
                                     "--progress-path", ef.PROGRESS, "--manifest", fixture.manifest],
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 1)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema"], "replay-evidence-operation/v1")
            self.assertEqual(payload["operation"], "validate")
            self.assertEqual(payload["state"], "ok")
        finally:
            fixture.close()



class ReviewRegressionTests(unittest.TestCase):
    """Findings from the U5A independent review; engine-free where possible."""

    def fixture(self, **kwargs):
        fixture = ReplayFixture(**kwargs)
        self.addCleanup(fixture.close)
        return fixture

    def patch(self, name, value):
        real = getattr(runner, name)
        setattr(runner, name, value)
        self.addCleanup(setattr, runner, name, real)

    def test_a_manifest_without_a_predicate_blocks_before_any_engine_run(self):
        fixture = self.fixture(with_predicate=False)
        started = []
        self.patch("_run_setup", lambda *args: started.append(True))
        result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, "podman")
        self.assertEqual((result["state"], result["diagnostic"]), ("blocked", "material-omitted"))
        self.assertEqual(started, [])

    def test_an_unrunnable_predicate_is_not_an_observation(self):
        fixture = self.fixture(predicate="#!/bin/sh\nexec /nonexistent-predicate\n")
        result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, "podman")
        self.assertEqual((result["state"], result["diagnostic"]), ("blocked", "predicate-unrunnable"))
        self.assertNotIn("accepted", result)

    def test_resource_names_of_a_prefix_overlapping_event_are_not_owned(self):
        mine = runner._resource_prefix("/repo/scope", "unit:foo:1", "podman")
        other = runner._resource_prefix("/repo/scope", "unit:foo-1-podman-x:1", "podman")
        names = [mine + "a" * 32, mine + "recipe-" + "b" * 32, other + "c" * 32,
                 mine + "c" * 32 + "-extra", "compound-replay-unit-foo-1-podman-" + "d" * 32]
        self.assertEqual(runner._owned_filter(mine, names), [mine + "a" * 32, mine + "recipe-" + "b" * 32])

    def test_a_concurrent_run_of_the_same_event_is_refused_before_any_sweep(self):
        fixture = self.fixture()
        swept = []
        self.patch("owned_names", lambda *args: swept.append(True) or ([], []))
        scope = fixture.repo / ef.SCOPE
        with runner._event_lock(scope, fixture.event_id):
            result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, "podman")
        self.assertEqual((result["state"], result["diagnostic"]), ("blocked", "replay-in-progress"))
        self.assertEqual(swept, [])

    def test_an_interrupt_names_resources_that_cleanup_could_not_remove(self):
        fixture = self.fixture()

        def interrupted(*args):
            raise KeyboardInterrupt()

        self.patch("_run_setup", interrupted)
        self.patch("_remaining_owned", lambda resolved, containers, volumes: ["volume leftover-" + resolved["engine"]])
        result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, "podman")
        self.assertEqual((result["state"], result["diagnostic"]), ("blocked", "cleanup-failed"))
        self.assertEqual(result["observations"]["cleanup"]["remaining"], ["volume leftover-docker", "volume leftover-podman"])

    def test_an_unexpected_error_still_runs_owned_cleanup(self):
        fixture = self.fixture()
        cleaned = []

        def broken(*args):
            raise OSError("disk full")

        self.patch("_run_setup", broken)
        self.patch("_remaining_owned", lambda resolved, containers, volumes: cleaned.append(resolved["engine"]) or [])
        result = runner.run_replay(fixture.repo, ef.PROGRESS, fixture.manifest, "podman")
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(sorted(cleaned), ["docker", "podman"])
        self.assertEqual(result["observations"]["cleanup"]["exit"], 0)

    def test_the_same_event_id_in_another_scope_keeps_its_own_lock_and_resources(self):
        first = self.fixture()
        second = self.fixture()
        self.assertEqual(first.event_id, second.event_id)
        planted = owned_prefix(first, "podman") + uuid.uuid4().hex
        subprocess.run(engine_command("podman", "volume", "create", planted), stdout=subprocess.PIPE, check=True)
        self.addCleanup(subprocess.run, engine_command("podman", "volume", "rm", "-f", planted),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with runner._event_lock(first.scope, first.event_id):
            other = runner.run_replay(second.repo, ef.PROGRESS, second.manifest, "podman")
        self.assertEqual(other["state"], "observed", other)
        self.assertIn(planted, resources("podman")[1])
        own = runner.run_replay(first.repo, ef.PROGRESS, first.manifest, "podman")
        self.assertEqual(own["state"], "observed", own)
        self.assertNotIn(planted, resources("podman")[1])

    def test_engine_config_redirection_variables_are_removed(self):
        keys = ("DOCKER_CONFIG", "CONTAINERS_CONF", "CONTAINERS_CONF_OVERRIDE", "PODMAN_CONNECTIONS_CONF", "DOCKER_HOST")
        saved = {key: os.environ.get(key) for key in keys}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        for key in keys:
            os.environ[key] = "/tmp/redirect"
        env = runner._engine_env()
        self.assertFalse([key for key in keys if key in env])


if __name__ == "__main__":
    unittest.main()
