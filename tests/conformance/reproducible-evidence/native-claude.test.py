#!/usr/bin/env python3
"""U5B.3 Claude transport: closed profile, relay binding, stream correlation, and native forms.

`FAKE_CLAUDE` is a labeled protocol fixture for the Claude CLI. It really
starts the MCP servers named by --mcp-config and speaks JSON-RPC to them, so the
relay, peer check, and correlation run for real. It is not a native client and
proves no live behavior; the live Claude chain runs under a USER grant in U5B.5.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402

observer_module = ef.load("evidence_observer", "evidence_observer.py")
sys.modules["evidence_observer"] = observer_module
sys.modules["review_event_integrity"] = ef.events
session_module = ef.load("native_evidence_session", "native-evidence-session.py")
Refused = observer_module.ObserverRefused
VERSION = "2.1.278"
STAGES = {"setup": {"exit": 0}, "execution": {"exit": 0}, "predicate": {"exit": 0}, "cleanup": {"exit": 0}}
RUN_RESULT = {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

FAKE_CLAUDE = r'''#!{python}
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.realpath(__file__))
MODE = json.load(open(os.path.join(HERE, "mode.json")))
argv = sys.argv[1:]
if argv == ["--version"]:
    print(MODE["version"] + " (Claude Code)")
    sys.exit(0)
with open(os.path.join(HERE, "launches.jsonl"), "a") as log:
    log.write(json.dumps({{"argv": argv, "env": sorted(os.environ)}}) + "\n")

def flag(name):
    return argv[argv.index(name) + 1] if name in argv else None

class Server(object):
    def __init__(self, entry, capabilities):
        self.process = subprocess.Popen([entry["command"]] + entry["args"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.next = 0
        self.request("initialize", {{"protocolVersion": "2025-11-25", "capabilities": capabilities,
                                    "clientInfo": {{"name": "fake-claude", "version": MODE["version"]}}}})
        self.notify("notifications/initialized")
    def send(self, value):
        self.process.stdin.write((json.dumps(value) + "\n").encode()); self.process.stdin.flush()
    def notify(self, method):
        self.send({{"jsonrpc": "2.0", "method": method}})
    def request(self, method, params):
        self.next += 1
        self.send({{"jsonrpc": "2.0", "id": self.next, "method": method, "params": params}})
        return self.read()
    def read(self):
        return json.loads(self.process.stdout.readline())

config = json.load(open(flag("--mcp-config")))["mcpServers"]
if "--print" in argv:
    sid = flag("--session-id")
    def emit(value):
        value.setdefault("session_id", sid)
        sys.stdout.write(json.dumps(value) + "\n"); sys.stdout.flush()
    server = Server(config["replay"], {{}})
    tools = server.request("tools/list", {{}})["result"]["tools"]
    emit({{"type": "system", "subtype": "init", "session_id": MODE.get("init_session", sid), "claude_code_version": MODE["version"],
          "tools": MODE.get("tools", ["Read", "Grep", "Glob", "ToolSearch", "mcp__replay__run_replay"]),
          "mcp_servers": [{{"name": "replay", "status": "connected"}}]}})
    if MODE.get("hang"):
        time.sleep(120)
    for index in range(MODE.get("calls", 1)):
        use = "toolu_" + str(index)
        emit({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "id": use, "name": "mcp__replay__run_replay", "input": {{}}}}]}}}})
        reply = server.request("tools/call", {{"name": "run_replay", "arguments": MODE.get("arguments", {{}})}})
        text = reply["result"]["content"][0]["text"]
        emit({{"type": "user", "message": {{"content": [{{"type": "tool_result", "tool_use_id": use, "content": MODE.get("forged", text)}}]}}}})
    for index in range(MODE.get("claimed", 0)):
        emit({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "id": "toolu_claim", "name": "mcp__replay__run_replay", "input": {{}}}}]}}}})
    emit({{"type": "result", "subtype": MODE.get("subtype", "success"), "is_error": MODE.get("subtype", "success") != "success",
          "result": MODE["body"]}})
    sys.exit(MODE.get("exit", 0))
entries = [config["approval"]] * MODE.get("connections", 1)
servers = [Server(entry, {{"elicitation": {{}}}}) for entry in entries]
for server in servers[:MODE.get("asking", 1)]:
    server.request("prompts/list", {{}})
    server.next += 1
    server.send({{"jsonrpc": "2.0", "id": server.next, "method": "prompts/get", "params": {{"name": "approval", "arguments": {{}}}}}})
    ask = server.read()
    with open(os.path.join(HERE, "forms.jsonl"), "a") as log:
        log.write(json.dumps(ask) + "\n")
    if "response" in MODE:
        server.send({{"jsonrpc": "2.0", "id": ask["id"], "result": MODE["response"]}})
        server.read()
if MODE.get("exit_after"):
    sys.exit(0)
time.sleep(120)
'''


def run(coroutine):
    return asyncio.run(coroutine)


class ClaudeBase(unittest.TestCase):
    def setUp(self):
        self.custody = cf.CustodyFixture()
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.repo = self.custody.repo
        self.client_dir = self.custody.custody / "claude"
        self.client_dir.mkdir()
        self.claude = self.client_dir / "claude"
        self.claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
        self.claude.chmod(0o755)
        self.mode(body=ef.review_body("clean", []).decode("utf-8"))
        self.configure()
        self.runs = []
        real = observer_module._replay_runner
        observer_module._replay_runner = lambda repo, progress, manifest: self.runner
        self.addCleanup(setattr, observer_module, "_replay_runner", real)

    def runner(self, challenge):
        self.runs.append(challenge)
        return dict(RUN_RESULT)

    def mode(self, **values):
        values.setdefault("version", VERSION)
        (self.client_dir / "mode.json").write_text(json.dumps(values))

    def configure(self, **overrides):
        values = {"claudeexecutable": str(self.claude), "claudeversion": VERSION,
                  "claudesha256": hashlib.sha256(self.claude.read_bytes()).hexdigest()}
        values.update(overrides)
        for key, value in values.items():
            ef.git(self.repo, "config", "--local", "compound-loop-native." + key, value)

    def launches(self):
        path = self.client_dir / "launches.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def control(self, allowance=1, terminal=None):
        self.event_id = self.fx.bound_event()
        return run(session_module.run_controller(self.repo, ef.PROGRESS, self.event_id, "claude", allowance, terminal=terminal))


class ProfileTests(ClaudeBase):
    def refused(self, diagnostic):
        with self.assertRaises(Refused) as caught:
            observer_module.load_native_profile(self.repo, "claude")
        self.assertEqual(caught.exception.diagnostic, diagnostic)

    def test_the_pinned_file_and_version_resolve(self):
        profile = observer_module.load_native_profile(self.repo, "claude")
        self.assertEqual((profile["executable"], profile["version"]), (str(self.claude), VERSION))

    def test_a_changed_executable_digest_blocks(self):
        self.configure(claudesha256="0" * 64)
        self.refused("native-runtime-unavailable")

    def test_a_different_reported_version_blocks(self):
        self.mode(version="2.1.279", body="x")
        self.refused("native-runtime-unavailable")

    def test_a_linked_executable_is_invalid(self):
        link = self.client_dir / "claude-link"
        link.symlink_to(self.claude)
        self.configure(claudeexecutable=str(link))
        self.refused("native-profile-invalid")

    def test_an_omp_only_profile_does_not_select_claude(self):
        for key in ("claudeexecutable", "claudeversion", "claudesha256"):
            ef.git(self.repo, "config", "--local", "--unset", "compound-loop-native." + key)
        ef.git(self.repo, "config", "--local", "compound-loop-native.ompexecutable", "/opt/omp")
        ef.git(self.repo, "config", "--local", "compound-loop-native.ompversion", "omp/18.3.0")
        self.refused("native-runtime-unavailable")


class WorkerTests(ClaudeBase):
    def test_an_observed_replay_and_body_complete_the_event(self):
        decision = self.control()
        self.assertEqual(decision, {"state": "completed", "outcome": "clean"})
        self.assertEqual(self.runs, [{"engine": "podman"}])
        row = self.fx.event(self.event_id)
        self.assertEqual(row["state"], "complete")
        authority = json.loads((self.repo / ef.SCOPE / row["authority_path"]).read_bytes())
        self.assertTrue(authority["native_profile"].startswith("claude " + VERSION + " " + str(self.claude) + " sha256:"))
        [launch] = self.launches()
        argv = launch["argv"]
        for required in ("--print", "--restricted", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(required, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertEqual(argv[-2], "--mcp-config")
        self.assertEqual(authority["native_session_ref"], "claude-session:" + argv[argv.index("--session-id") + 1])
        self.assertNotIn("PYTHONPATH", launch["env"])

    def test_a_body_without_a_replay_call_blocks_completion(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"), calls=0)
        decision = self.control()
        self.assertEqual(decision["diagnostic"], "run-observation-missing")
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_a_substituted_replay_result_is_uncorrelated(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"), forged=json.dumps({"state": "observed"}))
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_a_claimed_replay_use_without_a_relayed_call_is_uncorrelated(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"), calls=0, claimed=1)
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")
        self.assertEqual(self.runs, [])

    def test_another_session_in_the_stream_is_not_this_worker(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"), init_session="00000000-0000-4000-8000-000000000000")
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")

    def test_an_unrestricted_tool_surface_blocks(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"),
                  tools=["Read", "Grep", "Glob", "Bash", "mcp__replay__run_replay"])
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")

    def test_a_failed_result_blocks(self):
        self.mode(body="partial", subtype="error_max_budget_usd", exit=1)
        self.assertEqual(self.control()["diagnostic"], "native-worker-failed")

    def test_an_error_result_blocks_even_when_the_client_exits_cleanly(self):
        self.mode(body="partial", subtype="error_max_budget_usd")
        self.assertEqual(self.control()["diagnostic"], "native-worker-failed")

    def test_a_nonzero_exit_blocks_even_after_a_success_result(self):
        self.mode(body=ef.review_body("clean", []).decode("utf-8"), exit=3)
        self.assertEqual(self.control()["diagnostic"], "native-worker-failed")

    def test_no_grant_launches_nothing(self):
        decision = self.control(allowance=0)
        self.assertEqual(decision["diagnostic"], "native-grant-missing")
        self.assertEqual(self.launches(), [])
        self.assertIsNone(self.fx.event(self.event_id)["dispatch_receipt_path"])

    def test_an_unexpected_failure_still_returns_a_named_decision(self):
        real = observer_module._write_json

        def full(path, value):
            raise OSError(28, "No space left on device")

        observer_module._write_json = full
        self.addCleanup(setattr, observer_module, "_write_json", real)
        decision = self.control()
        self.assertEqual(decision["diagnostic"], "native-controller-failed")
        self.assertIn("No space left", decision["detail"])

    def test_codex_is_unavailable_until_its_transport_exists(self):
        self.event_id = self.fx.bound_event()
        decision = run(session_module.run_controller(self.repo, ef.PROGRESS, self.event_id, "codex", 1))
        self.assertEqual(decision["diagnostic"], "native-runtime-unavailable")
        self.assertEqual(self.launches(), [])


class TransportTests(ClaudeBase):
    """Direct transport checks inside one live session."""

    def transport(self, allowance=2, **kwargs):
        profile = observer_module.load_native_profile(self.repo, "claude")
        attempt = self.custody.custody / ("attempt-" + str(len(list(self.custody.custody.iterdir()))))
        attempt.mkdir()
        transport = observer_module.ClaudeTransport(profile, self.repo, attempt, observer_module.ClientAllowance(allowance), **kwargs)
        session = observer_module.ObserverSession(transport, self.runner)
        transport.session = session
        return transport, session

    def started_worker(self, transport, session):
        async def start():
            binding = {field: "x" for field in observer_module.BINDING_FIELDS}
            task = {"event": "e"}
            binding["task_sha256"] = observer_module.sha256_bytes(observer_module.canonical_bytes(task))
            created = await session.dispatch(binding)
            handle = created["worker_handle"]
            receipt = dict(binding, worker_handle=handle, native_session_ref=created["native_session_ref"])
            await session.activate_replay(handle, receipt)
            await session.start_worker(handle, task)
            return handle
        return run(start())

    def test_a_relay_peer_outside_the_client_is_refused(self):
        self.mode(body="x", hang=True)
        transport, session = self.transport()
        handle = self.started_worker(transport, session)
        self.addCleanup(lambda: run(transport.cancel(handle)))
        worker = transport._workers[handle]
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(worker.relay.path)
        client.sendall(b'{"op":"replay","arguments":{}}\n')
        reply = json.loads(client.makefile("rb").readline())
        client.close()
        self.assertEqual(reply, {"error": "relay-peer-ungranted"})
        self.assertEqual((worker.calls, self.runs), ([], []))

    def test_the_worker_timeout_stops_the_client(self):
        self.mode(body="x", hang=True)
        transport, session = self.transport(worker_seconds=0)
        handle = self.started_worker(transport, session)
        process = transport._workers[handle].process
        time.sleep(0.2)
        with self.assertRaises(Refused) as caught:
            run(session.wait_worker(handle))
        self.assertEqual(caught.exception.diagnostic, "native-worker-timeout")
        self.assertIsNotNone(process.poll())

    def test_a_timeout_waits_for_an_in_flight_replay_to_finish(self):
        finished = []

        def slow(challenge):
            time.sleep(1.5)
            finished.append(challenge)
            return dict(RUN_RESULT)

        self.runner = slow
        transport, session = self.transport(worker_seconds=0.5)
        handle = self.started_worker(transport, session)
        with self.assertRaises(Refused) as caught:
            while run(session.wait_worker(handle)) is None:
                time.sleep(0.1)
        self.assertEqual(caught.exception.diagnostic, "native-worker-timeout")
        self.assertEqual(finished, [{"engine": "podman"}])

    def test_every_launch_consumes_the_grant(self):
        self.mode(body="x", exit_after=True)
        transport, session = self.transport(allowance=1, terminal=lambda: True, ask_seconds=5)
        handle = self.started_worker(transport, session)
        self.addCleanup(lambda: run(transport.cancel(handle)))
        with self.assertRaises(Refused) as caught:
            run(transport.ask_user(b'{"event_id":"e"}\n'))
        self.assertEqual(caught.exception.diagnostic, "native-grant-exhausted")


class UserFormTests(ClaudeBase):
    REQUEST = b'{"event_id":"standalone:x:1","manifest_sha256":"' + b"a" * 64 + b'"}\n'

    def ask(self, terminal=True, **mode):
        mode.setdefault("body", "x")
        mode.setdefault("exit_after", True)
        self.mode(**mode)
        profile = observer_module.load_native_profile(self.repo, "claude")
        attempt = self.custody.custody / "attempt"
        attempt.mkdir(exist_ok=True)
        allowance = observer_module.ClientAllowance(1)
        transport = observer_module.ClaudeTransport(profile, self.repo, attempt, allowance,
                                                    terminal=lambda: terminal, ask_seconds=20)
        answer = run(transport.ask_user(self.REQUEST))
        return answer, allowance

    def forms(self):
        path = self.client_dir / "forms.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_an_accepted_approve_is_observed_and_bound_to_the_request(self):
        answer, _ = self.ask(response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual((answer["answer_state"], answer["answer"]), ("observed", "approve"))
        [form] = self.forms()
        self.assertEqual(form["method"], "elicitation/create")
        self.assertIn("standalone:x:1", form["params"]["message"])
        self.assertIn(hashlib.sha256(self.REQUEST).hexdigest(), form["params"]["message"])
        argv = self.launches()[0]["argv"]
        self.assertNotIn("--print", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "")

    def test_a_rejected_or_declined_form_is_declined(self):
        self.assertEqual(self.ask(response={"action": "accept", "content": {"approval": "reject"}})[0]["answer_state"], "declined")
        self.assertEqual(self.ask(response={"action": "decline"})[0]["answer_state"], "declined")

    def test_a_cancelled_or_malformed_form_is_unknown(self):
        self.assertEqual(self.ask(response={"action": "cancel"})[0]["answer_state"], "unknown")
        self.assertEqual(self.ask(response={"action": "accept", "content": {"approval": "approve", "note": "ok"}})[0]["answer_state"], "unknown")
        self.assertEqual(self.ask(response={"action": "accept", "content": {"approval": "approve"}, "comment": "ok"})[0]["answer_state"], "unknown")

    def test_answers_on_two_connections_are_ambiguous(self):
        answer, _ = self.ask(connections=2, asking=2, response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual(answer["answer_state"], "unknown")
        self.assertEqual(len(self.forms()), 2)

    def test_a_client_that_exits_without_an_answer_is_unavailable(self):
        answer, _ = self.ask()
        self.assertEqual(answer["answer_state"], "unavailable")
        self.assertEqual(len(self.forms()), 1)

    def test_no_visible_terminal_blocks_before_launch(self):
        answer, allowance = self.ask(terminal=False, response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual(answer["answer_state"], "unavailable")
        self.assertEqual((self.launches(), allowance.remaining), ([], 1))


if __name__ == "__main__":
    unittest.main()
