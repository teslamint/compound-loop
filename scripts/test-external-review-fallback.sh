#!/usr/bin/env bash
# Fixture tests for skills/shipping/scripts/external-review-state.py.
#
# Every adapter and host command crosses a local shim. No test reaches the
# network, invokes the real CodeRabbit CLI, or calls gh.
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$ROOT/skills/shipping/scripts/external-review-state.py"
PUBLISHER="$ROOT/skills/implementing/scripts/phase-artifact-integrity.py"
FIXTURE="$(mktemp -d "${TMPDIR:-/tmp}/erf.XXXXXX")"
if [ "${ERF_KEEP:-0}" = 1 ]; then trap 'echo KEPT $FIXTURE' EXIT; else trap 'rm -rf "$FIXTURE"' EXIT; fi

PLAN_REL="docs/plans/fixture-plan.md"
ARTIFACT_ROOT=".release-loop/runs/fixture-plan"
PROGRESS="$ARTIFACT_ROOT/progress.md"

mock_bin="$FIXTURE/shims"
DATA="$FIXTURE/data"
solo_bin="$FIXTURE/solo-bin"
mkdir -p "$mock_bin" "$DATA" "$solo_bin"

NOW="$(date -u +%Y-%m-%dT%H:00:00Z)"

PYTHON="$(python3 -c 'import sys; print(sys.executable)')"
LN_SOURCES="$(command -v ln)"

case_total=0
failure_total=0
current_case=""
case_ok=1
captured_stdout=""
captured_stderr=""
captured_status=0


fail_case() { case_ok=0; printf 'FAIL %s: %s\n' "$current_case" "$*" >&2; failure_total=$((failure_total + 1)); }
start_case() { current_case="$1"; case_ok=1; captured_stdout=""; captured_stderr=""; }
finish_case() {
  case_total=$((case_total + 1))
  if [ "$case_ok" -eq 1 ]; then
    printf 'PASS %s\n' "$current_case"
  fi
}

assert_equal() {
  if [ "$1" != "$2" ]; then fail_case "$3: expected [$1] got [$2]"; fi
}

assert_contains() {
  case "$1" in
    *"$2"*) : ;;
    *) fail_case "$3: [$2] absent" ;;
  esac
}

assert_absent() {
  case "$1" in
    *"$2"*) fail_case "$3: [$2] unexpectedly present" ;;
    *) : ;;
  esac
}

json_field() {
  "$PYTHON" -c 'import json,sys
try:
    cur = json.loads(sys.stdin.read())
except ValueError:
    print("")
    raise SystemExit(0)
for part in sys.argv[1].split("."):
    cur = cur[int(part)] if isinstance(cur, list) else (cur or {}).get(part)
print("" if cur is None else cur)' "$1" <<<"$2"
}



link_tool() {
  local tool="$1" found
  found="$(command -v "$tool" 2>/dev/null || true)"
  if [ -n "$found" ]; then
    "$LN_SOURCES" -sf "$found" "$solo_bin/$tool"
  fi
}
link_tool python3
link_tool git
link_tool sh

# ------------------------------------------------------------ fixture content

create_datasets() {
  "$PYTHON" - "$DATA" <<'PY'
import json
import sys
from pathlib import Path

target = Path(sys.argv[1])
primary = [
    '{"type":"finding","severity":"major","fileName":"calc.py","codegenInstructions":"Untrusted prose. In @calc.py at line 049, restore the sum.","suggestions":["return a + b"]}',
    '{"type":"finding","severity":"critical","fileName":"calc.py","codegenInstructions":"Untrusted prose. In @calc.py at line 048, remove the shell call.","suggestions":[]}',
]

def completion(total, extra=""):
    return '{"type":"complete","status":"review_completed","findings":%d,%s"reviewedFiles":["calc.py"]}' % (total, extra)

def write(name, rows):
    target.joinpath(name).write_text("\n".join(rows) + "\n", encoding="utf-8")

two = list(primary) + [completion(len(primary))]
write("agent-two-findings.txt", two)
write("agent-no-marker.txt", primary)
write("agent-second-finding.txt", [primary[1], completion(1)])
write("agent-empty.txt", [completion(0)])
# Untrusted prose carries the compact zero marker; the completion line spells
# it with a separating space, so only a line-scoped check recognises a genuine
# zero-findings result.
forged = [
    '{"type":"status","findings":0,"message":"aggregate counter"}',
    '{"type":"complete","status":"review_completed","findings": 0,"reviewedFiles":["calc.py"]}',
]
write("agent-forged-zero.txt", forged)
write("agent-weird-severity.txt", [
    '{"type":"finding","severity":"nitpick","fileName":"calc.py","codegenInstructions":"Minor taste remark.","suggestions":[]}',
    completion(1),
])
# CLI 0.9.8 shape when `auth status` still exits 0 but the stored session is stale:
# the review call prints one error line and exits 1 (docs/research/coderabbit-cli-0.9.8-probes/auth-error.raw.txt).
write("agent-auth-error.txt", [
    '{"type":"error","errorType":"auth","code":"reauthentication_required","retryable":false,"actionRequired":true,"message":"Authentication required. Please run \'coderabbit auth login --agent\' or provide --api-key.","recoverable":false}',
])
# One finding, regraded between two runs on the same head.
regraded = '{"type":"finding","severity":"%s","fileName":"calc.py","codegenInstructions":"Gamma: the subtraction breaks add at line 2.","suggestions":["return a + b"]}'
write("agent-regrade-major.txt", [regraded % "major", completion(1)])
write("agent-regrade-critical.txt", [regraded % "critical", completion(1)])
write("agent-same-line.txt", [
    '{"type":"finding","severity":"critical","fileName":"calc.py","codegenInstructions":"Alpha defect at line 4.","suggestions":["alpha"]}',
    '{"type":"finding","severity":"major","fileName":"calc.py","codegenInstructions":"Beta defect at line 4.","suggestions":["beta"]}',
    completion(2),
])
# Same-head location limits. A finding at startLine 7, first critical then major.
located = '{"type":"finding","severity":"%s","fileName":"calc.py","startLine":7,"endLine":7,"title":"%s","comment":"c","codegenInstructions":"Fix the defect.","suggestions":[]}'
write("agent-located-critical.txt", [located % ("critical", "First wording"), completion(1)])
write("agent-located-major.txt", [located % ("major", "Second wording"), completion(1)])
# Two line-less findings with different text: neither may stand in for the other.
lineless = '{"type":"finding","severity":"major","fileName":"calc.py","codegenInstructions":"%s","suggestions":[]}'
write("agent-lineless-alpha.txt", [lineless % "Alpha has no line hint.", completion(1)])
write("agent-lineless-beta.txt", [lineless % "Beta has no line hint.", completion(1)])
# Two findings on one line at different grades, major listed first, reworded between runs.
mixed = '{"type":"finding","severity":"%s","fileName":"calc.py","startLine":3,"endLine":3,"title":"%s","comment":"c","codegenInstructions":"%s","suggestions":[]}'
write("agent-mixed-grade-a.txt", [mixed % ("major", "Prints output", "Remove the print."), mixed % ("critical", "Shell call", "Remove the shell call."), completion(2)])
write("agent-mixed-grade-b.txt", [mixed % ("major", "Unwanted output", "Drop the output."), mixed % ("critical", "Runs a shell", "Avoid os.system."), completion(2)])
# The same pair with critical listed first, to show the match does not depend on order.
write("agent-mixed-grade-a-rev.txt", [mixed % ("critical", "Shell call", "Remove the shell call."), mixed % ("major", "Prints output", "Remove the print."), completion(2)])
write("agent-mixed-grade-b-rev.txt", [mixed % ("critical", "Runs a shell", "Avoid os.system."), mixed % ("major", "Unwanted output", "Drop the output."), completion(2)])
# Negative: two criticals earlier, a critical and a major in the rerun. Same row count, one grade lower.
write("agent-two-critical.txt", [mixed % ("critical", "Shell call", "Remove the shell call."), mixed % ("critical", "Eval call", "Remove eval."), completion(2)])
PY
}

create_shims() {
  "$PYTHON" - "$mock_bin" "$PYTHON" <<'PY'
import os
import sys
from pathlib import Path

shims = Path(sys.argv[1])
python_bin = sys.argv[2]
healthy = "0"
broken = "1"

cr = '''#!/usr/bin/env bash
if [ -n "${ERF_CALL_LOG:-}" ]; then
  case "$1 ${2:-}" in
    "review --help") printf '%%s\\n' "coderabbit review --help" >> "$ERF_CALL_LOG" ;;
    "review "*) printf '%%s\\n' "coderabbit review" >> "$ERF_CALL_LOG" ;;
    *) printf 'coderabbit %%s\\n' "$1" >> "$ERF_CALL_LOG" ;;
  esac
fi
if [ "$1" = "auth" ]; then exit "${CODERABBIT_SHIM_AUTH_EXIT:-%(healthy)s}"; fi
if [ "$1" = "--version" ]; then printf '%%s\\n' "${CODERABBIT_SHIM_VERSION:-0.9.8}"; exit %(healthy)s; fi
if [ "$1" = "review" ] && [ "$2" = "--help" ]; then printf '%%s\\n' "--agent   Emit structured findings for agents"; exit %(healthy)s; fi
if [ "$1" = "review" ]; then
  if [ -n "${CODERABBIT_SHIM_FIXTURE:-}" ]; then cat "$CODERABBIT_SHIM_FIXTURE"; fi
  if [ -n "${CODERABBIT_SHIM_HANG:-}" ]; then printf '%%s\\n' "partial diagnostic before hang" >&2; exec sleep "$CODERABBIT_SHIM_HANG"; fi
  exit "${CODERABBIT_SHIM_EXIT:-%(healthy)s}"
fi
exit %(broken)s
''' % {"healthy": healthy, "broken": broken}

gh = '''#!/usr/bin/env bash
if [ -n "${ERF_CALL_LOG:-}" ]; then printf 'gh %%s %%s\\n' "$1" "$2" >> "$ERF_CALL_LOG"; fi
if [ "$1" = "repo" ] && [ "$2" = "view" ]; then
  if [ -n "${ERF_REPO_VIEW_EXIT:-}" ]; then printf '%%s\\n' "repo view failed" >&2; exit "$ERF_REPO_VIEW_EXIT"; fi
  printf '%%s\\n' "${ERF_REPO_VISIBILITY:-PUBLIC}"
  exit %(healthy)s
fi
if [ -n "${ERF_PR_HEAD:-}" ]; then
  current_sha="$ERF_PR_HEAD"
else
  current_sha="$(git -C "$ERF_TARGET_REPO" rev-parse HEAD)" || exit %(broken)s
fi
printf '{"headRefOid":"%%s","baseRefName":"main"}\\n' "$current_sha"
exit %(healthy)s
''' % {"healthy": healthy, "broken": broken}

for name, body in (("coderabbit", cr), ("gh", gh)):
    path = shims / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
PY
}

# -------------------------------------------------------------- fixture repos

template_repo="$FIXTURE/primordial"
origin_bank="$FIXTURE/origin-bank.git"

create_template() {
  mkdir -p "$template_repo/docs/plans"
  git -C "$template_repo" init -q -b main
  git -C "$template_repo" config user.name fixture
  git -C "$template_repo" config user.email fixture@example.invalid
  git -C "$template_repo" config commit.gpgsign false
  git -C "$template_repo" config core.autocrlf false
  git -C "$template_repo" config core.safecrlf false
  printf -- '---\nschema: plan/v1\nstatus: approved\n---\n# Fixture plan\n' > "$template_repo/$PLAN_REL"
  printf 'def add(left, right):\n    return left + right\n' > "$template_repo/calculator.py"
  printf 'fixture\n' > "$template_repo/README.md"
  printf '.release-loop/\n' > "$template_repo/.gitignore"
  git -C "$template_repo" add -A
  git -C "$template_repo" commit -qm 'fixture base'
  git clone -q --bare "$template_repo" "$origin_bank"
}

add_origin() {
  local repo="$1"
  git -C "$repo" remote add origin "$origin_bank"
  git -C "$repo" fetch -q origin
}

clone_repository() {
  # clone_repository NAME [moving]
  local slug="$1" mobility="${2:-steady}"
  local repository="$FIXTURE/$slug"
  cp -R "$template_repo" "$repository"
  add_origin "$repository"
  if [ "$mobility" = "moving" ]; then
    printf 'def add(left, right):\n    return left - right\n' > "$repository/calculator.py"
    git -C "$repository" add -A
    git -C "$repository" commit -qm 'introduce defect'
  fi
  "$PYTHON" "$PUBLISHER" initialize --repo "$repository" --plan "$PLAN_REL" >/dev/null || { printf 'clone_repository failed for %s\n' "$slug" >&2; return 1; }
  if [ ! -f "$repository/$PROGRESS" ]; then printf 'clone_repository left no ledger for %s\n' "$slug" >&2; fi
  printf '%s' "$repository"
}

advance_repository() {
  local repository="$1" label="$2"
  printf 'def add(left, right):\n    return left - right  # %s\n' "$label" > "$repository/calculator.py"
  git -C "$repository" add -A
  git -C "$repository" commit -qm "$label"
}

drop_last_commit() {
  git -C "$1" reset --hard -q HEAD~
}

current_head() { git -C "$1" rev-parse HEAD; }
previous_head() { git -C "$1" rev-parse HEAD~; }


seed_wait_rows() {
  # seed_wait_rows ESTATE HEAD HOWMANY LATEST_AGE GAP
  "$PYTHON" - "$1/$PROGRESS" "$2" "$NOW" "$3" "$4" "$5" <<'PY'
import sys
from datetime import datetime, timedelta

book, current_sha, now, count, latest, gap = sys.argv[1:]
moment = datetime.fromisoformat(now.replace("Z", "+00:00"))
rows = []
for index in range(int(count)):
    age = int(latest) + index * int(gap)
    stamp = (moment - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
    rows.append(
        "- %s ship: external-review \u2014 reviewer=fixture; reviews=0; threads=0; "
        "status=QUEUED; bucket=pending; attempts=%d; pr_head=%s; decision=wait"
        % (stamp, index + 1, current_sha)
    )
with open(book, "a", encoding="utf-8") as stream:
    stream.write("\n".join(rows) + "\n")
PY
}

seed_fallback_rows() {
  # seed_fallback_rows ESTATE COUNT [EVENT_ID]: one local-fallback line per
  # index; without EVENT_ID each line names its own event.
  "$PYTHON" - "$1/$PROGRESS" "$NOW" "$2" "${3:-}" <<'PY'
import sys
from datetime import datetime, timedelta

book, now, count, shared_event = sys.argv[1:]
moment = datetime.fromisoformat(now.replace("Z", "+00:00"))
rows = []
for index in range(int(count)):
    distance = (index + 1) * 300
    stamp = (moment - timedelta(seconds=distance)).isoformat().replace("+00:00", "Z")
    event = shared_event or "standalone:external-cli:%d" % (index + 1)
    rows.append(
        "- %s ship: external-review \u2014 reviewer=fixture; reviews=0; threads=0; "
        "status=DONE; bucket=pending; attempts=2; pr_head=feedface; decision=local-fallback; "
        "adapter=coderabbit@0.9.8; evidence=e; adoption=a; event=%s"
        % (stamp, event)
    )
with open(book, "a", encoding="utf-8") as stream:
    stream.write("\n".join(rows) + "\n")
PY
}

write_decide_input() {
  # write_decide_input DESTINATION HEAD [OVERLAY_JSON_FILE]
  local destination="$1" current_sha="$2" overlay="${3:-}"
  "$PYTHON" - "$destination" "$current_sha" "$overlay" <<'PY'
import json
import sys

destination, current_sha, overlay = sys.argv[1:]
payload = {
    "fetch_exit_status": 0,
    "reviews": 0,
    "threads": 0,
    "bot_state": "QUEUED",
    "bot_bucket": "pending",
    "pr_head": current_sha,
    "local": None,
    "mode": "release-loop",
}
if overlay:
    with open(overlay, encoding="utf-8") as overlay_file:
        payload.update(json.load(overlay_file))
with open(destination, "w", encoding="utf-8") as stream:
    json.dump(payload, stream)
PY
}

run_decide() {
  # run_decide ESTATE INPUT
  local error_file="$FIXTURE/run_decide.err"
  captured_stdout="$(EXTERNAL_REVIEW_STATE_TEST_NOW=allow-deterministic-clock "$PYTHON" "$STATE" decide --repo "$1" --progress-path "$PROGRESS" --input "$2" --now "$NOW" 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
}

decision_field() { json_field "$1" "$captured_stdout"; }

assert_decision() {
  # assert_decision ESTATE INPUT CLASS DECISION REASON_OR_DASH
  run_decide "$1" "$2"
  if [ -z "$captured_stdout" ]; then fail_case "decide produced no output; stderr=$captured_stderr"; fi
  assert_equal "$3" "$(decision_field class)" "$current_case class"
  assert_equal "$4" "$(decision_field decision)" "$current_case decision"
  if [ "$5" = "-" ]; then
    assert_equal "" "$(decision_field reason)" "$current_case reason"
  else
    assert_equal "$5" "$(decision_field reason)" "$current_case reason"
  fi
}

run_adoption() {
  # run_adoption ESTATE DATASET [extra env assignments are not modelled]
  local repo="$1" dataset="$2" adapter_status="${3:-0}" error_file="$FIXTURE/adopt.err"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" CODERABBIT_SHIM_FIXTURE="$DATA/$dataset" CODERABBIT_SHIM_EXIT="$adapter_status" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
}

adopted_artifact() { json_field adoption "$captured_stdout"; }
adopted_outcome() { json_field outcome "$captured_stdout"; }
adopted_evidence() { json_field evidence "$captured_stdout"; }
adopted_finding_count() { json_field findings_count "$captured_stdout"; }

publish_event_body() {
  # publish_event_body ESTATE TAG SOURCE_TEXT
  local repo="$1" tag="$2" body="$3"
  mkdir -p "$repo/$ARTIFACT_ROOT/.tmp"
  printf '%s\n' "$body" > "$repo/$ARTIFACT_ROOT/.tmp/$tag.source"
  "$PYTHON" "$PUBLISHER" publish --repo "$repo" --progress-path "$PROGRESS" \
    --source "$ARTIFACT_ROOT/.tmp/$tag.source" \
    --target "$ARTIFACT_ROOT/reviews/events/$tag.md" >/dev/null
  "$PYTHON" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' \
    "$repo/$ARTIFACT_ROOT/reviews/events/$tag.md"
}

render_event_assets() {
  # render_event_assets ESTATE ADOPTION_REL TRANSFORMATION DIRECTORY [EVENT_ID] [RESULT_REVISION]
  # The header carries event_id (when given), the reviewed head (RESULT_REVISION,
  # default HEAD), and body_bytes/body_sha256 over the bytes after the header.
  local repo="$1" adoption_rel="$2" transformation="$3" directory="$4" event_id="${5:-}" revision="${6:-HEAD}"
  "$PYTHON" - "$repo" "$repo/$adoption_rel" "$transformation" "$directory" "$event_id" "$revision" <<'PY'
import hashlib
import json
import subprocess
import sys

repo, adoption_path, transformation, directory, event_id, revision = sys.argv[1:]
adoption = json.load(open(adoption_path, encoding="utf-8"))

ordered = []
for item in adoption["findings"]:
    ordered.append({"fingerprint": dict(item["fingerprint"]), "severity": item["severity"]})
# ERF_LANE_ALSO: space-separated other adoptions on the head whose findings the lane
# also dispositions, as decide requires when several adoptions share a head.
import os
for extra in os.environ.get("ERF_LANE_ALSO", "").split():
    for item in json.load(open(os.path.join(repo, extra), encoding="utf-8"))["findings"]:
        ordered.append({"fingerprint": dict(item["fingerprint"]), "severity": item["severity"]})

grades = {"P0": 3999, "P1": 3899, "P2": 3750, "P3": 3749}

if transformation == "drop":
    ordered = ordered[1:]
elif transformation == "downgrade":
    if ordered:
        first = ordered[0]["severity"]
        ordered[0] = {"fingerprint": ordered[0]["fingerprint"], "severity": "P2" if first == "P0" else "P3"}
elif transformation.startswith("omit"):
    index = int(transformation[len("omit"):])
    ordered = ordered[:index] + ordered[index + 1:]
elif transformation == "relabel":
    # Same path and line, different rule_id: the lane must carry the adopted
    # fingerprint through, never re-derive it.
    if ordered:
        moved = dict(ordered[0]["fingerprint"], rule_id="lane-relabelled")
        ordered[0] = {"fingerprint": moved, "severity": ordered[0]["severity"]}
elif transformation == "dedup":
    folded = {}
    order = []
    for row in ordered:
        slot = repr(sorted(row["fingerprint"].items()))
        if slot not in folded:
            folded[slot] = row
            order.append(slot)
        elif grades[row["severity"]] > grades[folded[slot]["severity"]]:
            folded[slot] = row
    ordered = [folded[key] for key in order]
elif transformation not in ("full", "results-hidden", "started", "body-downgrade", "body-foreign", "body-digest-forged", "body-length-forged", "body-unbound", "body-digest-unbound", "body-length-unbound", "relabel"):
    raise SystemExit("unknown event transformation %s" % transformation)

document_rows = [] if transformation == "results-hidden" else ordered

def inventory(rows):
    return [
        {"fingerprint": row["fingerprint"], "severity": row["severity"], "source": "fixture"}
        for row in rows
    ]

header = {
    "schema": "review-result/v1",
    "outcome": "clean" if not document_rows else "actionable",
    "finding_inventory": inventory(document_rows),
}
if event_id:
    header["event_id"] = event_id
header["reviewed_head"] = subprocess.check_output(
    ["git", "-C", repo, "rev-parse", revision], text=True
).strip()
manifest_rows = [
    {"fingerprint": row["fingerprint"], "severity": row["severity"]}
    for row in document_rows
]
if transformation == "body-downgrade":
    manifest_rows = [{"fingerprint": row["fingerprint"], "severity": "P3"} for row in manifest_rows]
elif transformation == "body-foreign":
    manifest_rows = [
        {"fingerprint": {"path": "elsewhere.py", "line": None, "rule_id": "foreign-%d" % index}, "severity": row["severity"]}
        for index, row in enumerate(manifest_rows)
    ]
body = {
    "schema": "review-body/v1",
    "outcome": "clean" if not document_rows else "actionable",
    "findings": manifest_rows,
}
body_text = json.dumps(body, separators=(",", ":")) + "\n\nFixture lane review prose.\n"
header["body_bytes"] = len(body_text.encode("utf-8"))
header["body_sha256"] = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
if transformation == "body-digest-forged":
    header["body_sha256"] = "0" * 64
elif transformation == "body-length-forged":
    header["body_bytes"] += 1
elif transformation == "body-unbound":
    del header["body_bytes"], header["body_sha256"]
elif transformation == "body-digest-unbound":
    del header["body_sha256"]
elif transformation == "body-length-unbound":
    del header["body_bytes"]
document = json.dumps(header, separators=(",", ":")) + "\n" + body_text
with open(directory + "/result.md", "w", encoding="utf-8") as stream:
    stream.write(document)
with open(directory + "/inventory.json", "w", encoding="utf-8") as stream:
    json.dump(inventory(ordered), stream)
PY
}

append_review_event() {
  # append_review_event ESTATE EVENT_ID TAG STATE DIGEST INVENTORY REL ADOPTION_REL
  "$PYTHON" - "$1" "$1/$PROGRESS" "$ARTIFACT_ROOT" "$2" "$3" "$4" "$5" "$6" "$7" <<'PY'
import hashlib
import json
import subprocess
import sys

repo, book, root, event_id, tag, state, digest, inventory_file, adoption_rel = sys.argv[1:]
reviewed_head = subprocess.check_output(
    ["git", "-C", repo, "rev-parse", "HEAD"], text=True
).strip()
adoption_digest = hashlib.sha256(open(repo + "/" + adoption_rel, "rb").read()).hexdigest()
inventory = json.load(open(inventory_file, encoding="utf-8")) if inventory_file != "-" else []
kind, subject, ordinal = event_id.split(":")
reference = "%s/reviews/events/%s.md" % (root, tag)
lines = [
    "  - id: %s" % event_id,
    "    kind: %s" % kind,
    "    subject: %s" % subject,
    "    ordinal: %s" % ordinal,
    "    state: %s" % state,
    "    reviewed_head: %s" % reviewed_head,
    "    result_path: %s" % reference,
    "    result_sha256: %s" % ("null" if digest == "-" else digest),
    "    outcome: %s" % ("null" if state == "started" else "actionable"),
    "    finding_inventory: %s" % json.dumps(inventory, separators=(",", ":")),
    "    source_review_event: null",
    "    re_review_of: null",
    "    source_adoption_path: %s" % adoption_rel,
    "    source_adoption_sha256: %s" % adoption_digest,
]
text = open(book, encoding="utf-8").read()
rows = text.splitlines()
heading = "review_events:"
try:
    seat = rows.index(heading)
except ValueError:
    seat = next(i for i, row in enumerate(rows) if row.startswith(heading + " "))
inline = rows[seat].strip() == "review_events: []"
if inline:
    rows[seat:seat + 1] = [heading] + lines
else:
    cursor = seat + 1
    while cursor < len(rows) and (rows[cursor] == "" or rows[cursor].startswith((" ", "\t"))):
        cursor += 1
    rows[cursor:cursor] = lines
open(book, "w", encoding="utf-8").write("\n".join(rows) + "\n")
PY
}

write_local_block() {
  # write_local_block DESTINATION ESTATE EVENT_ID ADOPTION_REL OPTIONS
  "$PYTHON" - "$1" "$2" "$3" "$4" "$5" "$DATA/agent-two-findings.txt" <<'PY'
import json
import sys

destination, repository, event_id, adoption_rel, options, dataset = sys.argv[1:]
options = set(options.split(",")) if options else set()
adoption = json.load(open(repository + "/" + adoption_rel, encoding="utf-8"))
locals_map = {
    "available": True,
    "exit_status": 0,
    "completion_marker": True,
    "findings_count": len(adoption["findings"]),
    "zero_findings_marker": False,
    "diff_nonempty": True,
    "pr_head": adoption["pr_head"],
    "adoption_path": adoption_rel,
    "event_id": event_id,
}
if "unavailable" in options:
    locals_map["available"] = False
if "nocount" in options:
    locals_map["findings_count"] = 0
if "nomarker" in options:
    locals_map["completion_marker"] = False
if "flatdiff" in options:
    locals_map["diff_nonempty"] = False
if "zeros" in options:
    locals_map["zero_findings_marker"] = True
    locals_map["findings_count"] = 0
if "olderhead" in options:
    locals_map["pr_head"] = "abadaba"
json.dump({"local": locals_map}, open(destination, "w", encoding="utf-8"))
PY
}

ledger_line_count() { wc -l < "$1" | tr -d ' '; }

base_repository() {
  printf '%s' "$base_repository_instance"
}

simple_classification() {
  # simple_classification NAME BUCKET REVIEWS THREADS CLASS DECISION REASON
  local test_name="$1" bucket="$2" reviews="$3" threads="$4" expected_class="$5" decision="$6" expected_reason_alt="$7"
  start_case "$test_name"
  local repo input_path
  repo="$(base_repository)"
  input_path="$FIXTURE/$test_name.input.json"
  printf '{"bot_bucket":%s,"bot_state":"FINISHED","reviews":%s,"threads":%s}' \
    "$( [ "$bucket" = "null" ] && printf 'null' || printf '"%s"' "$bucket" )" "$reviews" "$threads" > "$FIXTURE/$test_name.overlay.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/$test_name.overlay.json"
  assert_decision "$repo" "$input_path" "$expected_class" "$decision" "$expected_reason_alt"
  finish_case
}

throttle_case() {
  # throttle_case NAME PRIORS LATEST EXPECT_DECISION EXPECT_CLASS [REASON]
  local test_name="$1" prior_rows="$2" latest_age="$3" expected_decision="$4" expected_class="$5" expected_reason_alt="${6:--}"
  start_case "$test_name"
  local repo input_path current_sha before after
  repo="$(clone_repository "pendulum-$test_name" steady)"
  current_sha="$(current_head "$repo")"
  if [ "$prior_rows" -gt 0 ]; then
    seed_wait_rows "$repo" "$current_sha" "$prior_rows" "$latest_age" 91
  fi
  input_path="$FIXTURE/$test_name.input.json"
  write_decide_input "$input_path" "$current_sha"
  before="$(ledger_line_count "$repo/$PROGRESS")"
  assert_decision "$repo" "$input_path" "$expected_class" "$expected_decision" "$expected_reason_alt"
  after="$(ledger_line_count "$repo/$PROGRESS")"
  if [ "$expected_decision" = wait ]; then
    if [ "$latest_age" -lt 60 ]; then
      assert_equal "$before" "$after" "suppressed wait count"
    else
      assert_equal "$((before + 1))" "$after" "wait append count"
    fi
  else
    assert_equal "$before" "$after" "no line for non-wait"
  fi
  finish_case
}


scenario_changed_revision() {
  start_case changed-revision
  local repo input_path current_sha stale_pr_head
  repo="$(clone_repository wedge-changed steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" 23 64 78
  stale_pr_head="deadbeefdeadbeefdeadbeefdeadbeef"
  printf '{"local":{"pr_head":"%s","available":true}}' "$stale_pr_head" > "$FIXTURE/changed.overlay.json"
  input_path="$FIXTURE/changed.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/changed.overlay.json"
  assert_decision "$repo" "$input_path" stuck stale -
  finish_case
}

scenario_round_cap() {
  start_case round-cap
  local repo input_path current_sha
  repo="$(clone_repository wedge-rounds steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" 32 69 76
  seed_fallback_rows "$repo" 3
  printf '{"local":{"pr_head":"%s","available":false,"event_id":"standalone:external-cli:4"}}' "$current_sha" > "$FIXTURE/rounds.overlay.json"
  input_path="$FIXTURE/rounds.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/rounds.overlay.json"
  assert_decision "$repo" "$input_path" stuck blocked local-review-round-cap
  finish_case
}

scenario_round_cap_counts_events() {
  # Three local-fallback lines for the current event are re-evaluations of
  # one round, so they must not reach the cap.
  start_case round-cap-counts-events
  local repo input_path current_sha
  repo="$(clone_repository wedge-reevaluated steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" 32 69 76
  seed_fallback_rows "$repo" 3 standalone:external-cli:1
  printf '{"local":{"pr_head":"%s","available":false,"event_id":"standalone:external-cli:1"}}' "$current_sha" > "$FIXTURE/reevaluated.overlay.json"
  input_path="$FIXTURE/reevaluated.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/reevaluated.overlay.json"
  assert_decision "$repo" "$input_path" stuck blocked external-review-stuck-no-local-reviewer
  finish_case
}

scenario_round_cap_excludes_current_event() {
  # Three earlier events exist and the current local result belongs to the
  # third, so only two earlier rounds count and the cap must not fire.
  start_case round-cap-excludes-current-event
  local repo input_path current_sha
  repo="$(clone_repository wedge-third-round steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" 32 69 76
  seed_fallback_rows "$repo" 3
  printf '{"local":{"pr_head":"%s","available":false,"event_id":"standalone:external-cli:3"}}' "$current_sha" > "$FIXTURE/third-round.overlay.json"
  input_path="$FIXTURE/third-round.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/third-round.overlay.json"
  assert_decision "$repo" "$input_path" stuck blocked external-review-stuck-no-local-reviewer
  finish_case
}

scenario_stale_before_classification() {
  # A completed external review on a new head must still invalidate the
  # local record built for the old head.
  start_case stale-before-classification
  local repo input_path current_sha
  repo="$(clone_repository wedge-stale-complete steady)"
  current_sha="$(current_head "$repo")"
  printf '{"reviews":1,"local":{"pr_head":"0000000000000000000000000000000000000000","available":true}}' > "$FIXTURE/stale-complete.overlay.json"
  input_path="$FIXTURE/stale-complete.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/stale-complete.overlay.json"
  assert_decision "$repo" "$input_path" stuck stale -
  finish_case
}

case_declared_incomplete_outcome() {
  # adopt returns incomplete for an exit-0 run with the marker whose declared
  # finding count disagrees with the parsed lines; decide must report the
  # declared outcome, not a missing event.
  start_case declared-incomplete-outcome
  local repo input_path current_sha
  repo="$(clone_repository wedge-declared steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  printf '{"local":{"outcome":"incomplete","pr_head":"%s","available":true,"exit_status":0,"completion_marker":true,"findings_count":2,"zero_findings_marker":false,"diff_nonempty":true}}' "$current_sha" > "$FIXTURE/declared.overlay.json"
  input_path="$FIXTURE/declared.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/declared.overlay.json"
  assert_decision "$repo" "$input_path" stuck blocked local-review-incomplete
  finish_case
}

scenario_standalone() {
  start_case standalone-stuck
  local repo input_path current_sha
  repo="$(clone_repository wedge-standalone steady)"
  current_sha="$(current_head "$repo")"
  printf '{"mode":"standalone"}' > "$FIXTURE/standing.overlay.json"
  input_path="$FIXTURE/standing.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/standing.overlay.json"
  run_decide "$repo" "$input_path"
  assert_equal stuck "$(decision_field class)" "class"
  assert_equal blocked "$(decision_field decision)" "decision"
  assert_equal external-review-stuck-standalone "$(decision_field reason)" "reason"
  assert_contains "$(decision_field next)" "coderabbit review" "adapter recipe"
  finish_case
}

scenario_unknown_bucket() {
  start_case unknown-bucket
  local repo input_path
  repo="$(base_repository)"
  input_path="$FIXTURE/mystery.input.json"
  printf '{"bot_bucket":"mystery","bot_state":"WHAT"}' > "$FIXTURE/mystery.overlay.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/mystery.overlay.json"
  assert_decision "$repo" "$input_path" failed fired unknown-bucket
  finish_case
}

scenario_fetch_failed() {
  start_case fetch-failed
  local repo input_path
  repo="$(base_repository)"
  printf '{"fetch_exit_status":%s,"reviews":%s}' "1" "2" > "$FIXTURE/fetch.overlay.json"
  input_path="$FIXTURE/fetch.input.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/fetch.overlay.json"
  assert_decision "$repo" "$input_path" fetch-failed fired fetch-failed
  finish_case
}

capture_adoption() {
  # capture_adoption ESTATE DATASET -> adoption relative path or empty
  run_adoption "$1" "$2"
  SETUP_ADOPT_STATUS="$captured_status"
  SETUP_ADOPT_STDOUT="$captured_stdout"
  SETUP_ADOPT_STDERR="$captured_stderr"
  SETUP_OUTCOME="$(adopted_outcome)"
  SETUP_COUNT="$(adopted_finding_count)"
  SETUP_EVIDENCE="$(adopted_evidence)"
  SETUP_ADOPTION="$(adopted_artifact)"
  if [ "$SETUP_OUTCOME" != "match" ]; then
    SETUP_ADOPTION=""
  fi
}

make_tag() {
  # make_tag TAG INDEX
  printf '%s-%s' "$1" "$2"
}

publish_review_event() {
  # publish_review_event ESTATE TAG EVENT_ID TRANSFORMATION ADOPTION_REL [RESULT_REVISION]
  local repo="$1" event_tag="$2" event_id_arg="$3" transformation="$4" adoption_rel="$5" revision="${6:-HEAD}"
  local workspace digest
  workspace="$(mktemp -d "$FIXTURE/assets.XXXXXX")"
  render_event_assets "$repo" "$adoption_rel" "$transformation" "$workspace" "$event_id_arg" "$revision"
  # Shipping Step 7 step 5: allocate the started row bound to the adoption,
  # bind it, and only then let the lane publish its result.
  append_review_event "$repo" "$event_id_arg" "$event_tag" started - - "$adoption_rel"
  if [ -z "${ERF_SKIP_BIND:-}" ]; then bind_event "$repo" "$event_id_arg" "$adoption_rel" >/dev/null 2>&1; fi
  if [ "$transformation" != "started" ]; then
    digest="$(publish_event_body "$repo" "$event_tag" "$(cat "$workspace/result.md")")"
    edit_event_field "$repo" "$event_id_arg" state complete
    edit_event_field "$repo" "$event_id_arg" result_sha256 "$digest"
    edit_event_field "$repo" "$event_id_arg" outcome actionable
    edit_event_field "$repo" "$event_id_arg" finding_inventory "$("$PYTHON" -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8")), separators=(",", ":")))' "$workspace/inventory.json")"
  fi
  printf '%s' "$event_id_arg"
}

bind_event() {
  # bind_event ESTATE EVENT_ID ADOPTION_REL: publish the allocation binding
  # shipping Step 7 step 5 writes with the started row.
  "$PYTHON" "$STATE" bind --repo "$1" --progress-path "$PROGRESS" --event-id "$2" --adoption "$3"
}

setup_adoption() {
  # setup_adoption NICKNAME MOTION DATASET EVENT_SUFFIX TRANSFORMATION OPTIONS [RESULT_REVISION]
  local test_name="$1" mobility="$2" dataset_arg="$3" id_suffix="$4" storage_mode="$5" options="$6" revision="${7:-HEAD}"
  SETUP_REPO="$(clone_repository "arranged-$test_name" "$mobility")"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" "$dataset_arg"
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption failed for $test_name"; fi
  SETUP_TAG="$(make_tag "$test_name" event)"
  SETUP_EVENT="standalone:external-cli:$id_suffix"
  publish_review_event "$SETUP_REPO" "$SETUP_TAG" "$SETUP_EVENT" "$storage_mode" "$SETUP_ADOPTION" "$revision" >/dev/null
  SETUP_INPUT="$FIXTURE/$test_name.decision.json"
  write_local_block "$FIXTURE/$test_name.locals.json" "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_ADOPTION" "$options"
  write_decide_input "$SETUP_INPUT" "$SETUP_HEAD" "$FIXTURE/$test_name.locals.json"
}

corrupt_event_digest() {
  "$PYTHON" - "$1/$PROGRESS" <<'PY'
import sys
book = sys.argv[1]
text = open(book, encoding="utf-8").read().splitlines()
for index, row in enumerate(text):
    if row.startswith("    result_sha256:"):
        text[index] = "    result_sha256: " + "0" * 64
        break
open(book, "w", encoding="utf-8").write("\n".join(text) + "\n")
PY
}

edit_event_field() {
  # edit_event_field ESTATE EVENT_ID FIELD VALUE: rewrite one scalar of one ledger event.
  "$PYTHON" - "$1/$PROGRESS" "$2" "$3" "$4" <<'PY'
import sys

book, event_id, field, value = sys.argv[1:]
rows = open(book, encoding="utf-8").read().splitlines()
inside = False
for index, row in enumerate(rows):
    if row.startswith("  - id: "):
        inside = row == "  - id: " + event_id
        continue
    if inside and row.startswith("    %s:" % field):
        rows[index] = "    %s: %s" % (field, value)
        break
else:
    raise SystemExit("event field %s not found for %s" % (field, event_id))
open(book, "w", encoding="utf-8").write("\n".join(rows) + "\n")
PY
}

audit_adoption() {
  # audit_adoption ESTATE ADOPTION_REL RAW_REL DATASET
  "$PYTHON" - "$1/$2" "$1/$3" "$4" <<'PY'
import hashlib
import json
import re
import sys

adoption_path, raw_path, dataset = sys.argv[1:]
adoption = json.load(open(adoption_path, encoding="utf-8"))
claimed = hashlib.sha256(open(raw_path, "rb").read()).hexdigest()
problems = []
if adoption.get("raw_output_sha256") != claimed:
    problems.append("raw digest does not bind the published file")
expected = []
for line in open(dataset, encoding="utf-8"):
    line = line.strip()
    if not line.startswith('{"type":"finding"'):
        continue
    body = json.loads(line)
    prose = body.get("codegenInstructions", "")
    hint = re.search(r"at line (\d+)", prose)
    expected.append({
        "path": body.get("fileName"),
        "severity": {"critical": "P0", "major": "P1"}.get(body.get("severity"), "P1"),
        "line": int(hint.group(1)) if hint else None,
    })
got = adoption.get("findings", [])
if len(got) != len(expected):
    problems.append("inventory size %d != %d" % (len(got), len(expected)))
for mine, theirs in zip(got, expected):
    if mine.get("fingerprint", {}).get("path") != theirs["path"]:
        problems.append("path mismatch")
    if mine.get("severity") != theirs["severity"]:
        problems.append("severity mismatch")
    if mine.get("fingerprint", {}).get("line") != theirs["line"]:
        problems.append("line hint mismatch")
print("; ".join(problems))
PY
}

verify_adoption_inventory() {
  # verify_adoption_inventory ESTATE ADOPTION_REL DATASET
  local faults
  if ! faults="$(audit_adoption "$1" "$2" "${2%-adoption.json}.raw.txt" "$3")"; then
    fail_case "adoption survey failed"
    return 1
  fi
  assert_equal "" "$faults" "adoption inventory"
}

case_fallback_success() {
  start_case fallback-success
  setup_adoption victory moving agent-two-findings.txt 011 full ""
  assert_equal 0 "$SETUP_ADOPT_STATUS" "adopt exit"
  assert_equal match "$SETUP_OUTCOME" "adopt outcome"
  assert_equal 2 "$SETUP_COUNT" "findings count"
  verify_adoption_inventory "$SETUP_REPO" "$SETUP_ADOPTION" "$DATA/agent-two-findings.txt"
  if [ ! -f "$SETUP_REPO/$SETUP_EVIDENCE" ]; then fail_case "evidence record missing"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck local-fallback -
  assert_absent "waived" "$(decision_field decision)" "never waived"
  finish_case
}

case_fallback_success_zero() {
  start_case fallback-success-zero
  setup_adoption serene moving agent-empty.txt 016 full zeros
  assert_equal 0 "$SETUP_ADOPT_STATUS" "adopt exit"
  assert_equal match "$SETUP_OUTCOME" "adopt outcome"
  assert_equal 0 "$SETUP_COUNT" "findings count"
  verify_adoption_inventory "$SETUP_REPO" "$SETUP_ADOPTION" "$DATA/agent-empty.txt"
  if [ ! -f "$SETUP_REPO/$SETUP_EVIDENCE" ]; then fail_case "evidence record missing"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck local-fallback -
  assert_absent "waived" "$(decision_field decision)" "never waived"
  finish_case
}

shrinkage_case() {
  # shrinkage_case NICKNAME EVENT_SUFFIX MODE EXPECTED_REASON
  local test_name="$1" id_suffix="$2" storage_mode="$3" expected_reason="$4"
  start_case "$test_name"
  setup_adoption "$test_name" moving agent-two-findings.txt "$id_suffix" "$storage_mode" ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked "$expected_reason"
  finish_case
}

case_manifest_shrink() {
  shrinkage_case manifest-shrink-rejected 012 drop manifest-shrink
}

case_manifest_downgrade() {
  shrinkage_case manifest-downgrade-rejected 013 downgrade manifest-shrink
}

case_manifest_relabel() {
  # The same-head check compares adoptions by location; the lane check stays on the
  # full fingerprint, so a lane that re-derives a finding's rule_id is refused, and
  # by the lane check itself, not by an earlier guard.
  start_case manifest-relabel-rejected
  setup_adoption manifest-relabel-rejected moving agent-two-findings.txt 084 relabel ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-shrink
  assert_equal "the lane inventory omits or downgrades an adopted finding" "$(decision_field next)" "refused by the lane check"
  finish_case
}

case_manifest_started() {
  shrinkage_case manifest-digest-unowned-rejected 014 started manifest-digest-unowned
}

case_manifest_digest() {
  start_case manifest-digest-unowned-alt
  setup_adoption digest moving agent-two-findings.txt 015 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  corrupt_event_digest "$SETUP_REPO"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  finish_case
}

mutate_adoption() {
  # mutate_adoption REPO ADOPTION_REL OPERATION
  "$PYTHON" - "$1/$2" "$3" <<'PY'
import json
import sys

path, operation = sys.argv[1:]
document = json.load(open(path, encoding="utf-8"))
findings = document["findings"]
if operation == "severity-low":
    lowered = "P2" if findings[0]["severity"] == "P0" else "P3"
    findings[0]["severity"] = lowered
elif operation == "drop-first":
    findings = findings[1:]
elif operation == "empty":
    findings = []
else:
    raise SystemExit("unknown adoption mutation %s" % operation)
document["findings"] = findings
with open(path, "w", encoding="utf-8") as stream:
    json.dump(document, stream)
PY
}

refresh_decision_input() {
  # refresh_decision_input TEST_NAME REPO HEAD OPTIONS
  local test_name="$1" repo="$2" head="$3" options="$4"
  write_local_block "$FIXTURE/$test_name.locals.json" "$repo" "$SETUP_EVENT" "$SETUP_ADOPTION" "$options"
  "$PYTHON" - "$FIXTURE/$test_name.locals.json" "$head" <<'PY'
import json
import sys

path, head = sys.argv[1:]
payload = json.load(open(path, encoding="utf-8"))
payload["local"]["pr_head"] = head
with open(path, "w", encoding="utf-8") as stream:
    json.dump(payload, stream)
PY
  write_decide_input "$FIXTURE/$test_name.decision.json" "$head" "$FIXTURE/$test_name.locals.json"
}

case_adoption_severity_edit() {
  start_case adoption-post-publish-severity-edit
  setup_adoption amended-moving moving agent-two-findings.txt 018 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  mutate_adoption "$SETUP_REPO" "$SETUP_ADOPTION" severity-low
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  finish_case
}

case_adoption_drop_edit() {
  start_case adoption-post-publish-dropped-finding
  setup_adoption amended-dropped moving agent-two-findings.txt 019 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  mutate_adoption "$SETUP_REPO" "$SETUP_ADOPTION" drop-first
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  finish_case
}

case_adoption_empty_edit() {
  start_case adoption-post-publish-emptied-findings
  setup_adoption amended-empty moving agent-two-findings.txt 026 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  mutate_adoption "$SETUP_REPO" "$SETUP_ADOPTION" empty
  refresh_decision_input amended-empty "$SETUP_REPO" "$SETUP_HEAD" zeros
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  finish_case
}

case_adoption_head_rebinding() {
  start_case adoption-head-rebinding-rejected
  setup_adoption rebound moving agent-two-findings.txt 024 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  advance_repository "$SETUP_REPO" head-moved-after-adoption
  local successor
  successor="$(current_head "$SETUP_REPO")"
  seed_wait_rows "$SETUP_REPO" "$successor" "2" "60" "2"
  refresh_decision_input rebound "$SETUP_REPO" "$successor" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck stale -
  finish_case
}

case_result_bytes_lead() {
  start_case result-bytes-dominate-ledger-inventory
  setup_adoption concealed moving agent-two-findings.txt 025 results-hidden ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  finish_case
}

case_distinct_rule_identities() {
  start_case same-line-findings-need-distinct-rule-ids
  setup_adoption twins moving agent-same-line.txt 022 dedup ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  if ! "$PYTHON" - "$SETUP_REPO/$SETUP_ADOPTION" <<'PY'
import json
import sys

adoption = json.load(open(sys.argv[1], encoding="utf-8"))
labels = [item["fingerprint"]["rule_id"] for item in adoption["findings"]]
if len(set(labels)) != len(labels) or any(not label for label in labels):
    raise SystemExit("adopted findings do not carry distinct rule ids: %r" % labels)
PY
  then
    fail_case "rule id check exited nonzero"
    finish_case
    return
  fi
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck local-fallback -
  finish_case
}

case_same_line_partial_loss() {
  # Removing either coincident finding must still fail closed.
  local index
  for index in 0 1; do
    start_case "same-line-dropped-finding-$index-still-blocks"
    setup_adoption "twins-omit-$index" moving agent-same-line.txt "02$((3 + index))" "omit$index" ""
    seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
    assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-shrink
    finish_case
  done
}

result_guard_case() {
  # result_guard_case NAME EVENT_SUFFIX TRANSFORMATION NEXT_PHRASE
  # The header and ledger inventories list every adopted row at its adopted
  # severity; only the owned result's body bytes or their binding differ.
  local test_name="$1" id_suffix="$2" storage_mode="$3" reminder="$4"
  start_case "$test_name"
  setup_adoption "$test_name" moving agent-two-findings.txt "$id_suffix" "$storage_mode" ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "$reminder" "$(decision_field next)" "$test_name next"
  finish_case
}

case_body_manifest_downgraded() {
  result_guard_case body-manifest-downgrade-rejected 027 body-downgrade "the result header inventory disagrees with its review-body/v1 manifest"
}

case_body_manifest_foreign() {
  result_guard_case body-manifest-foreign-rows-rejected 028 body-foreign "the result header inventory disagrees with its review-body/v1 manifest"
}

case_body_digest_forged() {
  result_guard_case body-digest-mismatch-rejected 029 body-digest-forged "the result header body_sha256 does not match the bytes after the header"
}

case_body_length_forged() {
  result_guard_case body-length-mismatch-rejected 030 body-length-forged "the result header body_bytes does not match the bytes after the header"
}

case_result_of_another_event() {
  # Event 2 on head B binds event 1's owned head-A result. Both adoptions carry
  # identical fingerprints, so only the header's event binding can refuse it.
  start_case result-of-another-event-rejected
  setup_adoption borrowed moving agent-two-findings.txt 031 full ""
  local first_tag="$SETUP_TAG" first_event="$SETUP_EVENT" first_digest successor workspace
  first_digest="$(file_hash "$SETUP_REPO/$ARTIFACT_ROOT/reviews/events/$first_tag.md")"
  advance_repository "$SETUP_REPO" borrowed-head-b
  successor="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "head-B adoption failed"; fi
  workspace="$(mktemp -d "$FIXTURE/assets.XXXXXX")"
  render_event_assets "$SETUP_REPO" "$SETUP_ADOPTION" full "$workspace"
  SETUP_EVENT="standalone:external-cli:032"
  append_review_event "$SETUP_REPO" "$SETUP_EVENT" "$first_tag" complete "$first_digest" "$workspace/inventory.json" "$SETUP_ADOPTION"
  seed_wait_rows "$SETUP_REPO" "$successor" "2" "60" "2"
  refresh_decision_input borrowed "$SETUP_REPO" "$successor" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the bound result belongs to another event; publish and bind this event's own result" "$(decision_field next)" "next"
  assert_equal "$first_event" "$(decision_field result_event_id)" "result event disclosed"
  finish_case
}

case_result_reviewed_other_head() {
  # Event, adoption, and fetched head agree; only the owned result header
  # names the previous head.
  start_case result-header-head-mismatch-stale
  setup_adoption result-head moving agent-two-findings.txt 035 full "" HEAD~
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck stale -
  assert_equal "$(previous_head "$SETUP_REPO")" "$(decision_field result_pr_head)" "result head disclosed"
  assert_equal "$SETUP_HEAD" "$(decision_field pr_head)" "fetched head disclosed"
  assert_contains "$(decision_field next)" "the bound result reviewed another head" "next"
  finish_case
}

case_adoption_head_only_mismatch() {
  # The adoption reviewed head A; the event and its result bind head B, which
  # is also the fetched head. Only the adoption half of the head binding sees it.
  start_case adoption-head-only-mismatch-stale
  SETUP_REPO="$(clone_repository arranged-adoption-half moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption failed"; fi
  advance_repository "$SETUP_REPO" event-on-new-head
  local successor
  successor="$(current_head "$SETUP_REPO")"
  SETUP_EVENT="standalone:external-cli:033"
  publish_review_event "$SETUP_REPO" "$(make_tag adoption-half event)" "$SETUP_EVENT" full "$SETUP_ADOPTION" >/dev/null
  seed_wait_rows "$SETUP_REPO" "$successor" "2" "60" "2"
  refresh_decision_input adoption-half "$SETUP_REPO" "$successor" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/adoption-half.decision.json" stuck stale -
  assert_equal "$SETUP_HEAD" "$(decision_field reviewed_pr_head)" "adoption head disclosed"
  assert_equal "$successor" "$(decision_field event_pr_head)" "event head disclosed"
  assert_equal "discard the event and adoption, then re-enter classification on the fetched head" "$(decision_field next)" "next"
  finish_case
}

case_event_head_only_mismatch() {
  # Adoption, result header, and fetched head agree; only the ledger event's
  # reviewed_head names another head.
  start_case event-head-only-mismatch-stale
  setup_adoption event-half moving agent-two-findings.txt 034 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  local earlier
  earlier="$(previous_head "$SETUP_REPO")"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" reviewed_head "$earlier"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck stale -
  assert_equal "$earlier" "$(decision_field event_pr_head)" "event head disclosed"
  assert_equal "$SETUP_HEAD" "$(decision_field reviewed_pr_head)" "adoption head disclosed"
  assert_equal "discard the event and adoption, then re-enter classification on the fetched head" "$(decision_field next)" "next"
  finish_case
}

case_unowned_adoption_copy() {
  # The event binds an edited, never-published copy inside the run scope with
  # no announced digest; ownership must refuse it with the documented remedy.
  start_case unowned-adoption-copy-rejected
  setup_adoption orphan moving agent-two-findings.txt 036 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  local copy="${SETUP_ADOPTION%-adoption.json}-copy-adoption.json"
  cp "$SETUP_REPO/$SETUP_ADOPTION" "$SETUP_REPO/$copy"
  mutate_adoption "$SETUP_REPO" "$copy" drop-first
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path "$copy"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 "$(file_hash "$SETUP_REPO/$copy")"
  SETUP_ADOPTION="$copy"
  refresh_decision_input orphan "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "publish the adoption artifact through the packaged publisher" "$(decision_field next)" "next"
  assert_equal "" "$captured_stderr" "no traceback"
  finish_case
}

case_event_adoption_digest_mismatch() {
  start_case event-adoption-digest-mismatch-rejected
  setup_adoption misbound moving agent-two-findings.txt 037 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 "$(printf '0%.0s' $(seq 64))"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event binds a different adoption digest" "$(decision_field next)" "next"
  finish_case
}

case_rule_id_stable_across_adoptions() {
  # Head A reports Alpha and Beta with no line hint; after Alpha is fixed, head
  # B reports only Beta. Beta must keep its fingerprint and never inherit Alpha's.
  start_case adoption-rule-id-stable-across-adoptions
  local verdict
  verdict="$("$PYTHON" - "$STATE" <<'PY'
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("external_review_state", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

alpha = '{"type":"finding","severity":"critical","fileName":"calc.py","codegenInstructions":"Alpha: remove the shell call.","suggestions":[]}'
beta = '{"type":"finding","severity":"major","fileName":"calc.py","codegenInstructions":"Beta: restore the sum.","suggestions":[]}'

def complete(total):
    return '{"type":"complete","status":"review_completed","findings":%d,"reviewedFiles":["calc.py"]}' % total

def keys(lines):
    total, findings, _, _ = module.parse_adapter_output("\n".join(lines) + "\n")
    assert total == len(findings), (total, findings)
    return [module.fingerprint_key(item["fingerprint"]) for item in findings]

head_a = keys([alpha, beta, complete(2)])
head_b = keys([beta, complete(1)])
twins = keys([beta, beta, complete(2)])
problems = []
if head_a[0] == head_a[1]:
    problems.append("Alpha and Beta share a fingerprint on head A")
if head_b[0] != head_a[1]:
    problems.append("Beta changed fingerprint across adoptions: %s -> %s" % (head_a[1], head_b[0]))
if head_b[0] == head_a[0]:
    problems.append("Beta inherited Alpha's fingerprint")
if twins[0] == twins[1]:
    problems.append("byte-identical lines in one run share a fingerprint")
print("; ".join(problems))
PY
)"
  local verdict_status=$?
  if [ "$verdict_status" -ne 0 ]; then
    fail_case "rule identity check exited $verdict_status"
    finish_case
    return
  fi
  assert_equal "" "$verdict" "rule identity"
  finish_case
}

case_body_binding_absent() {
  result_guard_case body-binding-absent-rejected 038 body-unbound "the owned result is not a review-result/v1 header plus a review-body/v1 line"
}

case_body_digest_absent() {
  result_guard_case body-digest-absent-rejected 039 body-digest-unbound "the owned result is not a review-result/v1 header plus a review-body/v1 line"
}

case_body_length_absent() {
  result_guard_case body-length-absent-rejected 045 body-length-unbound "the owned result is not a review-result/v1 header plus a review-body/v1 line"
}

case_null_adoption_digest() {
  # The event's path is rebound to the owned same-head subset adoption 2 and
  # its digest nulled; local agrees. Only the required digest refuses it.
  start_case null-adoption-digest-rejected
  setup_adoption null-digest moving agent-two-findings.txt 046 drop ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "subset adoption failed"; fi
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path "$SETUP_ADOPTION"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 null
  refresh_decision_input null-digest "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event must bind source_adoption_path and source_adoption_sha256 to the adoption artifact" "$(decision_field next)" "next"
  finish_case
}

case_null_adoption_path() {
  # The event keeps a digest (of the same-head subset adoption 2) but its path
  # is nulled; local names adoption 2. Only the required path refuses it.
  start_case null-adoption-path-rejected
  setup_adoption null-path moving agent-two-findings.txt 047 drop ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "subset adoption failed"; fi
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path null
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 "$(file_hash "$SETUP_REPO/$SETUP_ADOPTION")"
  refresh_decision_input null-path "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event must bind source_adoption_path and source_adoption_sha256 to the adoption artifact" "$(decision_field next)" "next"
  finish_case
}

case_null_adoption_binding_swap() {
  # Adoption 1 carries A and B; a rerun on the same head adopts only B. The
  # lane dropped A. With the event's adoption binding nulled, a caller-built
  # local.adoption_path naming adoption 2 must not choose the adoption.
  start_case null-adoption-binding-swap-rejected
  setup_adoption null-swap moving agent-two-findings.txt 040 drop ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "subset adoption failed"; fi
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path null
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 null
  refresh_decision_input null-swap "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event must bind source_adoption_path and source_adoption_sha256 to the adoption artifact" "$(decision_field next)" "next"
  finish_case
}

case_supplied_adoption_path_differs() {
  # The event binds adoption 1; local.adoption_path names a same-head subset
  # adoption 2. The supplied path may only agree with the binding.
  start_case supplied-adoption-path-differs-rejected
  setup_adoption path-differs moving agent-two-findings.txt 044 drop ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "subset adoption failed"; fi
  refresh_decision_input path-differs "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the adoption path differs from the event's bound source" "$(decision_field next)" "next"
  finish_case
}

wrong_event_case() {
  # wrong_event_case NAME EVENT_ID: an event other than standalone:external-cli
  # with an owned result on the fetched head and a zero-findings adoption; no
  # external-cli lane reviewed the adoption.
  local test_name="$1"
  start_case "$test_name"
  SETUP_REPO="$(clone_repository "arranged-$test_name" moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-empty.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption failed"; fi
  SETUP_EVENT="$2"
  publish_review_event "$SETUP_REPO" "$(make_tag "$test_name" event)" "$SETUP_EVENT" full "$SETUP_ADOPTION" >/dev/null
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input "$test_name" "$SETUP_REPO" "$SETUP_HEAD" zeros
  assert_decision "$SETUP_REPO" "$FIXTURE/$test_name.decision.json" stuck blocked manifest-digest-unowned
  assert_equal "the event is not a standalone external-cli review; dispatch one bound to the adoption artifact" "$(decision_field next)" "next"
  finish_case
}

case_wrong_event_kind() {
  wrong_event_case wrong-event-kind-rejected final:branch:1
}

case_wrong_event_kind_same_subject() {
  wrong_event_case wrong-event-kind-same-subject-rejected final:external-cli:1
}

case_wrong_event_subject() {
  wrong_event_case wrong-event-subject-rejected standalone:branch:1
}

respell_inventory() {
  # respell_inventory ESTATE EVENT_ID STYLE: rewrite the event's inline
  # finding_inventory as a block list whose object fingerprints are spelled
  # json (one inline JSON object), block (a nested YAML mapping), or flow
  # (a YAML flow mapping).
  "$PYTHON" - "$1/$PROGRESS" "$2" "$3" <<'PY'
import json
import sys

book, event_id, style = sys.argv[1:]
rows = open(book, encoding="utf-8").read().splitlines()

def scalar(value):
    return "null" if value is None else str(value)

inside = False
for index, row in enumerate(rows):
    if row.startswith("  - id: "):
        inside = row == "  - id: " + event_id
        continue
    if inside and row.startswith("    finding_inventory: "):
        inventory = json.loads(row.split(": ", 1)[1])
        break
else:
    raise SystemExit("inline finding_inventory not found for %s" % event_id)
spelled = ["    finding_inventory:"]
for item in inventory:
    fingerprint = item["fingerprint"]
    if style == "json":
        spelled.append("      - fingerprint: " + json.dumps(fingerprint, separators=(",", ":")))
    elif style == "block":
        spelled.append("      - fingerprint:")
        spelled.extend("          %s: %s" % (key, scalar(fingerprint[key])) for key in ("path", "line", "rule_id"))
    elif style == "flow":
        spelled.append("      - fingerprint: {%s}" % ", ".join("%s: %s" % (key, scalar(fingerprint[key])) for key in ("path", "line", "rule_id")))
    else:
        raise SystemExit("unknown spelling %s" % style)
    spelled.append("        severity: %s" % item["severity"])
    spelled.append("        source: %s" % item["source"])
rows[index:index + 1] = spelled
open(book, "w", encoding="utf-8").write("\n".join(rows) + "\n")
PY
}

spelling_case() {
  # spelling_case NAME EVENT_SUFFIX STYLE DECISION REASON NEXT_OR_DASH
  local test_name="$1" id_suffix="$2" style="$3" decision="$4" reason="$5" reminder="$6"
  start_case "$test_name"
  setup_adoption "$test_name" moving agent-two-findings.txt "$id_suffix" full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  respell_inventory "$SETUP_REPO" "$SETUP_EVENT" "$style"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck "$decision" "$reason"
  if [ "$reminder" != "-" ]; then
    assert_equal "$reminder" "$(decision_field next)" "$test_name next"
  fi
  finish_case
}

case_documented_allocation_binding() {
  # Shipping Step 7 step 5: the started row binds adopt's printed adoption path
  # and that path's digest read from the publisher journal, nothing else.
  start_case documented-allocation-binding-local-fallback
  setup_adoption documented moving agent-two-findings.txt 048 full ""
  local journal_digest
  journal_digest="$("$PYTHON" - "$SETUP_REPO/$ARTIFACT_ROOT/.phase-artifact-ownership.json" "$ARTIFACT_ROOT" "$(adopted_artifact)" <<'PY2'
import json
import sys

journal, root, printed = sys.argv[1:]
print(json.load(open(journal, encoding="utf-8"))["owned"][printed[len(root) + 1:]])
PY2
)"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path null
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 null
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path "$(adopted_artifact)"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 "$journal_digest"
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck local-fallback -
  finish_case
}

case_ledger_fingerprint_json_object() {
  spelling_case ledger-fingerprint-json-object-accepted 041 json local-fallback - -
}

case_ledger_fingerprint_yaml_block() {
  spelling_case ledger-fingerprint-yaml-block-rejected 042 block blocked manifest-digest-unowned \
    "spell each object fingerprint in the ledger finding_inventory as one inline JSON object"
}

case_ledger_fingerprint_yaml_flow() {
  spelling_case ledger-fingerprint-yaml-flow-rejected 043 flow blocked manifest-digest-unowned \
    "spell each object fingerprint in the ledger finding_inventory as one inline JSON object"
}

case_manifest_path() {
  start_case manifest-path-unbound-rejected
  local repo input_path
  repo="$(base_repository)"
  printf '{"manifest_path":"somewhere"}' > "$FIXTURE/manifest-path.overlay.json"
  input_path="$FIXTURE/manifest-path.input.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/manifest-path.overlay.json"
  run_decide "$repo" "$input_path"
  assert_equal "2" "$captured_status" "manifest_path exit status"
  assert_equal manifest-path-refused "$(decision_field reason)" "reason"
  finish_case
}

case_attempts_supplied() {
  start_case attempts-oversupplied-rejected
  local repo input_path
  repo="$(base_repository)"
  printf '{"attempts":%s}' "1" > "$FIXTURE/attempts.overlay.json"
  input_path="$FIXTURE/attempts.input.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/attempts.overlay.json"
  run_decide "$repo" "$input_path"
  assert_equal "2" "$captured_status" "attempts exit status"
  assert_equal attempts-supplied "$(decision_field reason)" "reason"
  finish_case
}

case_rounds_supplied() {
  start_case rounds-oversupplied-rejected
  local repo input_path
  repo="$(base_repository)"
  printf '{"rounds":%s}' "0" > "$FIXTURE/rounds-over.overlay.json"
  input_path="$FIXTURE/rounds-over.input.json"
  write_decide_input "$input_path" "$(current_head "$repo")" "$FIXTURE/rounds-over.overlay.json"
  run_decide "$repo" "$input_path"
  assert_equal "2" "$captured_status" "rounds exit status"
  assert_equal rounds-supplied "$(decision_field reason)" "reason"
  finish_case
}

case_missing_subcommand() {
  start_case missing-subcommand
  local error_file="$FIXTURE/no-command.err"
  captured_stdout="$("$PYTHON" "$STATE" 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
  assert_equal 2 "$captured_status" "usage exit status"
  assert_equal "" "$captured_stdout" "no decision on usage error"
  assert_contains "$captured_stderr" usage "usage banner"
  finish_case
}

case_readonly_ledger() {
  start_case readonly-ledger
  local repo current_sha input_path before after
  repo="$(clone_repository sealed-book steady)"
  current_sha="$(current_head "$repo")"
  input_path="$FIXTURE/sealed.input.json"
  write_decide_input "$input_path" "$current_sha"
  before="$(file_hash "$repo/$PROGRESS")"
  chmod 0444 "$repo/$PROGRESS"
  run_decide "$repo" "$input_path"
  chmod 0644 "$repo/$PROGRESS"
  assert_equal 2 "$captured_status" "locked ledger exit status"
  assert_contains "$captured_stderr" "not writable" "locked ledger reason"
  assert_equal "" "$captured_stdout" "no decision on locked ledger"
  after="$(file_hash "$repo/$PROGRESS")"
  assert_equal "$before" "$after" "ledger untouched"
  finish_case
}

file_hash() {
  shasum -a 256 "$1" | cut -d' ' -f1
}

write_minimal_local() {
  # write_minimal_local FILE HEAD AVAILABLE EXIT MARKER COUNT ZERO DIFF
  printf '{"local":{"pr_head":"%s","available":%s,"exit_status":%s,"completion_marker":%s,"findings_count":%s,"zero_findings_marker":%s,"diff_nonempty":%s}}' \
    "$2" "$3" "$4" "$5" "$6" "$7" "$8" > "$1"
}

case_unavailable_cli() {
  start_case unavailable-cli
  local repo error_file
  repo="$(clone_repository stranded-moving moving)"
  error_file="$FIXTURE/unavailable.err"
  "$LN_SOURCES" -sf "$mock_bin/gh" "$solo_bin/gh"
  captured_stdout="$(PATH="$solo_bin" ERF_TARGET_REPO="$repo" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
  assert_equal unavailable "$(adopted_outcome)" "adopt outcome (stderr=$captured_stderr rc=$captured_status)"
  local current_sha input_path
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  input_path="$FIXTURE/unavailable.input.json"
  write_minimal_local "$FIXTURE/unavailable.locals.json" "$current_sha" false null false "0" false true
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/unavailable.locals.json"
  assert_decision "$repo" "$input_path" stuck blocked external-review-stuck-no-local-reviewer
  finish_case
}

case_adapter_auth_error() {
  # 0.9.8 passes `auth status` with a stale session; the review call then reports an
  # auth error. That is the adapter being unavailable, never an incomplete review.
  start_case adapter-auth-error
  local repo
  repo="$(clone_repository stranded-auth moving)"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" CODERABBIT_SHIM_VERSION=0.9.8 CODERABBIT_SHIM_FIXTURE="$DATA/agent-auth-error.txt" CODERABBIT_SHIM_EXIT=1 "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$FIXTURE/auth-error.err")"
  captured_status=$?
  captured_stderr="$(cat "$FIXTURE/auth-error.err")"
  assert_equal unavailable "$(adopted_outcome)" "adopt outcome (stderr=$captured_stderr rc=$captured_status)"
  assert_equal "" "$(adopted_artifact)" "no adoption for an auth error"
  assert_contains "$(cat "$repo/$(adopted_evidence)")" "reauthentication_required" "evidence names the auth code"
  finish_case
}

case_adapter_version_range() {
  # The pinned range starts at the probed 0.9.8: it refuses unprobed 0.9.7, the retired 0.7.x, and the next minor.
  start_case adapter-version-range
  local repo version expected
  for pair in 0.9.8:match 0.9.9:match 0.9.7:unavailable 0.7.6:unavailable 0.10.0:unavailable; do
    version="${pair%%:*}" expected="${pair##*:}"
    repo="$(clone_repository "ranged-${version//./-}" moving)"
    captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" CODERABBIT_SHIM_VERSION="$version" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>/dev/null)"
    assert_equal "$expected" "$(adopted_outcome)" "version $version"
  done
  finish_case
}

case_incomplete_review() {
  start_case incomplete-review
  local repo current_sha input_path
  repo="$(clone_repository halting-moving moving)"
  run_adoption "$repo" agent-no-marker.txt
  assert_equal incomplete "$(adopted_outcome)" "adopt outcome"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  input_path="$FIXTURE/incomplete.input.json"
  write_minimal_local "$FIXTURE/incomplete.locals.json" "$current_sha" true "0" false "0" false true
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/incomplete.locals.json"
  assert_decision "$repo" "$input_path" stuck blocked local-review-incomplete
  finish_case
}

case_wrong_base_empty() {
  start_case wrong-base-empty-diff
  local repo current_sha input_path
  repo="$(clone_repository placid-standing steady)"
  run_adoption "$repo" agent-empty.txt
  assert_equal incomplete "$(adopted_outcome)" "adopt outcome"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  input_path="$FIXTURE/wrongbase.input.json"
  write_minimal_local "$FIXTURE/wrongbase.locals.json" "$current_sha" true "0" true "0" true false
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/wrongbase.locals.json"
  assert_decision "$repo" "$input_path" stuck blocked local-review-incomplete
  finish_case
}

case_failed_adapter_matrix() {
  start_case failed-adapter-incomplete
  local repo current_sha input_path
  repo="$(clone_repository faltering-moving moving)"
  run_adoption "$repo" agent-no-marker.txt "2"
  assert_equal incomplete "$(adopted_outcome)" "adopt outcome"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  input_path="$FIXTURE/faltering.input.json"
  write_minimal_local "$FIXTURE/faltering.locals.json" "$current_sha" true "2" false "0" false true
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/faltering.locals.json"
  assert_decision "$repo" "$input_path" stuck blocked local-review-incomplete
  finish_case
}

case_forged_zero_marker() {
  start_case forged-zero-marker
  local repo
  repo="$(clone_repository counterfeit-mark moving)"
  run_adoption "$repo" agent-forged-zero.txt
  assert_equal 0 "$captured_status" "adopt exit"
  assert_equal incomplete "$(adopted_outcome)" "adopt outcome"
  if [ -f "$repo/$ARTIFACT_ROOT/evidence/ship/coderabbit-1-adoption.json" ]; then
    fail_case "forged marker minted an adoption artifact"
  fi
  finish_case
}

case_unknown_category() {
  start_case unknown-category-p1
  local repo adoption
  repo="$(clone_repository novel-grade moving)"
  run_adoption "$repo" agent-weird-severity.txt
  assert_equal 0 "$captured_status" "adopt exit"
  assert_equal match "$(adopted_outcome)" "adopt outcome"
  assert_equal 1 "$(adopted_finding_count)" "findings count"
  adoption="$(adopted_artifact)"
  assert_equal "P1" "$(json_field findings.0.severity "$(cat "$repo/$adoption")")" "unknown category rank"
  finish_case
}

head_mismatch_case() {
  # head_mismatch_case NAME RELATION NEXT_PHRASE
  local test_name="$1" relation="$2" reminder="$3"
  start_case "$test_name"
  local repo presented_pr_head current_sha error_file input_path published
  repo="$(clone_repository "kin-$test_name" moving)"
  case "$relation" in
    ahead)
      presented_pr_head="$(previous_head "$repo")"
      advance_repository "$repo" advancement
      ;;
    behind)
      presented_pr_head="$(current_head "$repo")"
      drop_last_commit "$repo"
      ;;
    diverged)
      presented_pr_head="$(divergent_commit "$repo")"
      advance_repository "$repo" opposite-direction
      ;;
  esac
  current_sha="$(current_head "$repo")"
  error_file="$FIXTURE/kin-$test_name.err"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" ERF_PR_HEAD="$presented_pr_head" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
  assert_equal 2 "$captured_status" "head mismatch exit"
  assert_equal head-mismatch "$(adopted_outcome)" "adopt outcome"
  assert_equal "$relation" "$(json_field relation "$captured_stdout")" "head relation"
  assert_equal "$presented_pr_head" "$(json_field pr_head "$captured_stdout")" "PR head echoed"
  assert_equal "$current_sha" "$(json_field head "$captured_stdout")" "local head echoed"
  assert_equal "$reminder" "$(json_field next "$captured_stdout")" "adopt remedy"
  assert_equal "" "$captured_stderr" "no unstructured stderr"
  published="$(find "$repo/$ARTIFACT_ROOT/evidence/ship" -type f 2>/dev/null | wc -l | tr -d ' ')"
  assert_equal 0 "$published" "no artifact for unreviewed revision"
  # Feed decide only from what adopt printed: the fetched PR head is the head
  # adopt reported, and local carries adopt's outcome, relation, and pr_head.
  seed_wait_rows "$repo" "$presented_pr_head" "2" "60" "2"
  input_path="$FIXTURE/kin-$test_name.input.json"
  printf '{"local":{"outcome":"%s","head_relation":"%s","pr_head":"%s","available":true}}' "$(json_field outcome "$captured_stdout")" "$(json_field relation "$captured_stdout")" "$(json_field pr_head "$captured_stdout")" > "$FIXTURE/kin-$test_name.locals.json"
  write_decide_input "$input_path" "$presented_pr_head" "$FIXTURE/kin-$test_name.locals.json"
  run_decide "$repo" "$input_path"
  assert_equal blocked "$(decision_field decision)" "decide blockade"
  assert_equal local-review-head-mismatch "$(decision_field reason)" "decide reason"
  assert_contains "$(decision_field next)" "$reminder" "decide remedy"
  finish_case
}

divergent_commit() {
  local repo="$1" cradle side
  cradle="$(current_head "$repo")"
  printf 'alternate timeline\n' > "$repo/alternate.txt"
  git -C "$repo" add -A
  git -C "$repo" commit -qm 'alternate world'
  side="$(current_head "$repo")"
  git -C "$repo" reset --hard -q "$cradle"
  printf '%s' "$side"
}

case_ahead() { head_mismatch_case head-mismatch-ahead ahead "push"; }
case_behind() { head_mismatch_case head-mismatch-behind behind "fetch and checkout"; }
case_diverged() { head_mismatch_case head-mismatch-diverged diverged "stop and ask"; }

case_never_waived() {
  start_case never-waived
  local repo current_sha input_path decision
  repo="$(clone_repository abstain-holding steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" "2" "60" "2"
  input_path="$FIXTURE/never.input.json"
  write_decide_input "$input_path" "$current_sha"
  run_decide "$repo" "$input_path"
  decision="$(decision_field decision)"
  if [ "$decision" = waived ] || [ "$decision" = satisfied ]; then fail_case "stuck classified as $decision"; fi
  printf '{"mode":"standalone"}' > "$FIXTURE/never-stand.overlay.json"
  input_path="$FIXTURE/never-stand.input.json"
  write_decide_input "$input_path" "$current_sha" "$FIXTURE/never-stand.overlay.json"
  run_decide "$repo" "$input_path"
  decision="$(decision_field decision)"
  if [ "$decision" = waived ] || [ "$decision" = satisfied ]; then fail_case "standalone classified as $decision"; fi
  finish_case
}

case_inline_json_over_name_limit() {
  # An inline --input longer than a file name: CPython 3.9/3.10 raise
  # ENAMETOOLONG from Path.is_file() unless inline JSON is recognised first.
  start_case inline-json-over-name-limit
  local repo interpreter padding inline error_file="$FIXTURE/inline.err"
  repo="$(base_repository)"
  interpreter="$(command -v python3.9 || command -v python3.10 || printf '%s' "$PYTHON")"
  padding="$(printf 'x%.0s' $(seq 300))"
  inline="{\"fetch_exit_status\":0,\"reviews\":0,\"threads\":0,\"bot_bucket\":null,\"pr_head\":\"$(current_head "$repo")\",\"local\":null,\"note\":\"$padding\"}"
  captured_stdout="$("$interpreter" "$STATE" decide --repo "$repo" --progress-path "$PROGRESS" --input "$inline" 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
  assert_equal 0 "$captured_status" "inline exit ($interpreter; stderr=$captured_stderr)"
  assert_equal not-applicable "$(decision_field class)" "class"
  assert_equal satisfied "$(decision_field decision)" "decision"
  finish_case
}

case_adapter_timeout_keeps_output() {
  start_case adapter-timeout-keeps-raw-output
  local repo raw error_file="$FIXTURE/timeout.err"
  repo="$(clone_repository lingering moving)"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" CODERABBIT_SHIM_HANG=30 EXTERNAL_REVIEW_STATE_TEST_NOW=allow-deterministic-clock EXTERNAL_REVIEW_STATE_TEST_ADAPTER_TIMEOUT=2 "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$error_file")"
  captured_status=$?
  assert_equal 0 "$captured_status" "adopt exit ($(cat "$error_file"))"
  assert_equal failed "$(adopted_outcome)" "adopt outcome"
  assert_equal "" "$(adopted_artifact)" "no adoption"
  if [ -f "$repo/$ARTIFACT_ROOT/evidence/ship/coderabbit-1-adoption.json" ]; then fail_case "timed-out run minted an adoption"; fi
  raw="$(cat "$repo/$ARTIFACT_ROOT/evidence/ship/coderabbit-1.raw.txt" 2>/dev/null)"
  assert_contains "$raw" "In @calc.py at line 049, restore the sum." "stdout kept"
  assert_contains "$raw" "partial diagnostic before hang" "stderr kept"
  assert_contains "$raw" "adapter timed out after 2 s" "timeout note"
  finish_case
}

case_event_adoption_rebound() {
  # Two owned adoptions on one head: A (two findings) and B (one finding).
  # The event was allocated bound to A; its row is later rebound to B while
  # the lane result still lists both. The allocation binding refuses it.
  start_case event-adoption-rebound-rejected
  setup_adoption rebound-ab moving agent-two-findings.txt 049 full ""
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption B failed"; fi
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_path "$SETUP_ADOPTION"
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" source_adoption_sha256 "$(file_hash "$SETUP_REPO/$SETUP_ADOPTION")"
  refresh_decision_input rebound-ab "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event's adoption binding differs from the binding published at allocation" "$(decision_field next)" "next"
  finish_case
}

case_event_binding_missing() {
  # An event row bound to a real owned adoption but allocated without its
  # allocation binding cannot prove the row was never rebound.
  start_case event-allocation-binding-missing-rejected
  SETUP_REPO="$(clone_repository arranged-unbound moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption failed"; fi
  SETUP_EVENT="standalone:external-cli:050"
  ERF_SKIP_BIND=1 publish_review_event "$SETUP_REPO" "$(make_tag unbound event)" "$SETUP_EVENT" full "$SETUP_ADOPTION" >/dev/null
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input unbound "$SETUP_REPO" "$SETUP_HEAD" ""
  SETUP_INPUT="$FIXTURE/unbound.decision.json"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event lacks its allocation binding; discard it and run the review as a new event, running external-review-state.py bind before dispatch" "$(decision_field next)" "next"
  finish_case
}

run_bind() {
  # run_bind ESTATE EVENT_ID ADOPTION_REL: capture bind's exit, stdout, stderr.
  local error_file="$FIXTURE/bind.err"
  captured_stdout="$(bind_event "$1" "$2" "$3" 2>"$error_file")"
  captured_status=$?
  captured_stderr="$(cat "$error_file")"
}

bind_refusal_setup() {
  # bind_refusal_setup NAME EVENT_SUFFIX TRANSFORMATION: adoption A, an
  # unbound event against A (complete with its result owned, or started),
  # and a same-head adoption B in SETUP_SECOND.
  SETUP_REPO="$(clone_repository "arranged-$1" moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption A failed"; fi
  SETUP_FIRST="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:$2"
  ERF_SKIP_BIND=1 publish_review_event "$SETUP_REPO" "$(make_tag "$1" event)" "$SETUP_EVENT" "$3" "$SETUP_FIRST" >/dev/null
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  if [ -z "$SETUP_ADOPTION" ]; then fail_case "adoption B failed"; fi
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_ADOPTION="$SETUP_FIRST"
}

rebind_row() {
  # rebind_row ESTATE EVENT_ID ADOPTION_REL
  edit_event_field "$1" "$2" source_adoption_path "$3"
  edit_event_field "$1" "$2" source_adoption_sha256 "$(file_hash "$1/$3")"
}

assert_bind_refused() {
  # assert_bind_refused EXPECTED_STDERR_FRAGMENT
  assert_equal 2 "$captured_status" "bind exit"
  assert_contains "$captured_stderr" "$1" "bind reason"
  assert_equal "" "$captured_stdout" "bind stdout"
}

case_bind_after_completion_refused() {
  # The event completed against A without a binding. Flipping the row back
  # to started and rebinding it to B cannot buy a binding: the journal owns
  # the event's result, so the event is past allocation.
  start_case bind-after-completion-refused
  bind_refusal_setup late-bind 060 full
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" state started
  rebind_row "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "the event already has a published result; bind runs only at allocation, so run the review as a new event: result_path is journal-owned"
  if [ -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-060.json" ]; then fail_case "a binding was published"; fi
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" state complete
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  SETUP_ADOPTION="$SETUP_SECOND"
  refresh_decision_input late-bind "$SETUP_REPO" "$SETUP_HEAD" ""
  SETUP_INPUT="$FIXTURE/late-bind.decision.json"
  assert_decision "$SETUP_REPO" "$SETUP_INPUT" stuck blocked manifest-digest-unowned
  assert_equal "the event lacks its allocation binding; discard it and run the review as a new event, running external-review-state.py bind before dispatch" "$(decision_field next)" "next"
  finish_case
}

case_bind_after_result_path_cleared_refused() {
  # As above, but the row's result_path is nulled too; the owned result
  # whose header names the event still proves the event is past allocation.
  start_case bind-after-result-path-cleared-refused
  bind_refusal_setup cleared-bind 061 full
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" state started
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" result_path null
  rebind_row "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "the event already has a published result; bind runs only at allocation, so run the review as a new event: reviews/events/cleared-bind-event.md names it"
  finish_case
}

case_bind_without_row_refused() {
  start_case bind-without-row-refused
  local repo adoption
  repo="$(clone_repository arranged-rowless moving)"
  capture_adoption "$repo" agent-two-findings.txt
  adoption="$SETUP_ADOPTION"
  run_bind "$repo" standalone:external-cli:062 "$adoption"
  assert_bind_refused "allocate the started standalone:external-cli:062 row before bind"
  finish_case
}

case_bind_wrong_kind_refused() {
  start_case bind-wrong-kind-refused
  bind_refusal_setup kind-bind 063 started
  edit_event_field "$SETUP_REPO" "$SETUP_EVENT" kind final
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_FIRST"
  assert_bind_refused "the standalone:external-cli:063 row is not a standalone external-cli event"
  finish_case
}

case_bind_row_differs_refused() {
  # The started row binds A; bind names B.
  start_case bind-row-adoption-differs-refused
  bind_refusal_setup differs-bind 064 started
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "the standalone:external-cli:064 row must bind source_adoption_path $SETUP_SECOND"
  finish_case
}

case_bind_second_adoption_refused() {
  # Bound to A at allocation; the row is then rebound to B and bind rerun.
  # Rerunning bind for A itself is accepted.
  start_case bind-second-adoption-refused
  bind_refusal_setup second-bind 065 started
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_FIRST"
  assert_equal 0 "$captured_status" "first bind exit ($captured_stderr)"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_FIRST"
  assert_equal 0 "$captured_status" "same-bytes bind exit ($captured_stderr)"
  rebind_row "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "standalone:external-cli:065 already owns an allocation binding to another adoption; run the review as a new event"
  finish_case
}

dominance_setup() {
  # dominance_setup NAME EVENT_SUFFIX BOUND(first|second): same-head adoption
  # A (two findings) then a rerun B (A's P0 only); the started row binds the
  # chosen adoption and the lane result covers exactly that adoption.
  SETUP_REPO="$(clone_repository "arranged-$1" moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; fi
  if [ "$3" = first ]; then SETUP_ADOPTION="$SETUP_FIRST"; fi
  SETUP_EVENT="standalone:external-cli:$2"
}

case_allocation_subset_adoption_rejected() {
  # Allocation at the subset rerun B: bind refuses, naming A.
  start_case allocation-subset-adoption-rejected
  dominance_setup subset-bind 075 second
  append_review_event "$SETUP_REPO" "$SETUP_EVENT" "$(make_tag subset-bind event)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "manifest-shrink: the bound adoption omits or downgrades a finding of same-head adoption $SETUP_FIRST"
  if [ -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-075.json" ]; then fail_case "a binding was published"; fi
  finish_case
  # B was the only adoption at allocation; A's later same-head run reports
  # more. The gate still refuses B, naming A.
  start_case allocation-subset-adoption-rejected-at-decide
  SETUP_REPO="$(clone_repository arranged-subset-decide moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:076"
  publish_review_event "$SETUP_REPO" "$(make_tag subset-decide event)" "$SETUP_EVENT" full "$SETUP_SECOND" >/dev/null
  if [ ! -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-076.json" ]; then fail_case "allocation binding missing"; fi
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  SETUP_ADOPTION="$SETUP_SECOND"
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input subset-decide "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/subset-decide.decision.json" stuck blocked manifest-shrink
  assert_equal "the bound adoption omits or downgrades a finding of same-head adoption $SETUP_FIRST; run the review as a new event bound to an adoption that covers it" "$(decision_field next)" "next"
  finish_case
}

case_allocation_dominating_adoption_accepted() {
  start_case allocation-dominating-adoption-accepted
  dominance_setup dominating 077 first
  publish_review_event "$SETUP_REPO" "$(make_tag dominating event)" "$SETUP_EVENT" full "$SETUP_FIRST" >/dev/null
  if [ ! -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-077.json" ]; then fail_case "allocation binding missing"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input dominating "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/dominating.decision.json" stuck local-fallback -
  finish_case
}

recorded_run_dataset() {
  # recorded_run_dataset NAME PROBE_FILE: the JSON lines of a committed 0.9.8 probe as a dataset.
  grep '^{' "$ROOT/docs/research/coderabbit-cli-0.9.8-probes/$2" > "$DATA/$1"
}

case_recorded_rerun_covers_same_head() {
  # Two real 0.9.8 runs of one input reworded every finding and added one. A same-head
  # rerun that still reports every earlier location at an equal or higher grade covers it.
  start_case recorded-rerun-covers-same-head
  recorded_run_dataset recorded-run-1.txt P1.raw.txt
  recorded_run_dataset recorded-run-2.txt P1-rerun.raw.txt
  SETUP_REPO="$(clone_repository arranged-recorded-rerun moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" recorded-run-1.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" recorded-run-2.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; finish_case; return; fi
  SETUP_ADOPTION="$SETUP_SECOND"
  SETUP_EVENT="standalone:external-cli:082"
  # The lane dispositions both adoptions on the head, so run 1's findings (reworded,
  # different rule_ids) are handled even though run 2's locations cover them.
  ERF_LANE_ALSO="$SETUP_FIRST" publish_review_event "$SETUP_REPO" "$(make_tag recorded-rerun event)" "$SETUP_EVENT" full "$SETUP_SECOND" >/dev/null
  if [ ! -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-082.json" ]; then fail_case "bind refused the recorded rerun"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input recorded-rerun "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/recorded-rerun.decision.json" stuck local-fallback -
  finish_case
  # The same pair, but the lane handles only the bound run 2: location coverage let run 2
  # stand in for run 1 at bind, yet run 1's own findings were never dispositioned.
  start_case recorded-rerun-lane-skips-earlier
  SETUP_REPO="$(clone_repository arranged-recorded-skip moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" recorded-run-1.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" recorded-run-2.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_ADOPTION="$SETUP_SECOND"
  SETUP_EVENT="standalone:external-cli:087"
  # bind names every other adoption on the head, so shipping can hand them to the lane.
  append_review_event "$SETUP_REPO" standalone:external-cli:088 "$(make_tag recorded-skip bound)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" standalone:external-cli:088 "$SETUP_SECOND"
  assert_equal 0 "$captured_status" "bind exit ($captured_stderr)"
  assert_equal "$SETUP_FIRST=$(file_hash "$SETUP_REPO/$SETUP_FIRST")" "$("$PYTHON" -c 'import json,sys; print(" ".join("%s=%s" % (s["path"], s["sha256"]) for s in json.load(sys.stdin)["same_head_adoptions"]))' <<<"$captured_stdout" 2>/dev/null)" "bind lists the same-head adoption"
  publish_review_event "$SETUP_REPO" "$(make_tag recorded-skip event)" "$SETUP_EVENT" full "$SETUP_SECOND" >/dev/null
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input recorded-skip "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/recorded-skip.decision.json" stuck blocked manifest-shrink
  assert_equal "the lane inventory omits or downgrades a finding of same-head adoption $SETUP_FIRST" "$(decision_field next)" "names the skipped adoption"
  finish_case
  # An adoption that lands on the head after the lane result is sealed: the sealed result
  # cannot list it, so decide blocks and names it; the remedy is a new event.
  start_case late-same-head-adoption-blocks
  SETUP_REPO="$(clone_repository arranged-late-adoption moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  # The lane is sealed on run 2; run 1 lands later. Run 2's locations cover run 1, so the
  # location check passes and only the lane check can see that run 1's own fingerprints
  # are missing from the sealed result.
  capture_adoption "$SETUP_REPO" recorded-run-2.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:089"
  publish_review_event "$SETUP_REPO" "$(make_tag late-adoption event)" "$SETUP_EVENT" full "$SETUP_FIRST" >/dev/null
  capture_adoption "$SETUP_REPO" recorded-run-1.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_ADOPTION="$SETUP_FIRST"
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input late-adoption "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/late-adoption.decision.json" stuck blocked manifest-shrink
  assert_equal "the lane inventory omits or downgrades a finding of same-head adoption $SETUP_SECOND" "$(decision_field next)" "refused by the lane check, naming the late adoption"
  finish_case
  # The other direction: the lane is sealed on the smaller run 1, then run 2 (two findings at
  # line 3) lands. Run 1 does not cover run 2 by location, so decide's location check refuses
  # first, naming the bound adoption's shrink.
  start_case late-larger-adoption-blocks
  SETUP_REPO="$(clone_repository arranged-late-larger moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" recorded-run-1.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:091"
  publish_review_event "$SETUP_REPO" "$(make_tag late-larger event)" "$SETUP_EVENT" full "$SETUP_FIRST" >/dev/null
  capture_adoption "$SETUP_REPO" recorded-run-2.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_ADOPTION="$SETUP_FIRST"
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input late-larger "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/late-larger.decision.json" stuck blocked manifest-shrink
  assert_equal "the bound adoption omits or downgrades a finding of same-head adoption $SETUP_SECOND; run the review as a new event bound to an adoption that covers it" "$(decision_field next)" "refused by the location check"
  finish_case
  # The reverse is a shrink: run 2 reports two findings at line 3, run 1 only one.
  start_case recorded-run-subset-rejected
  SETUP_REPO="$(clone_repository arranged-recorded-subset moving)"
  capture_adoption "$SETUP_REPO" recorded-run-2.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" recorded-run-1.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:083"
  append_review_event "$SETUP_REPO" "$SETUP_EVENT" "$(make_tag recorded-subset event)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "manifest-shrink: the bound adoption omits or downgrades a finding of same-head adoption $SETUP_FIRST"
  finish_case
}

same_head_bind_refused_case() {
  # same_head_bind_refused_case NAME SUFFIX FIRST_DATASET SECOND_DATASET: adopt FIRST
  # then SECOND on one head; binding SECOND must be refused as a shrink of FIRST.
  start_case "$1"
  SETUP_REPO="$(clone_repository "arranged-$1" moving)"
  capture_adoption "$SETUP_REPO" "$3"
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" "$4"
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; finish_case; return; fi
  SETUP_EVENT="standalone:external-cli:$2"
  append_review_event "$SETUP_REPO" "$SETUP_EVENT" "$(make_tag "$1" event)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  assert_bind_refused "manifest-shrink: the bound adoption omits or downgrades a finding of same-head adoption $SETUP_FIRST"
  finish_case
}

case_same_head_location_limits() {
  # Same location, lower grade: the location key never absorbs a downgrade.
  same_head_bind_refused_case same-location-downgrade-rejected 085 agent-located-critical.txt agent-located-major.txt
  # Line-less findings have no location, so one cannot cover a different one.
  same_head_bind_refused_case lineless-finding-not-covered 086 agent-lineless-alpha.txt agent-lineless-beta.txt
  # One line holds a major and a critical in both runs. Matching must not spend the rerun's
  # critical on the earlier major and then miss the earlier critical, in either listing order.
  same_head_bind_accepted_case same-line-mixed-grades-covered 090 agent-mixed-grade-a.txt agent-mixed-grade-b.txt
  same_head_bind_accepted_case same-line-mixed-grades-covered-reversed 092 agent-mixed-grade-a-rev.txt agent-mixed-grade-b-rev.txt
  # Same row count but one grade lower: two criticals are not covered by a critical and a major.
  same_head_bind_refused_case same-line-grade-loss-rejected 093 agent-two-critical.txt agent-mixed-grade-b.txt
}

same_head_bind_accepted_case() {
  # same_head_bind_accepted_case NAME SUFFIX FIRST_DATASET SECOND_DATASET: adopt FIRST then
  # SECOND on one head; binding SECOND must be accepted.
  start_case "$1"
  SETUP_REPO="$(clone_repository "arranged-$1" moving)"
  capture_adoption "$SETUP_REPO" "$3"
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" "$4"
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; finish_case; return; fi
  append_review_event "$SETUP_REPO" "standalone:external-cli:$2" "$(make_tag "$1" event)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "standalone:external-cli:$2" "$SETUP_SECOND"
  assert_equal 0 "$captured_status" "bind exit ($captured_stderr)"
  finish_case
}

case_other_head_adoption_ignored() {
  # A two-finding adoption on the previous head does not bind a subset
  # adoption on the fetched head.
  start_case other-head-adoption-ignored
  SETUP_REPO="$(clone_repository arranged-other-head moving)"
  capture_adoption "$SETUP_REPO" agent-two-findings.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  advance_repository "$SETUP_REPO" other-head-successor
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-second-finding.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; fi
  SETUP_EVENT="standalone:external-cli:078"
  publish_review_event "$SETUP_REPO" "$(make_tag other-head event)" "$SETUP_EVENT" full "$SETUP_SECOND" >/dev/null
  if [ ! -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-078.json" ]; then fail_case "allocation binding missing"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  refresh_decision_input other-head "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/other-head.decision.json" stuck local-fallback -
  finish_case
}

second_wait_case() {
  # Two wait lines exist and the latest is 10 s old: the second interval is
  # still running, so decide waits and appends nothing even at attempts=2.
  # Once the clock passes 60 s after that line, the stuck branch runs.
  start_case second-wait-holds-full-interval
  local repo input_path current_sha before after
  repo="$(clone_repository pendulum-second-wait steady)"
  current_sha="$(current_head "$repo")"
  seed_wait_rows "$repo" "$current_sha" 2 10 91
  input_path="$FIXTURE/second-wait.input.json"
  write_decide_input "$input_path" "$current_sha"
  before="$(ledger_line_count "$repo/$PROGRESS")"
  assert_decision "$repo" "$input_path" in-progress wait -
  assert_equal 2 "$(decision_field attempts)" "attempts reported"
  after="$(ledger_line_count "$repo/$PROGRESS")"
  assert_equal "$before" "$after" "no wait line inside the second interval"
  local saved_now="$NOW"
  NOW="$("$PYTHON" -c 'import sys; from datetime import datetime, timedelta; t = datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00")) + timedelta(seconds=50); print(t.isoformat().replace("+00:00", "Z"))' "$saved_now")"
  assert_decision "$repo" "$input_path" stuck blocked external-review-stuck-no-local-reviewer
  NOW="$saved_now"
  assert_equal "$before" "$(ledger_line_count "$repo/$PROGRESS")" "no wait line once the interval ends"
  finish_case
}

grade_adoption_case() {
  # grade_adoption_case NAME SUFFIX FIRST_DATASET SECOND_DATASET EXPECT(accepted|refused)
  # Same finding, same head, regraded between two adoptions; the event binds
  # the second adoption.
  start_case "$1"
  SETUP_REPO="$(clone_repository "arranged-$1" moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" "$3"
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" "$4"
  SETUP_SECOND="$SETUP_ADOPTION"
  if [ -z "$SETUP_FIRST" ] || [ -z "$SETUP_SECOND" ]; then fail_case "adoption failed"; finish_case; return; fi
  SETUP_EVENT="standalone:external-cli:$2"
  append_review_event "$SETUP_REPO" "$SETUP_EVENT" "$(make_tag "$1" event)" started - - "$SETUP_SECOND"
  run_bind "$SETUP_REPO" "$SETUP_EVENT" "$SETUP_SECOND"
  if [ "$5" = accepted ]; then
    assert_equal 0 "$captured_status" "bind exit ($captured_stderr)"
  else
    assert_bind_refused "manifest-shrink: the bound adoption omits or downgrades a finding of same-head adoption $SETUP_FIRST"
  fi
  finish_case
}

case_severity_upgrade_keeps_identity() {
  grade_adoption_case severity-upgrade-same-finding-accepted 081 agent-regrade-major.txt agent-regrade-critical.txt accepted
  # The upgraded adoption also carries the gate end to end.
  start_case severity-upgrade-same-finding-local-fallback
  SETUP_REPO="$(clone_repository arranged-regrade-decide moving)"
  SETUP_HEAD="$(current_head "$SETUP_REPO")"
  capture_adoption "$SETUP_REPO" agent-regrade-major.txt
  SETUP_FIRST="$SETUP_ADOPTION"
  capture_adoption "$SETUP_REPO" agent-regrade-critical.txt
  SETUP_SECOND="$SETUP_ADOPTION"
  SETUP_EVENT="standalone:external-cli:082"
  publish_review_event "$SETUP_REPO" "$(make_tag regrade-decide event)" "$SETUP_EVENT" full "$SETUP_SECOND" >/dev/null
  if [ ! -e "$SETUP_REPO/$ARTIFACT_ROOT/evidence/ship/bindings/standalone-external-cli-082.json" ]; then fail_case "allocation binding missing"; fi
  seed_wait_rows "$SETUP_REPO" "$SETUP_HEAD" "2" "60" "2"
  SETUP_ADOPTION="$SETUP_SECOND"
  refresh_decision_input regrade-decide "$SETUP_REPO" "$SETUP_HEAD" ""
  assert_decision "$SETUP_REPO" "$FIXTURE/regrade-decide.decision.json" stuck local-fallback -
  finish_case
}

case_severity_downgrade_still_blocks() {
  grade_adoption_case severity-downgrade-same-finding-refused 083 agent-regrade-critical.txt agent-regrade-major.txt refused
}

call_log_lines() {
  # call_log_lines LOG PATTERN -> number of shim invocations matching PATTERN
  if [ -f "$1" ]; then grep -c -- "$2" "$1"; else printf '0'; fi
}

case_auto_head_mismatch_before_visibility() {
  # Under --auto the visibility query covers the head actually sent, so it
  # runs only after the PR head is pinned and matches HEAD. A mismatching
  # head reports head-mismatch without asking, even for a private repository.
  start_case auto-head-mismatch-before-visibility
  local repo presented error_file call_log
  repo="$(clone_repository consent-head-mismatch moving)"
  presented="$(previous_head "$repo")"
  advance_repository "$repo" ahead-of-pr
  call_log="$FIXTURE/auto-head-mismatch.calls"
  error_file="$FIXTURE/auto-head-mismatch.err"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" ERF_PR_HEAD="$presented" ERF_REPO_VISIBILITY=PRIVATE ERF_CALL_LOG="$call_log" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit --auto 2>"$error_file")"
  captured_status=$?
  assert_equal 2 "$captured_status" "adopt exit"
  assert_equal head-mismatch "$(adopted_outcome)" "adopt outcome ($(cat "$error_file"))"
  assert_equal ahead "$(json_field relation "$captured_stdout")" "relation"
  assert_equal 0 "$(call_log_lines "$call_log" '^gh repo view')" "visibility queried before the head matched"
  assert_equal 0 "$(call_log_lines "$call_log" '^coderabbit review$')" "adapter review runs"
  finish_case
  # With the head matching, the query runs once, after the PR head is
  # pinned and the preflight, and the private repository still blocks.
  start_case auto-visibility-after-head-pin
  repo="$(clone_repository consent-ordered moving)"
  call_log="$FIXTURE/auto-ordered.calls"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" ERF_REPO_VISIBILITY=PRIVATE ERF_CALL_LOG="$call_log" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit --auto 2>"$error_file")"
  captured_status=$?
  assert_equal 2 "$captured_status" "adopt exit"
  assert_equal consent-required "$(adopted_outcome)" "adopt outcome"
  assert_equal 1 "$(call_log_lines "$call_log" '^gh repo view')" "visibility queries"
  assert_equal "gh pr view|coderabbit auth|coderabbit review --help|coderabbit --version|gh repo view" "$(paste -sd'|' "$call_log" 2>/dev/null)" "call order"
  finish_case
}

auto_consent_case() {
  # auto_consent_case NAME VISIBILITY VIEW_EXIT EXPECTED_OUTCOME
  local test_name="$1" visibility="$2" view_exit="$3" expected="$4" repo error_file call_log
  start_case "$test_name"
  repo="$(clone_repository "consent-$test_name" moving)"
  error_file="$FIXTURE/$test_name.err"
  call_log="$FIXTURE/$test_name.calls"
  captured_stdout="$(PATH="$mock_bin:$PATH" ERF_TARGET_REPO="$repo" ERF_REPO_VISIBILITY="$visibility" ERF_REPO_VIEW_EXIT="$view_exit" ERF_CALL_LOG="$call_log" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$repo" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit --auto 2>"$error_file")"
  captured_status=$?
  assert_equal "$expected" "$(adopted_outcome)" "adopt outcome ($(cat "$error_file"))"
  if [ "$expected" = consent-required ]; then
    assert_equal 2 "$captured_status" "adopt exit"
    assert_equal external-review-adapter-consent-required "$(json_field reason "$captured_stdout")" "reason"
    if [ -d "$repo/$ARTIFACT_ROOT/evidence/ship" ]; then fail_case "adapter ran without consent"; fi
    assert_equal 0 "$(call_log_lines "$call_log" '^coderabbit review$')" "adapter review invocations without consent"
  else
    assert_equal 0 "$captured_status" "adopt exit"
    assert_equal 1 "$(call_log_lines "$call_log" '^coderabbit review$')" "adapter review invocations"
  fi
  finish_case
}

case_auto_private() { auto_consent_case auto-private-repo-needs-consent PRIVATE "" consent-required; }
case_auto_internal() { auto_consent_case auto-internal-repo-needs-consent INTERNAL "" consent-required; }
case_auto_query_failed() { auto_consent_case auto-visibility-query-failed-needs-consent PUBLIC 1 consent-required; }
case_auto_public() { auto_consent_case auto-public-repo-runs-adapter PUBLIC "" match; }

exercise_everything() {
  simple_classification completed-reviews pending "2" "0" completed satisfied -
  simple_classification completed-threads pending "0" "2" completed satisfied -
  simple_classification artifact-free-success pass "0" "0" artifact-free-success fired external-review-artifact-free
  simple_classification skipped skipping "0" "0" skipped fired external-review-skipped
  simple_classification failed-fail fail "0" "0" failed fired external-review-fail
  simple_classification failed-cancel cancel "0" "0" failed fired external-review-cancel
  simple_classification not-applicable null "0" "0" not-applicable satisfied -

  throttle_case in-progress-first "0" "60" wait in-progress -
  throttle_case in-progress-second "1" "60" wait in-progress -
  throttle_case stuck-after-cap "2" "60" blocked stuck external-review-stuck-no-local-reviewer
  throttle_case resume-continues-count "2" "60" blocked stuck external-review-stuck-no-local-reviewer
  throttle_case repeat-inside-60s "1" "10" wait in-progress -
  second_wait_case

  scenario_changed_revision
  scenario_round_cap
  scenario_round_cap_counts_events
  scenario_round_cap_excludes_current_event
  scenario_stale_before_classification
  scenario_standalone
  scenario_unknown_bucket
  scenario_fetch_failed

  case_attempts_supplied
  case_rounds_supplied
  case_missing_subcommand
  case_readonly_ledger
  case_manifest_path
  case_unavailable_cli
  case_adapter_auth_error
  case_adapter_version_range
  case_incomplete_review
  case_declared_incomplete_outcome
  case_wrong_base_empty
  case_failed_adapter_matrix
  case_forged_zero_marker
  case_unknown_category

  case_ahead
  case_behind
  case_diverged

  case_fallback_success
  case_fallback_success_zero
  case_manifest_shrink
  case_manifest_downgrade
  case_manifest_relabel
  case_manifest_started
  case_manifest_digest
  case_adoption_severity_edit
  case_adoption_drop_edit
  case_adoption_empty_edit
  case_adoption_head_rebinding
  case_result_bytes_lead
  case_distinct_rule_identities
  case_same_line_partial_loss
  case_body_manifest_downgraded
  case_body_manifest_foreign
  case_body_digest_forged
  case_body_length_forged
  case_result_of_another_event
  case_result_reviewed_other_head
  case_adoption_head_only_mismatch
  case_event_head_only_mismatch
  case_unowned_adoption_copy
  case_event_adoption_digest_mismatch
  case_rule_id_stable_across_adoptions
  case_body_binding_absent
  case_body_digest_absent
  case_body_length_absent
  case_null_adoption_binding_swap
  case_null_adoption_digest
  case_null_adoption_path
  case_supplied_adoption_path_differs
  case_wrong_event_kind
  case_wrong_event_kind_same_subject
  case_wrong_event_subject
  case_documented_allocation_binding
  case_ledger_fingerprint_json_object
  case_ledger_fingerprint_yaml_block
  case_ledger_fingerprint_yaml_flow
  case_never_waived
  case_inline_json_over_name_limit
  case_adapter_timeout_keeps_output
  case_event_adoption_rebound
  case_event_binding_missing
  case_bind_after_completion_refused
  case_bind_after_result_path_cleared_refused
  case_bind_without_row_refused
  case_bind_wrong_kind_refused
  case_bind_row_differs_refused
  case_bind_second_adoption_refused
  case_allocation_subset_adoption_rejected
  case_allocation_dominating_adoption_accepted
  case_recorded_rerun_covers_same_head
  case_same_head_location_limits
  case_other_head_adoption_ignored
  case_auto_private
  case_auto_internal
  case_auto_query_failed
  case_auto_public
  case_auto_head_mismatch_before_visibility
  case_severity_upgrade_keeps_identity
  case_severity_downgrade_still_blocks
}

create_template
create_datasets
create_shims
link_tool bash
base_repository_instance="$(clone_repository fundamental-house steady)"

exercise_everything

if [ "$failure_total" -ne 0 ]; then
  printf '%d failure(s) across %d case(s)\n' "$failure_total" "$case_total"
  exit 1
fi
printf 'all %d external-review fallback cases passed\n' "$case_total"
exit 0
