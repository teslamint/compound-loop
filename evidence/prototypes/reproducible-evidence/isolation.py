#!/usr/bin/env python3
"""Bounded experiment: identical archived image, two engines, causal controls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

# Expectations precede execution. Metadata differences cannot satisfy the effect check.
def accept(rows):
    for row in rows:
        observation = row['observation']
        assert observation['checks'] and all(observation['checks'].values()), row
        assert observation['effect'] == int(row['axis']) * 7, row
    for engine in ('podman', 'docker'):
        values = [row['observation']['effect'] for row in rows if row['engine'] == engine]
        assert values == [14, 14, 21], (engine, values)
    assert [r['observation']['effect'] for r in rows[:3]] == [r['observation']['effect'] for r in rows[3:]]


PROBE = r'''
import ctypes, errno, json, os, pathlib, socket, sys
checks = {}
def denied(name, operation):
    try:
        operation()
    except OSError as error:
        checks[name] = error.errno in (errno.EPERM, errno.EACCES, errno.EROFS)
    else:
        checks[name] = False
status = pathlib.Path('/proc/self/status').read_text()
fields = dict(line.split(':', 1) for line in status.splitlines() if ':' in line)
checks['no_capabilities'] = int(fields['CapEff'].strip(), 16) == 0
checks['no_new_privileges'] = fields['NoNewPrivs'].strip() == '1'
checks['nonroot'] = os.getuid() == 65534
checks['isolated_network'] = sorted(p.name for p in pathlib.Path('/sys/class/net').iterdir()) == ['lo']
checks['memory_limit'] = pathlib.Path('/sys/fs/cgroup/memory.max').read_text().strip() == '134217728'
checks['pid_limit'] = pathlib.Path('/sys/fs/cgroup/pids.max').read_text().strip() == '64'
quota, period = pathlib.Path('/sys/fs/cgroup/cpu.max').read_text().split()
checks['cpu_limit'] = quota != 'max' and int(quota) == int(period)
checks['environment_allowlist'] = set(os.environ) <= {'PATH', 'PYTHONDONTWRITEBYTECODE', 'LC_CTYPE'}
denied('readonly_root', lambda: pathlib.Path('/tmp/replay-forbidden').write_text('forbidden'))
denied('raw_socket', lambda: socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP))
libc = ctypes.CDLL(None, use_errno=True)
result = libc.mount(b'none', b'/scratch', b'tmpfs', 0, None)
checks['mount_denied'] = result == -1 and ctypes.get_errno() == errno.EPERM
pathlib.Path('/scratch/output').write_text('allowed')
checks['scratch_writable'] = pathlib.Path('/scratch/output').read_text() == 'allowed'
checks['no_runtime_socket'] = not any(pathlib.Path(p).exists() for p in ('/var/run/docker.sock', '/run/podman/podman.sock'))
print(json.dumps({'effect': int(sys.argv[1]) * 7, 'checks': checks}, sort_keys=True))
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
    expected_archive = '7439b02a02008c453e53e5d0a453dd4a1db3a95e2e099ddaff9d01815e64ebb7'
    if archive_digest != expected_archive:
        raise SystemExit('image archive digest mismatch')
    commands = []
    rows = []
    def run(command):
        result = subprocess.run(command, text=True, capture_output=True, timeout=60)
        commands.append({'argv': command, 'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr})
        (args.output / 'commands.json').write_text(json.dumps(commands, indent=2) + '\n')
        result.check_returncode()
        return result.stdout
    images = {
        'podman': 'sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221',
        'docker': 'sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77',
    }
    inspections = {}
    for engine, image in images.items():
        prefix = [engine] + (['--context', args.docker_context] if engine == 'docker' else [])
        run(prefix + ['version'])
        inspections[engine] = json.loads(run(prefix + ['image', 'inspect', image]))[0]
        for axis in (2, 2, 3):
            command = prefix + ['run', '--rm', '--pull=never', '--network=none', '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--user=65534:65534', '--cpus=1', '--memory=128m', '--pids-limit=64', '--tmpfs=/scratch:rw,nosuid,nodev,noexec,size=16m,mode=1777', '--entrypoint=/usr/bin/env', image, '-i', 'PATH=/usr/local/bin:/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE=1', 'python3', '-c', PROBE, str(axis)]
            if engine == 'podman':
                # Podman otherwise adds writable /tmp despite --read-only.
                command.insert(2, '--read-only-tmpfs=false')
            rows.append({'engine': engine, 'axis': axis, 'observation': json.loads(run(command))})
    assert inspections['podman']['RootFS']['Layers'] == inspections['docker']['RootFS']['Layers'], 'image layer mismatch'
    accept(rows)
    # A constant or falsely accepted capability must fail the same acceptance predicate.
    rejected = []
    for mutation in ('constant-effect', 'capability-escape'):
        changed = json.loads(json.dumps(rows))
        if mutation == 'constant-effect':
            changed[2]['observation']['effect'] = 14
        else:
            changed[0]['observation']['checks']['mount_denied'] = False
        try:
            accept(changed)
        except AssertionError:
            rejected.append(mutation)
        else:
            raise AssertionError('predicate accepted ' + mutation)
    (args.output / 'result.json').write_text(json.dumps({'schema': 'prototype-isolation/v1', 'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'archive_sha256': archive_digest, 'images': images, 'identical_layers': inspections['podman']['RootFS']['Layers'], 'rows': rows, 'rejected_mutations': rejected, 'scope': 'Local two-engine feasibility only; not production security certification.'}, indent=2) + '\n')
    print(json.dumps({'result': 'pass', 'output': str(args.output), 'runs': len(rows), 'rejected_mutations': rejected}))


if __name__ == '__main__':
    main()
