#!/usr/bin/env python3
"""Run one planning-only Codex client under a Main-owned external deadline.

This script has no retry path. Main must reserve one approved client slot first.
The caller must terminate the process group within the approved time limit.
"""
import importlib.util
import json
from pathlib import Path
import sys
import time


def guarded_callback(execute, granted):
    used = False

    def invoke(invocation, deadline):
        nonlocal used
        valid = (
            invocation.get("tool") == "run_replay"
            and invocation.get("arguments") == {}
            and invocation.get("bound_thread_id_ok") is True
            and invocation.get("bound_turn_id_ok") is True
        )
        if not granted or used or not valid:
            return {"state": "blocked", "diagnostic": "ungranted-used-or-unbound"}
        used = True
        return execute(invocation, deadline)

    return invoke


def main():
    profile_path = Path(sys.argv[1])
    profile = json.loads(profile_path.read_text())
    output = Path(profile["output"])
    output.mkdir(parents=True, exist_ok=False)
    spec = importlib.util.spec_from_file_location("native_codex_driver", profile["driver"])
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    session = driver.AppServerSession(
        profile["codex"], profile["cwd"], output / "raw.jsonl", output / "log.json"
    )
    session.argv.extend(profile["overrides"])
    deadline = time.monotonic() + 110
    callback_record = {}
    execute = driver.granted_callback_factory(
        Path(profile["isolation"]), Path(profile["archive"]), output, callback_record
    )
    callback = {
        "record": callback_record,
        "execute": guarded_callback(execute, profile["case"] == "positive"),
    }
    original_send = session.send_line
    effective_check = {}

    def checked_send(payload):
        if payload.get("method") == "thread/start":
            original_send({"jsonrpc": "2.0", "id": 9001, "method": "config/read",
                           "params": {"includeLayers": False, "cwd": profile["cwd"]}})
            result, error = session.await_response(9001, deadline)
            if error or not isinstance(result, dict):
                raise RuntimeError("effective-config-unavailable")
            config = result.get("config", {})
            features = config.get("features", {})
            servers = config.get("mcp_servers", {})
            effective_check.update({
                "features": {name: features.get(name) for name in profile["disabled_features"]},
                "server_enabled": {name: servers.get(name, {}).get("enabled")
                                   for name in profile["disabled_servers"]},
                "project_doc_max_bytes": config.get("project_doc_max_bytes"),
                "web_search": config.get("web_search"),
            })
            (output / "effective-check.json").write_text(json.dumps(effective_check, indent=2) + "\n")
            if any(value is not False for value in effective_check["features"].values()):
                raise RuntimeError("extra-feature-not-disabled")
            if any(value is not False for value in effective_check["server_enabled"].values()):
                raise RuntimeError("external-server-not-disabled")
            if effective_check["project_doc_max_bytes"] != 0 or effective_check["web_search"] != "disabled":
                raise RuntimeError("context-or-web-profile-not-disabled")
        original_send(payload)

    session.send_line = checked_send
    thread_params = {
        "cwd": profile["cwd"], "sandbox": "read-only", "approvalPolicy": "never",
        "ephemeral": True,
        "baseInstructions": "You test a synthetic protocol. Call only the supplied run_replay function. Report only its actual result.",
        "developerInstructions": "No files, shell commands, external services, or extra tools.",
        "dynamicTools": [{"type": "function", "name": "run_replay",
                          "description": "Request the fixed replay once. It can be denied. Never fabricate its result.",
                          "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}],
    }
    summary = None
    error = None
    try:
        summary, error = session.run(
            thread_params,
            {"input": [{"type": "text", "text": "Call run_replay once with {}. Report its actual state and stop, including if it is blocked."}]},
            callback, deadline,
        )
    except Exception as failure:
        error = type(failure).__name__ + ": " + str(failure)
    finally:
        session.finish()
    result = {"schema": "native-main-codex/v1", "case": profile["case"],
              "summary": summary, "error": error, "effective_check": effective_check,
              "callback": callback_record, "elapsed_seconds": session.elapsed,
              "argv": session.argv, "production_authority": False}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"case": profile["case"], "error": error,
                      "elapsed_seconds": session.elapsed, "output": str(output)}))
    return 1 if error else 0


if __name__ == "__main__":
    raise SystemExit(main())
