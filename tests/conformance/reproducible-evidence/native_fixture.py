"""Shared labeled protocol fixtures for the native transport tests.

`FAKE_CLAUDE` is a protocol fixture for the Claude CLI, not a native client. It
really starts the MCP servers named by --mcp-config and speaks JSON-RPC to them,
so the relay, peer check, and correlation run for real. Its behavior comes from
`mode.json` next to it. It proves no live behavior.
"""

FAKE_CLAUDE = r'''#!{python}
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.realpath(__file__))
MODE = json.load(open(os.path.join(HERE, "mode.json")))
argv = sys.argv[1:]
if argv == ["--version"]:
    print(MODE["version"] + " (Claude Code)")
    sys.exit(0)
with open(os.path.join(HERE, "launches.jsonl"), "a") as log:
    log.write(json.dumps({{"argv": argv, "env": dict(os.environ), "cwd": os.getcwd()}}) + "\n")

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
          "mcp_servers": MODE.get("mcp_servers", [{{"name": "replay", "status": "connected", "source": "dynamic"}}])}})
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


def configure_form_directory(git, repo, custody):
    """Point the native profile at an empty form directory outside the repository."""
    form = custody / "form"
    form.mkdir(exist_ok=True)
    git(repo, "config", "--local", "compound-loop-native.formdirectory", str(form))
    return form
