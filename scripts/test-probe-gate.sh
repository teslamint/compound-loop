#!/usr/bin/env bash
# Fixture tests for skills/implementing/scripts/probe-gate.py.
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GATE="$ROOT/skills/implementing/scripts/probe-gate.py"
PUBLISHER="$ROOT/skills/implementing/scripts/phase-artifact-integrity.py"
FIXTURE="$(mktemp -d "${TMPDIR:-/tmp}/probe-gate.XXXXXX")"
trap 'rm -rf "$FIXTURE"' EXIT

PLAN_REL="docs/plans/2026-09-07-001-feat-fixture-plan.md"
ARTIFACT_ROOT=".release-loop/runs/2026-09-07-001-feat-fixture-plan"
PROGRESS="$ARTIFACT_ROOT/progress.md"

FAILURES=0
CASE=""
CASE_OK=1

begin() {
  CASE="$1"
  CASE_OK=1
}

fail() {
  CASE_OK=0
  printf 'FAIL %s: %s\n' "$CASE" "$1" >&2
}

check_eq() {
  if [ "$1" != "$2" ]; then
    fail "$3: expected '$1' got '$2'"
  fi
}

check_contains() {
  case "$1" in
    *"$2"*) : ;;
    *) fail "$3: '$2' not found" ;;
  esac
}

check_not_contains() {
  case "$1" in
    *"$2"*) fail "$3: '$2' unexpectedly found" ;;
    *) : ;;
  esac
}

end() {
  if [ "$CASE_OK" -eq 1 ]; then
    printf 'PASS %s\n' "$CASE"
  else
    FAILURES=$((FAILURES + 1))
  fi
}

# ---------------------------------------------------------------- plan writers

plan_head() {
  cat >"$1" <<'EOF'
---
schema: plan/v1
status: approved
---

# Fixture plan

Fixture plan body for probe-gate tests.

EOF
}

# plan_base FILE P1COMMAND P1EXPECTED P1FALLBACK
plan_base() {
  local file="$1" p1cmd="$2" p1exp="$3" p1fb="$4"
  plan_head "$file"
  cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: ${p1cmd}
    expected: ${p1exp}
    fallback: ${p1fb}
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md
  P2:
    command: procedure
    steps:
      1. Open the fixture console.
      2. Read the fixture banner.
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P2-<attempt>.md

## U3: Fixture unit three

Prerequisites: P1, P2
EOF
}

plan_default() {
  plan_base "$1" "printf 'marker-ok\n'" "stdout contains marker-ok" "none"
}

plan_tab() {
  plan_head "$1"
  {
    printf '## U1: Fixture unit one\n\n'
    printf 'Probes:\n'
    printf '  P1:\n'
    printf '\tcommand: printf 1\n'
    printf '    expected: stdout contains marker-ok\n'
    printf '    fallback: none\n'
    printf '    evidence: %s/evidence/U1/probe-P1-<attempt>.md\n' "$ARTIFACT_ROOT"
    printf '\n## U3: Fixture unit three\n\nPrerequisites: P1\n'
  } >>"$1"
}

plan_variant() {
  # plan_variant FILE VARIANT
  local file="$1" variant="$2"
  plan_head "$file"
  case "$variant" in
    fenced-in-unit)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

Template for future units:

\`\`\`markdown
## U9: Template unit

Probes:                             # optional; this unit owns each listed probe
  P<N>:
    command: <shell command>
Prerequisites: P<N>, P<M>           # optional; probes whose pass evidence must exist
\`\`\`

## U3: Fixture unit three

Prerequisites: P1
EOF
      ;;
    indented-fence-marker)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

An indented example line, which CommonMark treats as code content:

    \`\`\`

Prerequisites: P1
EOF
      ;;
    mismatched-fence-char)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

~~~text
\`\`\`
~~~

Prerequisites: P1
EOF
      ;;
    unclosed-fence)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

\`\`\`markdown
Prerequisites: P1
EOF
      ;;
    dangling)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

Prerequisites: P9
EOF
      ;;
    double-owned)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U2: Fixture unit two

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U2/probe-P1-<attempt>.md
EOF
      ;;
    command-with-steps)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    steps:
      1. Not allowed on a command probe.
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md
EOF
      ;;
    procedure-without-steps)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P2:
    command: procedure
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P2-<attempt>.md
EOF
      ;;
    self-prerequisite)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

Prerequisites: P1
EOF
      ;;
    procedure-exit-clause)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P2:
    command: procedure
    steps:
      1. Open the fixture console.
      2. Read the fixture banner.
    expected: exit 0; stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P2-<attempt>.md
EOF
      ;;
    split-units)
      cat >>"$file" <<EOF
## U7: Fixture unit seven

## U7a: Fixture unit seven-a

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U7a/probe-P1-<attempt>.md

## U7b: Fixture unit seven-b

Prerequisites: P1
EOF
      ;;
    fence-info-string)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

~~~markdown
Example of a nested block:
~~~text
inner example
~~~

Prerequisites: P1
EOF
      ;;
    probes-header-comment)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:                             # optional; this unit owns each listed probe
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

Prerequisites: P1
EOF
      ;;
    prerequisites-outside-unit)
      cat >>"$file" <<EOF
Prerequisites: P1

## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md
EOF
      ;;
    unparseable)
      cat >>"$file" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: prints something useful
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

## U3: Fixture unit three

Prerequisites: P1
EOF
      ;;
    *)
      printf 'unknown plan variant %s\n' "$variant" >&2
      exit 1
      ;;
  esac
}

# ------------------------------------------------------------------- fixtures

new_repo() {
  # new_repo NAME  -> prints repo path; plan must be written by the caller hook
  local name="$1"
  local repo="$FIXTURE/$name"
  mkdir -p "$repo/docs/plans"
  git -C "$repo" init -q -b main
  git -C "$repo" config user.name fixture
  git -C "$repo" config user.email fixture@example.invalid
  git -C "$repo" config commit.gpgsign false
  git -C "$repo" config core.autocrlf false
  git -C "$repo" config core.safecrlf false
  printf '%s\n' "$repo"
}

seal_repo() {
  local repo="$1"
  printf 'fixture\n' >"$repo/README.md"
  git -C "$repo" add -A >/dev/null 2>&1
  git -C "$repo" commit -qm 'fixture base' >/dev/null 2>&1
  python3 "$PUBLISHER" initialize --repo "$repo" --plan "$PLAN_REL" >/dev/null
}

fixture_default() {
  local repo
  repo="$(new_repo "$1")"
  plan_default "$repo/$PLAN_REL"
  seal_repo "$repo"
  printf '%s\n' "$repo"
}

fixture_with_plan() {
  # fixture_with_plan NAME VARIANT
  local repo
  repo="$(new_repo "$1")"
  plan_variant "$repo/$PLAN_REL" "$2"
  seal_repo "$repo"
  printf '%s\n' "$repo"
}

fixture_probe() {
  # fixture_probe NAME COMMAND EXPECTED FALLBACK
  local repo
  repo="$(new_repo "$1")"
  plan_base "$repo/$PLAN_REL" "$2" "$3" "$4"
  seal_repo "$repo"
  printf '%s\n' "$repo"
}

own_artifact() {
  # own_artifact REPO TARGET_RELATIVE CONTENT
  local repo="$1" target="$2" content="$3" name
  name="$(basename "$target")"
  mkdir -p "$repo/$ARTIFACT_ROOT/.tmp"
  printf '%s\n' "$content" >"$repo/$ARTIFACT_ROOT/.tmp/$name"
  python3 "$PUBLISHER" publish --repo "$repo" --progress-path "$PROGRESS" \
    --source "$ARTIFACT_ROOT/.tmp/$name" --target "$ARTIFACT_ROOT/$target" >/dev/null
}

gate() {
  local repo="$1"
  shift
  python3 "$GATE" "$@" --repo "$repo" --progress-path "$PROGRESS" --plan "$PLAN_REL"
}

record_p1() {
  gate "$1" record --probe P1 >/dev/null 2>&1
}

record_p2() {
  local repo="$1"
  printf 'marker-ok observed by hand\n' >"$FIXTURE/observed-$$.txt"
  gate "$repo" record --probe P2 --observer alice --observed-file "$FIXTURE/observed-$$.txt" >/dev/null 2>&1
}

record_both() {
  record_p1 "$1"
  record_p2 "$1"
}

status_of() {
  python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["status"])'
}

check_status() {
  gate "$1" check --unit "$2" 2>/dev/null | status_of
}

check_field() {
  # check_field REPO UNIT FIELD
  gate "$1" check --unit "$2" 2>/dev/null | python3 -c '
import json, sys
value = json.loads(sys.stdin.read()).get(sys.argv[1])
print("" if value is None else value)
' "$3"
}

audit_field() {
  # audit_field REPO UNIT FIELD
  gate "$1" audit --all 2>/dev/null | python3 -c '
import json, sys
unit, field = sys.argv[1], sys.argv[2]
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    row = json.loads(line)
    if row.get("unit") == unit:
        value = row.get(field)
        print(json.dumps(value) if not isinstance(value, str) else value)
        break
else:
    print("NOROW")
' "$2" "$3"
}

ledger() {
  cat "$1/$PROGRESS"
}

# ----------------------------------------------------------------------- cases

case_pass() {
  begin pass
  local repo
  repo="$(fixture_default pass)"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3"
  check_not_contains "$(ledger "$repo")" "late_for" "ledger"
  end
}

case_unavailable_with_fallback() {
  begin unavailable-with-fallback
  local repo
  repo="$(fixture_probe unavailable-with-fallback "sh -c 'exit 127'" "stdout contains marker-ok" "read the value from the spec table")"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3"
  check_contains "$(ledger "$repo")" "outcome=unavailable" "ledger"
  end
}

case_missing() {
  begin missing
  local repo
  repo="$(fixture_default missing)"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3 before record"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after record"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=match" "ledger line"
  check_contains "$(ledger "$repo")" "evidence=$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md" "ledger evidence"
  [ -f "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.raw.txt" ] || fail "raw output not published"
  end
}

case_late() {
  begin late
  local repo
  repo="$(fixture_default late)"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief"
  record_both "$repo"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  end
}

case_dispatch_without_gate() {
  begin dispatch-without-gate
  local repo
  repo="$(fixture_default dispatch-without-gate)"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief"
  record_both "$repo"
  check_eq "late" "$(audit_field "$repo" U3 status)" "audit U3"
  end
}

case_owner_stamped_late() {
  # A record stamped for its own owner is consuming evidence: the owner is
  # late, exactly as a dependent that lists the probe would be.
  begin owner-stamped-late
  local repo
  repo="$(fixture_default owner-stamped-late)"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  # U1 owns P1 and P2 and implicitly lists both, so both are recorded.
  record_both "$repo"
  if ! grep -q 'late_for: \[U1\]' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "record does not stamp the owner in late_for"
  fi
  check_eq "late" "$(check_status "$repo" U1)" "check U1"
  check_eq "late" "$(owned_status "$repo" U1 P1)" "check U1 owned P1"
  check_eq "late" "$(owned_status "$repo" U1 P2)" "check U1 owned P2"
  check_eq "late" "$(audit_field "$repo" U1 status)" "audit U1"
  end
}

case_owner_recorded_before_brief_passes() {
  # The control: a fresh unit records its owned probes before its brief is
  # published, so no late_for stamp names it and the owner passes.
  begin owner-recorded-before-brief-passes
  local repo
  repo="$(fixture_default owner-recorded-before-brief-passes)"
  record_both "$repo"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  check_eq "pass" "$(check_status "$repo" U1)" "check U1"
  check_eq "pass" "$(owned_status "$repo" U1 P1)" "check U1 owned P1"
  check_eq "pass" "$(audit_field "$repo" U1 status)" "audit U1"
  end
}

fixture_owner_with_prereq() {
  # U1 owns P1 and depends on P2, which U2 owns.
  local repo
  repo="$(new_repo "$1")"
  plan_head "$repo/$PLAN_REL"
  cat >>"$repo/$PLAN_REL" <<EOF
## U1: Fixture unit one

Probes:
  P1:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U1/probe-P1-<attempt>.md

Prerequisites: P2

## U2: Fixture unit two

Probes:
  P2:
    command: printf 'marker-ok\n'
    expected: stdout contains marker-ok
    fallback: none
    evidence: ${ARTIFACT_ROOT}/evidence/U2/probe-P2-<attempt>.md
EOF
  seal_repo "$repo"
  printf '%s\n' "$repo"
}

case_owner_anchor_not_applied() {
  # The git anchor is dependent-scoped: an owned probe whose subject_head is
  # at or after the owner's landed commits stays pass. The row itself may be
  # late through the genuine prerequisite P2, so the owned entry is judged.
  begin owner-anchor-not-marked-late
  local repo before coded
  repo="$(fixture_owner_with_prereq owner-anchor-not-marked-late)"
  before="$(git -C "$repo" rev-parse HEAD)"
  coded="$(commit_label "$repo" landed-before-probe.txt 'code landed before probe')"
  record_p1 "$repo"
  record_p2 "$repo"
  printf -- '- 2026-09-06T01:00:00Z implement: Unit 1: complete (commits %s..%s)\n' "$before" "$coded" >>"$repo/$PROGRESS"
  check_eq "pass" "$(owned_status "$repo" U1 P1)" "check U1 owned P1"
  end
}

case_redispatch_keeps_late() {
  begin redispatch-keeps-late
  local repo
  repo="$(fixture_default redispatch-keeps-late)"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief"
  record_both "$repo"
  own_artifact "$repo" "briefs/U3-brief-2.md" "U3 brief second dispatch"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  end
}

case_unbriefed() {
  begin unbriefed
  local repo
  repo="$(fixture_default unbriefed)"
  record_both "$repo"
  printf -- '- 2026-09-08T00:00:00Z implement: U3 dispatched prerequisites=[P1,P2] gate=pass\n' >>"$repo/$PROGRESS"
  check_eq "unbriefed" "$(audit_field "$repo" U3 status)" "audit U3"
  end
}

case_current_unit_not_dispatch() {
  # Implement sets current_unit on entering a unit, before Step 1a. That alone
  # must not mark the unit dispatched: missing -> record -> check = pass.
  begin current-unit-before-gate-pass
  local repo
  repo="$(fixture_default current-unit-before-gate-pass)"
  sed -i.bak 's|^current_unit: null$|current_unit: U3|' "$repo/$PROGRESS"
  rm -f "$repo/$PROGRESS.bak"
  check_eq "current_unit: U3" "$(grep '^current_unit:' "$repo/$PROGRESS")" "fixture current_unit"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3 before record"
  record_both "$repo"
  if grep -q 'late_for: \[U3\]' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "record stamped U3 late from current_unit alone"
  fi
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after record"
  end
}

case_dispatch_line_with_current_unit_late() {
  # A resumed unit whose dispatch line is already in the Log stays late.
  begin dispatch-line-with-current-unit-late
  local repo
  repo="$(fixture_default dispatch-line-with-current-unit-late)"
  sed -i.bak 's|^current_unit: null$|current_unit: U3|' "$repo/$PROGRESS"
  rm -f "$repo/$PROGRESS.bak"
  printf -- '- 2026-09-08T00:00:00Z implement: U3 dispatched prerequisites=[P1,P2] gate=pass\n' >>"$repo/$PROGRESS"
  record_both "$repo"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  end
}

case_brief_after_probe() {
  begin brief-after-probe
  local repo
  repo="$(fixture_default brief-after-probe)"
  own_artifact "$repo" "reports/U3-report.md" "U3 report without commits"
  record_both "$repo"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief published late"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  end
}

case_code_ancestor_of_probe() {
  begin code-ancestor-of-probe
  local repo before probe
  repo="$(fixture_default code-ancestor-of-probe)"
  before="$(git -C "$repo" rev-parse HEAD)"
  commit_label "$repo" landed-before.txt 'code landed before probe' >/dev/null
  record_both "$repo"
  probe="$(git -C "$repo" rev-parse HEAD)"
  printf -- '- 2026-09-09T01:00:00Z implement: Unit 3: complete (commits %s..%s)\n' "$before" "$probe" >>"$repo/$PROGRESS"
  check_eq "late" "$(audit_field "$repo" U3 status)" "audit U3"
  end
}

case_record_digest_enforced() {
  begin record-digest-enforced
  local repo
  repo="$(fixture_default record-digest-enforced)"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief forces a late stamp"
  record_both "$repo"
  if ! grep -q 'late_for: \[U3\]$' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "fixture record did not earn a late_for stamp"
  fi
  sed -i.bak 's|^late_for: \[[^]]*\]$|late_for: []|' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"
  rm -f "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md.bak"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  check_contains "$(check_field "$repo" U3 reason)" "P1: published record does not match its journal digest" "check reason"
  end
}

commit_label() {
  # commit_label REPO FILENAME LABEL -> prints the new commit SHA
  local repo="$1" filename="$2" label="$3"
  printf '%s\n' "$label" >"$repo/$filename"
  git -C "$repo" add "$filename" >/dev/null
  git -C "$repo" commit -qm "$label"
  git -C "$repo" rev-parse HEAD
}

case_abbreviated_anchor() {
  begin abbreviated-anchor
  local repo before coded probe
  repo="$(fixture_default abbreviated-anchor)"
  before="$(git -C "$repo" rev-parse HEAD)"
  coded="$(commit_label "$repo" prior-code.txt 'pre-probe code')"
  record_both "$repo"
  probe="$(git -C "$repo" rev-parse HEAD)"
  printf -- '- 2026-09-09T01:00:00Z implement: Unit 3: complete (commits %.7s..%.7s); review clean\n' "$before" "$coded" >>"$repo/$PROGRESS"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  end
}

case_anchor_excludes_base() {
  begin anchor-excludes-base
  local repo probe follower
  repo="$(fixture_default anchor-excludes-base)"
  record_both "$repo"
  probe="$(git -C "$repo" rev-parse HEAD)"
  follower="$(commit_label "$repo" post-probe.txt 'post-probe landing')"
  printf -- '- 2026-09-09T01:00:00Z implement: Unit 3: complete (commits %.7s..%.7s); review clean\n' "$probe" "$follower" >>"$repo/$PROGRESS"
  own_artifact "$repo" "reports/U3-report.md" "Baseline $probe inherited; landed $follower."
  check_eq "pass" "$(check_status "$repo" U3)" "check U3"
  end
}

anchor_form_case() {
  # anchor_form_case NAME CLAUSE_TEMPLATE EXPECTED_STATUS REASON_FRAGMENT [PREREQ_STATUS]
  # Code lands before the probe; CLAUSE_TEMPLATE expands %B (base before the
  # unit), %C (the pre-probe code commit), and %D (a second pre-probe commit),
  # each abbreviated to seven characters, and %X (a commit landed after the
  # probe). The template also applies to REASON_FRAGMENT. PREREQ_STATUS, when
  # given, is the expected status of prerequisite P1 itself.
  local name="$1" template="$2" expected="$3" fragment="$4" prereq_status="${5:-}"
  begin "$name"
  local repo before coded second later clause
  repo="$(fixture_default "$name")"
  before="$(git -C "$repo" rev-parse HEAD)"
  coded="$(commit_label "$repo" prior-code.txt 'pre-probe code')"
  second="$(commit_label "$repo" prior-code-2.txt 'second pre-probe code')"
  record_both "$repo"
  later="$(commit_label "$repo" post-probe.txt 'post-probe code')"
  clause="${template//%B/${before:0:7}}"
  clause="${clause//%C/${coded:0:7}}"
  clause="${clause//%D/${second:0:7}}"
  clause="${clause//%X/${later:0:7}}"
  fragment="${fragment//%C/${coded:0:7}}"
  fragment="${fragment//%D/${second:0:7}}"
  printf -- '- 2026-09-09T01:00:00Z implement: Unit 3: complete (%s); review clean\n' "$clause" >>"$repo/$PROGRESS"
  check_eq "$expected" "$(check_status "$repo" U3)" "check U3"
  check_eq "$expected" "$(audit_field "$repo" U3 status)" "audit U3"
  if [ -n "$fragment" ]; then
    check_contains "$(check_field "$repo" U3 reason)" "$fragment" "check reason"
  else
    check_eq "" "$(check_field "$repo" U3 reason)" "check reason"
  fi
  if [ -n "$prereq_status" ]; then
    check_eq "$prereq_status" "$(gate "$repo" check --unit U3 2>/dev/null | python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["prerequisites"][0]["status"])')" "check U3 P1 status"
  fi
  end
}

case_anchor_single_commit() {
  anchor_form_case code-ancestor-of-probe-single-commit 'commit %C' late ""
}

case_anchor_commit_list() {
  anchor_form_case code-ancestor-of-probe-commit-list 'commits %C, %D' late ""
}

case_anchor_spaced_range() {
  anchor_form_case anchor-spaced-range 'commits %B .. %D' late ""
}

case_anchor_stale_sha_first() {
  anchor_form_case anchor-stale-sha-first-invalid 'commits deadbee, %C' invalid \
    'Unit 3: complete commits clause "commits deadbee, ' late
}

case_anchor_three_dot_range() {
  anchor_form_case anchor-three-dot-range-invalid 'commits %B...%D' invalid 'is not an A..B range'
}

case_anchor_symbolic_ref() {
  anchor_form_case anchor-symbolic-ref-invalid 'commits HEAD~0' invalid \
    'Unit 3: complete commits clause "commits HEAD~0": HEAD~0 is not a hexadecimal revision'
}

case_anchor_no_commit() {
  anchor_form_case anchor-clause-without-commit-invalid 'commits pending review' invalid \
    'Unit 3: complete commits clause "commits pending review": no commit is named'
}

case_anchor_prose_and_item() {
  anchor_form_case anchor-prose-item-with-commits-invalid 'commits %X, %C and %D, review clean' invalid \
    'the list ends at prose "%C and %D" but the clause still names %C'
}

case_anchor_inner_parenthesis() {
  anchor_form_case anchor-inner-parenthesis-invalid 'commits %X, %C (fixup)' invalid \
    'the list ends at prose "%C (fixup" but the clause still names %C'
}

case_anchor_commit_after_prose() {
  anchor_form_case anchor-commit-after-prose-item-invalid 'commits %X, then also, %C' invalid \
    'the list ends at prose "then also" but the clause still names %C'
}

case_anchor_prose_without_commits() {
  anchor_form_case anchor-prose-item-without-commits-late 'commits %C, %D, review clean' late ""
}

case_record_restore_remedy() {
  # Follow the documented remedy for a damaged record end to end: the reason
  # names the record and its journal digest, record refuses while the record
  # is damaged, and restoring the bytes to that digest clears invalid.
  begin record-restore-remedy
  local repo record saved reason digest restored
  repo="$(fixture_default record-restore-remedy)"
  record_both "$repo"
  record="$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"
  saved="$FIXTURE/record-restore-remedy.saved"
  cp "$record" "$saved"
  printf 'tampered\n' >>"$record"
  reason="$(check_field "$repo" U3 reason)"
  digest="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$saved")"
  check_contains "$reason" "restore $ARTIFACT_ROOT/evidence/U1/probe-P1-1.md to sha256 $digest" "check reason names the restore"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "2" "$?" "record refuses while the record is damaged"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3 while damaged"
  cp "$saved" "$record"
  restored="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$record")"
  check_eq "$digest" "$restored" "restored digest"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after restore"
  check_eq "" "$(check_field "$repo" U3 reason)" "no reason after restore"
  end
}

case_record_symlink_rejected() {
  begin record-symlink-rejected
  local repo record
  repo="$(fixture_default record-symlink-rejected)"
  record_both "$repo"
  record="$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"
  mv "$record" "$FIXTURE/record-symlink-target.md"
  ln -s "$FIXTURE/record-symlink-target.md" "$record"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  check_contains "$(check_field "$repo" U3 reason)" "P1: published record is not a regular file" "check reason"
  end
}

case_audit_owner_invalid() {
  begin audit-owner-row-shows-invalid-record
  local repo record
  repo="$(fixture_default audit-owner-row-shows-invalid-record)"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  record_both "$repo"
  record="$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"
  sed -i.bak 's|^late_for: \[[^]]*\]$|late_for: []|' "$record"
  rm -f "$record.bak"
  check_eq '["P1"]' "$(audit_field "$repo" U1 owner_invalid)" "audit owner_invalid"
  check_contains "$(audit_field "$repo" U1 reason)" "P1: published record does not match its journal digest; restore $ARTIFACT_ROOT/evidence/U1/probe-P1-1.md to sha256" "audit owner reason"
  check_eq "invalid" "$(audit_field "$repo" U1 status)" "audit U1"
  end
}

case_unavailable_without_fallback() {
  begin unavailable-without-fallback
  local repo
  repo="$(fixture_probe unavailable-without-fallback "sh -c 'exit 127'" "stdout contains marker-ok" "none")"
  record_both "$repo"
  check_eq "unavailable" "$(check_status "$repo" U3)" "check U3"
  end
}

case_failed() {
  begin failed
  local repo
  repo="$(fixture_probe failed "sh -c 'kill -TERM \$\$'" "stdout contains marker-ok" "none")"
  record_both "$repo"
  check_eq "failed" "$(check_status "$repo" U3)" "check U3"
  end
}

case_contradiction() {
  begin contradiction
  local repo
  repo="$(fixture_probe contradiction "sh -c \"printf 'other\n'\"" "stdout contains marker-ok" "none")"
  record_both "$repo"
  check_eq "contradiction" "$(check_status "$repo" U3)" "check U3"
  end
}

case_record_without_output() {
  begin record-without-output
  local repo rc
  repo="$(fixture_probe record-without-output "sh -c 'exit 0'" "exit 0" "none")"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  rc=$?
  check_eq "2" "$rc" "record exit status"
  if [ -d "$repo/$ARTIFACT_ROOT/evidence/U1" ]; then
    if [ -n "$(ls -A "$repo/$ARTIFACT_ROOT/evidence/U1")" ]; then
      fail "evidence published for an empty-output probe"
    fi
  fi
  check_not_contains "$(ledger "$repo")" "implement: probe P1" "ledger untouched"
  gate "$repo" record --probe P2 >/dev/null 2>&1
  rc=$?
  check_eq "2" "$rc" "procedure record without observer"
  end
}

case_procedure_without_observed_file() {
  begin procedure-without-observed-file
  local repo rc
  repo="$(fixture_default procedure-without-observed-file)"
  gate "$repo" record --probe P2 --observer alice >/dev/null 2>&1
  rc=$?
  check_eq "2" "$rc" "observer without observed file"
  check_not_contains "$(ledger "$repo")" "implement: probe P2" "ledger untouched"
  printf 'marker-ok observed by hand\n' >"$FIXTURE/observed-procedure.txt"
  gate "$repo" record --probe P2 --observer alice --observed-file "$FIXTURE/observed-procedure.txt" >/dev/null 2>&1
  rc=$?
  check_eq "0" "$rc" "procedure record with both flags"
  check_contains "$(ledger "$repo")" "implement: probe P2 attempt=1 outcome=match" "ledger line"
  end
}

case_expected_unparseable() {
  begin expected-unparseable
  local repo out rc
  repo="$(fixture_with_plan expected-unparseable unparseable)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "2" "$rc" "validate exit status"
  check_contains "$out" "expected unparseable" "validate reason"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  end
}

case_empty_fallback_rejected() {
  # An empty fallback is no declaration: without this, record treats "" as an
  # allowed fallback and an unavailable probe passes on fallback_used: true.
  begin empty-fallback-rejected
  local repo out rc
  repo="$(fixture_probe empty-fallback-rejected "sh -c 'exit 127'" "stdout contains marker-ok" "")"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "2" "$rc" "validate exit status"
  check_contains "$out" "P1: empty fallback" "validate reason"
  record_p1 "$repo"
  if [ -e "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md" ]; then
    fail "record published a record under an empty fallback"
  fi
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  end
}

case_fallback_comment_is_not_a_declaration() {
  # A trailing comment never turns "none" into an allowed fallback, and a
  # comment-only value declares nothing. A '#' inside text is kept.
  begin fallback-comment-is-not-a-declaration
  local repo out rc
  repo="$(fixture_probe fallback-comment-none "sh -c 'exit 127'" "stdout contains marker-ok" "none   # no fallback is allowed")"
  record_p1 "$repo"
  if ! grep -q '^fallback_used: false$' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "a commented none granted fallback_used"
  fi
  check_eq "unavailable" "$(owned_status "$repo" U1 P1)" "check U1 owned P1 with a commented none"
  repo="$(fixture_probe fallback-comment-only "sh -c 'exit 127'" "stdout contains marker-ok" "# decide later")"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "2" "$rc" "validate exit status for a comment-only fallback"
  check_contains "$out" "P1: empty fallback" "validate reason for a comment-only fallback"
  repo="$(fixture_probe fallback-hash-in-text "sh -c 'exit 127'" "stdout contains marker-ok" "read the value from issue #36")"
  record_p1 "$repo"
  if ! grep -q '^fallback: read the value from issue #36$' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "a '#' inside the fallback text was cut"
  fi
  check_eq "pass" "$(owned_status "$repo" U1 P1)" "check U1 owned P1 with '#' in the fallback text"
  end
}

case_outcome_derivation() {
  begin outcome-derivation
  local repo
  repo="$(fixture_probe derivation-unavailable "sh -c 'exit 127'" "stdout contains marker-ok" "none")"
  record_p1 "$repo"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=unavailable" "exit 127"
  repo="$(fixture_probe derivation-contradiction "sh -c \"printf 'other\n'\"" "stdout contains marker-ok" "none")"
  record_p1 "$repo"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=contradiction" "other output"
  repo="$(fixture_probe derivation-failed "sh -c 'kill -TERM \$\$'" "stdout contains marker-ok" "none")"
  record_p1 "$repo"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=failed" "killed command"
  repo="$(fixture_probe derivation-match "sh -c \"printf 'marker-ok\n'\"" "exit 0; stdout contains marker-ok; stdout matches [^[:space:]]" "none")"
  record_p1 "$repo"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=match" "posix class clause"
  end
}

case_invalid() {
  begin invalid
  local repo status
  repo="$(new_repo invalid)"
  plan_tab "$repo/$PLAN_REL"
  seal_repo "$repo"
  status="$(check_status "$repo" U3)"
  check_eq "invalid" "$status" "check U3"
  end
}

case_check_late_forbids_dispatch() {
  begin check-late-forbids-dispatch
  local repo
  repo="$(fixture_default check-late-forbids-dispatch)"
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief"
  record_both "$repo"
  check_eq "late" "$(check_status "$repo" U3)" "check U3"
  printf -- '- 2026-09-08T00:00:00Z implement: U3 dispatched prerequisites=[P1,P2] gate=pass\n' >>"$repo/$PROGRESS"
  check_eq "late" "$(audit_field "$repo" U3 status)" "audit U3 after forced dispatch"
  end
}

case_validate_fenced_in_unit() {
  begin validate-fenced-in-unit
  local repo out rc
  repo="$(fixture_with_plan validate-fenced-in-unit fenced-in-unit)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "0" "$rc" "validate exit status"
  check_eq "" "$out" "validate output"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3"
  end
}

prereq_kept_case() {
  # prereq_kept_case CASE_NAME VARIANT
  begin "$1"
  local repo out rc
  repo="$(fixture_with_plan "$1" "$2")"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "0" "$rc" "validate exit status"
  check_eq "" "$out" "validate output"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3"
  end
}

case_exit_status_above_128() {
  begin exit-status-above-128
  local repo
  repo="$(fixture_probe exit-status-above-128 "sh -c 'exit 200'" "exit 200" "none")"
  record_p1 "$repo"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=1 outcome=match" "ledger line"
  end
}

case_attempt_skips_owned_raw() {
  begin attempt-skips-owned-raw
  local repo rc
  repo="$(fixture_default attempt-skips-owned-raw)"
  own_artifact "$repo" "evidence/U1/probe-P1-1.raw.txt" "stale raw output"
  printf 'stale\n' >"$repo/$ARTIFACT_ROOT/.tmp/probe-P1-1.md"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  rc=$?
  check_eq "0" "$rc" "record exit status"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=2 outcome=match" "ledger line"
  if [ ! -f "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-2.md" ]; then
    fail "attempt 2 evidence record missing"
  fi
  local leftover
  for leftover in "$repo/$ARTIFACT_ROOT/.tmp"/probe-P1-*; do
    if [ -e "$leftover" ]; then
      fail "temporary probe files left behind"
    fi
  done
  record_p2 "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3"
  end
}

case_check_unknown_unit() {
  begin check-unknown-unit
  local repo out rc
  repo="$(fixture_default check-unknown-unit)"
  out="$(gate "$repo" check --unit U9 2>&1)"
  rc=$?
  check_eq "2" "$rc" "check exit status"
  check_contains "$out" "unknown unit U9" "check reason"
  check_contains "$out" '"status": "invalid"' "check status"
  end
}

case_audit_unreadable_plan() {
  begin audit-unreadable-plan
  local repo out rc
  repo="$(fixture_default audit-unreadable-plan)"
  out="$(python3 "$GATE" audit --all --repo "$repo" --progress-path "$PROGRESS" --plan docs/plans/nope.md 2>&1)"
  rc=$?
  check_eq "2" "$rc" "audit exit status"
  check_contains "$out" "plan unreadable" "audit reason"
  end
}

case_brief_after_gate() {
  # Step 1a runs before the brief is published: a fresh unit with missing
  # evidence records it in time and passes, and the brief published after the
  # gate passed does not make the evidence late.
  begin brief-after-gate
  local repo
  repo="$(fixture_default brief-after-gate)"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3 before record"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after record"
  if [ -d "$repo/$ARTIFACT_ROOT/briefs" ]; then
    fail "a brief was published before the gate passed"
  fi
  if grep -q 'late_for: \[U3\]' "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"; then
    fail "record stamped U3 late"
  fi
  own_artifact "$repo" "briefs/U3-brief.md" "U3 brief published after the gate"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after brief"
  end
}

case_split_unit_ids() {
  begin split-unit-ids
  local repo out rc
  repo="$(fixture_with_plan split-unit-ids split-units)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "0" "$rc" "validate exit status"
  check_eq "" "$out" "validate output"
  check_eq "missing" "$(check_status "$repo" U7b)" "check U7b before record"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "0" "$?" "record P1"
  [ -f "$repo/$ARTIFACT_ROOT/evidence/U7a/probe-P1-1.md" ] || fail "P1 evidence not under its owner U7a"
  check_eq "pass" "$(check_status "$repo" U7b)" "check U7b after record"
  check_eq "pass" "$(check_status "$repo" U7a)" "check U7a"
  printf -- '- 2026-09-09T01:00:00Z implement: Unit 7b: complete (commits deadbee)\n' >>"$repo/$PROGRESS"
  check_eq "invalid" "$(check_status "$repo" U7b)" "U7b completion line is attributed to U7b"
  check_contains "$(check_field "$repo" U7b reason)" 'Unit 7b: complete commits clause "commits deadbee"' "U7b reason"
  check_eq "pass" "$(check_status "$repo" U7)" "U7 does not inherit U7b's line"
  check_eq "U7 U7a U7b" "$(gate "$repo" audit --all 2>/dev/null | python3 -c 'import json,sys; print(" ".join(json.loads(l)["unit"] for l in sys.stdin if l.strip()))')" "audit order"
  end
}

case_fence_info_string() {
  begin validate-fence-info-string-stays-open
  local repo out rc
  repo="$(fixture_with_plan validate-fence-info-string-stays-open fence-info-string)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "0" "$rc" "validate exit status"
  check_eq "" "$out" "validate output"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3"
  end
}

case_raw_output_tampered() {
  begin raw-output-tampered-invalid
  local repo raw reason
  repo="$(fixture_default raw-output-tampered-invalid)"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 before tamper"
  raw="$ARTIFACT_ROOT/evidence/U1/probe-P1-1.raw.txt"
  printf 'edited after publish\n' >>"$repo/$raw"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  reason="$(check_field "$repo" U3 reason)"
  check_contains "$reason" "P1: raw output does not match its journal digest; restore $raw to sha256" "check reason"
  check_eq "invalid" "$(audit_field "$repo" U1 status)" "audit owner row"
  end
}

forged_record() {
  # forged_record REPO ARTIFACT_DIGEST RAW_OUTPUT: publish a P1 record whose
  # own digest is journal-owned but whose raw binding is wrong, plus its line.
  local repo="$1" digest="$2" raw="$3" md="$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md"
  own_artifact "$repo" "evidence/U1/probe-P1-1.raw.txt" "marker-ok"
  own_artifact "$repo" "evidence/U1/probe-P1-1.md" "---
schema: evidence-record/v1
kind: planned-probe
id: P1
owner: U1
subject_head: 0000000
outcome: match
fallback_used: false
late_for: []
raw_output: $raw
artifact_digest: $digest
recorded_at: 2026-09-09T00:00:00Z
---"
  printf -- '- 2026-09-09T00:00:00Z implement: probe P1 attempt=1 outcome=match evidence=%s head=0000000 host=fixture\n' "$md" >>"$repo/$PROGRESS"
}

case_record_raw_binding() {
  begin record-raw-binding-invalid
  local repo
  repo="$(fixture_default record-raw-binding-invalid)"
  forged_record "$repo" "$(printf '0%.0s' $(seq 64))" "$ARTIFACT_ROOT/evidence/U1/probe-P1-1.raw.txt"
  check_contains "$(check_field "$repo" U3 reason)" "P1: record artifact_digest does not match its raw output" "digest disagreement"
  repo="$(fixture_default record-raw-unowned-invalid)"
  forged_record "$repo" "$(printf '0%.0s' $(seq 64))" "$ARTIFACT_ROOT/evidence/U1/elsewhere.raw.txt"
  check_contains "$(check_field "$repo" U3 reason)" "P1: raw output $ARTIFACT_ROOT/evidence/U1/elsewhere.raw.txt is not a journal-owned artifact" "unowned raw"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3"
  end
}

case_record_ledger_line_missing() {
  # Simulate a record interrupted after publication and before the ledger
  # append: the attempt must not count, and rerunning record appends only the
  # missing line.
  begin record-ledger-line-missing
  local repo before
  repo="$(fixture_default record-ledger-line-missing)"
  record_both "$repo"
  grep -v 'implement: probe P1 attempt=1' "$repo/$PROGRESS" >"$repo/$PROGRESS.cut"
  mv "$repo/$PROGRESS.cut" "$repo/$PROGRESS"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3 without the ledger line"
  check_contains "$(check_field "$repo" U3 reason)" "P1: ledger has no implement: probe P1 attempt=1 outcome=match evidence=$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md line; rerun record --probe P1" "check reason"
  before="$(cat "$repo/$ARTIFACT_ROOT/.phase-artifact-ownership.json")"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "0" "$?" "recovering record"
  check_eq "$before" "$(cat "$repo/$ARTIFACT_ROOT/.phase-artifact-ownership.json")" "nothing republished"
  if [ -e "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-2.md" ]; then fail "a duplicate attempt was published"; fi
  check_eq "1" "$(grep -c 'implement: probe P1 attempt=1 outcome=match' "$repo/$PROGRESS")" "ledger line appended once"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after recovery"
  end
}

owned_status() {
  # owned_status REPO UNIT PROBE -> status of an owned probe in the check row
  gate "$1" check --unit "$2" 2>/dev/null | python3 -c '
import json, sys
row = json.loads(sys.stdin.read())
print(" ".join(entry["status"] for entry in row.get("owned", []) if entry["id"] == sys.argv[1]) or "NONE")
' "$3"
}

case_probes_header_comment() {
  # The plan-schema template line carries a trailing comment.
  begin probes-header-with-comment
  local repo out rc
  repo="$(fixture_with_plan probes-header-with-comment probes-header-comment)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "0" "$rc" "validate exit status"
  check_eq "" "$out" "validate output"
  check_eq "missing" "$(check_status "$repo" U3)" "check U3 before record"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "0" "$?" "record P1"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after record"
  end
}

case_prerequisites_outside_unit() {
  begin prerequisites-outside-unit
  local repo out rc
  repo="$(fixture_with_plan prerequisites-outside-unit prerequisites-outside-unit)"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "2" "$rc" "validate exit status"
  check_contains "$out" "Prerequisites line outside a unit" "validate reason"
  out="$(gate "$repo" audit --all 2>&1)"
  rc=$?
  check_eq "2" "$rc" "audit exit status"
  check_contains "$out" "Prerequisites line outside a unit" "audit reason"
  end
}

redeclare_p1() {
  # redeclare_p1 REPO FIELD OLD NEW: rewrite one declaration field of P1.
  python3 - "$1/$PLAN_REL" "$2" "$3" "$4" <<'PY'
import sys
path, field, old, new = sys.argv[1:]
text = open(path, encoding="utf-8").read()
line = "    %s: %s\n" % (field, old)
if line not in text:
    raise SystemExit("declaration line not found: %r" % line)
text = text.replace(line, "    %s: %s\n" % (field, new), 1)
open(path, "w", encoding="utf-8").write(text)
PY
}

case_record_declaration_drift() {
  # A record taken under an earlier expected never answers for the current
  # declaration; rerunning record publishes a new attempt.
  begin record-declaration-drift
  local repo
  repo="$(fixture_default record-declaration-drift)"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 before the plan change"
  redeclare_p1 "$repo" expected "stdout contains marker-ok" "stdout contains marker"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3 after the plan change"
  check_contains "$(check_field "$repo" U3 reason)" "P1: recorded expected differs from the current plan declaration; rerun record --probe P1 to publish a new attempt under the current declaration, then rerun the gate" "check reason"
  check_eq "invalid" "$(audit_field "$repo" U1 status)" "audit owner row"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "0" "$?" "record P1 again"
  [ -f "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-2.md" ] || fail "attempt 2 not published"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after the new attempt"
  redeclare_p1 "$repo" command "printf 'marker-ok\n'" "printf 'marker-ok again\n'"
  check_contains "$(check_field "$repo" U3 reason)" "P1: recorded command differs from the current plan declaration" "command drift"
  end
}

case_record_steps_drift() {
  begin record-steps-drift
  local repo
  repo="$(fixture_default record-steps-drift)"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 before the plan change"
  python3 - "$repo/$PLAN_REL" <<'PY'
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
text = text.replace("      2. Read the fixture banner.\n", "      2. Read the fixture footer.\n", 1)
open(path, "w", encoding="utf-8").write(text)
PY
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3 after the steps change"
  check_contains "$(check_field "$repo" U3 reason)" "P2: recorded steps differs from the current plan declaration; rerun record --probe P2" "steps reason"
  record_p2 "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after the new attempt"
  end
}

case_record_steps_legacy_without_digest() {
  # Older procedure records carried no steps_sha256; they cannot testify to
  # the current steps, so they are drift, not an unchecked pass.
  begin record-steps-legacy-without-digest
  local repo raw_rel md_rel digest record
  repo="$(fixture_default record-steps-legacy-without-digest)"
  raw_rel="evidence/U1/probe-P2-1.raw.txt"
  md_rel="evidence/U1/probe-P2-1.md"
  own_artifact "$repo" "$raw_rel" "marker-ok observed by hand"
  digest="$(shasum -a 256 "$repo/$ARTIFACT_ROOT/$raw_rel" | awk '{print $1}')"
  own_artifact "$repo" "$md_rel" "---
schema: evidence-record/v1
kind: planned-probe
id: P2
owner: U1
subject_head: $(git -C "$repo" rev-parse HEAD)
host: fixture-host:darwin:arm64
command: procedure
expected: stdout contains marker-ok
observed: marker-ok observed by hand
exit_status: null
outcome: match
fallback_used: false
late_for: []
raw_output: $ARTIFACT_ROOT/$raw_rel
artifact_digest: $digest
observer: alice
recorded_at: 2026-09-06T00:00:00Z
---

# Probe P2 attempt 1

Outcome: match"
  printf -- '- 2026-09-06T00:00:00Z implement: probe P2 attempt=1 outcome=match evidence=%s head=x host=y\n' "$ARTIFACT_ROOT/$md_rel" >>"$repo/$PROGRESS"
  record="$repo/$ARTIFACT_ROOT/$md_rel"
  check_eq "invalid" "$(check_status "$repo" U1)" "check U1 with a legacy record"
  check_contains "$(check_field "$repo" U1 reason)" "P2: recorded steps differs from the current plan declaration; rerun record --probe P2" "steps drift"
  record_p2 "$repo"
  check_eq "pass" "$(owned_status "$repo" U1 P2)" "check U1 owned P2 after a current attempt"
  [ -f "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P2-2.md" ] || fail "attempt 2 not published"
  end
}

case_record_fallback_drift() {
  # A fallback-made pass rests partly on the declared fallback: narrowing the
  # declaration to none must reopen the record, and rerunning record then
  # measures the probe honestly (here, unavailable with no fallback).
  begin record-fallback-drift
  local repo
  repo="$(fixture_probe record-fallback-drift nosuchcommand_pr49_fallback "stdout contains marker-ok" "ask the operator for the measured value")"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 before the plan change"
  check_contains "$(cat "$repo/$ARTIFACT_ROOT/evidence/U1/probe-P1-1.md")" "fallback: ask the operator for the measured value" "record stores the declaration"
  redeclare_p1 "$repo" fallback "ask the operator for the measured value" "none"
  check_eq "invalid" "$(check_status "$repo" U3)" "check U3 after the plan change"
  check_contains "$(check_field "$repo" U3 reason)" "P1: recorded fallback differs from the current plan declaration; rerun record --probe P1 to publish a new attempt under the current declaration, then rerun the gate" "fallback drift reason"
  check_eq "invalid" "$(audit_field "$repo" U1 status)" "audit owner row"
  gate "$repo" record --probe P1 >/dev/null 2>&1
  check_eq "0" "$?" "record P1 again"
  check_contains "$(ledger "$repo")" "implement: probe P1 attempt=2 outcome=unavailable" "fresh attempt ledger line"
  check_eq "unavailable" "$(check_status "$repo" U3)" "check U3 after the honest re-record"
  end
}

case_record_fallback_legacy_without_field() {
  # Records predating the fallback field cannot testify that the fallback-made
  # pass rested on the current declaration: missing means drift, not a waiver.
  begin record-fallback-legacy-without-field
  local repo raw_rel md_rel digest record_body stamp attempt_num
  repo="$(fixture_probe record-fallback-legacy-without-field nosuchcommand_pr49_fallback "stdout contains marker-ok" "ask the operator for the measured value")"
  stamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  attempt_num=930
  raw_rel="evidence/U1/probe-P1-${attempt_num}.raw.txt"
  md_rel="evidence/U1/probe-P1-${attempt_num}.md"
  if ! own_artifact "$repo" "$raw_rel" "sh: nosuchcommand_pr49_fallback: not found"; then
    fail "raw output was not published"
  fi
  digest="$(shasum -a 256 "$repo/$ARTIFACT_ROOT/$raw_rel" | awk '{print $1}')"
  record_body="---
schema: evidence-record/v1
kind: planned-probe
id: P1
owner: U1
subject_head: $(git -C "$repo" rev-parse HEAD)
host: fixture-host:darwin:arm64
command: nosuchcommand_pr49_fallback
expected: stdout contains marker-ok
observed: sh: nosuchcommand_pr49_fallback: not found
exit_status: 944
outcome: unavailable
fallback_used: true
late_for: []
raw_output: $ARTIFACT_ROOT/$raw_rel
artifact_digest: $digest
observer: null
recorded_at: ${stamp}
---

# Probe P1 attempt ${attempt_num}

Outcome: unavailable"
  if ! own_artifact "$repo" "$md_rel" "$record_body"; then
    fail "legacy record was not published"
  fi
  printf -- "- %s implement: probe P1 attempt=%s outcome=unavailable evidence=%s head=x host=y\n" "$stamp" "$attempt_num" "$ARTIFACT_ROOT/$md_rel" >>"$repo/$PROGRESS"
  check_eq "invalid" "$(check_status "$repo" U1)" "check U1 with a legacy record"
  check_contains "$(check_field "$repo" U1 reason)" "P1: recorded fallback differs from the current plan declaration; rerun record --probe P1" "fallback drift reason"
  end
}

case_record_match_ignores_fallback_change() {
  # A match never leans on the fallback: editing its text leaves the record
  # answering for the same observed behaviour.
  begin record-match-ignores-fallback-change
  local repo
  repo="$(fixture_default record-match-ignores-fallback-change)"
  record_both "$repo"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 before the plan change"
  redeclare_p1 "$repo" fallback "none" "cite the maintenance handbook"
  check_eq "pass" "$(check_status "$repo" U3)" "check U3 after the fallback edit"
  check_not_contains "$(check_field "$repo" U3 reason)" "fallback" "no fallback drift on a match"
  end
}

case_owner_missing_probe() {
  # The owner implicitly lists its own probes: a missing owned record keeps
  # the owner from pass, and audit reports a dispatched owner missing.
  begin owner-missing-probe
  local repo
  repo="$(fixture_default owner-missing-probe)"
  check_eq "missing" "$(check_status "$repo" U1)" "check U1 before record"
  check_eq "missing" "$(owned_status "$repo" U1 P1)" "check U1 owned P1"
  # Record first: a fresh unit records its owned probes before its brief.
  record_p1 "$repo"
  check_eq "missing" "$(check_status "$repo" U1)" "check U1 with P2 still missing"
  record_p2 "$repo"
  check_eq "pass" "$(check_status "$repo" U1)" "check U1 after both records"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  check_eq "pass" "$(audit_field "$repo" U1 status)" "audit U1 after both records"
  # Separately, a dispatched owner whose owned probe has no record is missing.
  repo="$(fixture_default owner-missing-probe-dispatched)"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  check_eq "missing" "$(audit_field "$repo" U1 status)" "audit dispatched U1"
  end
}

owner_outcome_case() {
  # owner_outcome_case NAME COMMAND FALLBACK STATUS
  begin "$1"
  local repo
  repo="$(fixture_probe "$1" "$2" "stdout contains marker-ok" "$3")"
  record_both "$repo"
  own_artifact "$repo" "briefs/U1-brief.md" "U1 brief"
  check_eq "$4" "$(check_status "$repo" U1)" "check U1"
  check_eq "$4" "$(owned_status "$repo" U1 P1)" "check U1 owned P1"
  check_eq "$4" "$(audit_field "$repo" U1 status)" "audit U1"
  end
}

case_owner_failed_probe() {
  owner_outcome_case owner-failed-probe "sh -c 'kill -TERM \$\$'" none failed
}

case_owner_contradiction_probe() {
  owner_outcome_case owner-contradiction-probe "sh -c \"printf 'other\n'\"" none contradiction
}

case_owner_unavailable_probe() {
  owner_outcome_case owner-unavailable-probe "sh -c 'exit 127'" none unavailable
}

case_owner_unavailable_with_fallback() {
  owner_outcome_case owner-unavailable-with-fallback "sh -c 'exit 127'" "read the value from the spec table" pass
}

validate_case() {
  # validate_case CASE_NAME VARIANT REASON
  begin "$1"
  local repo out rc
  repo="$(fixture_with_plan "$1" "$2")"
  out="$(python3 "$GATE" validate --plan "$repo/$PLAN_REL" 2>&1)"
  rc=$?
  check_eq "2" "$rc" "validate exit status"
  check_contains "$out" "$3" "validate reason"
  end
}

# -------------------------------------------------------------------- driver

case_pass
case_unavailable_with_fallback
case_missing
case_late
case_dispatch_without_gate
case_owner_stamped_late
case_owner_recorded_before_brief_passes
case_owner_anchor_not_applied
case_owner_missing_probe
case_owner_failed_probe
case_owner_contradiction_probe
case_owner_unavailable_probe
case_owner_unavailable_with_fallback
case_probes_header_comment
case_prerequisites_outside_unit
case_record_declaration_drift
case_record_steps_drift
case_record_steps_legacy_without_digest
case_record_fallback_drift
case_record_fallback_legacy_without_field
case_record_match_ignores_fallback_change
case_redispatch_keeps_late
case_unbriefed
case_current_unit_not_dispatch
case_dispatch_line_with_current_unit_late
case_brief_after_probe
case_brief_after_gate
case_split_unit_ids
case_fence_info_string
case_raw_output_tampered
case_record_ledger_line_missing
case_record_raw_binding
case_code_ancestor_of_probe
case_record_digest_enforced
case_abbreviated_anchor
case_anchor_excludes_base
case_anchor_single_commit
case_anchor_commit_list
case_anchor_spaced_range
case_anchor_stale_sha_first
case_anchor_three_dot_range
case_anchor_symbolic_ref
case_anchor_no_commit
case_anchor_prose_and_item
case_anchor_inner_parenthesis
case_anchor_commit_after_prose
case_anchor_prose_without_commits
case_record_restore_remedy
case_record_symlink_rejected
case_audit_owner_invalid
case_unavailable_without_fallback
case_failed
case_contradiction
case_record_without_output
case_procedure_without_observed_file
case_expected_unparseable
case_empty_fallback_rejected
case_fallback_comment_is_not_a_declaration
case_outcome_derivation
case_invalid
case_check_late_forbids_dispatch
case_validate_fenced_in_unit
case_exit_status_above_128
case_attempt_skips_owned_raw
case_check_unknown_unit
case_audit_unreadable_plan
prereq_kept_case validate-indented-fence-marker indented-fence-marker
prereq_kept_case validate-mismatched-fence-char mismatched-fence-char
validate_case validate-unclosed-fence unclosed-fence "unclosed fence"
validate_case validate-dangling dangling "dangling prerequisite"
validate_case validate-double-owned double-owned "owned by more than one unit"
validate_case validate-command-with-steps command-with-steps "command probe carries steps"
validate_case validate-procedure-without-steps procedure-without-steps "procedure probe without steps"
validate_case validate-self-prerequisite self-prerequisite "self prerequisite"
validate_case validate-procedure-exit-clause procedure-exit-clause "procedure probe carries exit clause"

if [ "$FAILURES" -ne 0 ]; then
  printf '%d probe gate case(s) failed\n' "$FAILURES" >&2
  exit 1
fi
printf 'probe gate fixtures OK\n'
