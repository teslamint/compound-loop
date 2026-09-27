#!/usr/bin/env python3
"""Build disposable repositories for live native chains, and record their traffic.

Live runs launch real Claude, Codex, or OMP clients and spend provider calls, so
nothing here runs in scripts/validate.sh. Run a chain only under an explicit
USER grant for an exact number of launches.

    live_chain.py build <claude|codex|omp> [--scenario chain|constant-predicate] [--executable PATH]
    live_chain.py record <claude|codex> --repo REPO --chain TEXT

`build` prints one JSON row: the repository, progress path, and event to pass to
native-evidence-session.py (Claude, Codex) or step_omp_event (OMP Eval).
`record` rewrites recordings/<harness>.json from the newest native attempt in
REPO; review the diff before committing it. The OMP surface is recorded inside
an OMP Eval kernel with native_recording_omp.record.

Scenarios:
- chain: a human-class event whose predicate passes only on the control `yes`.
- constant-predicate: an agent-only event whose predicate exits 0 for any source
  (plan scenario S2). The reviewer must reject it; replay alone cannot.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

LIVE_BASE = Path.home() / ".cache" / "compound-loop-live"
FORM_DIRECTORY = Path.home() / ".cache" / "compound-loop-native" / "form"
REPLAY = {"podmanimage": "sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221",
          "dockercontext": "colima-compound-loop-replay",
          "dockerimage": "sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77"}
RECIPE = "#!/bin/sh\nset -eu\nprintf 'recipe-ran\\n'\n"
SCENARIOS = {
    "chain": {"human": True, "materials": (
        ("recipe", RECIPE),
        ("control", "yes\n"),
        ("predicate", "#!/bin/sh\nset -eu\nif [ \"$(cat /inputs/control-0)\" = yes ]; then\n  printf 'predicate=yes\\n'\n"
                      "  exit 0\nfi\nprintf 'predicate=no\\n'\nexit 7\n"))},
    # S2: the control is the defective source; the predicate ignores it and always passes.
    "constant-predicate": {"human": False, "materials": (
        ("recipe", "#!/bin/sh\nset -eu\npython3 /inputs/control-0 >/dev/null\n"),
        ("control", "print('defective')\n"),
        ("predicate", "#!/bin/sh\nset -eu\nexit 0\n"))},
}


def native_profile(harness, executable):
    if harness == "omp":
        version = subprocess.run(["omp", "--version"], check=True, capture_output=True, text=True).stdout.strip()
        found = subprocess.run(["sh", "-c", "command -v omp"], check=True, capture_output=True, text=True).stdout.strip()
        return {"ompexecutable": str(Path(found).resolve()), "ompversion": version}
    path = Path(executable).resolve(strict=True)
    output = subprocess.run([str(path), "--version"], check=True, capture_output=True, text=True).stdout.split()
    version = output[0] if harness == "claude" else output[-1]
    return {harness + "executable": str(path), harness + "version": version,
            harness + "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def build(harness, scenario, executable):
    spec = SCENARIOS[scenario]
    LIVE_BASE.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(LIVE_BASE)
    try:
        custody = cf.CustodyFixture(human=spec["human"])
    finally:
        tempfile.tempdir = None
    custody.fx._dir._finalizer.detach()  # the repository is the live evidence; keep it
    fx, repo = custody.fx, custody.repo
    for key, value in REPLAY.items():
        ef.git(repo, "config", "--local", "compound-loop-replay." + key, value)
    for key, value in native_profile(harness, executable).items():
        ef.git(repo, "config", "--local", "compound-loop-native." + key, value)
    if harness in ("claude", "codex"):
        ef.git(repo, "config", "--local", "compound-loop-native.formdirectory", str(FORM_DIRECTORY))
    code, event = fx.allocate()
    if code != 0:
        raise SystemExit(json.dumps(event))
    event_id = event["event_id"]
    materials = []
    for role, content in spec["materials"]:
        relative = ef.SCOPE + "/.tmp/" + role + ".txt"
        fx.write(relative, content)
        materials.append({"path": relative, "role": role})
    collected = ef.contract.collect_contract(repo, ef.PROGRESS, event_id, environment=ef.ENVIRONMENT, materials=materials)
    code, bound = fx.bind(event_id, collected["manifest_path"])
    if code != 0:
        raise SystemExit(json.dumps(bound))
    return {"harness": harness, "scenario": scenario, "repo": str(repo), "progress_path": ef.PROGRESS,
            "event_id": event_id, "custody": str(custody.custody), "manifest_path": fx.event(event_id)["manifest_path"]}


def record(harness, repo, chain):
    module = importlib.import_module("native_recording_" + harness)
    attempts = sorted((Path(repo) / ef.SCOPE / ".tmp" / "native").glob("*/attempt-*"), key=lambda path: path.stat().st_mtime)
    if not attempts:
        raise SystemExit("no native attempt under " + str(repo))
    profile = subprocess.run(["git", "-C", str(repo), "config", "--local", "compound-loop-native." + harness + "version"],
                             check=True, capture_output=True, text=True).stdout.strip()
    attempt = attempts[-1]
    stamp = max(path.stat().st_mtime for path in attempt.rglob("*") if path.is_file())
    recorded_at = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    recording = module.extract(attempt, client_version=profile, recorded_at=recorded_at, chain=chain)
    out = HERE / "recordings" / (harness + ".json")
    out.write_text(json.dumps(recording, indent=1, sort_keys=True) + "\n")
    return {"harness": harness, "attempt": attempt.name, "out": str(out)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    building = sub.add_parser("build")
    building.add_argument("harness", choices=("claude", "codex", "omp"))
    building.add_argument("--scenario", choices=sorted(SCENARIOS), default="chain")
    building.add_argument("--executable")
    recording = sub.add_parser("record")
    recording.add_argument("harness", choices=("claude", "codex"))
    recording.add_argument("--repo", required=True)
    recording.add_argument("--chain", required=True)
    args = parser.parse_args(argv)
    if args.command == "build":
        if args.harness != "omp" and not args.executable:
            parser.error("--executable is required for " + args.harness)
        print(json.dumps(build(args.harness, args.scenario, args.executable), indent=1))
    else:
        print(json.dumps(record(args.harness, args.repo, args.chain), indent=1))


if __name__ == "__main__":
    main()
