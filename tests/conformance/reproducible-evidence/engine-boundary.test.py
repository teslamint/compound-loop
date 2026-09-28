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
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import event_fixture as ef  # noqa: E402

runner = ef.load("evidence_runner", "evidence_runner.py")

HOST = ef.host_replay_profile()
PODMAN_IMAGE = HOST["podmanimage"]
PODMAN_EXECUTABLE = HOST["podmanexecutable"]
PODMAN_VERSION = HOST["podmanversion"]
PODMAN_HOST_IDENTITY = HOST["podmanhostidentity"]
PODMAN_MACHINE_IDENTITY = HOST["podmanmachineidentity"]
PODMAN_CONNECTION_URI = runner._podman_default_connection(runner.engine_prefix(PODMAN_EXECUTABLE, "podman"))["uri"]
DOCKER_CONTEXT = HOST["dockercontext"]
DOCKER_ENDPOINT = HOST["dockerendpoint"]
DOCKER_IMAGE = HOST["dockerimage"]
DOCKER_EXECUTABLE = HOST["dockerexecutable"]
DOCKER_DAEMON_ID = HOST["dockerdaemonid"]
ENGINES = ("podman", "docker")
RESULT_KEYS = {"state", "generation", "observations", "provenance", "exit", "stdout_ref", "stderr_ref"}
RECIPE = "#!/bin/sh\nset -eu\nprintf 'recipe-ran\\n'\n"
PREDICATE = "#!/bin/sh\nset -eu\nif [ \"$(cat /inputs/control-0)\" = yes ]; then\n  printf 'predicate=yes\\n'\n  exit 0\nfi\nprintf 'predicate=no\\n'\nexit 7\n"
DOCKER_PROFILE = tuple(sorted(HOST.items()))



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
        for key, value in DOCKER_PROFILE:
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


class EngineSelectorTests(unittest.TestCase):
    def test_docker_commands_bind_to_the_verified_endpoint_and_recheck_daemon(self):
        endpoint = "unix:///tmp/fake-docker.sock"
        observed = {"endpoint": endpoint, "daemon": "daemon-1"}
        profile = {
            "dockerexecutable": "/fake/docker",
            "dockerimage": "sha256:" + "a" * 64,
            "dockercontext": "fixture-context",
            "dockerendpoint": endpoint,
            "dockerdaemonid": "daemon-1",
        }
        original_resolve, original_capture = runner._resolve_executable, runner._capture

        def capture(argv, what, timeout=60.0):
            if "context" in argv and "inspect" in argv:
                return json.dumps([{"Endpoints": {"docker": {"Host": observed["endpoint"]}}}])
            if "info" in argv:
                return observed["daemon"]
            if argv[-1:] == ["version"]:
                return "Docker fixture"
            if "image" in argv and "inspect" in argv:
                return json.dumps([{"RootFS": {"Layers": ["layer-a"]}}])
            raise AssertionError((what, argv))

        runner._resolve_executable = lambda _profile, _engine: "/fake/docker"
        runner._capture = capture
        try:
            resolved = runner.resolve_engine(profile, "docker")
            self.assertEqual(resolved["prefix"], ["/fake/docker", "--host", endpoint])
            observed["daemon"] = "daemon-changed"
            with self.assertRaises(runner.RunnerBlocked) as caught:
                runner._revalidate_engine(profile, resolved)
            self.assertEqual(caught.exception.diagnostic, "engine-identity-mismatch")
        finally:
            runner._resolve_executable, runner._capture = original_resolve, original_capture

    def test_podman_commands_bind_and_revalidate_the_selected_connection(self):
        uri = "unix:///tmp/fake-podman.sock"
        connection = {"uri": uri}
        host = {
            "hostname": "host-a", "os": "linux", "arch": "arm64", "kernel": "kernel-a",
            "distribution": {"distribution": "distro-a", "version": "1"},
            "remoteSocket": {"path": "/tmp/fake-podman.sock"},
        }
        profile = {
            "podmanexecutable": "/fake/podman",
            "podmanimage": "sha256:" + "b" * 64,
            "podmanhostidentity": "host-a|linux|arm64|kernel-a|distro-a|1|/tmp/fake-podman.sock",
            "podmanversion": "5.0",
            "podmanmachineidentity": "machine-a|created-a",
        }
        original_resolve, original_capture = runner._resolve_executable, runner._capture

        def capture(argv, what, timeout=60.0):
            if "system" in argv and "connection" in argv:
                return json.dumps([{
                    "Name": "fixture-local", "URI": connection["uri"], "IsMachine": True, "Default": True,
                }])
            if "machine" in argv and "inspect" in argv:
                return json.dumps([{
                    "Name": "machine-a", "Created": "created-a",
                    "ConnectionInfo": {"PodmanSocket": {"Path": "/tmp/fake-podman.sock"}},
                }])
            if "info" in argv and "--format" in argv:
                return json.dumps({"host": host, "version": {"Version": "5.0"}})
            if argv[-1:] == ["version"]:
                return "Podman fixture"
            if "image" in argv and "inspect" in argv:
                return json.dumps([{"RootFS": {"Layers": ["layer-a"]}}])
            raise AssertionError((what, argv))

        runner._resolve_executable = lambda _profile, _engine: "/fake/podman"
        runner._capture = capture
        try:
            resolved = runner.resolve_engine(profile, "podman")
            self.assertEqual(resolved["prefix"], ["/fake/podman", "--connection", "fixture-local"])
            connection["uri"] = "unix:///tmp/changed-podman.sock"
            with self.assertRaises(runner.RunnerBlocked) as caught:
                runner._revalidate_engine(profile, resolved)
            self.assertEqual(caught.exception.diagnostic, "engine-identity-mismatch")
        finally:
            runner._resolve_executable, runner._capture = original_resolve, original_capture

    def test_all_stage_launches_use_resolved_engine_selectors(self):
        endpoint = "unix:///tmp/fake-docker.sock"
        uri = "unix:///tmp/fake-podman.sock"
        daemon = {"docker": "docker-daemon-a"}
        host = {
            "hostname": "host-a", "os": "linux", "arch": "arm64", "kernel": "kernel-a",
            "distribution": {"distribution": "distro-a", "version": "1"},
            "remoteSocket": {"path": "/tmp/fake-podman.sock"},
        }
        profile = {
            "dockerexecutable": "/fake/docker", "dockerimage": "sha256:" + "a" * 64,
            "dockercontext": "fixture-context", "dockerendpoint": endpoint,
            "dockerdaemonid": "docker-daemon-a",
            "podmanexecutable": "/fake/podman", "podmanimage": "sha256:" + "b" * 64,
            "podmanhostidentity": "host-a|linux|arm64|kernel-a|distro-a|1|/tmp/fake-podman.sock",
            "podmanversion": "5.0", "podmanmachineidentity": "machine-a|created-a",
        }
        original_resolve = runner._resolve_executable
        original_capture = runner._capture
        original_subprocess = runner.subprocess
        original_revalidate = runner._revalidate_engine
        real_popen = subprocess.Popen
        launches = []
        probe = json.dumps({"checks": {"mount_allowlist": True, "run_secrets_empty": True}, "mounts": []})

        def capture(argv, what, timeout=60.0):
            if argv[0] == "/fake/docker":
                if "context" in argv and "inspect" in argv:
                    return json.dumps([{"Endpoints": {"docker": {"Host": endpoint}}}])
                if "info" in argv:
                    return daemon["docker"] if argv[-1] == "{{.ID}}" else "docker-host"
                if argv[-1:] == ["version"]:
                    return "Docker fixture"
                if "image" in argv and "inspect" in argv:
                    return json.dumps([{"RootFS": {"Layers": ["layer-a"]}}])
            if argv[0] == "/fake/podman":
                if "system" in argv and "connection" in argv:
                    return json.dumps([{"Name": "fixture-local", "URI": uri,
                                        "IsMachine": True, "Default": True}])
                if "machine" in argv and "inspect" in argv:
                    return json.dumps([{"Name": "machine-a", "Created": "created-a",
                                        "ConnectionInfo": {"PodmanSocket": {"Path": "/tmp/fake-podman.sock"}}}])
                if "info" in argv:
                    if argv[-1] == "json":
                        return json.dumps({"host": host, "version": {"Version": "5.0"}})
                    return "host-a"
                if argv[-1:] == ["version"]:
                    return "Podman fixture"
                if "image" in argv and "inspect" in argv:
                    return json.dumps([{"RootFS": {"Layers": ["layer-a"]}}])
            if "ps" in argv or "volume" in argv and "ls" in argv:
                return ""
            raise AssertionError((what, argv))

        def record_popen(argv, stdout=None, stderr=None, env=None):
            launches.append(list(argv))
            output = probe if runner.PROBE in argv else ""
            child_code = "import sys; sys.stdout.write(" + repr(output) + ")"
            return real_popen([sys.executable, "-c", child_code],
                              stdout=stdout, stderr=stderr, env=env)

        try:
            runner._resolve_executable = lambda _profile, engine: "/fake/" + engine
            runner._capture = capture
            runner._revalidate_engine = lambda _profile, _resolved: None
            runner.subprocess = types.SimpleNamespace(
                Popen=record_popen, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired,
            )
            engines = runner.resolve_engines(profile)
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for selected in ("podman", "docker"):
                    work = root / selected
                    work.mkdir()
                    staging = work / "staging"
                    staging.mkdir()
                    results = work / "results"
                    results.mkdir()
                    owned = {
                        engine: runner.OwnedResources(engines[engine], work, "event-1")
                        for engine in ENGINES
                    }
                    setup, volumes = runner._run_setup(
                        engines, selected, owned, staging, results, 30.0,
                    )
                    self.assertEqual(setup["exit"], 0)
                    for engine in ENGINES:
                        runner._run_prerequisites(
                            engines[engine], owned[engine], volumes[engine],
                            [{"name": "fixture", "value": "ready", "prerequisite_check": "true"}],
                            results, 30.0, [],
                        )
                    runner._run_recipe(engines[selected], owned[selected], volumes[selected],
                                       "/inputs/recipe", results, 30.0)
                    runner._run_predicate(engines[selected], owned[selected], volumes[selected], results, 30.0)
                    cleanup = runner._run_cleanup(owned, results)
                    self.assertEqual(cleanup["remaining"], [])
            docker = [argv for argv in launches if argv[0] == "/fake/docker"]
            podman = [argv for argv in launches if argv[0] == "/fake/podman"]
            self.assertTrue(docker)
            self.assertTrue(podman)
            self.assertTrue(all(argv[1:3] == ["--host", endpoint] for argv in docker), docker)
            self.assertTrue(all(argv[1:3] == ["--connection", "fixture-local"] for argv in podman), podman)
        finally:
            runner._resolve_executable = original_resolve
            runner._capture = original_capture
            runner.subprocess = original_subprocess
            runner._revalidate_engine = original_revalidate

    def test_daemon_identity_drift_blocks_before_the_first_launch(self):
        endpoint = "unix:///tmp/fake-docker.sock"
        observed = {"endpoint": endpoint, "daemon": "daemon-1"}
        profile = {
            "dockerexecutable": "/fake/docker",
            "dockerimage": "sha256:" + "a" * 64,
            "dockercontext": "fixture-context",
            "dockerendpoint": endpoint,
            "dockerdaemonid": "daemon-1",
        }
        original_resolve, original_capture = runner._resolve_executable, runner._capture
        original_subprocess = runner.subprocess
        real_popen = subprocess.Popen
        launches = []

        def capture(argv, what, timeout=60.0):
            if "context" in argv and "inspect" in argv:
                return json.dumps([{"Endpoints": {"docker": {"Host": observed["endpoint"]}}}])
            if "info" in argv:
                return observed["daemon"]
            if argv[-1:] == ["version"]:
                return "Docker fixture"
            if "image" in argv and "inspect" in argv:
                return json.dumps([{"RootFS": {"Layers": ["layer-a"]}}])
            raise AssertionError((what, argv))

        def record_popen(argv, stdout=None, stderr=None, env=None):
            launches.append(list(argv))
            return real_popen([sys.executable, "-c", "pass"],
                              stdout=stdout, stderr=stderr, env=env)

        runner._resolve_executable = lambda _profile, _engine: "/fake/docker"
        runner._capture = capture
        runner.subprocess = types.SimpleNamespace(
            Popen=record_popen, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired,
        )
        try:
            resolved = runner.resolve_engine(profile, "docker")
            observed["daemon"] = "daemon-changed"
            with tempfile.TemporaryDirectory() as temporary:
                results = Path(temporary)
                owned = runner.OwnedResources(resolved, results, "event-1")
                with self.assertRaises(runner.RunnerBlocked) as caught:
                    runner._revalidate_engine(profile, resolved)
                    runner._run_recipe(resolved, owned, "volume", "/inputs/recipe", results, 30.0)
            self.assertEqual(caught.exception.diagnostic, "engine-identity-mismatch")
            self.assertEqual(launches, [])
        finally:
            runner._resolve_executable, runner._capture = original_resolve, original_capture
            runner.subprocess = original_subprocess


class EngineBoundaryTests(unittest.TestCase):
    def test_sigterm_runs_replay_resource_cleanup(self):
        fixture = ReplayFixture()
        self.addCleanup(fixture.close)
        created = fixture.repo / ".runner-resource-created"
        cleaned = fixture.repo / ".runner-resource-cleaned"
        child = r'''
import importlib.util, json, pathlib, sys, time
spec = importlib.util.spec_from_file_location("runner_child", sys.argv[1])
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
created, cleaned = pathlib.Path(sys.argv[5]), pathlib.Path(sys.argv[6])
runner.resolve_engines = lambda profile: dict(
    (name, {"engine": name, "executable": "fake", "version": "fixture", "context": None,
            "endpoint": None, "daemon_identity": {}, "image_id": "sha256:" + "a" * 64,
            "layers": [], "prefix": ["fake", name]})
    for name in ("podman", "docker")
)
runner._revalidate_engine = lambda profile, resolved: None
runner.owned_names = lambda *args: ([], [])
def setup(*args):
    created.write_text("owned")
    while True:
        time.sleep(0.05)
runner._run_setup = setup
def cleanup(owned, results):
    cleaned.write_text("cleanup")
    if created.exists():
        created.unlink()
    return {"remaining": [], "argv": [], "exit": 0, "duration_ms": 0,
            "stdout_sha256": runner.sha256_bytes(b""), "stderr_sha256": runner.sha256_bytes(b""),
            "truncated": False, "timed_out": False}
runner._run_cleanup = cleanup
print(json.dumps(runner.run_replay(sys.argv[2], sys.argv[3], sys.argv[4], "podman")))
'''
        process = subprocess.Popen(
            [sys.executable, "-c", child, str(Path(runner.__file__).resolve()), str(fixture.repo),
             ef.PROGRESS, fixture.manifest, str(created), str(cleaned)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.monotonic() + 10
        while not created.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not created.exists():
            process.terminate()
            stdout, stderr = process.communicate(timeout=10)
            detail = json.loads(stdout).get("diagnostic", "no result") if stdout else "no result"
            self.fail("replay setup did not create its owned resource: " + detail + stderr)
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, stderr)
        self.assertTrue(cleaned.exists())
        self.assertFalse(created.exists())
        self.assertEqual(json.loads(stdout)["diagnostic"], "replay-interrupted")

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
                if engine == "podman":
                    self.assertEqual(first["provenance"]["daemon_identity"],
                                     {"host": PODMAN_HOST_IDENTITY, "version": PODMAN_VERSION,
                                      "machine": PODMAN_MACHINE_IDENTITY,
                                      "connection": PODMAN_CONNECTION_URI})
                    self.assertIsNone(first["provenance"]["endpoint"])
                else:
                    self.assertEqual(first["provenance"]["daemon_identity"], {"id": DOCKER_DAEMON_ID})
                    self.assertEqual(first["provenance"]["endpoint"], DOCKER_ENDPOINT)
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

    def test_fake_docker_earlier_on_path_is_blocked_before_recipe(self):
        fixture = ReplayFixture()
        try:
            with tempfile.TemporaryDirectory() as bin_dir:
                fake = Path(bin_dir) / "docker"
                fake.write_text("#!/bin/sh\nexec \"" + DOCKER_EXECUTABLE + "\" \"$@\"\n", encoding="utf-8")
                fake.chmod(0o755)
                previous_path = os.environ.get("PATH")
                os.environ["PATH"] = bin_dir + os.pathsep + (previous_path or "")
                try:
                    result = self.replay(fixture, "docker")
                finally:
                    if previous_path is None:
                        os.environ.pop("PATH", None)
                    else:
                        os.environ["PATH"] = previous_path
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-identity-mismatch"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            fixture.close()

    def test_wrong_docker_context_endpoint_is_blocked_before_recipe(self):
        fixture = ReplayFixture()
        try:
            original_capture = runner._capture

            def remote_context(argv, what, timeout=60.0):
                if argv[-3:-1] == ["context", "inspect"]:
                    return json.dumps([{"Endpoints": {"docker": {"Host": "tcp://127.0.0.1:2375"}}}])
                return original_capture(argv, what, timeout)

            runner._capture = remote_context
            try:
                result = self.replay(fixture, "docker")
            finally:
                runner._capture = original_capture
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-endpoint-not-local"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            fixture.close()

    def test_nonlocal_podman_connection_blocks_before_recipe(self):
        fixture = ReplayFixture()
        original_capture = runner._capture
        try:
            def remote_connection(argv, what, timeout=60.0):
                if argv[:3] == [PODMAN_EXECUTABLE, "system", "connection"]:
                    return json.dumps([{
                        "Name": "remote", "URI": "ssh://root@192.0.2.1:2222/run/podman/podman.sock",
                        "Identity": "/unused", "IsMachine": True, "Default": True, "ReadWrite": True,
                    }])
                return original_capture(argv, what, timeout)

            runner._capture = remote_connection
            result = self.replay(fixture, "podman")
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-endpoint-not-local"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            runner._capture = original_capture
            fixture.close()

    def test_wrong_podman_machine_identity_blocks_before_recipe(self):
        fixture = ReplayFixture()
        try:
            ef.git(fixture.repo, "config", "--local", "compound-loop-replay.podmanmachineidentity",
                   "wrong-machine|2026-01-01T00:00:00Z")
            result = self.replay(fixture, "podman")
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-identity-mismatch"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            fixture.close()

    def test_wrong_docker_daemon_id_is_blocked_before_recipe(self):
        fixture = ReplayFixture()
        try:
            ef.git(fixture.repo, "config", "--local", "compound-loop-replay.dockerdaemonid",
                   "wrong-daemon-id")
            result = self.replay(fixture, "docker")
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-identity-mismatch"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            fixture.close()

    def test_real_engine_mount_tables_are_reported_and_allowlisted(self):
        fixture = ReplayFixture()
        try:
            result = self.replay(fixture, "podman")
            self.assertEqual(result["state"], "observed", result)
            setup = result["observations"]["setup"]
            self.assertIn("mounts", setup)
            self.assertEqual(set(setup["mounts"]), set(ENGINES))
            allowed = {
                "/", "/inputs", "/scratch", "/proc", "/proc/bus", "/proc/fs", "/proc/irq",
                "/proc/sys", "/proc/sysrq-trigger", "/proc/acpi", "/proc/interrupts",
                "/proc/kcore", "/proc/keys", "/proc/latency_stats", "/proc/scsi",
                "/proc/timer_list", "/sys", "/sys/fs/cgroup", "/sys/firmware",
                "/sys/fs/selinux", "/dev", "/dev/pts", "/dev/mqueue", "/dev/shm",
                "/etc/hosts", "/etc/hostname", "/etc/resolv.conf", "/run/.containerenv",
                "/run/secrets",
            }
            for engine in ENGINES:
                checks = setup["checks"][engine]
                mounts = setup["mounts"][engine]
                self.assertTrue(checks["mount_allowlist"], (engine, mounts))
                self.assertTrue(checks["run_secrets_empty"], engine)
                if engine == "podman":
                    secrets = [item for item in mounts if item["mountpoint"] == "/run/secrets"]
                    self.assertEqual([(item["filesystem"], item["read_only"]) for item in secrets],
                                     [("tmpfs", False)])
                self.assertTrue(all(isinstance(item, dict) for item in mounts), (engine, mounts))
                self.assertTrue({item["mountpoint"] for item in mounts} <= allowed, (engine, mounts))
                self.assertTrue(any(item["mountpoint"] == "/inputs" and item["read_only"] for item in mounts),
                                (engine, mounts))
                self.assertTrue(any(item["mountpoint"] == "/scratch" and item["filesystem"] == "tmpfs"
                                    for item in mounts), (engine, mounts))
        finally:
            fixture.close()

    def test_unapproved_host_mount_blocks_probe_before_recipe(self):
        fixture = ReplayFixture()
        original_strict_args = runner._strict_args
        try:
            with tempfile.TemporaryDirectory(dir=str(Path.home() / ".cache" / "compound-loop-custody-tests")) as source:
                runner._strict_args = lambda resolved: original_strict_args(resolved) + (
                    ["--mount=type=bind,source=" + source + ",target=/unexpected,readonly"]
                    if resolved["engine"] == "podman" else []
                )
                result = self.replay(fixture, "podman")
            self.assertEqual((result["state"], result.get("diagnostic")),
                             ("blocked", "engine-mount-isolation-failed"), result)
            self.assertIsNone(result["observations"]["execution"]["exit"])
            self.assert_no_acceptance(result)
        finally:
            runner._strict_args = original_strict_args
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
