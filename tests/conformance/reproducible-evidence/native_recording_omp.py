"""Record the live OMP agent() surface the OMP transport calls.

OMP runs a worker through the Python prelude's `agent()` and reads the returned
handle. Unlike Claude and Codex there is no message stream to record, so the
recording holds the call surface instead: the `agent()` signature and every
public handle member with its kind (a method with its signature, or a value).

`record()` reads the live prelude, so it runs only inside an OMP Eval kernel:
    from native_recording_omp import record; record(out, recorded_at, chain)
"""

from __future__ import annotations

import inspect
import json
import subprocess
import sys

import native_recording as nr


def member_kinds(cls, instance=None):
    """Map each public member of a class (or an instance's attributes) to 'value' or 'method<sig>'."""
    names = set(name for name in dir(cls) if not name.startswith("_"))
    if instance is not None:
        names |= set(name for name in vars(instance) if not name.startswith("_"))
    kinds = {}
    for name in sorted(names):
        static = inspect.getattr_static(cls, name, None)
        if inspect.isfunction(static):
            kinds[name] = "method" + str(inspect.signature(static))
        else:
            kinds[name] = "value"
    return kinds


def surface(agent_function, handle_class):
    return {"agent_signature": str(inspect.signature(agent_function)),
            "handle": member_kinds(handle_class)}


def record(out, recorded_at, chain, main=None):
    main = main if main is not None else sys.modules["__main__"]
    agent_function = main._STATE.user_ns["agent"]
    handle_class = agent_function.__globals__["AgentHandle"]
    version = subprocess.run(["omp", "--version"], check=True, capture_output=True, text=True).stdout.strip()
    recording = {"schema": nr.SCHEMA, "harness": "omp", "client_version": version,
                 "source": {"recorded_at": recorded_at, "chain": chain},
                 "surface": surface(agent_function, handle_class)}
    nr.check_private(recording)
    with open(out, "w") as handle:
        handle.write(json.dumps(recording, indent=1, sort_keys=True) + "\n")
    return recording
