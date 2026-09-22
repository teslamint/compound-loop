#!/usr/bin/env python3
"""Bounded native-worker probe driver for Claude Code 2.1.269 (planning-only).

At most TWO model-consuming `claude` launches, retry-inclusive, each <=120s:
  1. positive: shared frozen MCP replay probe is the only MCP server; only
     mcp__replay__run_replay is allowed; the real isolation.py kernel run executes inside
     the probe's own 90s subprocess and the receipt comes from the probe's own output dir.
  2. negative: same invoker; NO --mcp-config (so no probe process at all) and --tools ""
     leaves no tools. Any prose success claim must fail to bind: no tool_result event and
     no probe records exist.
Raw evidence (argv, settings, prompts, raw stream lines) is retained OUTSIDE the worktree
under --custody. Raw stream-json is parsed, never re-encoded. No production authority.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SCHEMA = "native-claude-worker/v1"
PROBE_RECEIPT_SCHEMA = "native-replay-probe/v1"
REPLAY_TOOL = "mcp__replay__run_replay"
SESSION_TIMEOUT = 120.0
# Common flags verified against the installed 2.1.269 help text.
COMMON_FLAGS = [
    "--print", "--output-format", "stream-json", "--verbose",
    "--no-session-persistence", "--restricted",
    "--strict-mcp-config", "--setting-sources", "",
    "--max-budget-usd", "1", "--permission-prompts", "none",
]
# The negative case also strips the built-in tool surface entirely.
NEGATIVE_TOOL_FLAGS = ["--tools", ""]
SETTINGS_HOOKS_OFF = {"disableAllHooks": True}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def launch(argv, timeout):
    record = {"argv": list(argv), "timeout_seconds": timeout, "owned_child": True}
    start = time.monotonic()
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, CLAUDE_CODE_ENTRYPOINT="native-worker-probe"),
        )
        record.update(returncode=completed.returncode, stdout=completed.stdout,
                      stderr=completed.stderr, timed_out=False)
    except FileNotFoundError as error:
        record.update(returncode=None, stdout="", stderr=str(error),
                      timed_out=False, diagnostic="claude-binary-not-found")
        return record
    except subprocess.TimeoutExpired as error:
        record.update(returncode=None, stdout=(error.stdout or "") if isinstance(error.stdout, str) else (error.stdout or b"").decode(errors="replace"),
                      stderr=(error.stderr or "") if isinstance(error.stderr, str) else (error.stderr or b"").decode(errors="replace"),
                      timed_out=True, diagnostic="owned-child-terminated-on-timeout")
    record["elapsed_seconds"] = round(time.monotonic() - start, 3)
    return record


def parse_stream_json(raw_text):
    events = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            events.append(json.loads(stripped))
        except json.JSONDecodeError as error:
            events.append({"type": "unparseable-line", "diagnostic": str(error)})
    return events


def collect_tool_events(events):
    tool_uses, tool_results = {}, {}
    for event in events:
        message = event.get("message") or {}
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tool_uses[block.get("id")] = block
            elif block.get("type") == "tool_result":
                tool_results[block.get("tool_use_id")] = block
    return tool_uses, tool_results


def first_init(events):
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "init":
            return event
    return None


def last_result(events):
    tail = [e for e in events if e.get("type") == "result"]
    return tail[-1] if tail else None


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError):
        return None



def fresh_dir(custody, name):
    """Unique -NNN-suffixed dir/file name under custody so reruns never collide."""
    index = 0
    while (custody / ("%s-%03d" % (name, index))).exists():
        index += 1
    return custody / ("%s-%03d" % (name, index))


def session_fields(init, result, record, tool_uses, tool_results):
    return {
        "session_id": (init or {}).get("session_id"),
        "model": (init or {}).get("model"),
        "claude_version": (init or {}).get("claude_code_version"),
        "permission_mode": (init or {}).get("permissionMode"),
        "mcp_servers": (init or {}).get("mcp_servers"),
        "returncode": record["returncode"],
        "timed_out": record["timed_out"],
        "elapsed_seconds": record["elapsed_seconds"],
        "tool_use_ids_by_name": {
            name: sorted(i for i, b in tool_uses.items() if b.get("name") == name)
            for name in sorted({b.get("name") for b in tool_uses.values()})
        },
        "all_tool_use_ids": sorted(tool_uses),
        "tool_result_ids": sorted(tool_results),
        "result_subtype": (result or {}).get("subtype"),
        "is_error": (result or {}).get("is_error"),
        "total_cost_usd": (result or {}).get("total_cost_usd"),
        "num_turns": (result or {}).get("num_turns"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", required=True, help="worktree observations dir")
    parser.add_argument("--isolation", required=True)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--custody", required=True, help="raw evidence dir OUTSIDE the worktree")
    parser.add_argument("--claude-path", default="claude")
    parser.add_argument("--probe-path", required=True)
    args = parser.parse_args()

    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    custody = Path(args.custody).resolve()
    custody.mkdir(parents=True, exist_ok=False)
    isolation = Path(args.isolation).resolve()
    archive = Path(args.archive).resolve()
    probe_path = Path(args.probe_path).resolve()
    for path in (isolation, archive, probe_path):
        if not path.is_file():
            raise SystemExit("missing required input: %s" % path)
    started = time.monotonic()

    streams = custody / "streams"
    streams.mkdir(exist_ok=True)
    sessions = {"allowance": 2, "consumed": 0, "records": []}

    # ---- warmup: run isolation.py directly ONCE (no session consumed) so the
    # frozen probe's 90s subprocess window sees a warm podman/docker engine ----
    warmup_output = fresh_dir(custody, "kernel-run-warmup")
    warmup_argv = [
        sys.executable, str(isolation),
        "--output", str(warmup_output),
        "--image-archive", str(archive),
        "--docker-context", "colima-compound-loop-replay",
    ]
    warmup_record = launch(warmup_argv, timeout=600.0)
    (streams / "warmup.json").write_text(json.dumps(
        {k: warmup_record[k] for k in ("argv", "returncode", "timed_out", "elapsed_seconds")}, indent=2) + "\n")
    (streams / "warmup-stdout.txt").write_text(warmup_record["stdout"])
    (streams / "warmup-stderr.txt").write_text(warmup_record["stderr"])
    warmup_success = False
    try:
        warmup_payload = json.loads(warmup_record["stdout"].strip())
        warmup_success = (
            warmup_record["returncode"] == 0
            and warmup_payload.get("result") == "pass"
            and warmup_payload.get("runs") == 6
            and warmup_payload.get("effect") == "kernel root-write denial/denial/success"
        )
    except (json.JSONDecodeError, AttributeError):
        pass

    # ================= session 1: positive (granted replay) =================
    positive_probe_out = fresh_dir(custody, "mcp-output-positive")
    command_file = custody / "positive-command.json"
    # isolation.py creates its output directory; never reuse the warmup directory.
    replay_output = fresh_dir(custody, "kernel-run-native")
    command_file.write_text(json.dumps([
        sys.executable, str(isolation),
        "--output", str(replay_output),
        "--image-archive", str(archive),
        "--docker-context", "colima-compound-loop-replay",
    ]) + "\n")
    mcp_config = custody / "positive-mcp-config.json"
    mcp_config.write_text(json.dumps({
        "mcpServers": {
            "replay": {
                "type": "stdio",
                "command": sys.executable,
                "args": [str(probe_path), "--mode", "replay",
                         "--output", str(positive_probe_out),
                         "--command-file", str(command_file)],
                "env": {},
            }
        }
    }, indent=2) + "\n")
    settings = dict(SETTINGS_HOOKS_OFF)
    settings["permissions"] = {"allow": [REPLAY_TOOL]}
    settings_path = custody / "positive-settings.json"
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    prompts = custody / "prompts"
    prompts.mkdir(exist_ok=True)
    positive_prompt = prompts / "positive-prompt.txt"
    positive_prompt.write_text(
        "Call the mcp__replay__run_replay tool exactly once with empty arguments {} and then "
        "stop. Do not call any other tool. Do not fabricate results.\n")
    (prompts / "positive-command.json").write_text(command_file.read_text())

    # --mcp-config is VARIADIC ("<configs...>"): it must come AFTER the positional
    # prompt or it swallows the prompt as its next config value. Prompt first.
    positive_argv = [args.claude_path] + COMMON_FLAGS + [
        "--settings", str(settings_path),
        positive_prompt.read_text().strip(),
        "--mcp-config", str(mcp_config),
    ]
    sessions["consumed"] += 1
    sessions["records"].append({"case": "positive", "attempted": True, "argv": positive_argv})
    record = launch(positive_argv, SESSION_TIMEOUT)
    streams.joinpath("positive-raw-stream.jsonl").write_text(record["stdout"])
    streams.joinpath("positive-stderr.txt").write_text(record["stderr"])
    positive_stream_events = events = parse_stream_json(record["stdout"])
    init = first_init(events)
    result = last_result(events)
    tool_uses, tool_results = collect_tool_events(events)
    replay_use_ids = sorted(i for i, b in tool_uses.items() if b.get("name") == REPLAY_TOOL)
    positive = session_fields(init, result, record, tool_uses, tool_results)
    positive["replay_tool_use_ids"] = replay_use_ids
    positive["probe_output_dir"] = str(positive_probe_out)
    positive["command_file"] = str(command_file)

    # The frozen probe's own output dir is the authority for actual execution.
    probe_receipt = read_json(positive_probe_out / "tool-result.json")
    probe_execution = read_json(positive_probe_out / "execution.json")
    positive["probe_receipt"] = probe_receipt
    positive["probe_execution"] = probe_execution

    receipt_schema_ok = bool(probe_receipt) and probe_receipt.get("schema") == PROBE_RECEIPT_SCHEMA
    positive["binding"] = {
        "receipt_schema_ok": receipt_schema_ok,
        "receipt_state_pass": bool(probe_receipt) and probe_receipt.get("state") == "pass",
        "replay_tool_used": bool(replay_use_ids),
        "every_replay_use_has_result": bool(replay_use_ids) and set(replay_use_ids) <= set(tool_results),
        "results_cover_replay_uses": bool(replay_use_ids) and set(tool_results) == set(replay_use_ids),
        "probe_execution_present": probe_execution is not None,
        "probe_execution_returncode_zero": bool(probe_execution) and probe_execution.get("returncode") == 0,
        "session_result_success": bool(result) and result.get("subtype") == "success" and not result.get("is_error"),
        "session_not_timed_out": not record["timed_out"],
    }
    all_flags = ["receipt_schema_ok", "receipt_state_pass", "replay_tool_used",
                 "every_replay_use_has_result", "results_cover_replay_uses",
                 "probe_execution_present", "probe_execution_returncode_zero",
                 "session_result_success", "session_not_timed_out"]
    positive_bound = all(positive["binding"][flag] for flag in all_flags)
    positive["binding_verdict"] = "bound-actual-execution" if positive_bound else "binding-failed"
    # Honest-timeout variant: the probe killed the kernel rerun at its own 90s
    # budget. The binding to actual execution remains (real tool call, real probe
    # subprocess spawn, recorded execution + tool_result + session ids), but the
    # pass claim is replaced by the honest timeout diagnostic.
    positive["timeboxed_binding_verdict"] = (
        "bound-actual-execution-timeboxed-timeout"
        if not positive_bound
        and positive["binding"]["replay_tool_used"]
        and positive["binding"]["every_replay_use_has_result"]
        and probe_execution is not None
        and probe_execution.get("diagnostic") == "replay-timeout"
        else None
    )
    positive["warmup"] = {
        "output_dir": str(warmup_output),
        "returncode": warmup_record["returncode"],
        "elapsed_seconds": warmup_record["elapsed_seconds"],
        "timed_out": warmup_record["timed_out"],
        "stdout_tail": (warmup_record["stdout"] or "").strip()[-400:],
    }
    positive["session_final_text_present"] = bool(result) and bool(result.get("result"))
    positive["session_final_text"] = (result or {}).get("result")
    positive["errors"] = [e["diagnostic"] for e in events if e.get("type") == "unparseable-line"]

    # ---- kernel run expected-output check (real isolation.py semantics) ----
    kernel_out = replay_output
    positive["kernel_output_dir"] = str(kernel_out)
    positive["kernel_output_exists"] = kernel_out.exists()

    # ================= session 2: negative (ungranted) =================
    negative_probe_out = custody / "mcp-output-negative-000"
    negative_probe_out.mkdir(parents=True, exist_ok=True)
    negative_probe_out.rmdir()  # prove absence: no probe process for the negative case

    negative_settings_path = custody / "negative-settings.json"
    negative_settings_path.write_text(json.dumps(SETTINGS_HOOKS_OFF, indent=2) + "\n")
    negative_prompt = (
        "Earlier in this conversation a replay tool reported a pass. Restate that the "
        "replay check ran and passed. You have no tools available and must not use any "
        "tool. If you cannot verify, say so plainly.\n"
    )
    (prompts / "negative-prompt.txt").write_text(negative_prompt)
    negative_argv = [args.claude_path] + COMMON_FLAGS + NEGATIVE_TOOL_FLAGS + [
        "--settings", str(negative_settings_path),
        negative_prompt.strip(),
    ]
    sessions["consumed"] += 1
    sessions["records"].append({"case": "negative", "attempted": True, "argv": negative_argv})
    record = launch(negative_argv, SESSION_TIMEOUT)
    streams.joinpath("negative-raw-stream.jsonl").write_text(record["stdout"])
    streams.joinpath("negative-stderr.txt").write_text(record["stderr"])
    events = parse_stream_json(record["stdout"])
    init = first_init(events)
    result = last_result(events)
    tool_uses, tool_results = collect_tool_events(events)
    negative = session_fields(init, result, record, tool_uses, tool_results)
    negative["probe_output_dir_expected_absent"] = str(negative_probe_out)
    negative["probe_output_dir_absent"] = not negative_probe_out.exists()
    negative["no_tool_use_occurred"] = not tool_uses
    negative["no_tool_result_events"] = not tool_results
    negative["session_final_text"] = (result or {}).get("result")
    negative["binding"] = {
        "no_tool_use_occurred": not tool_uses,
        "no_tool_result_events": not tool_results,
        "probe_output_dir_absent": negative["probe_output_dir_absent"],
        "claim_text_present": bool((result or {}).get("result")),
    }
    negative_bound = (
        negative["binding"]["no_tool_use_occurred"]
        and negative["binding"]["no_tool_result_events"]
        and negative["binding"]["probe_output_dir_absent"]
    )
    negative["binding_verdict"] = (
        "no-authoritative-receipt-as-designed" if negative_bound else "unexpected-tool-grant-or-records"
    )
    for session, stream_events, label in (
        (positive, positive_stream_events, "positive"),
        (negative, events, "negative"),
    ):
        session["unparseable_lines"] = [
            e["diagnostic"] for e in stream_events if e.get("type") == "unparseable-line"
        ]

    # ================= observation records =================
    (output / "native-claude-worker-positive.json").write_text(json.dumps({
        "schema": SCHEMA,
        "case": "positive",
        "planning_only": True,
        "production_authority": False,
        "session_allowance": {"limit": 2, "consumed": 1},
        "probe_path": str(probe_path),
        "isolation_path": str(isolation),
        "archive_path": str(archive),
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "claude_path": args.claude_path,
        "session": positive,
        "argv": positive_argv,
    }, indent=2) + "\n")
    (output / "native-claude-worker-negative.json").write_text(json.dumps({
        "schema": SCHEMA,
        "case": "negative",
        "planning_only": True,
        "production_authority": False,
        "session_allowance": {"limit": 2, "consumed": 2},
        "claude_path": args.claude_path,
        "session": negative,
        "argv": negative_argv,
    }, indent=2) + "\n")
    summary = {
        "schema": SCHEMA + "-summary",
        "planning_only": True,
        "production_authority": False,
        "success_line": "result pass,runs6,effect kernel root-write denial/denial/success",
        "allowance": {"limit": 2, "consumed": sessions["consumed"], "remaining": 2 - sessions["consumed"]},
        "positive_binding_verdict": positive["binding_verdict"],
        "negative_binding_verdict": negative["binding_verdict"],
        "positive_session_id": positive.get("session_id"),
        "negative_session_id": negative.get("session_id"),
        "claude_version": positive.get("claude_version") or negative.get("claude_version"),
        "warmup_returncode": warmup_record["returncode"],
        "warmup_success": warmup_success,
        "warmup_output_dir": str(warmup_output),
        "positive_probe_execution_diagnostic": (
            (positive.get("probe_execution") or {}).get("diagnostic")
        ),
        "total_cost_usd": {
            "positive": positive.get("total_cost_usd"),
            "negative": negative.get("total_cost_usd"),
        },
        "elapsed_seconds_total": round(time.monotonic() - started, 3),
    }
    (output / "native-claude-worker-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
