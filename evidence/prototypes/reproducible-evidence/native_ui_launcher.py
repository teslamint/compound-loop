#!/usr/bin/env python3
"""Run one visible native-UI probe, without typing or answering for the user."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("profile")
    args = parser.parse_args()
    profile_path = Path(args.profile)
    profile_bytes = profile_path.read_bytes()
    profile = json.loads(profile_bytes)
    output = profile_path.parent
    result_path = output / "launcher-result.json"
    if result_path.exists():
        raise ValueError("ui-attempt-already-recorded")
    mcp_output = output / "mcp"
    mcp_output.mkdir(exist_ok=False)
    start = time.monotonic()
    child = subprocess.Popen(profile["argv"], cwd=profile["cwd"])
    observed = {"schema": "native-ui-probe/v2", "harness": profile["harness"], "pid": child.pid, "profile_sha256": hashlib.sha256(profile_bytes).hexdigest(), "limit_seconds": 120, "automated_form_answer": False}
    try:
        while child.poll() is None and time.monotonic() - start < 117:
            responses = list(mcp_output.glob("connection-*/elicitation-response.json"))
            blocked_records = list(mcp_output.glob("connection-*/blocked.json"))
            if len(responses) > 1:
                observed.update(state="blocked", diagnostic="ambiguous-native-responses")
                break
            response = responses[0] if responses else None
            blocked = blocked_records[0] if blocked_records else None
            if response is not None:
                observed["state"] = "native-response-observed"
                observed["response_sha256"] = hashlib.sha256(response.read_bytes()).hexdigest()
                observed["connection"] = response.parent.name
                time.sleep(1)
                break
            if blocked is not None:
                observed["state"] = "blocked"
                observed["diagnostic"] = json.loads(blocked.read_text())["diagnostic"]
                break
            time.sleep(0.1)
        observed.setdefault("state", "blocked")
        if "diagnostic" not in observed and observed["state"] == "blocked":
            observed["diagnostic"] = "native-ui-exited" if child.poll() is not None else "native-ui-timeout"
    except KeyboardInterrupt:
        observed.update(state="blocked", diagnostic="user-interrupted")
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=max(0.01, 120 - (time.monotonic() - start)))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        observed["returncode"] = child.returncode
        observed["elapsed_seconds"] = round(time.monotonic() - start, 3)
        result_path.write_text(json.dumps(observed, indent=2) + "\n")
    print(json.dumps(observed, sort_keys=True))


if __name__ == "__main__":
    main()
