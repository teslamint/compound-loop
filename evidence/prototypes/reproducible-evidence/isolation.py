#!/usr/bin/env python3
"""Prototype: real kernel write behavior, protected inputs, two container engines."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid


def accept(rows):
    for row in rows:
        assert all(row['observation']['checks'].values()), row
    for engine in ('podman', 'docker'):
        effects = [row['observation']['root_write_succeeded'] for row in rows if row['engine'] == engine]
        assert effects == [False, False, True], (engine, effects)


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
# The measured effect comes from the kernel, not from a scenario label.
try:
    pathlib.Path('/tmp/replay-write').write_text('causal control')
    root_write_succeeded = True
except OSError as error:
    if error.errno not in (errno.EPERM, errno.EACCES, errno.EROFS):
        raise
    root_write_succeeded = False
print(json.dumps({'root_write_succeeded': root_write_succeeded, 'checks': checks}, sort_keys=True))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--image-archive', type=Path, required=True)
    parser.add_argument('--docker-context', default='colima-compound-loop-replay')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    digest = hashlib.sha256()
    with args.image_archive.open('rb') as archive:
        for chunk in iter(lambda: archive.read(1024 * 1024), b''):
            digest.update(chunk)
    archive_digest = digest.hexdigest()
    if archive_digest != '7439b02a02008c453e53e5d0a453dd4a1db3a95e2e099ddaff9d01815e64ebb7':
        raise SystemExit('image archive digest mismatch')
    commands, rows, inspections = [], [], {}
    def run(command):
        result = subprocess.run(command, text=True, capture_output=True, timeout=60,
                                env=dict(os.environ, REPLAY_SECRET_SENTINEL='synthetic-canary-not-a-secret'))
        commands.append({'argv': command, 'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr})
        (args.output / 'commands.json').write_text(json.dumps(commands, indent=2) + '\n')
        result.check_returncode()
        return result.stdout
    images = {
        'podman': 'sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221',
        'docker': 'sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77',
    }
    for engine, image in images.items():
        prefix = [engine] + (['--context', args.docker_context] if engine == 'docker' else [])
        run(prefix + ['version'])
        inspections[engine] = json.loads(run(prefix + ['image', 'inspect', image]))[0]
        hostname_template = '{{.Host.Hostname}}' if engine == 'podman' else '{{.Name}}'
        host_name = run(prefix + ['info', '--format', hostname_template]).strip()
        if not host_name:
            raise SystemExit('engine hostname unavailable')
        volume = 'compound-replay-' + uuid.uuid4().hex
        run(prefix + ['volume', 'create', volume])
        common = ['run', '--rm', '--pull=never', '--network=none', '--cap-drop=ALL',
                  '--security-opt=no-new-privileges', '--cpus=1', '--memory=128m', '--pids-limit=64',
                  '--tmpfs=/scratch:rw,nosuid,nodev,noexec,size=16m,mode=1777', '--entrypoint=/usr/bin/env']
        if engine == 'podman':
            common += ['--read-only-tmpfs=false']
        interpreter = [image, '-i', 'PATH=/usr/local/bin:/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE=1', 'python3', '-c']
        try:
            seed = "from pathlib import Path; Path('/inputs/input.txt').write_text('preserved input')"
            run(prefix + common + ['--read-only=true', '--user=0:0', '--mount=type=volume,source=' + volume + ',target=/inputs'] + interpreter + [seed])
            for protected in (True, True, False):
                command = prefix + common + ['--read-only=' + str(protected).lower(), '--user=65534:65534',
                          '--mount=type=volume,source=' + volume + ',target=/inputs,readonly'] + interpreter + [PROBE, host_name]
                rows.append({'engine': engine, 'protected': protected, 'observation': json.loads(run(command))})
        finally:
            run(prefix + ['volume', 'rm', volume])
    assert inspections['podman']['RootFS']['Layers'] == inspections['docker']['RootFS']['Layers'], 'image layer mismatch'
    accept(rows)
    (args.output / 'result.json').write_text(json.dumps({
        'schema': 'prototype-isolation/v2',
        'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'archive_sha256': archive_digest, 'images': images,
        'identical_layers': inspections['podman']['RootFS']['Layers'], 'rows': rows,
        'scope': 'Actual read-only on/on/off kernel controls. Bounded capabilities only; not universal semantic or security certification.'
    }, indent=2) + '\n')
    print(json.dumps({'result': 'pass', 'output': str(args.output), 'runs': len(rows), 'effect': 'kernel root-write denial/denial/success'}))


if __name__ == '__main__':
    main()
