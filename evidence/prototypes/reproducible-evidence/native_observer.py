"""Experimental native Eval observer; not production authority code.

Load this module in the orchestrator's existing persistent Eval kernel.
Pass only execute() as an eval-defined tool to a fresh agent() child.
The producer receives neither this object nor the child's native handle.
"""

import hashlib
import json
from pathlib import Path
import subprocess


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


class NativeObserverProbe:
    def __init__(self, output, command, manifest_sha256):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False)
        self.command = list(command)
        self.manifest_sha256 = manifest_sha256
        self.handle = None
        self.receipt = None
        self.returned = None

    def bind(self, native_handle):
        if self.handle is not None:
            raise ValueError("dispatch-already-bound")
        self.handle = native_handle
        self._write("dispatch.json", {
            "manifest_sha256": self.manifest_sha256,
            "worker_handle": native_handle.id,
            "source": "actual Eval agent() return",
        })

    def execute(self):
        if self.handle is None:
            return {"state": "blocked", "diagnostic": "dispatch-not-bound"}
        if self.receipt is not None:
            return {"state": "blocked", "diagnostic": "capability-already-used"}
        result = subprocess.run(
            self.command, capture_output=True, text=True, timeout=240,
        )
        observed = {
            "command": self.command,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "manifest_sha256": self.manifest_sha256,
            "worker_handle": self.handle.id,
        }
        self._write("execution.json", observed)
        if result.returncode != 0:
            return {"state": "blocked", "diagnostic": "actual-replay-failed"}
        self.receipt = {
            "state": "ran",
            "manifest_sha256": self.manifest_sha256,
            "execution_sha256": digest(observed),
            "worker_handle": self.handle.id,
        }
        self._write("run-receipt.json", self.receipt)
        return dict(self.receipt)

    def observe_return(self, native_handle, raw_text):
        if native_handle is not self.handle:
            raise ValueError("unobserved-worker")
        self.returned = json.loads(raw_text)
        self._write("worker-return.json", {
            "source": "actual native handle.wait() return",
            "raw_text": raw_text,
            "sha256": hashlib.sha256(raw_text.encode()).hexdigest(),
        })

    def verify(self, candidate, native_handle=None):
        if native_handle is not self.handle or native_handle is None:
            return "observer-unavailable"
        if self.receipt is None:
            return "replay-unobserved"
        if self.returned is None:
            return "worker-return-unobserved"
        if candidate != self.receipt or self.returned != self.receipt:
            return "observed-result-mismatch"
        return "accepted-bounded-probe"

    def _write(self, name, value):
        (self.output / name).write_text(json.dumps(value, indent=2) + "\n")
