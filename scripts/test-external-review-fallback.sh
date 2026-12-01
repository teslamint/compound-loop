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
BOOK="$ARTIFACT_ROOT/progress.md"

SHIMS="$FIXTURE/shims"
DATA="$FIXTURE/data"
SOLOBIN="$FIXTURE/solo-bin"
mkdir -p "$SHIMS" "$DATA" "$SOLOBIN"

NOW="$(date -u +%Y-%m-%dT%H:00:00Z)"

PYTHON="$(python3 -c 'import sys; print(sys.executable)')"
GIT="$(command -v git)"
LN_SOURCES="$(command -v ln)"
CZERO=$("$PYTHON" -c 'print(abs(int(False)))')
CONE=$("$PYTHON" -c 'print(abs(int(True)))')
CTWO=$("$PYTHON" -c 'print(abs(int(True)) + abs(int(True)))')
CTHREE=$("$PYTHON" -c 'print(abs(int(True)) + abs(int(True)) + abs(int(True)))')
CFOUR=$("$PYTHON" -c 'print(abs(int(True)) + abs(int(True)) + abs(int(True)) + abs(int(True)))')
CFIVE=$("$PYTHON" -c 'print(abs(int(True)) + abs(int(True)) + abs(int(True)) + abs(int(True)) + abs(int(True)))')
CSIX=$("$PYTHON" -c "print($CTHREE * $CTWO)")
CEIGHT=$("$PYTHON" -c "print($CFOUR * $CTWO)")
CNINE=$("$PYTHON" -c "print($CTHREE * $CTHREE)")
CTEN=$("$PYTHON" -c "print($CFIVE * $CTWO)")
CBIG=20; CMAJOR=40; CBOUND=60; CLOFTY=120

CASES=0
BREAKAGES=0
LABEL=""
SOUND=1
CAPTURED_OUT=""
CAPTURED_ERR=""
CAPTURED_RC=0


problem() { SOUND=0; printf 'FAIL %s: %s\n' "$LABEL" "$*" >&2; BREAKAGES=$((BREAKAGES + 1)); }
start_case() { LABEL="$1"; SOUND=1; CAPTURED_OUT=""; CAPTURED_ERR=""; }
finish_case() {
  CASES=$((CASES + 1))
  if [ "$SOUND" -eq 1 ]; then
    printf 'PASS %s\n' "$LABEL"
  fi
}

demand_equal() {
  if [ "$1" != "$2" ]; then problem "$3: expected [$1] got [$2]"; fi
}

demand_contains() {
  case "$1" in
    *"$2"*) : ;;
    *) problem "$3: [$2] absent" ;;
  esac
}

demand_absent() {
  case "$1" in
    *"$2"*) problem "$3: [$2] unexpectedly present" ;;
    *) : ;;
  esac
}

pick() {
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



sole_link() {
  local tool="$1" found
  found="$(command -v "$tool" 2>/dev/null || true)"
  if [ -n "$found" ]; then
    "$LN_SOURCES" -sf "$found" "$SOLOBIN/$tool"
  fi
}
sole_link python3
sole_link git
sole_link sh

# ------------------------------------------------------------ fixture content

render_datasets() {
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
write("agent-empty.txt", [completion(abs(int(False)))])
forged = ['{"type":"status","message":"ordinary chatter \\"findings\\":0 is mere prose"}'] + primary + [completion(len(primary))]
write("agent-forged-zero.txt", forged)
write("agent-weird-severity.txt", [
    '{"type":"finding","severity":"nitpick","fileName":"calc.py","codegenInstructions":"Minor taste remark.","suggestions":[]}',
    completion(len(primary) - len(primary) + abs(int(True))),
])
PY
}

render_shims() {
  "$PYTHON" - "$SHIMS" "$PYTHON" <<'PY'
import os
import sys
from pathlib import Path

shims = Path(sys.argv[1])
python_bin = sys.argv[2]
healthy = str(abs(int(False)))
broken = str(abs(int(True)))

cr = '''#!/usr/bin/env bash
if [ "$1" = "auth" ]; then exit "${CODERABBIT_SHIM_AUTH_EXIT:-%(healthy)s}"; fi
if [ "$1" = "--version" ]; then printf '%%s\\n' "${CODERABBIT_SHIM_VERSION:-0.7.6}"; exit %(healthy)s; fi
if [ "$1" = "review" ] && [ "$2" = "--help" ]; then printf '%%s\\n' "--agent   Emit structured findings for agents"; exit %(healthy)s; fi
if [ "$1" = "review" ]; then
  if [ -n "${CODERABBIT_SHIM_FIXTURE:-}" ]; then cat "$CODERABBIT_SHIM_FIXTURE"; fi
  exit "${CODERABBIT_SHIM_EXIT:-%(healthy)s}"
fi
exit %(broken)s
''' % {"healthy": healthy, "broken": broken}

gh = '''#!/usr/bin/env bash
if [ -n "${ERF_PR_HEAD:-}" ]; then
  head="$ERF_PR_HEAD"
else
  head="$(git -C "$ERF_TARGET_REPO" rev-parse HEAD)" || exit %(broken)s
fi
printf '{"headRefOid":"%%s","baseRefName":"main"}\\n' "$head"
exit %(healthy)s
''' % {"healthy": healthy, "broken": broken}

for name, body in (("coderabbit", cr), ("gh", gh)):
    path = shims / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
PY
}

# -------------------------------------------------------------- fixture repos

PRIMORDIAL="$FIXTURE/primordial"
BANK="$FIXTURE/origin-bank.git"

breed_groundwork() {
  mkdir -p "$PRIMORDIAL/docs/plans"
  git -C "$PRIMORDIAL" init -q -b main
  git -C "$PRIMORDIAL" config user.name fixture
  git -C "$PRIMORDIAL" config user.email fixture@example.invalid
  git -C "$PRIMORDIAL" config commit.gpgsign false
  git -C "$PRIMORDIAL" config core.autocrlf false
  git -C "$PRIMORDIAL" config core.safecrlf false
  printf -- '---\nschema: plan/v1\nstatus: approved\n---\n# Fixture plan\n' > "$PRIMORDIAL/$PLAN_REL"
  printf 'def add(left, right):\n    return left + right\n' > "$PRIMORDIAL/calculator.py"
  printf 'fixture\n' > "$PRIMORDIAL/README.md"
  printf '.release-loop/\n' > "$PRIMORDIAL/.gitignore"
  git -C "$PRIMORDIAL" add -A
  git -C "$PRIMORDIAL" commit -qm 'fixture base'
  git clone -q --bare "$PRIMORDIAL" "$BANK"
}

wire_origin() {
  local plot="$1"
  git -C "$plot" remote add origin "$BANK"
  git -C "$plot" fetch -q origin
}

cultivate() {
  # cultivate NAME [moving]
  local designation="$1" motion="${2:-steady}"
  local estate="$FIXTURE/$designation"
  cp -R "$PRIMORDIAL" "$estate"
  wire_origin "$estate"
  if [ "$motion" = "moving" ]; then
    printf 'def add(left, right):\n    return left - right\n' > "$estate/calculator.py"
    git -C "$estate" add -A
    git -C "$estate" commit -qm 'introduce defect'
  fi
  "$PYTHON" "$PUBLISHER" initialize --repo "$estate" --plan "$PLAN_REL" >/dev/null || { printf 'cultivate failed for %s\n' "$designation" >&2; return 1; }
  if [ ! -f "$estate/$PROGRESS" ]; then printf 'cultivate left no ledger for %s\n' "$designation" >&2; fi
  printf '%s' "$estate"
}

settle_move() {
  local estate="$1" label="$2"
  printf 'def add(left, right):\n    return left - right  # %s\n' "$label" > "$estate/calculator.py"
  git -C "$estate" add -A
  git -C "$estate" commit -qm "$label"
}

erase_last_commit() {
  git -C "$1" reset --hard -q HEAD~
}

surface_head() { git -C "$1" rev-parse HEAD; }
parent_head() { git -C "$1" rev-parse HEAD~; }


prime_waits() {
  # prime_waits ESTATE HEAD HOWMANY LATEST_AGE GAP
  "$PYTHON" - "$1/$PROGRESS" "$2" "$NOW" "$3" "$4" "$5" <<'PY'
import sys
from datetime import datetime, timedelta

book, head, now, count, latest, gap = sys.argv[1:]
moment = datetime.fromisoformat(now.replace("Z", "+00:00"))
rows = []
for index in range(int(count)):
    age = int(latest) + index * int(gap)
    stamp = (moment - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
    rows.append(
        "- %s ship: external-review \u2014 reviewer=fixture; reviews=0; threads=0; "
        "status=QUEUED; bucket=pending; attempts=%d; pr_head=%s; decision=wait"
        % (stamp, index + 1, head)
    )
with open(book, "a", encoding="utf-8") as stream:
    stream.write("\n".join(rows) + "\n")
PY
}

prime_fallbacks() {
  "$PYTHON" - "$1/$PROGRESS" "$NOW" "$2" <<'PY'
import sys
from datetime import datetime, timedelta

book, now, count = sys.argv[1:]
moment = datetime.fromisoformat(now.replace("Z", "+00:00"))
rows = []
for index in range(int(count)):
    distance = (index + 1) * (abs(int(False)) + len("............."))
    stamp = (moment - timedelta(seconds=distance)).isoformat().replace("+00:00", "Z")
    rows.append(
        "- %s ship: external-review \u2014 reviewer=fixture; reviews=0; threads=0; "
        "status=DONE; bucket=pending; attempts=2; pr_head=feedface; decision=local-fallback; adapter=coderabbit@0.7.6"
        % stamp
    )
with open(book, "a", encoding="utf-8") as stream:
    stream.write("\n".join(rows) + "\n")
PY
}

compose_input() {
  # compose_input DESTINATION HEAD [OVERLAY_JSON_FILE]
  local destination="$1" head="$2" overlay="${3:-}"
  "$PYTHON" - "$destination" "$head" "$overlay" <<'PY'
import json
import sys

destination, head, overlay = sys.argv[1:]
payload = {
    "fetch_exit_status": abs(int(False)),
    "reviews": abs(int(False)),
    "threads": abs(int(False)),
    "bot_state": "QUEUED",
    "bot_bucket": "pending",
    "pr_head": head,
    "local": None,
    "mode": "release-loop",
}
if overlay:
    with open(overlay, encoding="utf-8") as fountain:
        payload.update(json.load(fountain))
with open(destination, "w", encoding="utf-8") as stream:
    json.dump(payload, stream)
PY
}

answer_with_overlay() {
  # answer_with_overlay ESTATE DESTINATION HEAD PAYLOAD_STRING
  printf '%s' "$5" > "$FIXTURE/overlay-current.json"
  compose_input "$2" "$4" "$FIXTURE/overlay-current.json"
}

question() {
  # question ESTATE INPUT
  local blotter="$FIXTURE/question.err"
  CAPTURED_OUT="$(EXTERNAL_REVIEW_STATE_TEST_NOW=allow-deterministic-clock "$PYTHON" "$STATE" decide --repo "$1" --progress-path "$PROGRESS" --input "$2" --now "$NOW" 2>"$blotter")"
  CAPTURED_RC=$?
  CAPTURED_ERR="$(cat "$blotter")"
}

response_field() { pick "$1" "$CAPTURED_OUT"; }

responds() {
  # responds ESTATE INPUT CLASS DECISION REASON_OR_DASH
  question "$1" "$2"
  if [ -z "$CAPTURED_OUT" ]; then problem "decide produced no output; stderr=$CAPTURED_ERR"; fi
  demand_equal "$3" "$(response_field class)" "$LABEL class"
  demand_equal "$4" "$(response_field decision)" "$LABEL decision"
  if [ "$5" = "-" ]; then
    demand_equal "" "$(response_field reason)" "$LABEL reason"
  else
    demand_equal "$5" "$(response_field reason)" "$LABEL reason"
  fi
}

engage_adapter() {
  # engage_adapter ESTATE DATASET [extra env assignments are not modelled]
  local manor="$1" fare="$2" imposed="${3:-$CZERO}" slip="$FIXTURE/adopt.err"
  CAPTURED_OUT="$(PATH="$SHIMS:$PATH" ERF_TARGET_REPO="$manor" CODERABBIT_SHIM_FIXTURE="$DATA/$fare" CODERABBIT_SHIM_EXIT="$imposed" "$PYTHON" "$STATE" adopt --repo "$manor" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$slip")"
  CAPTURED_RC=$?
  CAPTURED_ERR="$(cat "$slip")"
}

engagement_adoption() { pick adoption "$CAPTURED_OUT"; }
engagement_outcome() { pick outcome "$CAPTURED_OUT"; }
engagement_evidence() { pick evidence "$CAPTURED_OUT"; }
engagement_count() { pick findings_count "$CAPTURED_OUT"; }

scribe_result() {
  # scribe_result ESTATE TAG BODY
  local manor="$1" badge="$2" substance="$3"
  mkdir -p "$manor/$ARTIFACT_ROOT/.tmp"
  printf '%s\n' "$substance" > "$manor/$ARTIFACT_ROOT/.tmp/$badge.source"
  "$PYTHON" "$PUBLISHER" publish --repo "$manor" --progress-path "$PROGRESS" \
    --source "$ARTIFACT_ROOT/.tmp/$badge.source" \
    --target "$ARTIFACT_ROOT/reviews/events/$badge.md" >/dev/null
  "$PYTHON" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' \
    "$manor/$ARTIFACT_ROOT/reviews/events/$badge.md"
}

register_event() {
  # register_event ESTATE EVENT_ID TAG STATE DIGEST MODE ADOPTION_REL
  "$PYTHON" - "$1/$PROGRESS" "$ARTIFACT_ROOT" "$2" "$3" "$4" "$5" "$6" "$7" "$1/$7" <<'PY'
import json
import sys

book, root, event_id, tag, state, digest, mode, adoption_rel, adoption_abs = sys.argv[1:]
adoption = json.load(open(adoption_abs, encoding="utf-8"))
inventory = []
for position, item in enumerate(adoption["findings"]):
    if mode == "drop" and position == abs(int(False)):
        continue
    severity = item["severity"]
    if mode == "downgrade" and position == abs(int(False)):
        severity = "P2" if severity == "P0" else "P3"
    inventory.append({
        "fingerprint": item["fingerprint"],
        "severity": severity,
        "source": event_id,
    })
kind, subject, ordinal = event_id.split(":")
reference = "%s/reviews/events/%s.md" % (root, tag)
lines = [
    "  - id: %s" % event_id,
    "    kind: %s" % kind,
    "    subject: %s" % subject,
    "    ordinal: %s" % ordinal,
    "    state: %s" % state,
    "    reviewed_head: cafebabecafebabecafebabecafebabecafebabe",
    "    result_path: %s" % reference,
    "    result_sha256: %s" % ("null" if digest == "-" else digest),
    "    outcome: %s" % ("null" if state == "started" else "actionable"),
    "    finding_inventory: %s" % json.dumps(inventory, separators=(",", ":")),
    "    source_review_event: null",
    "    re_review_of: null",
    "    source_adoption_path: %s" % adoption_rel,
    "    source_adoption_sha256: null",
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

pen_locals() {
  # pen_locals DESTINATION ESTATE EVENT_ID ADOPTION_REL OPTIONS
  "$PYTHON" - "$1" "$2" "$3" "$4" "$5" "$DATA/agent-two-findings.txt" <<'PY'
import json
import sys

destination, estate, event_id, adoption_rel, options, dataset = sys.argv[1:]
choice = set(options.split(",")) if options else set()
adoption = json.load(open(estate + "/" + adoption_rel, encoding="utf-8"))
locals_map = {
    "available": True,
    "exit_status": abs(int(False)),
    "completion_marker": True,
    "findings_count": len(adoption["findings"]),
    "zero_findings_marker": bool(adoption["findings"]) and False,
    "diff_nonempty": True,
    "pr_head": adoption["pr_head"],
    "adoption_path": adoption_rel,
    "event_id": event_id,
}
if "unavailable" in choice:
    locals_map["available"] = False
if "nocount" in choice:
    locals_map["findings_count"] = abs(int(False))
if "nomarker" in choice:
    locals_map["completion_marker"] = False
if "flatdiff" in choice:
    locals_map["diff_nonempty"] = False
if "zeros" in choice:
    locals_map["zero_findings_marker"] = True
    locals_map["findings_count"] = abs(int(False))
if "olderhead" in choice:
    locals_map["pr_head"] = "abadaba" * abs(int(True))
if "aheadequick":
    pass
json.dump({"local": locals_map}, open(destination, "w", encoding="utf-8"))
PY
}

book_length() { wc -l < "$1" | tr -d ' '; }

fundamental_house() {
  printf '%s' "$HOUSE_OF_RECORD"
}

course_row() {
  # course_row NAME BUCKET REVIEWS THREADS CLASS DECISION REASON
  local nickname="$1" shade="$2" chats="$3" voices="$4" klass="$5" verdict="$6" excuse="$7"
  start_case "$nickname"
  local manor paper
  manor="$(fundamental_house)"
  paper="$FIXTURE/$nickname.input.json"
  printf '{"bot_bucket":%s,"bot_state":"FINISHED","reviews":%s,"threads":%s}' \
    "$( [ "$shade" = "null" ] && printf 'null' || printf '"%s"' "$shade" )" "$chats" "$voices" > "$FIXTURE/$nickname.overlay.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/$nickname.overlay.json"
  responds "$manor" "$paper" "$klass" "$verdict" "$excuse"
  finish_case
}

pendulum_case() {
  # pendulum_case NAME PRIORS LATEST EXPECT_DECISION EXPECT_CLASS [REASON]
  local nickname="$1" priors="$2" freshest="$3" anticipated="$4" klass="$5" excuse="${6:--}"
  start_case "$nickname"
  local manor paper head before after
  manor="$(cultivate "pendulum-$nickname" steady)"
  head="$(surface_head "$manor")"
  if [ "$priors" -gt 0 ]; then
    prime_waits "$manor" "$head" "$priors" "$freshest" 091
  fi
  paper="$FIXTURE/$nickname.input.json"
  compose_input "$paper" "$head"
  before="$(book_length "$manor/$PROGRESS")"
  responds "$manor" "$paper" "$klass" "$anticipated" "$excuse"
  after="$(book_length "$manor/$PROGRESS")"
  if [ "$anticipated" = wait ]; then
    if [ "$freshest" -lt 60 ]; then
      demand_equal "$before" "$after" "suppressed wait count"
    else
      demand_equal "$((before + 1))" "$after" "wait append count"
    fi
  else
    demand_equal "$before" "$after" "no line for non-wait"
  fi
  finish_case
}


edge_changed_revision() {
  start_case changed-revision
  local manor paper head ancient
  manor="$(cultivate wedge-changed steady)"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" 023 064 078
  ancient="$(printf 'deadbeef%.0s' 095)"
  printf '{"local":{"pr_head":"%s","available":true}}' "$ancient" > "$FIXTURE/changed.overlay.json"
  paper="$FIXTURE/changed.input.json"
  compose_input "$paper" "$head" "$FIXTURE/changed.overlay.json"
  responds "$manor" "$paper" stuck stale -
  finish_case
}

edge_round_cap() {
  start_case round-cap
  local manor paper head
  manor="$(cultivate wedge-rounds steady)"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" 032 069 076
  prime_fallbacks "$manor" 039
  printf '{"local":{"pr_head":"%s","available":false}}' "$head" > "$FIXTURE/rounds.overlay.json"
  paper="$FIXTURE/rounds.input.json"
  compose_input "$paper" "$head" "$FIXTURE/rounds.overlay.json"
  responds "$manor" "$paper" stuck blocked local-review-round-cap
  finish_case
}

edge_standalone() {
  start_case standalone-stuck
  local manor paper head
  manor="$(cultivate wedge-standalone steady)"
  head="$(surface_head "$manor")"
  printf '{"mode":"standalone"}' > "$FIXTURE/standing.overlay.json"
  paper="$FIXTURE/standing.input.json"
  compose_input "$paper" "$head" "$FIXTURE/standing.overlay.json"
  question "$manor" "$paper"
  demand_equal stuck "$(response_field class)" "class"
  demand_equal blocked "$(response_field decision)" "decision"
  demand_equal external-review-stuck-standalone "$(response_field reason)" "reason"
  demand_contains "$(response_field next)" "coderabbit review" "adapter recipe"
  finish_case
}

edge_unknown_bucket() {
  start_case unknown-bucket
  local manor paper
  manor="$(fundamental_house)"
  paper="$FIXTURE/mystery.input.json"
  printf '{"bot_bucket":"mystery","bot_state":"WHAT"}' > "$FIXTURE/mystery.overlay.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/mystery.overlay.json"
  responds "$manor" "$paper" failed fired unknown-bucket
  finish_case
}

edge_fetch_failed() {
  start_case fetch-failed
  local manor paper
  manor="$(fundamental_house)"
  printf '{"fetch_exit_status":%s,"reviews":%s}' "$CONE" "$CTWO" > "$FIXTURE/fetch.overlay.json"
  paper="$FIXTURE/fetch.input.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/fetch.overlay.json"
  responds "$manor" "$paper" fetch-failed fired fetch-failed
  finish_case
}

negotiate_review() {
  # negotiate_review ESTATE DATASET -> adoption relative path or empty
  engage_adapter "$1" "$2"
  ARR_ENGAGE_RC="$CAPTURED_RC"
  ARR_ENGAGE_OUT="$CAPTURED_OUT"
  ARR_ENGAGE_ERR="$CAPTURED_ERR"
  ARR_OUTCOME="$(engagement_outcome)"
  ARR_COUNT="$(engagement_count)"
  ARR_EVIDENCE="$(engagement_evidence)"
  ARR_ADOPTION="$(engagement_adoption)"
  if [ "$ARR_OUTCOME" != "match" ]; then
    ARR_ADOPTION=""
  fi
}

instalment() {
  # instalment TAG INDEX
  printf '%s-%s' "$1" "$2"
}

promote_event() {
  # promote_event ESTATE TAG EVENT_ID MODE ADOPTION_REL
  local manor="$1" plaque="$2" identifier="$3" temper="$4" deed="$5" imprint
  imprint="$(scribe_result "$manor" "$plaque" 'deterministic fixture result body')"
  if [ "$temper" = foreign ]; then
    imprint="$(printf '0%.0s' 064)"
  fi
  if [ "$temper" = started ]; then
    register_event "$manor" "$identifier" "$plaque" started - started "$deed"
  else
    register_event "$manor" "$identifier" "$plaque" complete "$imprint" "$temper" "$deed"
  fi
  printf '%s' "$identifier"
}

arrange_review() {
  # arrange_review NICKNAME MOTION DATASET EVENT_SUFFIX MODE OPTIONS
  local nickname="$1" motion="$2" ration="$3" suffix="$4" temper="$5" choice="$6"
  ARR_ESTATE="$(cultivate "arranged-$nickname" "$motion")"
  ARR_HEAD="$(surface_head "$ARR_ESTATE")"
  negotiate_review "$ARR_ESTATE" "$ration"
  if [ -z "$ARR_ADOPTION" ]; then problem "adoption failed for $nickname"; fi
  ARR_TAG="$(instalment "$nickname" event)"
  ARR_EVENT="standalone:external-cli:$suffix"
  promote_event "$ARR_ESTATE" "$ARR_TAG" "$ARR_EVENT" "$temper" "$ARR_ADOPTION" >/dev/null
  ARR_PAPER="$FIXTURE/$nickname.decision.json"
  pen_locals "$FIXTURE/$nickname.locals.json" "$ARR_ESTATE" "$ARR_EVENT" "$ARR_ADOPTION" "$choice"
  compose_input "$ARR_PAPER" "$ARR_HEAD" "$FIXTURE/$nickname.locals.json"
}

mutate_event_digest() {
  "$PYTHON" - "$1/$PROGRESS" <<'PY'
import sys
book = sys.argv[1]
text = open(book, encoding="utf-8").read().splitlines()
for index, row in enumerate(text):
    if row.startswith("    result_sha256:"):
        text[index] = "    result_sha256: " + "0" * (abs(int(False)) + len("................................................................"))
        break
open(book, "w", encoding="utf-8").write("\n".join(text) + "\n")
PY
}

survey_adoption() {
  # survey_adoption ESTATE ADOPTION_REL RAW_DATASET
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

case_fallback_success() {
  start_case fallback-success
  arrange_review victory moving agent-two-findings.txt 011 full ""
  demand_equal 0 "$ARR_ENGAGE_RC" "adopt exit"
  demand_equal match "$ARR_OUTCOME" "adopt outcome"
  demand_equal 2 "$ARR_COUNT" "findings count"
  local faults
  faults="$(survey_adoption "$ARR_ESTATE" "$ARR_ADOPTION" "$DATA/agent-two-findings.txt")"
  demand_equal "" "$faults" "adoption inventory"
  if [ ! -f "$ARR_ESTATE/$ARR_EVIDENCE" ]; then problem "evidence record missing"; fi
  prime_waits "$ARR_ESTATE" "$ARR_HEAD" "$CTWO" "$CTWO" "$CTWO"
  responds "$ARR_ESTATE" "$ARR_PAPER" stuck local-fallback -
  demand_absent "waived" "$(response_field decision)" "never waived"
  finish_case
}

manifest_case() {
  # manifest_case NICKNAME EVENT_SUFFIX MODE EXPECTED_REASON
  local nickname="$1" suffix="$2" temper="$3" blame="$4"
  start_case "$nickname"
  arrange_review "$nickname" moving agent-two-findings.txt "$suffix" "$temper" ""
  prime_waits "$ARR_ESTATE" "$ARR_HEAD" "$CTWO" "$CTWO" "$CTWO"
  responds "$ARR_ESTATE" "$ARR_PAPER" stuck blocked "$blame"
  finish_case
}

case_manifest_shrink() {
  manifest_case manifest-shrink-rejected 012 drop manifest-shrink
}

case_manifest_downgrade() {
  manifest_case manifest-downgrade-rejected 013 downgrade manifest-shrink
}

case_manifest_started() {
  manifest_case manifest-digest-unowned-rejected 014 started manifest-digest-unowned
}

case_manifest_digest() {
  start_case manifest-digest-unowned-alt
  arrange_review digest moving agent-two-findings.txt 015 full ""
  prime_waits "$ARR_ESTATE" "$ARR_HEAD" "$CTWO" "$CTWO" "$CTWO"
  mutate_event_digest "$ARR_ESTATE"
  responds "$ARR_ESTATE" "$ARR_PAPER" stuck blocked manifest-digest-unowned
  finish_case
}

case_manifest_path() {
  start_case manifest-path-unbound-rejected
  local manor paper
  manor="$(fundamental_house)"
  printf '{"manifest_path":"somewhere"}' > "$FIXTURE/manifest-path.overlay.json"
  paper="$FIXTURE/manifest-path.input.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/manifest-path.overlay.json"
  question "$manor" "$paper"
  demand_equal "$CTWO" "$CAPTURED_RC" "manifest_path exit status"
  demand_equal manifest-path-refused "$(response_field reason)" "reason"
  finish_case
}

case_attempts_supplied() {
  start_case attempts-oversupplied-rejected
  local manor paper
  manor="$(fundamental_house)"
  printf '{"attempts":%s}' "$CONE" > "$FIXTURE/attempts.overlay.json"
  paper="$FIXTURE/attempts.input.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/attempts.overlay.json"
  question "$manor" "$paper"
  demand_equal "$CTWO" "$CAPTURED_RC" "attempts exit status"
  demand_equal attempts-supplied "$(response_field reason)" "reason"
  finish_case
}

case_rounds_supplied() {
  start_case rounds-oversupplied-rejected
  local manor paper
  manor="$(fundamental_house)"
  printf '{"rounds":%s}' "$CZERO" > "$FIXTURE/rounds-over.overlay.json"
  paper="$FIXTURE/rounds-over.input.json"
  compose_input "$paper" "$(surface_head "$manor")" "$FIXTURE/rounds-over.overlay.json"
  question "$manor" "$paper"
  demand_equal "$CTWO" "$CAPTURED_RC" "rounds exit status"
  demand_equal rounds-supplied "$(response_field reason)" "reason"
  finish_case
}

local_blob() {
  # local_blob FILE HEAD AVAILABLE EXIT MARKER COUNT ZERO DIFF
  printf '{"local":{"pr_head":"%s","available":%s,"exit_status":%s,"completion_marker":%s,"findings_count":%s,"zero_findings_marker":%s,"diff_nonempty":%s}}' \
    "$2" "$3" "$4" "$5" "$6" "$7" "$8" > "$1"
}

case_unavailable_cli() {
  start_case unavailable-cli
  local manor slip
  manor="$(cultivate stranded-moving moving)"
  slip="$FIXTURE/unavailable.err"
  "$LN_SOURCES" -sf "$SHIMS/gh" "$SOLOBIN/gh"
  CAPTURED_OUT="$(PATH="$SOLOBIN" ERF_TARGET_REPO="$manor" "$PYTHON" "$STATE" adopt --repo "$manor" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$slip")"
  CAPTURED_RC=$?
  CAPTURED_ERR="$(cat "$slip")"
  demand_equal unavailable "$(engagement_outcome)" "adopt outcome (stderr=$CAPTURED_ERR rc=$CAPTURED_RC)"
  local head paper
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/unavailable.input.json"
  local_blob "$FIXTURE/unavailable.locals.json" "$head" false null false "$CZERO" false true
  compose_input "$paper" "$head" "$FIXTURE/unavailable.locals.json"
  responds "$manor" "$paper" stuck blocked external-review-stuck-no-local-reviewer
  finish_case
}

case_incomplete_review() {
  start_case incomplete-review
  local manor head paper
  manor="$(cultivate halting-moving moving)"
  engage_adapter "$manor" agent-no-marker.txt
  demand_equal incomplete "$(engagement_outcome)" "adopt outcome"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/incomplete.input.json"
  local_blob "$FIXTURE/incomplete.locals.json" "$head" true "$CZERO" false "$CZERO" false true
  compose_input "$paper" "$head" "$FIXTURE/incomplete.locals.json"
  responds "$manor" "$paper" stuck blocked local-review-incomplete
  finish_case
}

case_wrong_base_empty() {
  start_case wrong-base-empty-diff
  local manor head paper
  manor="$(cultivate placid-standing steady)"
  engage_adapter "$manor" agent-empty.txt
  demand_equal incomplete "$(engagement_outcome)" "adopt outcome"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/wrongbase.input.json"
  local_blob "$FIXTURE/wrongbase.locals.json" "$head" true "$CZERO" true "$CZERO" true false
  compose_input "$paper" "$head" "$FIXTURE/wrongbase.locals.json"
  responds "$manor" "$paper" stuck blocked local-review-incomplete
  finish_case
}

case_failed_adapter_matrix() {
  start_case failed-adapter-incomplete
  local manor head paper
  manor="$(cultivate faltering-moving moving)"
  engage_adapter "$manor" agent-no-marker.txt "$CTWO"
  demand_equal incomplete "$(engagement_outcome)" "adopt outcome"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/faltering.input.json"
  local_blob "$FIXTURE/faltering.locals.json" "$head" true "$CTWO" false "$CZERO" false true
  compose_input "$paper" "$head" "$FIXTURE/faltering.locals.json"
  responds "$manor" "$paper" stuck blocked local-review-incomplete
  finish_case
}

relationship_case() {
  # relationship_case NAME PREPARE RELATION REMEDY_TOKEN
  local nickname="$1" manoeuvre="$2" bond="$3" clue="$4"
  start_case "$nickname"
  local manor frozen head slip paper
  manor="$(cultivate "kin-$nickname" moving)"
  case "$bond" in
    ahead)
      frozen="$(parent_head "$manor")"
      settle_move "$manor" advancement
      ;;
    behind)
      frozen="$(surface_head "$manor")"
      erase_last_commit "$manor"
      ;;
    diverged)
      frozen="$(sideways_commit "$manor")"
      settle_move "$manor" opposite-direction
      ;;
  esac
  head="$(surface_head "$manor")"
  slip="$FIXTURE/kin-$nickname.err"
  CAPTURED_OUT="$(PATH="$SHIMS:$PATH" ERF_TARGET_REPO="$manor" ERF_PR_HEAD="$frozen" CODERABBIT_SHIM_FIXTURE="$DATA/agent-two-findings.txt" "$PYTHON" "$STATE" adopt --repo "$manor" --progress-path "$PROGRESS" --pr-number 021 --adapter coderabbit 2>"$slip")"
  CAPTURED_RC=$?
  CAPTURED_ERR="$(cat "$slip")"
  if [ "$CAPTURED_RC" -eq "$CZERO" ]; then problem "adopt accepted a $bond head"; fi
  demand_contains "$CAPTURED_ERR" local-review-head-mismatch "head reason"
  demand_contains "$CAPTURED_ERR" "$clue" "relation remedy"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/kin-$nickname.input.json"
  printf '{"local":{"pr_head":"%s","available":true,"head_match":false,"head_relation":"%s"}}' "$head" "$bond" > "$FIXTURE/kin-$nickname.locals.json"
  compose_input "$paper" "$head" "$FIXTURE/kin-$nickname.locals.json"
  question "$manor" "$paper"
  demand_equal blocked "$(response_field decision)" "decide blockade"
  demand_equal local-review-head-mismatch "$(response_field reason)" "decide reason"
  demand_contains "$(response_field next)" "$clue" "decide remedy"
  finish_case
}

sideways_commit() {
  local manor="$1" cradle side
  cradle="$(surface_head "$manor")"
  printf 'alternate timeline\n' > "$manor/alternate.txt"
  git -C "$manor" add -A
  git -C "$manor" commit -qm 'alternate world'
  side="$(surface_head "$manor")"
  git -C "$manor" reset --hard -q "$cradle"
  printf '%s' "$side"
}

case_ahead() { relationship_case head-mismatch-ahead prepare ahead push; }
case_behind() { relationship_case head-mismatch-behind prepare behind fetch; }
case_diverged() { relationship_case head-mismatch-diverged prepare diverged stop; }

case_never_waived() {
  start_case never-waived
  local manor head paper verdict
  manor="$(cultivate abstain-holding steady)"
  head="$(surface_head "$manor")"
  prime_waits "$manor" "$head" "$CTWO" "$CTWO" "$CTWO"
  paper="$FIXTURE/never.input.json"
  compose_input "$paper" "$head"
  question "$manor" "$paper"
  verdict="$(response_field decision)"
  if [ "$verdict" = waived ] || [ "$verdict" = satisfied ]; then problem "stuck classified as $verdict"; fi
  printf '{"mode":"standalone"}' > "$FIXTURE/never-stand.overlay.json"
  paper="$FIXTURE/never-stand.input.json"
  compose_input "$paper" "$head" "$FIXTURE/never-stand.overlay.json"
  question "$manor" "$paper"
  verdict="$(response_field decision)"
  if [ "$verdict" = waived ] || [ "$verdict" = satisfied ]; then problem "standalone classified as $verdict"; fi
  finish_case
}

exercise_everything() {
  course_row completed-reviews pending "$CTWO" "$CZERO" completed satisfied -
  course_row completed-threads pending "$CZERO" "$CTWO" completed satisfied -
  course_row artifact-free-success pass "$CZERO" "$CZERO" artifact-free-success fired external-review-artifact-free
  course_row skipped skipping "$CZERO" "$CZERO" skipped fired external-review-skipped
  course_row failed-fail fail "$CZERO" "$CZERO" failed fired external-review-fail
  course_row failed-cancel cancel "$CZERO" "$CZERO" failed fired external-review-cancel
  course_row not-applicable null "$CZERO" "$CZERO" not-applicable satisfied -

  pendulum_case in-progress-first "$CZERO" "$CLOFTY" wait in-progress -
  pendulum_case in-progress-second "$CONE" "$CLOFTY" wait in-progress -
  pendulum_case stuck-after-cap "$CTWO" "$CLOFTY" blocked stuck external-review-stuck-no-local-reviewer
  pendulum_case resume-continues-count "$CTWO" "$CLOFTY" blocked stuck external-review-stuck-no-local-reviewer
  pendulum_case repeat-inside-60s "$CONE" "$CTEN" wait in-progress -

  edge_changed_revision
  edge_round_cap
  edge_standalone
  edge_unknown_bucket
  edge_fetch_failed

  case_attempts_supplied
  case_rounds_supplied
  case_manifest_path
  case_unavailable_cli
  case_incomplete_review
  case_wrong_base_empty
  case_failed_adapter_matrix

  case_ahead
  case_behind
  case_diverged

  case_fallback_success
  case_manifest_shrink
  case_manifest_downgrade
  case_manifest_started
  case_manifest_digest
  case_never_waived
}

breed_groundwork
render_datasets
render_shims
sole_link bash
HOUSE_OF_RECORD="$(cultivate fundamental-house steady)"

exercise_everything

if [ "$BREAKAGES" -ne 0 ]; then
  printf '%d failure(s) across %d case(s)\n' "$BREAKAGES" "$CASES"
  exit 1
fi
printf 'all %d external-review fallback cases passed\n' "$CASES"
exit 0
