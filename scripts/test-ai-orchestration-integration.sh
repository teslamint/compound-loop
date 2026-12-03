#!/usr/bin/env bash
# Structural contract for the optional ai-orchestration phase runtime.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL="$ROOT/skills/release-loop/SKILL.md"
CONTRACT="$ROOT/skills/release-loop/references/ai-orchestration-runtime.md"
FAIL=0

fail() {
  echo "FAIL: [ai-orchestration-integration] $1"
  FAIL=1
}

grep -Fq 'read `references/ai-orchestration-runtime.md`' "$SKILL" \
  || fail "release-loop does not route selected runtime dispatches to the contract"

for required in \
  'ai-orchestration-phase <request-path> --repo . --skill-root "$release_loop_skill_root/../.." --model codex --timeout-seconds 900' \
  'compound-loop-phase-request/v1' \
  'compound-loop-phase-result/v1' \
  '"mode:agent"' \
  'pins an ephemeral Codex `workspace-write` sandbox' \
  'started review under the same event ID and result path' \
  'The selected `progress.md` remains lifecycle authority' \
  'absent result degrades to the ordinary dispatch tier'
do
  grep -Fq "$required" "$CONTRACT" \
    || fail "runtime contract missing: $required"
done

python3 - "$CONTRACT" <<'PY' || FAIL=1
import json
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
matches = re.findall(r"```json\n(.*?)\n```", text, re.S)
if len(matches) != 1:
    print("FAIL: [ai-orchestration-integration] expected one JSON request example")
    raise SystemExit(1)
request = json.loads(matches[0])
expected = {
    "schema",
    "phase",
    "progress_path",
    "skill_path",
    "arguments",
    "artifacts",
    "result_path",
}
if set(request) != expected:
    print("FAIL: [ai-orchestration-integration] request example shape drift")
    raise SystemExit(1)
artifact = request["artifacts"]
if len(artifact) != 1 or set(artifact[0]) != {"role", "path", "sha256", "bytes"}:
    print("FAIL: [ai-orchestration-integration] artifact reference shape drift")
    raise SystemExit(1)
print("ok:   ai-orchestration request example has the closed v1 shape")
PY

if [[ "$FAIL" -ne 0 ]]; then
  exit 1
fi

echo "ok:   optional ai-orchestration runtime is path-only and fail-closed"
