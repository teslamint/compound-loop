#!/usr/bin/env python3
"""Codex transport tests using a labeled native-client protocol fixture.

`FAKE_CODEX` emits the recorded 0.157.0 app-server and form-client shapes.
The live recording used for conformance came from the accepted U5 Codex chain.
It proves fixture parity, not live Codex behavior.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import custody_fixture as cf  # noqa: E402
import event_fixture as ef  # noqa: E402
from native_fixture import configure_form_directory  # noqa: E402

observer_module = ef.load("evidence_observer", "evidence_observer.py")
sys.modules["evidence_observer"] = observer_module
sys.modules["review_event_integrity"] = ef.events
session_module = ef.load("native_evidence_session", "native-evidence-session.py")
Refused = observer_module.ObserverRefused
VERSION = "0.157.0"
SERVERS = ["blender", "cua_repl", "approval-ish"]
REVIEW = b'{"schema":"review-body/v1","outcome":"actionable","finding_inventory":[]}\n\nThe predicate ignores the source.\n'
STAGES = {"setup": {"exit": 0}, "execution": {"exit": 0}, "predicate": {"exit": 0}, "cleanup": {"exit": 0}}
RUN_RESULT = {"state": "observed", "observations": STAGES, "provenance": {"executable": "/usr/bin/podman"}}

FAKE_CODEX = r'''#!{python}
import json, os, subprocess, sys, time, uuid
HERE = os.path.dirname(os.path.realpath(__file__))
MODE = json.load(open(os.path.join(HERE, "mode.json")))
argv = sys.argv[1:]
if argv == ["--version"]:
    print("codex-cli " + MODE["version"])
    sys.exit(0)
def parse(args):
    found, rest, index = {{}}, [], 0
    while index < len(args):
        if args[index] == "-c":
            key, _, value = args[index + 1].partition("=")
            found[key] = value
            index += 2
        else:
            rest.append(args[index])
            index += 1
    return found, rest

# Plugin-provided servers exist only while plugins are on; an override for one
# creates a table without a transport, which real Codex rejects at startup.
PLUGIN_SERVERS = MODE.get("plugin_servers", ["cloudflare"])
if argv[:3] == ["mcp", "list", "--json"]:
    listed, _ = parse(argv[3:])
    names = MODE["servers"] + ([] if listed.get("features.plugins") == "false" else PLUGIN_SERVERS)
    print(json.dumps([{{"name": name, "enabled": True}} for name in names]))
    sys.exit(0)
with open(os.path.join(HERE, "launches.jsonl"), "a") as log:
    log.write(json.dumps({{"argv": argv, "cwd": os.getcwd()}}) + "\n")
overrides, rest = parse(argv)
if any("mcp_servers." + name + "." in key for key in overrides for name in PLUGIN_SERVERS):
    sys.stderr.write("Error: invalid transport\n")
    sys.exit(1)

def write(value):
    value.pop("jsonrpc", None)
    if "method" in value and "id" not in value:
        value.setdefault("emittedAtMs", int(time.time() * 1000))
    sys.stdout.write(json.dumps(value) + "\n"); sys.stdout.flush()

def event(method, params):
    write({{"method": method, "params": params}})

def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None

def log(name, value):
    with open(os.path.join(HERE, name), "a") as handle:
        handle.write(json.dumps(value) + "\n")

FEATURES = ["hooks", "plugins", "memories", "multi_agent", "browser_use", "computer_use", "view_image",
            "image_generation", "skill_search", "apps", "js_repl"]

def app_server():
    thread = turn = None
    while True:
        message = read()
        if message is None:
            return
        method, params = message.get("method"), message.get("params") or {{}}
        if "id" not in message:
            continue
        reply = {{"id": message["id"]}}
        if method == "initialize":
            reply["result"] = {{"userAgent": "fake-codex", "codexHome": os.path.join(HERE, "home")}}
        elif method == "config/read":
            servers = {{name: {{"enabled": overrides.get("mcp_servers." + name + ".enabled") != "false"
                                or name == MODE.get("keep_enabled")}} for name in MODE["servers"]}}
            reply["result"] = {{"config": {{
                "features": {{name: overrides.get("features." + name) != "false" for name in FEATURES}},
                "skills": {{"include_instructions": overrides.get("skills.include_instructions") != "false" or MODE.get("keep_skills", False)}},
                "mcp_servers": servers, "web_search": overrides.get("web_search", '"live"').strip('"'),
                "project_doc_max_bytes": int(overrides.get("project_doc_max_bytes", "32768"))}},
                "layers": layers(params.get("cwd"))}}
        elif method == "thread/start":
            log("threads.jsonl", params)
            thread = str(uuid.uuid4())
            sandbox = {{"type": "readOnly", "networkAccess": False}} if params.get("sandbox") == "read-only" else {{"type": "dangerFullAccess"}}
            sources = MODE.get("sources", [os.path.join(HERE, "home", "AGENTS.md")])
            reply["result"] = {{"thread": {{"id": thread, "ephemeral": params.get("ephemeral"), "cliVersion": MODE.get("cli", MODE["version"])}},
                                "approvalPolicy": params.get("approvalPolicy"), "sandbox": sandbox, "cwd": params.get("cwd"),
                                "instructionSources": [source.replace("REPO", params.get("cwd") or "") for source in sources]}}
        elif method == "turn/start" and MODE.get("turn_error"):
            reply["error"] = {{"code": -32000, "message": "model unavailable"}}
        elif method == "turn/start":
            turn = str(uuid.uuid4())
            reply["result"] = {{"turn": {{"id": turn, "status": "inProgress"}}}}
            write(reply)
            run_turn(thread, turn)
            continue
        else:
            reply["error"] = {{"code": -32601, "message": "unsupported"}}
        write(reply)
        if method == "thread/start":
            event("thread/started", {{"thread": reply["result"]["thread"]}})

def layers(cwd):
    """A project .codex layer loads unless this cwd is marked untrusted (or MODE ignores the mark)."""
    trusted = overrides.get("projects." + json.dumps(cwd) + ".trust_level") != '"untrusted"' or MODE.get("ignore_trust")
    project = {{"name": {{"type": "project", "file": "config.toml", "profile": None}}, "version": "1", "config": {{}}}}
    user = {{"name": {{"type": "user", "file": "config.toml"}}, "version": "1", "config": {{}}}}
    return [user, project] if trusted else [user]

def item(thread, turn, value):
    event("item/completed", {{"threadId": thread, "turnId": turn, "completedAtMs": 1, "item": value}})
def started_item(thread, turn, value):
    event("item/started", {{"threadId": thread, "turnId": turn, "startedAtMs": 1, "item": value}})

def emit_initial_events(thread):
    event("account/updated", {{"authMode": "chatgpt", "planType": "plus"}})
    event("configWarning", {{"details": None, "summary": "configuration warning"}})
    event("remoteControl/status/changed", {{"environmentId": None, "installationId": "fixture", "serverName": "codex", "status": "connected"}})
    event("warning", {{"message": "warning", "threadId": thread}})
    event("thread/status/changed", {{"threadId": thread, "status": {{"type": "active", "activeFlags": []}}}})


def run_turn(thread, turn):
    event("turn/started", {{"threadId": thread, "turn": {{"id": turn, "status": "inProgress"}}}})
    emit_initial_events(thread)
    for item_type in ("userMessage", "reasoning", "commandExecution"):
        item_shape = {{"type": item_type, "id": "fixture"}}
        started_item(thread, turn, item_shape)
        item(thread, turn, item_shape)
    event("item/commandExecution/outputDelta", {{"itemId": "command", "threadId": thread, "turnId": turn, "delta": "output"}})
    event("thread/tokenUsage/updated", {{"threadId": thread, "turnId": turn}})
    event("account/rateLimits/updated", {{}})

    for index in range(MODE.get("calls", 1)):
        call = "call-" + str(index)
        started_item(thread, turn, {{"type": "dynamicToolCall", "id": call}})
        write({{"jsonrpc": "2.0", "id": 100 + index, "method": "item/tool/call",
               "params": {{"callId": call, "tool": "run_replay", "threadId": thread,
                          "turnId": MODE.get("call_turn", turn), "arguments": MODE.get("arguments", {{}})}}}})
        response = read()
        content = (response.get("result") or {{}}).get("contentItems")
        item(thread, turn, {{"type": "dynamicToolCall", "id": call, "tool": "run_replay", "status": "completed",
                           "arguments": {{}}, "contentItems": MODE.get("forged", content)}})
    for index in range(MODE.get("claimed", 0)):
        item(thread, turn, {{"type": "dynamicToolCall", "id": "claimed", "tool": "run_replay", "status": "completed",
                           "arguments": {{}}, "contentItems": [{{"type": "inputText", "text": "{{}}"}}]}})
    if MODE.get("foreign"):
        item("00000000-0000-4000-8000-000000000000", turn, {{"type": "agentMessage", "id": "msg-0", "text": "other"}})
    if MODE.get("hang"):
        time.sleep(120)
    started_item(thread, turn, {{"type": "agentMessage", "id": "msg-1"}})
    event("item/agentMessage/delta", {{"threadId": thread, "turnId": turn, "itemId": "msg-1", "delta": MODE["body"]}})
    item(thread, turn, {{"type": "agentMessage", "id": "msg-1", "text": MODE["body"]}})
    write({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"threadId": thread, "turn": {{"id": turn, "status": MODE.get("status", "completed")}}}}}})

class Server(object):
    def __init__(self):
        command = json.loads(overrides["mcp_servers.approval.command"])
        args = json.loads(overrides["mcp_servers.approval.args"])
        self.process = subprocess.Popen([command] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.next = 0
        self.request("initialize", {{"protocolVersion": "2025-06-18",
                                    "capabilities": {{"elicitation": {{"form": {{}}, "url": {{}}}},
                                                     "experimental": {{"codex/auth-change": {{}}}},
                                                     "extensions": {{"openai/elicitation": {{}}}}}},
                                    "clientInfo": {{"name": "codex-mcp-client", "title": "Codex", "version": MODE["version"]}}}})
        self.send({{"jsonrpc": "2.0", "method": "notifications/initialized"}})
    def send(self, value):
        self.process.stdin.write((json.dumps(value) + "\n").encode()); self.process.stdin.flush()
    def request(self, method, params):
        self.next += 1
        self.send({{"jsonrpc": "2.0", "id": self.next, "method": method, "params": params}})
        return self.read()
    def read(self):
        return json.loads(self.process.stdout.readline())

if rest[:1] == ["app-server"]:
    app_server()
    sys.exit(0)
servers = [Server() for _ in range(MODE.get("connections", 1))]
for server in servers[:MODE.get("asking", 1)]:
    log("tool-lists.jsonl", server.request("tools/list", {{}}))
    server.next += 1
    server.send({{"jsonrpc": "2.0", "id": server.next, "method": "tools/call", "params": {{"name": "request_approval", "arguments": {{}}}}}})
    ask = server.read()
    log("forms.jsonl", ask)
    if "response" in MODE:
        server.send({{"jsonrpc": "2.0", "id": ask["id"], "result": MODE["response"]}})
        log("tool-results.jsonl", server.read())
if MODE.get("exit_after"):
    sys.exit(0)
time.sleep(120)
'''


def run(coroutine):
    return asyncio.run(coroutine)


class CodexBase(unittest.TestCase):
    def setUp(self):
        self.custody = cf.CustodyFixture()
        self.addCleanup(self.custody.close)
        self.fx = self.custody.fx
        self.repo = self.custody.repo
        self.client_dir = self.custody.custody / "codex"
        self.client_dir.mkdir()
        self.codex = self.client_dir / "codex"
        self.codex.write_text(FAKE_CODEX.format(python=sys.executable))
        self.codex.chmod(0o755)
        self.mode()
        for key, value in (("codexexecutable", str(self.codex)), ("codexversion", VERSION),
                           ("codexsha256", hashlib.sha256(self.codex.read_bytes()).hexdigest())):
            ef.git(self.repo, "config", "--local", "compound-loop-native." + key, value)
        self.form = configure_form_directory(ef.git, self.repo, self.custody.custody)
        self.runs = []
        real = observer_module._replay_runner
        observer_module._replay_runner = lambda repo, progress, manifest: self.runner
        self.addCleanup(setattr, observer_module, "_replay_runner", real)

    def runner(self, challenge):
        self.runs.append(challenge)
        return dict(RUN_RESULT)

    def mode(self, **values):
        values.setdefault("version", VERSION)
        values.setdefault("servers", SERVERS)
        values.setdefault("body", ef.review_body("clean", []).decode("utf-8"))
        (self.client_dir / "mode.json").write_text(json.dumps(values))

    def logged(self, name):
        path = self.client_dir / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def control(self, allowance=1):
        self.event_id = self.fx.bound_event()
        return run(session_module.run_controller(self.repo, ef.PROGRESS, self.event_id, "codex", allowance))

    def overrides(self, argv):
        return [argv[index + 1] for index, value in enumerate(argv) if value == "-c"]


class ProfileTests(CodexBase):
    def test_the_pinned_codex_resolves(self):
        profile = observer_module.load_native_profile(self.repo, "codex")
        self.assertEqual((profile["executable"], profile["version"]), (str(self.codex), VERSION))

    def test_a_different_reported_version_blocks(self):
        self.mode(version="0.156.1")
        with self.assertRaises(Refused) as caught:
            observer_module.load_native_profile(self.repo, "codex")
        self.assertEqual(caught.exception.diagnostic, "native-runtime-unavailable")


class WorkerTests(CodexBase):
    def test_an_observed_replay_and_agent_message_complete_the_event(self):
        decision = self.control()
        self.assertEqual((decision["state"], decision["outcome"]), ("accepted", "clean"))
        self.assertEqual(self.runs, [{"engine": "podman"}])
        row = self.fx.event(self.event_id)
        authority = json.loads((self.repo / ef.SCOPE / row["authority_path"]).read_bytes())
        self.assertTrue(authority["native_profile"].startswith("codex " + VERSION + " " + str(self.codex) + " sha256:"))
        [thread] = self.logged("threads.jsonl")
        self.assertEqual((thread["ephemeral"], thread["sandbox"], thread["approvalPolicy"]), (True, "read-only", "never"))
        self.assertEqual([tool["name"] for tool in thread["dynamicTools"]], ["run_replay"])
        self.assertEqual(thread["cwd"], str(self.repo))
        [launch] = self.logged("launches.jsonl")
        self.assertEqual(launch["argv"][:3], ["app-server", "--listen", "stdio://"])
        overrides = self.overrides(launch["argv"])
        for name in SERVERS:
            self.assertIn("mcp_servers." + name + ".enabled=false", overrides)
        self.assertIn("features.hooks=false", overrides)

    def test_a_body_without_a_replay_call_blocks_completion(self):
        self.mode(calls=0)
        self.assertEqual(self.control()["diagnostic"], "run-observation-missing")
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_a_substituted_tool_result_is_uncorrelated(self):
        self.mode(forged=[{"type": "inputText", "text": json.dumps({"state": "observed"})}])
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")
        self.assertEqual(self.fx.event(self.event_id)["state"], "started")

    def test_a_claimed_tool_item_without_a_call_is_uncorrelated(self):
        self.mode(calls=0, claimed=1)
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")
        self.assertEqual(self.runs, [])

    def test_a_call_bound_to_another_turn_never_runs_replay(self):
        self.mode(call_turn="00000000-0000-4000-8000-000000000000")
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")
        self.assertEqual(self.runs, [])

    def test_a_server_that_stays_enabled_blocks_before_the_thread(self):
        self.mode(keep_enabled="cua_repl")
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")
        self.assertEqual(self.logged("threads.jsonl"), [])

    def test_another_thread_in_the_stream_is_uncorrelated(self):
        self.mode(foreign=True)
        self.assertEqual(self.control()["diagnostic"], "native-output-uncorrelated")

    def test_a_repository_instruction_file_is_not_fresh_context(self):
        self.mode(sources=["REPO/AGENTS.md"])
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")

    def test_the_operator_global_instruction_file_is_allowed(self):
        self.mode(sources=[str(self.client_dir / "home" / "AGENTS.md")])
        self.assertEqual(self.control()["state"], "accepted")

    def test_loaded_skill_instructions_block(self):
        self.mode(keep_skills=True)
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")
        self.assertEqual(self.logged("threads.jsonl"), [])

    def test_a_rejected_turn_start_fails_without_waiting_for_the_watchdog(self):
        self.mode(turn_error=True)
        started = time.monotonic()
        self.assertEqual(self.control()["diagnostic"], "native-worker-failed")
        self.assertLess(time.monotonic() - started, 30)

    def test_a_trusted_project_config_layer_blocks(self):
        self.mode(ignore_trust=True)
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")
        self.assertEqual(self.logged("threads.jsonl"), [])

    def test_a_failed_turn_blocks(self):
        self.mode(status="failed")
        self.assertEqual(self.control()["diagnostic"], "native-worker-failed")

    def test_a_different_client_version_in_the_thread_blocks(self):
        self.mode(cli="0.155.1")
        self.assertEqual(self.control()["diagnostic"], "native-controls-unavailable")

    def test_the_worker_launch_consumes_the_grant(self):
        profile = observer_module.load_native_profile(self.repo, "codex")
        attempt = self.custody.custody / "attempt"
        attempt.mkdir()
        allowance = observer_module.ClientAllowance(1)
        transport = observer_module.CodexTransport(profile, self.repo, attempt, allowance, terminal=lambda: True)
        created = run(transport.create_worker({}))
        self.addCleanup(lambda: run(transport.cancel(created["handle"])))
        self.assertEqual(allowance.remaining, 0)
        with self.assertRaises(Refused) as caught:
            run(transport.ask_user(b'{"event_id":"e"}\n', REVIEW))
        self.assertEqual(caught.exception.diagnostic, "native-grant-exhausted")

    def test_no_grant_launches_nothing(self):
        self.assertEqual(self.control(allowance=0)["diagnostic"], "native-grant-missing")
        self.assertEqual(self.logged("launches.jsonl"), [])

    def test_the_worker_timeout_stops_the_app_server(self):
        self.mode(hang=True)
        self.event_id = self.fx.bound_event()
        profile = observer_module.load_native_profile(self.repo, "codex")
        attempt = self.custody.custody / "attempt"
        attempt.mkdir()
        transport = observer_module.CodexTransport(profile, self.repo, attempt, observer_module.ClientAllowance(1), worker_seconds=1)
        session = observer_module.ObserverSession(transport, self.runner)
        transport.session = session

        async def drive():
            binding = {field: "x" for field in observer_module.BINDING_FIELDS}
            task = {"event": "e"}
            binding["task_sha256"] = observer_module.sha256_bytes(observer_module.canonical_bytes(task))
            created = await session.dispatch(binding)
            handle = created["worker_handle"]
            await session.activate_replay(handle, dict(binding, worker_handle=handle, native_session_ref=created["native_session_ref"]))
            await session.start_worker(handle, task)
            while await session.wait_worker(handle) is None:
                await asyncio.sleep(0.1)

        with self.assertRaises(Refused) as caught:
            run(drive())
        self.assertEqual(caught.exception.diagnostic, "native-worker-timeout")
        worker = next(iter(transport._workers.values()))
        self.assertIsNotNone(worker.server.process.poll())


class UserFormTests(CodexBase):
    REQUEST = b'{"event_id":"standalone:x:1","manifest_sha256":"' + b"b" * 64 + b'"}\n'

    def ask(self, **mode):
        mode.setdefault("exit_after", True)
        self.mode(**mode)
        profile = observer_module.load_native_profile(self.repo, "codex")
        attempt = self.custody.custody / "attempt"
        attempt.mkdir(exist_ok=True)
        transport = observer_module.CodexTransport(profile, self.repo, attempt, observer_module.ClientAllowance(1),
                                                   terminal=lambda: True, ask_seconds=20)
        return run(transport.ask_user(self.REQUEST, REVIEW))

    def test_the_tool_triggered_form_is_observed_and_bound_to_the_request(self):
        answer = self.ask(response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual((answer["answer_state"], answer["answer"]), ("observed", "approve"))
        [form] = self.logged("forms.jsonl")
        self.assertIn(hashlib.sha256(self.REQUEST).hexdigest(), form["params"]["message"])
        self.assertIn(REVIEW.decode("utf-8").rstrip("\n"), form["params"]["message"])
        [tools] = self.logged("tool-lists.jsonl")
        self.assertEqual([tool["name"] for tool in tools["result"]["tools"]], ["request_approval"])
        argv = self.logged("launches.jsonl")[0]["argv"]
        overrides = self.overrides(argv)
        self.assertIn("mcp_servers.approval.enabled=true", overrides)
        for name in SERVERS:
            self.assertIn("mcp_servers." + name + ".enabled=false", overrides)
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        for feature in ("shell_tool", "unified_exec"):
            self.assertIn("features." + feature + "=false", overrides)
        self.assertIn("projects." + json.dumps(str(self.repo)) + '.trust_level="untrusted"', overrides)

    def test_the_form_client_runs_in_the_empty_form_directory(self):
        # Measured live on 0.157.0: the untrusted-project override did not stop the trust screen in the repository.
        self.assertEqual(self.ask(response={"action": "accept", "content": {"approval": "approve"}})["answer_state"], "observed")
        [launch] = [entry for entry in self.logged("launches.jsonl") if "app-server" not in entry["argv"]]
        self.assertEqual(launch["cwd"], str(self.form))

    def test_a_second_idle_connection_does_not_make_one_answer_ambiguous(self):
        answer = self.ask(connections=2, asking=1, response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual(answer["answer_state"], "observed")

    def test_answers_on_two_connections_are_unknown(self):
        answer = self.ask(connections=2, asking=2, response={"action": "accept", "content": {"approval": "approve"}})
        self.assertEqual(answer["answer_state"], "unknown")

    def test_a_declined_form_is_declined(self):
        self.assertEqual(self.ask(response={"action": "decline"})["answer_state"], "declined")


if __name__ == "__main__":
    unittest.main()
