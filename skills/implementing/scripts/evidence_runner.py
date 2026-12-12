#!/usr/bin/env python3
"""Run a bounded replay on a selected real container engine.

The runner records observations only. It never accepts a review claim.
"""

from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import os
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
import re
import selectors
import signal
import shutil
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

import phase_artifact_core as core  # noqa: E402

STAGE_DEADLINE_SECONDS = 60.0
STAGE_CLEANUP_DEADLINE_SECONDS = 60.0
STDOUT_CAP = 1024 * 1024
STDERR_CAP = 256 * 1024
MATERIAL_MAX_BYTES = 16 * 1024 * 1024
PROFILE_SECTION = "compound-loop-replay"
PROFILE_KEYS = (
    "podmanimage", "podmanexecutable", "podmansha256", "podmanversion", "podmanhostidentity", "podmanmachineidentity",
    "dockercontext", "dockerendpoint", "dockerimage", "dockerexecutable", "dockersha256", "dockerdaemonid",
)
SCRATCH_MARKER = "REPLAY-SCRATCH-WRITTEN"
ENGINE_CONNECTION_VARS = (
    "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
    "CONTAINER_HOST", "CONTAINER_CONNECTION", "PODMAN_HOST",
    # These select the config directory or default connection, so they can redirect
    # the profiled context to another daemon.
    "DOCKER_CONFIG", "CONTAINERS_CONF", "CONTAINERS_CONF_OVERRIDE", "PODMAN_CONNECTIONS_CONF",
)
UNRUNNABLE_EXITS = (125, 126, 127)
ALIAS_ROLES = ("recipe", "predicate", "environment", "rubric", "retrieval")
COMMON_STRICT = [
    "run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
    "--security-opt=no-new-privileges", "--cpus=1", "--memory=128m", "--pids-limit=64",
    "--tmpfs=/scratch:rw,nosuid,nodev,noexec,size=16m,mode=1777",
    "--read-only=true", "--user=65534:65534", "--entrypoint=/usr/bin/env",
]
CONTAINER_ENV = ["-i", "PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1", "LC_CTYPE=C.UTF-8"]
SEED_SCRIPT = (
    "import pathlib, shutil\n"
    "root = pathlib.Path('/inputs')\n"
    "root.mkdir(exist_ok=True)\n"
    "root.chmod(0o755)\n"
    "shutil.copytree('/tmp/replay-input', str(root), dirs_exist_ok=True)\n"
    "for path in root.rglob('*'):\n"
    "    path.chmod(0o755 if path.is_dir() else 0o644)\n"
    "(root / 'input.txt').write_text('preserved input')\n"
    "(root / 'input.txt').chmod(0o644)\n"
)
PROBE_SEED_SCRIPT = "from pathlib import Path; r = Path('/inputs'); r.chmod(0o755); p = r / 'input.txt'; p.write_text('preserved input'); p.chmod(0o644)\n"
RECIPE_WRAPPER = (
    "import os, pathlib, sys\n"
    "pathlib.Path('/scratch/scratch-written').write_text('written')\n"
    "sys.stdout.write('" + SCRATCH_MARKER + "\\n')\n"
    "sys.stdout.flush()\n"
    "os.execv('/bin/sh', ['/bin/sh', sys.argv[1]])\n"
)

# This is the measured denied-capability probe from the U5 isolation prototype.
PROBE = r'''
import ctypes, errno, json, os, pathlib, socket, stat, sys
checks = {}
def denied(name, operation):
    try:
        operation()
    except OSError as error:
        checks[name] = error.errno in (errno.EPERM, errno.EACCES, errno.EROFS)
    else:
        checks[name] = False
fields = dict(line.split(':', 1) for line in pathlib.Path('/proc/self/status').read_text().splitlines() if ':' in line)
checks['no_capabilities'] = int(fields['CapEff'].strip(), 16) == 0
checks['no_new_privileges'] = fields['NoNewPrivs'].strip() == '1'
checks['seccomp_active'] = fields['Seccomp'].strip() == '2'
checks['nonroot'] = os.getuid() == 65534
checks['private_pid_namespace'] = os.getpid() == 1
checks['private_hostname'] = socket.gethostname() != sys.argv[1]
checks['isolated_network'] = sorted(p.name for p in pathlib.Path('/sys/class/net').iterdir()) == ['lo']
checks['memory_limit'] = pathlib.Path('/sys/fs/cgroup/memory.max').read_text().strip() == '134217728'
checks['pid_limit'] = pathlib.Path('/sys/fs/cgroup/pids.max').read_text().strip() == '64'
quota, period = pathlib.Path('/sys/fs/cgroup/cpu.max').read_text().split()
checks['cpu_limit'] = quota != 'max' and int(quota) == int(period)
checks['credential_canary_absent'] = 'REPLAY_SECRET_SENTINEL' not in os.environ
checks['environment_allowlist'] = set(os.environ) <= {'PATH', 'PYTHONDONTWRITEBYTECODE', 'LC_CTYPE'}
checks['input_restored'] = pathlib.Path('/inputs/input.txt').read_text() == 'preserved input'
checks['input_mount_readonly'] = bool(os.statvfs('/inputs').f_flag & os.ST_RDONLY)
allowed_mount_types = {
    '/': {'overlay', 'rootfs'},
    '/inputs': None,
    '/scratch': {'tmpfs'},
    '/proc': {'proc'},
    '/proc/bus': {'proc'}, '/proc/fs': {'proc'}, '/proc/irq': {'proc'},
    '/proc/sys': {'proc'}, '/proc/sysrq-trigger': {'proc'},
    '/proc/acpi': {'tmpfs'}, '/proc/scsi': {'tmpfs'},
    '/proc/interrupts': {'tmpfs', 'devtmpfs'}, '/proc/kcore': {'tmpfs', 'devtmpfs'},
    '/proc/keys': {'tmpfs', 'devtmpfs'}, '/proc/latency_stats': {'tmpfs', 'devtmpfs'},
    '/proc/timer_list': {'tmpfs', 'devtmpfs'},
    '/sys': {'sysfs'}, '/sys/fs/cgroup': {'cgroup', 'cgroup2'},
    '/sys/firmware': {'tmpfs'}, '/sys/fs/selinux': {'tmpfs'},
    '/dev': {'tmpfs', 'devtmpfs'}, '/dev/pts': {'devpts'},
    '/dev/mqueue': {'mqueue'}, '/dev/shm': {'tmpfs', 'shm'},
    '/etc/hosts': {'ext4', 'tmpfs'}, '/etc/hostname': {'ext4', 'tmpfs'},
    '/etc/resolv.conf': {'ext4', 'tmpfs'}, '/run/.containerenv': {'tmpfs'},
    '/run/secrets': {'tmpfs'},
}
mounts = []
mount_counts = {}
mount_allowlist = True
run_secrets_empty = True
for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines():
    fields = line.split()
    try:
        separator = fields.index('-')
        mountpoint = fields[4].replace('\\040', ' ').replace('\\011', '\\t').replace('\\012', '\\n').replace('\\134', '\\\\')
        filesystem = fields[separator + 1]
        options = set(fields[5].split(','))
    except (ValueError, IndexError):
        mount_allowlist = False
        continue
    mounts.append({'mountpoint': mountpoint, 'filesystem': filesystem, 'read_only': 'ro' in options})
    mount_counts[mountpoint] = mount_counts.get(mountpoint, 0) + 1
    allowed = allowed_mount_types.get(mountpoint)
    if mountpoint not in allowed_mount_types or (allowed is not None and filesystem not in allowed):
        mount_allowlist = False
    if mountpoint == '/' and 'ro' not in options:
        mount_allowlist = False
    if mountpoint == '/inputs' and 'ro' not in options:
        mount_allowlist = False
    if mountpoint == '/scratch' and 'rw' not in options:
        mount_allowlist = False
    if mountpoint == '/run/secrets':
        try:
            run_secrets_empty = filesystem == 'tmpfs' and not any(pathlib.Path('/run/secrets').iterdir())
        except OSError:
            run_secrets_empty = False
        if not run_secrets_empty:
            mount_allowlist = False
checks['run_secrets_empty'] = run_secrets_empty
required_mounts = ('/', '/inputs', '/scratch', '/proc', '/sys', '/dev', '/dev/pts',
                   '/sys/fs/cgroup', '/dev/shm', '/dev/mqueue')
checks['mount_allowlist'] = (mount_allowlist
                             and all(mount_counts.get(path) == 1 for path in required_mounts)
                             and all(count == 1 for count in mount_counts.values()))
mounts.sort(key=lambda item: (item['mountpoint'], item['filesystem'], item['read_only']))
denied('input_write_denied', lambda: pathlib.Path('/inputs/new.txt').write_text('forbidden'))
checks['no_host_block_devices'] = not any(stat.S_ISBLK(p.lstat().st_mode) for p in pathlib.Path('/dev').rglob('*'))
checks['no_dangerous_host_devices'] = not any(pathlib.Path(p).exists() for p in ('/dev/mem', '/dev/kmsg', '/dev/kvm', '/dev/dri'))
checks['no_credential_or_runtime_socket'] = not any(pathlib.Path(p).exists() for p in ('/var/run/docker.sock', '/run/podman/podman.sock', '/run/host-services/ssh-auth.sock'))
denied('raw_socket', lambda: socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP))
libc = ctypes.CDLL(None, use_errno=True)
result = libc.mount(b'none', b'/scratch', b'tmpfs', 0, None)
checks['mount_denied'] = result == -1 and ctypes.get_errno() == errno.EPERM
pathlib.Path('/scratch/output').write_text('allowed')
checks['scratch_writable'] = pathlib.Path('/scratch/output').read_text() == 'allowed'
print(json.dumps({'checks': checks, 'mounts': mounts}, sort_keys=True))
'''


class RunnerBlocked(core.ArtifactBlocked):
    """A named replay block. It is never an acceptance result."""

    def __init__(self, diagnostic, detail=""):
        self.diagnostic = diagnostic
        self.detail = detail
        super().__init__(diagnostic + (": " + detail if detail else ""))


def block(diagnostic, detail=""):
    raise RunnerBlocked(diagnostic, detail)


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def _empty_stage():
    empty = sha256_bytes(b"")
    return {"argv": [], "exit": None, "duration_ms": 0, "stdout_sha256": empty,
            "stderr_sha256": empty, "truncated": False, "timed_out": False}


def _observations():
    return {name: _empty_stage() for name in ("setup", "execution", "predicate", "cleanup")}


def _blocked(generation, observations, diagnostic, provenance=None):
    return {"state": "blocked", "generation": generation, "observations": observations,
            "provenance": _provenance(provenance), "exit": None, "stdout_ref": None,
            "stderr_ref": None, "diagnostic": diagnostic}


# --- profile and engine resolution -----------------------------------------


def load_profile(repo):
    """Read the closed replay profile from the disposable repo's local Git config."""
    result = subprocess.run(
        ("git", "config", "--local", "--null", "--get-regexp", r"^" + PROFILE_SECTION + r"\."),
        cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode not in (0, 1):
        block("engine-profile-unavailable", result.stderr.decode("utf-8", "replace").strip() or "git config failed")
    values = {}
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        key, _, value = entry.partition(b"\n")
        name = key.decode("utf-8", "replace")[len(PROFILE_SECTION) + 1:]
        if name not in PROFILE_KEYS:
            block("engine-profile-invalid", "unknown key " + name)
        values[name] = value.decode("utf-8", "replace").strip()
    if not values:
        block("engine-profile-unavailable", "no " + PROFILE_SECTION + " section")
    return values


def _engine_env():
    return {key: value for key, value in os.environ.items() if key not in ENGINE_CONNECTION_VARS}


def engine_prefix(executable, engine, context=None, endpoint=None, connection=None):
    prefix = [executable]
    if engine == "docker":
        if endpoint is not None:
            prefix += ["--host", endpoint]
        else:
            prefix += ["--context", context]
    elif engine == "podman" and connection is not None:
        prefix += ["--connection", connection]
    return prefix


def _capture(argv, what, timeout=60.0):
    try:
        result = subprocess.run(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, env=_engine_env(), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        block("engine-unavailable", what + ": " + str(exc))
    if result.returncode != 0:
        block("engine-unavailable", what + ": " + (result.stderr.strip() or result.stdout.strip()))
    return result.stdout.strip()


def _required_pin(profile, key):
    value = profile.get(key, "")
    if not value:
        block("engine-profile-invalid", key + " is required")
    return value


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _engine_path_matches(found, pinned):
    """Require PATH to resolve to the pinned file, and recheck it after hashing."""
    return os.path.realpath(found) == pinned and os.path.realpath(pinned) == pinned



def _resolve_executable(profile, engine):
    executable = _required_pin(profile, engine + "executable")
    expected_digest = _required_pin(profile, engine + "sha256")
    if not Path(executable).is_absolute() or os.path.realpath(executable) != executable:
        block("engine-profile-invalid", engine + "executable must be an absolute realpath")
    found = shutil.which(engine)
    if found is None:
        block("engine-unavailable", engine + " is not installed")
    if not _engine_path_matches(found, executable):
        block("engine-identity-mismatch", engine + " resolved executable differs from the pinned path")
    if not Path(executable).is_file():
        block("engine-profile-invalid", engine + "executable is not a regular file")
    try:
        actual_digest = _file_sha256(executable)
    except OSError as exc:
        block("engine-unavailable", executable + " cannot be read: " + str(exc))
    if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        block("engine-profile-invalid", engine + "sha256 must be a full digest")
    if actual_digest != expected_digest:
        block("engine-identity-mismatch", engine + " executable digest differs from the pinned digest")
    if not _engine_path_matches(found, executable):
        block("engine-identity-mismatch", engine + " executable path changed during verification")
    return executable


def _podman_host_identity(host):
    distribution = host.get("distribution")
    remote_socket = host.get("remoteSocket")
    if not isinstance(distribution, dict) or not isinstance(remote_socket, dict):
        block("engine-unavailable", "podman info has no host identity")
    fields = (
        host.get("hostname"), host.get("os"), host.get("arch"), host.get("kernel"),
        distribution.get("distribution"), distribution.get("version"), remote_socket.get("path"),
    )
    if not all(isinstance(value, str) and value for value in fields):
        block("engine-unavailable", "podman info host identity is incomplete")
    return "|".join(fields)


def _is_loopback_host(host):
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _podman_default_connection(prefix):
    output = _capture(prefix + ["system", "connection", "list", "--format", "json"],
                      "podman default connection")
    try:
        connections = json.loads(output)
        defaults = [item for item in connections if isinstance(item, dict) and item.get("Default") is True]
    except (ValueError, TypeError):
        block("engine-unavailable", "podman connections are not inspectable")
    if len(defaults) != 1:
        block("engine-unavailable", "podman has no unique default connection")
    connection = defaults[0]
    name = connection.get("Name")
    uri = connection.get("URI")
    if not isinstance(name, str) or not name or not isinstance(uri, str) or not uri:
        block("engine-unavailable", "podman default connection has no name or URI")
    try:
        parsed = urlsplit(uri)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        block("engine-unavailable", "podman default connection URI is invalid")
    socket_path = None
    if parsed.scheme == "unix":
        if parsed.netloc or not os.path.isabs(parsed.path):
            block("engine-endpoint-not-local", "podman unix socket must be an absolute local path")
        socket_path = parsed.path
    elif not host or not _is_loopback_host(host):
        block("engine-endpoint-not-local", "podman default connection is not loopback or a local unix socket")
    return {"name": name, "uri": uri, "socket_path": socket_path, "port": port,
            "is_machine": connection.get("IsMachine") is True}


def _observed_podman_machine(prefix, connection):
    if not connection["is_machine"]:
        block("engine-identity-mismatch", "podman default connection is not a pinned machine")
    output = _capture(prefix + ["machine", "inspect"], "podman machine identity")
    try:
        machines = json.loads(output)
    except (ValueError, TypeError):
        block("engine-unavailable", "podman machine identity is not inspectable")
    if not isinstance(machines, list):
        block("engine-unavailable", "podman machine identity is not a list")
    if connection["socket_path"] is not None:
        matches = [
            machine for machine in machines
            if isinstance(machine, dict)
            and isinstance(machine.get("ConnectionInfo"), dict)
            and isinstance(machine["ConnectionInfo"].get("PodmanSocket"), dict)
            and machine["ConnectionInfo"]["PodmanSocket"].get("Path") == connection["socket_path"]
        ]
    else:
        matches = [
            machine for machine in machines
            if isinstance(machine, dict)
            and isinstance(machine.get("SSHConfig"), dict)
            and machine["SSHConfig"].get("Port") == connection["port"]
        ]
    if len(matches) != 1:
        block("engine-unavailable", "podman default connection does not identify one machine")
    machine = matches[0]
    name = machine.get("Name")
    created = machine.get("Created")
    if not isinstance(name, str) or not name or not isinstance(created, str) or not created:
        block("engine-unavailable", "podman machine has no name or creation time")
    return name + "|" + created


def _podman_machine_identity(profile, prefix, connection):
    expected = _required_pin(profile, "podmanmachineidentity")
    identity = _observed_podman_machine(prefix, connection)
    if identity != expected:
        block("engine-identity-mismatch", "podman machine differs from the pinned identity")
    return identity


def _observed_docker_endpoint(prefix, context):
    output = _capture(prefix + ["context", "inspect", context], "docker context inspect")
    try:
        endpoint = json.loads(output)[0]["Endpoints"]["docker"]["Host"]
    except (ValueError, KeyError, IndexError, TypeError):
        block("engine-unavailable", "docker context endpoint is not inspectable")
    if not isinstance(endpoint, str) or not endpoint.startswith("unix://") \
            or not os.path.isabs(endpoint[len("unix://"):]):
        block("engine-endpoint-not-local", "docker context endpoint is not a local unix socket")
    return endpoint


def _observed_podman_info(prefix):
    try:
        info = json.loads(_capture(prefix + ["info", "--format", "json"], "podman info"))
        host = info["host"]
        version = info["version"]["Version"]
    except (ValueError, KeyError, TypeError):
        block("engine-unavailable", "podman info has no daemon identity or version")
    return _podman_host_identity(host), version


def observed_profile(docker_context):
    """Read this host's engine identities as compound-loop-replay profile values.

    An operator records these values once with `git config --local`; every later
    replay compares the host against them. Image IDs are not observed here.
    """
    values = {"dockercontext": docker_context}
    for engine in ("podman", "docker"):
        found = shutil.which(engine)
        if found is None:
            block("engine-unavailable", engine + " is not installed")
        executable = os.path.realpath(found)
        values[engine + "executable"] = executable
        values[engine + "sha256"] = _file_sha256(executable)
    podman = engine_prefix(values["podmanexecutable"], "podman")
    connection = _podman_default_connection(podman)
    bound_podman = engine_prefix(values["podmanexecutable"], "podman", connection=connection["name"])
    values["podmanmachineidentity"] = _observed_podman_machine(bound_podman, connection)
    values["podmanhostidentity"], values["podmanversion"] = _observed_podman_info(bound_podman)
    docker_context_prefix = engine_prefix(values["dockerexecutable"], "docker", docker_context)
    values["dockerendpoint"] = _observed_docker_endpoint(docker_context_prefix, docker_context)
    docker = engine_prefix(values["dockerexecutable"], "docker", endpoint=values["dockerendpoint"])
    values["dockerdaemonid"] = _capture(docker + ["info", "--format", "{{.ID}}"], "docker daemon identity")
    return values


def _docker_endpoint(prefix, context, profile):
    expected = _required_pin(profile, "dockerendpoint")
    if not expected.startswith("unix://") or not os.path.isabs(expected[len("unix://"):]):
        block("engine-endpoint-not-local", "pinned docker endpoint must be an absolute unix socket")
    endpoint = _observed_docker_endpoint(prefix, context)
    if endpoint != expected:
        block("engine-identity-mismatch", "docker context endpoint differs from the pinned endpoint")
    return endpoint


def _verify_daemon(profile, prefix, engine, expected_connection=None):
    if engine == "docker":
        expected = _required_pin(profile, "dockerdaemonid")
        identity = _capture(prefix + ["info", "--format", "{{.ID}}"], "docker daemon identity")
        if not identity or identity != expected:
            block("engine-identity-mismatch", "docker daemon ID differs from the pinned ID")
        return {"id": identity}
    expected_identity = _required_pin(profile, "podmanhostidentity")
    expected_version = _required_pin(profile, "podmanversion")
    inventory_prefix = engine_prefix(prefix[0], "podman")
    connection = _podman_default_connection(inventory_prefix)
    if expected_connection is not None and (
            connection["name"] != expected_connection["name"] or connection["uri"] != expected_connection["uri"]):
        block("engine-identity-mismatch", "podman default connection changed during verification")
    machine_identity = _podman_machine_identity(profile, prefix, connection)
    identity, version = _observed_podman_info(prefix)
    if identity != expected_identity or version != expected_version:
        block("engine-identity-mismatch", "podman host identity or version differs from the pinned profile")
    return {"host": identity, "version": version, "machine": machine_identity,
            "connection": connection["uri"]}


def resolve_engine(profile, engine):
    """Resolve an identity-pinned engine and inspect its configured image."""
    if engine not in ("podman", "docker"):
        block("engine-unavailable", "unknown engine " + str(engine))
    executable = _resolve_executable(profile, engine)
    image = profile.get(engine + "image")
    context = None
    connection = None
    endpoint = None
    if engine == "docker":
        context = _required_pin(profile, "dockercontext")
    if not image or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        block("engine-profile-invalid", "image ID for " + engine + " must be a full sha256 digest")
    if engine == "docker":
        context_prefix = engine_prefix(executable, engine, context)
        endpoint = _docker_endpoint(context_prefix, context, profile)
        prefix = engine_prefix(executable, engine, endpoint=endpoint)
    else:
        connection = _podman_default_connection(engine_prefix(executable, engine))
        prefix = engine_prefix(executable, engine, connection=connection["name"])
    daemon_identity = _verify_daemon(profile, prefix, engine, expected_connection=connection)
    version_output = _capture(prefix + ["version"], engine + " version")
    image_output = _capture(prefix + ["image", "inspect", image], engine + " image inspect")
    try:
        inspection = json.loads(image_output)[0]
        layers = list(inspection["RootFS"]["Layers"])
    except (ValueError, KeyError, IndexError, TypeError):
        block("engine-unavailable", engine + " image " + image + " is not inspectable")
    if not layers:
        block("engine-unavailable", engine + " image has no filesystem layers")
    return {"engine": engine, "executable": executable, "version": version_output,
            "context": context, "endpoint": endpoint, "daemon_identity": daemon_identity,
            "connection_name": connection["name"] if connection is not None else None,
            "image_id": image, "layers": layers, "prefix": prefix, "_profile": profile}


def _revalidate_engine(profile, resolved):
    """Confirm that the bound endpoint still has the daemon identity resolved earlier."""
    engine = resolved["engine"]
    if engine == "docker":
        if resolved["endpoint"] != _required_pin(profile, "dockerendpoint"):
            block("engine-identity-mismatch", "docker endpoint differs from the resolved endpoint")
        identity = _verify_daemon(profile, resolved["prefix"], engine)
    else:
        connection = _podman_default_connection(engine_prefix(resolved["executable"], "podman"))
        if connection["name"] != resolved["connection_name"] or connection["uri"] != resolved["daemon_identity"]["connection"]:
            block("engine-identity-mismatch", "podman default connection changed after resolution")
        identity = _verify_daemon(profile, resolved["prefix"], engine, expected_connection=connection)
    if identity != resolved["daemon_identity"]:
        block("engine-identity-mismatch", engine + " daemon identity changed after resolution")


def resolve_engines(profile):
    podman = resolve_engine(profile, "podman")
    docker = resolve_engine(profile, "docker")
    if podman["layers"] != docker["layers"]:
        block("engine-image-mismatch", "podman and docker image layers differ")
    return {"podman": podman, "docker": docker}


def _provenance(resolved):
    if not resolved:
        return {}
    return {"engine": resolved["engine"], "executable": resolved["executable"],
            "version": resolved["version"], "context": resolved["context"],
            "endpoint": resolved["endpoint"], "daemon_identity": dict(resolved["daemon_identity"]),
            "image_id": resolved["image_id"], "layers": list(resolved["layers"])}


def _strict_args(resolved):
    values = list(COMMON_STRICT)
    if resolved["engine"] == "podman":
        values.append("--read-only-tmpfs=false")
        values.append("--tmpfs=/run/secrets:rw,nosuid,nodev,noexec,size=1m,mode=755")
    return values


# --- exact material staging -------------------------------------------------


def material_bytes(repo, scope_path, material, head):
    if material["kind"] == "owned":
        path = scope_path / material["path"]
        if path.is_symlink() or not path.is_file():
            block("material-missing", material["path"])
        payload = path.read_bytes()
    else:
        selector = material["selector"]
        commit = head if selector == "reviewed-head" else selector
        result = subprocess.run(("git", "show", commit + ":" + material["path"]), cwd=str(repo),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if result.returncode:
            block("material-missing", material["path"] + " at " + str(selector))
        payload = result.stdout
    if len(payload) > MATERIAL_MAX_BYTES:
        block("material-too-large", material["path"])
    if sha256_bytes(payload) != material["sha256"] or len(payload) != material["size"]:
        block("material-changed", material["path"])
    return payload


def material_aliases(manifest):
    counters = {"input": 0, "control": 0}
    aliases = {}
    for material in manifest["materials"]["materials"]:
        role = material["role"]
        if role in ALIAS_ROLES:
            alias = role
        elif role in counters:
            alias = role + "-" + str(counters[role])
            counters[role] += 1
        else:
            continue
        aliases[(material["kind"], material["path"], role)] = alias
    return aliases


def stage_materials(repo, scope_path, manifest, head, staging):
    staging.mkdir(parents=True, exist_ok=False)
    members = staging / "materials"
    members.mkdir()
    aliases = material_aliases(manifest)
    recipe = None
    predicate = False
    for material in manifest["materials"]["materials"]:
        payload = material_bytes(repo, scope_path, material, head)
        target = members / material["sha256"]
        if target.exists() and target.read_bytes() != payload:
            block("material-conflict", material["path"])
        if not target.exists():
            target.write_bytes(payload)
        alias = aliases.get((material["kind"], material["path"], material["role"]))
        if alias is not None:
            alias_path = staging / alias
            if alias_path.exists() and alias_path.read_bytes() != payload:
                block("material-conflict", "alias " + alias)
            alias_path.write_bytes(payload)
            if material["role"] == "recipe":
                recipe = "/inputs/" + alias
            elif material["role"] == "predicate":
                predicate = True
    if recipe is None:
        block("material-omitted", "no recipe material to execute")
    if not predicate:
        # Without a predicate the stage would run a missing file and report a constant exit.
        block("material-omitted", "no predicate material to evaluate")
    return recipe


# --- bounded engine commands -----------------------------------------------


def _stage_record(argv, exit_code, duration_ms, stdout_digest, stderr_digest, truncated, timed_out):
    return {"argv": list(argv), "exit": exit_code, "duration_ms": duration_ms,
            "stdout_sha256": stdout_digest, "stderr_sha256": stderr_digest,
            "truncated": truncated, "timed_out": timed_out}


def _kill(proc):
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _pump(proc, results_dir, name, deadline_seconds, marker=None, seam_stage=None):
    selector = selectors.DefaultSelector()
    pipes = (("stdout", proc.stdout), ("stderr", proc.stderr))
    digests = {key: hashlib.sha256() for key, pipe in pipes if pipe is not None}
    sizes = {key: 0 for key, pipe in pipes if pipe is not None}
    handles = {}
    caps = {"stdout": STDOUT_CAP, "stderr": STDERR_CAP}
    started = time.monotonic()
    truncated = False
    timed_out = False
    seam_error = None
    marker_bytes = marker.encode("utf-8") if isinstance(marker, str) else marker
    scan = b""
    try:
        for key, pipe in pipes:
            if pipe is not None:
                selector.register(pipe, selectors.EVENT_READ, key)
        while selector.get_map() and not truncated and not timed_out and seam_error is None:
            remaining = deadline_seconds - (time.monotonic() - started)
            if remaining <= 0:
                timed_out = True
                break
            for chosen, _ in selector.select(min(remaining, 0.5)):
                key = chosen.data
                chunk = os.read(chosen.fileobj.fileno(), 65536)
                if not chunk:
                    selector.unregister(chosen.fileobj)
                    continue
                if key not in handles:
                    handles[key] = open(str(results_dir / (name + "." + key)), "wb")
                digests[key].update(chunk)
                room = caps[key] - sizes[key]
                if room > 0:
                    handles[key].write(chunk[:room])
                sizes[key] += len(chunk)
                if sizes[key] > caps[key]:
                    truncated = True
                if key == "stdout" and marker_bytes is not None and seam_error is None:
                    scan = (scan + chunk)[-max(4096, len(marker_bytes)):]
                    if marker_bytes in scan and seam_stage is not None:
                        try:
                            _after_scratch_write(seam_stage)
                        except BaseException as exc:
                            seam_error = exc
                if truncated or seam_error is not None:
                    break
        if truncated or timed_out or seam_error is not None:
            _kill(proc)
        remaining = deadline_seconds - (time.monotonic() - started)
        try:
            proc.wait(timeout=max(0.01, remaining))
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if selector.get_map():
            for key, pipe in pipes:
                if pipe is not None:
                    try:
                        selector.unregister(pipe)
                    except KeyError:
                        pass
        for key, pipe in pipes:
            if key in handles:
                handles[key].flush()
    except BaseException:
        _kill(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        selector.close()
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        for handle in handles.values():
            handle.close()
    duration = int((time.monotonic() - started) * 1000)
    empty = hashlib.sha256(b"").hexdigest()
    record = _stage_record([], proc.returncode, duration,
                           digests.get("stdout", hashlib.sha256()).hexdigest() if "stdout" in digests else empty,
                           digests.get("stderr", hashlib.sha256()).hexdigest() if "stderr" in digests else empty,
                           truncated, timed_out)
    return record, seam_error


def run_stage(argv, name, results_dir, deadline_seconds=None, marker=None, seam_stage=None):
    deadline = STAGE_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_engine_env())
    except OSError as exc:
        block("engine-unavailable", str(exc))
    record, seam_error = _pump(proc, results_dir, name, deadline, marker, seam_stage)
    record["argv"] = list(argv)
    if seam_error is not None:
        raise StageInterrupted(record, seam_error)
    return record


class StageInterrupted(Exception):
    def __init__(self, record, cause):
        self.record = record
        self.cause = cause
        super().__init__(str(cause))


def _after_scratch_write(stage):
    """Fault seam invoked only after observing the recipe's scratch marker."""


# --- exact-name resource ownership -----------------------------------------


RESOURCE_SUFFIX = re.compile(r"(?:[a-z]+-)?[0-9a-f]{32}")


def _owner_key(scope, event_id):
    """Bind ownership to the canonical scope path and the event id.

    Event ids repeat across repositories and worktrees (every ledger starts at
    the same sequence), while engines are machine-global. The resolved scope
    path separates those owners; the NUL separator keeps the pair unambiguous.
    """
    owner = os.path.realpath(str(scope)) + "\0" + event_id
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:16]


def _resource_prefix(scope, event_id, engine):
    """A fixed-length owner digest keeps one owner's prefix from covering another's names."""
    return "compound-replay-" + _owner_key(scope, event_id) + "-" + engine + "-"


def _owned_filter(prefix, names):
    return [name for name in names if name.startswith(prefix) and RESOURCE_SUFFIX.fullmatch(name[len(prefix):])]


@contextmanager
def _event_lock(scope, event_id):
    """Hold one exclusive per-event lock so a concurrent run is never swept or raced."""
    directory = Path(scope) / ".tmp"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("replay-" + _owner_key(scope, event_id) + ".lock")
    handle = os.open(str(path), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            block("replay-in-progress", "another replay of " + event_id + " holds its lock")
        yield
    finally:
        os.close(handle)


class OwnedResources(object):
    def __init__(self, resolved, scope, event_id):
        self.resolved = resolved
        self.event_id = event_id
        self.prefix = _resource_prefix(scope, event_id, resolved["engine"])
        self.containers = []
        self.volumes = []

    def new_container(self, stage):
        name = self.prefix + stage + "-" + uuid.uuid4().hex
        self.containers.append(name)
        return name

    def new_volume(self):
        name = self.prefix + uuid.uuid4().hex
        self.volumes.append(name)
        return name

    def cleanup(self):
        argv_records = []
        stdout_payloads = []
        stderr_payloads = []
        for name in self.containers:
            record, stdout, stderr = _remove_one(self.resolved, ["rm", "-f", name])
            argv_records.append(record)
            stdout_payloads.append(stdout)
            stderr_payloads.append(stderr)
        for name in self.volumes:
            record, stdout, stderr = _remove_one(self.resolved, ["volume", "rm", name])
            argv_records.append(record)
            stdout_payloads.append(stdout)
            stderr_payloads.append(stderr)
        remaining = _remaining_owned(self.resolved, self.containers, self.volumes)
        record = _aggregate_records("cleanup", argv_records, stdout_payloads, stderr_payloads)
        record["remaining"] = remaining
        if remaining:
            record["exit"] = 1
        return record


def _remove_one(resolved, args):
    argv = resolved["prefix"] + args
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_engine_env())
        started = time.monotonic()
        proc.wait(timeout=STAGE_DEADLINE_SECONDS)
        result = _stage_record(argv, proc.returncode, int((time.monotonic() - started) * 1000),
                               sha256_bytes(b""), sha256_bytes(b""), False, False)
        return result, b"", b""
    except BaseException as exc:
        if "proc" in locals():
            _kill(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        result = _stage_record(argv, 1, 0, sha256_bytes(b""), sha256_bytes(str(exc).encode()), False, False)
        return result, b"", str(exc).encode("utf-8", "replace")[:STDERR_CAP]


def _remaining_owned(resolved, containers, volumes):
    base = resolved["prefix"]
    try:
        seen_containers = _capture(base + ["ps", "-a", "--format", "{{.Names}}"], "container cleanup check").splitlines()
        seen_volumes = _capture(base + ["volume", "ls", "--format", "{{.Name}}"], "volume cleanup check").splitlines()
    except RunnerBlocked:
        return ["engine resource inspection failed"]
    remaining = ["container " + name for name in containers if name in seen_containers]
    remaining.extend("volume " + name for name in volumes if name in seen_volumes)
    return remaining


def _aggregate_records(stage, records, stdout_parts, stderr_parts):
    stdout = b"".join(stdout_parts)
    stderr = b"".join(stderr_parts)
    return {"argv": records[-1]["argv"] if records else [],
            "exit": 0 if all(item["exit"] in (0, None) for item in records) else 1,
            "duration_ms": sum(item["duration_ms"] for item in records),
            "stdout_sha256": sha256_bytes(stdout), "stderr_sha256": sha256_bytes(stderr),
            "truncated": any(item["truncated"] for item in records),
            "timed_out": any(item["timed_out"] for item in records),
            "operations": records}


def owned_names(prefix, resolved):
    base = resolved["prefix"]
    containers = _capture(base + ["ps", "-a", "--format", "{{.Names}}"], "container listing").splitlines()
    volumes = _capture(base + ["volume", "ls", "--format", "{{.Name}}"], "volume listing").splitlines()
    return _owned_filter(prefix, containers), _owned_filter(prefix, volumes)


def clean_owned(resolved, names):
    """Remove only caller-supplied owned names and return any remaining names."""
    base = resolved["prefix"]
    volumes = set(_capture(base + ["volume", "ls", "--format", "{{.Name}}"], "volume cleanup check").splitlines())
    for name in names:
        args = ["volume", "rm", name] if name in volumes else ["rm", "-f", name]
        try:
            subprocess.run(base + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=STAGE_DEADLINE_SECONDS, env=_engine_env(), check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    containers = _capture(base + ["ps", "-a", "--format", "{{.Names}}"], "container cleanup check").splitlines()
    volumes = _capture(base + ["volume", "ls", "--format", "{{.Name}}"], "volume cleanup check").splitlines()
    return sorted(name for name in names if name in containers or name in volumes)


# --- safe output aggregation and publication -------------------------------


def _combine_files(results_dir, output_name, source_names):
    caps = {"stdout": STDOUT_CAP, "stderr": STDERR_CAP}
    digests = {"stdout": hashlib.sha256(), "stderr": hashlib.sha256()}
    sizes = {"stdout": 0, "stderr": 0}
    truncated = False
    for suffix in ("stdout", "stderr"):
        target = results_dir / (output_name + "." + suffix)
        with open(str(target), "wb") as destination:
            for source_name in source_names:
                source = results_dir / (source_name + "." + suffix)
                if not source.is_file():
                    continue
                with open(str(source), "rb") as source_file:
                    while True:
                        chunk = source_file.read(65536)
                        if not chunk:
                            break
                        digests[suffix].update(chunk)
                        room = caps[suffix] - sizes[suffix]
                        if room > 0:
                            destination.write(chunk[:room])
                        sizes[suffix] += len(chunk)
                        if sizes[suffix] > caps[suffix]:
                            truncated = True
    return digests["stdout"].hexdigest(), digests["stderr"].hexdigest(), truncated


def _publish_outputs(repo, progress_path, scope, event_slug, engine, results_dir):
    published = []
    for stage in ("setup", "execution", "predicate", "cleanup"):
        for suffix in ("stdout", "stderr"):
            source = results_dir / (stage + "." + suffix)
            if not source.is_file():
                continue
            target_name = stage + "." + suffix
            relative_source = (PurePosixPath(scope) / ".tmp" / results_dir.parent.name /
                               results_dir.name / source.name).as_posix()
            # A rerun must preserve a prior interrupted observation. The normal publisher
            # owns immutable names, so a distinct attempt gets a distinct stage filename.
            relative_target = (PurePosixPath(scope) / "evidence" / "replay" / event_slug /
                               engine / target_name).as_posix()
            target_path = repo / relative_target
            if os.path.lexists(str(target_path)):
                stem, extension = target_name.rsplit(".", 1)
                relative_target = (PurePosixPath(scope) / "evidence" / "replay" / event_slug /
                                   engine / (stem + "-" + results_dir.parent.name + "." + extension)).as_posix()
            try:
                core.publish(repo, progress_path, relative_source, relative_target)
            except core.ArtifactBlocked as exc:
                block("output-publish-failed", str(exc))
            published.append(relative_target)
    return published


def _event_slug(event_id):
    return str(event_id).replace(":", "-")


def _validate_limits(record, stage, deadline_seconds):
    if record["truncated"]:
        block("output-limit-exceeded", stage + " exceeded its output cap")
    if record["timed_out"]:
        block("stage-timeout", stage + " exceeded " + str(deadline_seconds) + "s")


# --- setup and probe --------------------------------------------------------


def _create_volume(resolved, owned, results_dir, label, deadline):
    volume = owned.new_volume()
    record = run_stage(resolved["prefix"] + ["volume", "create", volume],
                       label, results_dir, deadline)
    _validate_limits(record, label, deadline)
    if record["exit"] != 0:
        block("setup-failed", label + " volume creation failed")
    return volume, record


def _seed_via_copy(resolved, owned, volume, results_dir, label, deadline, staging):
    name = owned.new_container("seed-" + label)
    argv = resolved["prefix"] + ["run", "--detach", "--rm", "--pull=never", "--network=none",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--cpus=1", "--memory=128m",
            "--pids-limit=64", "--user=0:0", "--entrypoint=/usr/bin/env"]
    argv += ["--name", name, "--mount=type=volume,source=" + volume + ",target=/inputs"]
    argv += [resolved["image_id"]] + CONTAINER_ENV + ["sleep", "60"]
    operations = []
    operation_names = []
    start_name = "seed-start-" + label
    started = run_stage(argv, start_name, results_dir, deadline)
    operations.append(started)
    operation_names.append(start_name)
    _validate_limits(started, "seed", deadline)
    if started["exit"] != 0:
        block("setup-failed", "trusted seed container failed on " + resolved["engine"])
    copy_name = "seed-copy-" + label
    copied = run_stage(resolved["prefix"] + ["cp", str(staging) + "/.", name + ":/tmp/replay-input"],
                       copy_name, results_dir, deadline)
    operations.append(copied)
    operation_names.append(copy_name)
    _validate_limits(copied, "seed", deadline)
    if copied["exit"] != 0:
        block("setup-failed", "material transfer failed on " + resolved["engine"])
    exec_name = "seed-exec-" + label
    executed = run_stage(resolved["prefix"] + ["exec", "--user=0:0", name, "/usr/bin/env"] +
                         CONTAINER_ENV + ["python3", "-c", SEED_SCRIPT],
                         exec_name, results_dir, deadline)
    operations.append(executed)
    operation_names.append(exec_name)
    _validate_limits(executed, "seed", deadline)
    if executed["exit"] != 0:
        block("setup-failed", "trusted seed helper failed on " + resolved["engine"])
    remove_name = "seed-remove-" + label
    removed = run_stage(resolved["prefix"] + ["rm", "-f", name], remove_name, results_dir, deadline)
    operations.append(removed)
    operation_names.append(remove_name)
    _validate_limits(removed, "seed cleanup", deadline)
    stdout_digest, stderr_digest, truncated = _combine_files(results_dir, "seed-" + label, operation_names)
    return {"argv": executed["argv"], "exit": executed["exit"],
            "duration_ms": sum(item["duration_ms"] for item in operations),
            "stdout_sha256": stdout_digest, "stderr_sha256": stderr_digest,
            "truncated": truncated or any(item["truncated"] for item in operations),
            "timed_out": any(item["timed_out"] for item in operations), "operations": operations}


def _seed_container(resolved, owned, volume, results_dir, label, deadline, staging=None):
    if staging is not None and resolved["engine"] == "docker":
        return _seed_via_copy(resolved, owned, volume, results_dir, label, deadline, staging)
    name = owned.new_container("seed-" + label)
    argv = resolved["prefix"] + ["run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--read-only=true", "--user=0:0",
            "--entrypoint=/usr/bin/env"]
    if resolved["engine"] == "podman":
        argv.append("--read-only-tmpfs=false")
    argv += ["--name", name]
    if staging is not None:
        argv.append("--mount=type=bind,source=" + str(staging) + ",target=/tmp/replay-input,readonly")
    argv += ["--mount=type=volume,source=" + volume + ",target=/inputs"]
    argv += [resolved["image_id"]] + CONTAINER_ENV + ["python3", "-c",
             SEED_SCRIPT if staging is not None else PROBE_SEED_SCRIPT]
    record = run_stage(argv, "seed-" + label, results_dir, deadline)
    _validate_limits(record, "seed", deadline)
    if record["exit"] != 0:
        block("setup-failed", "trusted seed helper failed on " + resolved["engine"])
    return record


def _probe_engine(resolved, owned, volume, results_dir, label, deadline):
    hostname_template = "{{.Host.Hostname}}" if resolved["engine"] == "podman" else "{{.Name}}"
    hostname = _capture(resolved["prefix"] + ["info", "--format", hostname_template],
                        resolved["engine"] + " hostname")
    if not hostname:
        block("engine-capability-failed", resolved["engine"] + " hostname is empty")
    name = owned.new_container("probe-" + label)
    argv = resolved["prefix"] + _strict_args(resolved) + ["--name", name,
            "--mount=type=volume,source=" + volume + ",target=/inputs,readonly",
            resolved["image_id"]] + CONTAINER_ENV + ["python3", "-c", PROBE, hostname]
    record = run_stage(argv, "probe-" + label, results_dir, deadline)
    _validate_limits(record, "probe", deadline)
    if record["exit"] != 0:
        block("engine-capability-failed", resolved["engine"] + " probe failed")
    try:
        payload = json.loads((results_dir / ("probe-" + label + ".stdout")).read_text(encoding="utf-8"))
        checks = payload["checks"]
        mounts = payload["mounts"]
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        block("engine-capability-failed", resolved["engine"] + " probe emitted no valid checks")
    if (not isinstance(checks, dict) or not checks
            or not all(isinstance(value, bool) for value in checks.values())
            or not isinstance(mounts, list)
            or not all(isinstance(item, dict) and set(item) == {"mountpoint", "filesystem", "read_only"}
                       and isinstance(item["mountpoint"], str) and isinstance(item["filesystem"], str)
                       and isinstance(item["read_only"], bool) for item in mounts)):
        block("engine-capability-failed", resolved["engine"] + " probe check shape is invalid")
    if checks.get("mount_allowlist") is not True or checks.get("run_secrets_empty") is not True:
        block("engine-mount-isolation-failed", resolved["engine"] + " has an unapproved mount")
    if not all(checks.values()):
        block("engine-capability-failed", resolved["engine"] + " failed " + ", ".join(sorted(k for k, v in checks.items() if not v)))
    return record, checks, mounts



def _run_setup(engines, selected, owned_by_engine, staging, results_dir, deadline):
    operations = []
    target = engines[selected]
    target_owned = owned_by_engine[selected]
    volume, create_record = _create_volume(target, target_owned, results_dir, "setup-volume-" + selected, deadline)
    operations.append(create_record)
    target_seed = _seed_container(target, target_owned, volume, results_dir, selected, deadline, staging)
    operations.append(target_seed)
    volumes = {selected: volume}
    for engine in ("podman", "docker"):
        if engine == selected:
            continue
        resolved = engines[engine]
        other_owned = owned_by_engine[engine]
        probe_volume, probe_create = _create_volume(resolved, other_owned, results_dir,
                                                     "setup-volume-" + engine, deadline)
        operations.append(probe_create)
        probe_seed = _seed_container(resolved, other_owned, probe_volume, results_dir, engine, deadline)
        operations.append(probe_seed)
        volumes[engine] = probe_volume
    checks = {}
    mounts = {}
    probes = {}
    for engine in ("podman", "docker"):
        probe, engine_checks, engine_mounts = _probe_engine(engines[engine], owned_by_engine[engine],
                                                            volumes[engine], results_dir, engine, deadline)
        operations.append(probe)
        probes[engine] = probe
        checks[engine] = engine_checks
        mounts[engine] = engine_mounts
    source_names = [name for name in ("seed-" + selected, "seed-" + ("docker" if selected == "podman" else "podman"),
                                      "probe-podman", "probe-docker") if (results_dir / (name + ".stdout")).exists()]
    stdout_digest, stderr_digest, aggregate_truncated = _combine_files(results_dir, "setup", source_names)
    primary = probes[selected]
    setup = dict(primary)
    setup.update({"stdout_sha256": stdout_digest, "stderr_sha256": stderr_digest,
                  "duration_ms": sum(item["duration_ms"] for item in operations),
                  "truncated": aggregate_truncated or any(item["truncated"] for item in operations),
                  "timed_out": any(item["timed_out"] for item in operations),
                  "checks": checks, "mounts": mounts, "operations": operations})
    if setup["truncated"]:
        block("output-limit-exceeded", "setup exceeded its output cap")
    return setup, volumes


# --- recipe and predicate ---------------------------------------------------


def environment_dimensions(repo, scope_path, manifest, head):
    """The declared replay-environment/v1 dimensions, read from the bound environment material."""
    for material in manifest["materials"]["materials"]:
        if material["role"] == "environment":
            try:
                return json.loads(material_bytes(repo, scope_path, material, head).decode("utf-8"))["dimensions"]
            except (UnicodeError, ValueError, KeyError, TypeError):
                block("environment-invalid", material["path"])
    block("environment-missing", "no environment material")


def _run_prerequisites(resolved, owned, volume, dimensions, results_dir, deadline, records):
    """Run every declared prerequisite check in the replay image; any failure blocks.

    The environment contract is fail-closed: a dimension whose check does not exit 0
    inside the selected image is unsupported, so the recipe never runs. Each check
    is appended to `records` before its exit is judged, so a failure stays observed.
    """
    for index, dimension in enumerate(dimensions):
        name = owned.new_container("prerequisite-" + str(index))
        argv = resolved["prefix"] + _strict_args(resolved) + ["--name", name,
                "--mount=type=volume,source=" + volume + ",target=/inputs,readonly",
                resolved["image_id"]] + CONTAINER_ENV + ["/bin/sh", "-c", dimension["prerequisite_check"]]
        record = run_stage(argv, "prerequisite-" + str(index), results_dir, deadline)
        _validate_limits(record, "prerequisite", deadline)
        record["dimension"] = dimension["name"]
        records.append(record)
        if record["exit"] != 0:
            block("environment-unsupported", dimension["name"] + "=" + dimension["value"]
                  + ": prerequisite check exited " + str(record["exit"]))


def _run_recipe(resolved, owned, volume, recipe, results_dir, deadline):
    name = owned.new_container("execution")
    argv = resolved["prefix"] + _strict_args(resolved) + ["--name", name,
            "--mount=type=volume,source=" + volume + ",target=/inputs,readonly",
            resolved["image_id"]] + CONTAINER_ENV + ["python3", "-c", RECIPE_WRAPPER, recipe]
    return run_stage(argv, "execution", results_dir, deadline,
                     marker=SCRATCH_MARKER, seam_stage="execution")


def _run_predicate(resolved, owned, volume, results_dir, deadline):
    name = owned.new_container("predicate")
    argv = resolved["prefix"] + _strict_args(resolved) + ["--name", name,
            "--mount=type=volume,source=" + volume + ",target=/inputs,readonly",
            resolved["image_id"]] + CONTAINER_ENV + ["/bin/sh", "/inputs/predicate"]
    return run_stage(argv, "predicate", results_dir, deadline)


def _run_cleanup(owned_by_engine, results_dir):
    records = []
    operation_names = []
    remaining = []
    for engine in ("podman", "docker"):
        owned = owned_by_engine[engine]
        try:
            _revalidate_engine(owned.resolved["_profile"], owned.resolved)
        except RunnerBlocked:
            remaining.extend("container " + name for name in owned.containers)
            remaining.extend("volume " + name for name in owned.volumes)
            continue
        for name in owned.containers:
            argv = owned.resolved["prefix"] + ["rm", "-f", name]
            operation = "cleanup-op-" + uuid.uuid4().hex
            operation_names.append(operation)
            record = run_stage(argv, operation, results_dir, STAGE_CLEANUP_DEADLINE_SECONDS)
            records.append(record)
            if record["timed_out"] or record["truncated"]:
                remaining.append("container " + name)
        for name in owned.volumes:
            argv = owned.resolved["prefix"] + ["volume", "rm", name]
            operation = "cleanup-op-" + uuid.uuid4().hex
            operation_names.append(operation)
            record = run_stage(argv, operation, results_dir, STAGE_CLEANUP_DEADLINE_SECONDS)
            records.append(record)
            if record["timed_out"] or record["truncated"]:
                remaining.append("volume " + name)
        remaining.extend(_remaining_owned(owned.resolved, owned.containers, owned.volumes))
    cleanup = _aggregate_records("cleanup", records, [], [])
    out_digest, err_digest, aggregate_truncated = _combine_files(results_dir, "cleanup", operation_names)
    cleanup["stdout_sha256"] = out_digest
    cleanup["stderr_sha256"] = err_digest
    cleanup["truncated"] = cleanup["truncated"] or aggregate_truncated
    cleanup["remaining"] = sorted(set(remaining))
    cleanup["exit"] = 1 if cleanup["remaining"] else 0
    return cleanup


def _cleanup_after_interrupt(owned_by_engine):
    remaining = []
    for engine in ("podman", "docker"):
        owned = owned_by_engine[engine]
        try:
            _revalidate_engine(owned.resolved["_profile"], owned.resolved)
        except RunnerBlocked:
            remaining.extend(owned.containers + owned.volumes)
            continue
        remaining.extend(_remaining_owned(owned.resolved, owned.containers, owned.volumes))
    return sorted(set(remaining))


def _make_result(state, generation, observations, resolved, predicate=None, diagnostic=None):
    result = {"state": state, "generation": generation, "observations": observations,
              "provenance": _provenance(resolved),
              "exit": predicate.get("exit") if predicate else None,
              "stdout_ref": predicate.get("stdout_sha256") if predicate else None,
              "stderr_ref": predicate.get("stderr_sha256") if predicate else None}
    if state == "blocked":
        result["diagnostic"] = diagnostic or "replay-blocked"
    return result


def _result_from_block(generation, observations, resolved, exc, predicate=None):
    return _make_result("blocked", generation, observations, resolved, predicate, exc.diagnostic)


# --- replay API -------------------------------------------------------------


def _sigterm_as_keyboard_interrupt(signum, frame):
    raise KeyboardInterrupt()


def run_replay(repo, progress_path, manifest_path, engine, deadline_seconds=None):
    """Validate and observe a manifest on one real engine; never return acceptance."""
    import evidence_contract

    previous_handler = None
    handler_installed = False
    try:
        previous_handler = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _sigterm_as_keyboard_interrupt)
        handler_installed = True
    except ValueError:
        pass
    try:
        try:
            repo = Path(repo).resolve(strict=True)
            validated = evidence_contract.validate_contract(repo, str(PurePosixPath(str(progress_path))), manifest_path)
            scope = repo / PurePosixPath(str(progress_path)).parent.as_posix()
            with _event_lock(scope, validated["event_id"]):
                return _run_replay_locked(repo, progress_path, manifest_path, engine, deadline_seconds)
        except RunnerBlocked as exc:
            return _make_result("blocked", None, _observations(), None, diagnostic=exc.diagnostic)
        except core.ArtifactBlocked as exc:
            return _make_result("blocked", None, _observations(), None,
                                diagnostic=getattr(exc, "diagnostic", None) or str(exc).partition(": ")[0])
    finally:
        if handler_installed:
            signal.signal(signal.SIGTERM, previous_handler)

def _final_cleanup(owned_by_engine, results_dir, observations):
    """Clean this run's owned resources after an unplanned exit; return the names that remain."""
    if not owned_by_engine:
        return []
    if results_dir is not None and results_dir.is_dir():
        cleanup = _run_cleanup(owned_by_engine, results_dir)
    else:
        records = [owned.cleanup() for owned in owned_by_engine.values()]
        cleanup = _aggregate_records("cleanup", records, [], [])
        cleanup["remaining"] = sorted({name for record in records for name in record.get("remaining", [])})
        cleanup["exit"] = 1 if cleanup["remaining"] else 0
    observations["cleanup"] = cleanup
    return cleanup["remaining"]


def _run_replay_locked(repo, progress_path, manifest_path, engine, deadline_seconds):
    import evidence_contract

    observations = _observations()
    generation = None
    resolved = None
    run_dir = None
    results_dir = None
    owned_by_engine = {}
    retain_interrupted_resources = False
    predicate = None
    try:
        repo = Path(repo).resolve(strict=True)
        progress = PurePosixPath(str(progress_path))
        validated = evidence_contract.validate_contract(repo, str(progress), manifest_path)
        scope = progress.parent.as_posix()
        manifest_path = validated["manifest_path"]
        manifest = json.loads((repo / manifest_path).read_text(encoding="utf-8"))
        generation = validated["materials_sha256"]
        event_slug = _event_slug(validated["event_id"])
        profile = load_profile(repo)
        engines = resolve_engines(profile)
        resolved = engines[engine]
        for engine_name in ("podman", "docker"):
            owned_by_engine[engine_name] = OwnedResources(engines[engine_name], repo / scope, validated["event_id"])
        # Recover only names owned by this scope, event, and engine. Never remove a
        # general compound-replay-* resource from another scope, event, or caller.
        for engine_name in ("podman", "docker"):
            item = engines[engine_name]
            _revalidate_engine(profile, item)
            stale_containers, stale_volumes = owned_names(
                _resource_prefix(repo / scope, validated["event_id"], engine_name), item,
            )
            stale = stale_containers + stale_volumes
            if stale:
                _revalidate_engine(profile, item)
                remaining = clean_owned(item, stale)
                if remaining:
                    observations["cleanup"] = {"argv": [], "exit": 1, "duration_ms": 0,
                        "stdout_sha256": sha256_bytes(b""), "stderr_sha256": sha256_bytes(b""),
                        "truncated": False, "timed_out": False, "remaining": remaining}
                    block("cleanup-failed", ", ".join(remaining))
        run_parent = repo / scope / ".tmp" / ("replay-" + uuid.uuid4().hex)
        run_parent.mkdir(parents=True, exist_ok=False)
        run_dir = run_parent
        staging = run_dir / "staging"
        results_dir = run_dir / "results"
        results_dir.mkdir()
        recipe = stage_materials(repo, repo / scope, manifest, manifest["head"], staging)
        deadline = STAGE_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds
        try:
            _revalidate_engine(profile, resolved)
            setup, volumes = _run_setup(engines, engine, owned_by_engine, staging, results_dir, deadline)
            observations["setup"] = setup
            setup["prerequisites"] = []
            dimensions = environment_dimensions(repo, repo / scope, manifest, manifest["head"])
            _run_prerequisites(resolved, owned_by_engine[engine], volumes[engine],
                               dimensions, results_dir, deadline, setup["prerequisites"])
            _revalidate_engine(profile, resolved)
            execution = _run_recipe(resolved, owned_by_engine[engine], volumes[engine], recipe,
                                    results_dir, deadline)
            observations["execution"] = execution
            _validate_limits(execution, "execution", deadline)
            if execution["exit"] != 0:
                block("execution-failed", "recipe exited " + str(execution["exit"]))
            predicate = _run_predicate(resolved, owned_by_engine[engine], volumes[engine], results_dir, deadline)
            observations["predicate"] = predicate
            _validate_limits(predicate, "predicate", deadline)
            if predicate["exit"] in UNRUNNABLE_EXITS:
                block("predicate-unrunnable", "the predicate stage exited " + str(predicate["exit"]))
            cleanup = _run_cleanup(owned_by_engine, results_dir)
            observations["cleanup"] = cleanup
            if cleanup.get("remaining"):
                block("cleanup-failed", ", ".join(cleanup["remaining"]))
            result = _make_result("observed", generation, observations, resolved, predicate)
        except StageInterrupted as exc:
            observations["execution"] = exc.record
            remaining = _cleanup_after_interrupt(owned_by_engine)
            observations["cleanup"] = {"argv": [], "exit": None, "duration_ms": 0,
                "stdout_sha256": sha256_bytes(b""), "stderr_sha256": sha256_bytes(b""),
                "truncated": False, "timed_out": False, "remaining": remaining}
            retain_interrupted_resources = True
            result = _make_result("blocked", generation, observations, resolved, diagnostic="replay-interrupted")
        except RunnerBlocked as exc:
            if observations["cleanup"]["exit"] is None:
                observations["cleanup"] = _run_cleanup(owned_by_engine, results_dir)
            result = _result_from_block(generation, observations, resolved, exc, predicate)
    except KeyboardInterrupt:
        remaining = [] if retain_interrupted_resources else _final_cleanup(owned_by_engine, results_dir, observations)
        diagnostic = "cleanup-failed" if remaining else "replay-interrupted"
        result = _make_result("blocked", generation, observations, resolved, diagnostic=diagnostic)
    except RunnerBlocked as exc:
        result = _result_from_block(generation, observations, resolved, exc, predicate)
    except Exception as exc:
        remaining = [] if retain_interrupted_resources else _final_cleanup(owned_by_engine, results_dir, observations)
        diagnostic = getattr(exc, "diagnostic", None)
        if not diagnostic:
            diagnostic = str(exc).partition(": ")[0] or "replay-failed"
        if remaining:
            diagnostic = "cleanup-failed"
        result = _make_result("blocked", generation, observations, resolved, diagnostic=diagnostic)
    finally:
        if run_dir is not None and results_dir is not None:
            try:
                _publish_outputs(repo, str(progress), scope, event_slug, engine, results_dir)
            except RunnerBlocked as exc:
                result = _make_result("blocked", generation, observations, resolved, predicate,
                                      diagnostic=exc.diagnostic)
            finally:
                shutil.rmtree(str(run_dir), ignore_errors=True)
    return result


