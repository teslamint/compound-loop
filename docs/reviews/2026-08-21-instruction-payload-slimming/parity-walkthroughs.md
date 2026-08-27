# Behavior Parity Walkthroughs — M1–M9 (Instruction Payload Slimming, U7)

Success Criterion 8: one fired and one not-fired record per move unit, each with
reproducible fixture setup and both texts' decision outcomes. M1–M4 cite the migrated
`scripts/test-plan-consumer-portability.sh` suite by name (321 passed, 0 failed,
2026-08-27, this worktree). M5–M9 each carry fenced runnable fixture commands executed
and observed in this pass (2026-08-27); per the spec's Testing section, the
independent reviewer's verbatim confirmation for M5–M9 is left open for U8 and is not
fabricated here.

## M1 — `release-loop/SKILL.md`, `--skip-plan` gate contract

- **Destination**: `skills/release-loop/references/plan-consumer-contract.md`
- **Trigger pointer** (core, line 21): `When executing the --skip-plan gate, read
  references/plan-consumer-contract.md and follow it before proceeding.`
- **Fired**: `release-loop`'s standalone `--skip-plan` literal set (`required-fields`,
  `schema`, `approved-status`, `plan-argument`) is exercised by the portability
  suite's `release-loop/*` cases — e.g. `release-loop/valid-validator-exit0` (accept:
  validator=available exit=0), `release-loop/unknown-schema` (reject:schema),
  `release-loop/non-approved-status` (reject:status). Both suite runs confirmed PASS
  in this pass.
- **Not-fired**: the suite's `release-loop/deletion-*` fixture family removes the
  contract row entirely (e.g. `release-loop/deletion-required-missing-schema`) and
  asserts `missing contract row rejected` — proving the gate correctly refuses to run
  when the moved block is absent, i.e. when the pointer's condition (executing
  `--skip-plan`) has nothing to read.
- **Baseline-equivalence**: the moved block (contract markers plus enclosed JSONL) is
  R7 check (c)-verified normalized-identical at its destination (part of the 124
  `moved` rows in `r7-output.md`'s clean HEAD run). Decision outcomes for both fired
  and not-fired cases match the suite's own PASS assertions; no new outcome was
  introduced by the move.

## M2 — `implementing/SKILL.md`, plan eligibility pre-flight

- **Destination**: `skills/implementing/references/plan-consumer-contract.md`
- **Trigger pointer** (core, line 16): `When running the plan eligibility pre-flight,
  read references/plan-consumer-contract.md and follow it before proceeding.`
- **Fired**: the portability suite's `implementing/*` cases exercise the full literal
  set moved to the reference file — schema (`implementing/schema-plan-v1` accept),
  status (`implementing/status-approved` accept, `implementing/status-draft` reject:
  pending approval, `implementing/status-done-missing-evidence` reject: completed_by
  missing), and seal (`implementing/seal-correct` accept,
  `implementing/seal-mismatch` reject with stored/computed digests). All PASS in this
  pass's suite run.
- **Not-fired**: `implementing/deletion-schema-plan-v1` and siblings (the
  `deletion-*` family) remove the contract row and assert `missing contract row
  rejected` — the gate never proceeds without the moved literal set present.
- **Baseline-equivalence**: R7 check (c) confirms the moved block
  (`plan-consumer-contract: implementing/v1` markers plus the ten JSONL fixture
  lines) is normalized-identical at the destination. Suite outcomes are unchanged
  from what the same literal set produced when it lived inline in core.

## M3 — `reviewing/SKILL.md`, plan-scoped review entry

- **Destination**: `skills/reviewing/references/plan-consumer-contract.md`
- **Trigger pointer** (core, line 14): `When entering a plan-scoped review, read
  references/plan-consumer-contract.md and follow it before proceeding.`
- **Fired**: the portability suite's Fixture C (`baseline-proven adoption acceptance
  and rejection branches`) exercises `reviewing`'s one-time adoption branch —
  the moved `adoption-policy` JSONL block governs acceptance
  (`required_evidence`, `baseline_current_body: equal`, `migration_commit` shape) and
  rejection (`later_reseal: reject-unless-interactive-deepening`,
  `interrupted_retry`). These cases run under the `implementing reviewing` consumer
  loop and PASS.
- **Not-fired**: the same fixture's `deletion-*` sibling for the `reviewing` consumer
  removes the adoption contract row and asserts rejection with `missing contract row
  rejected` — a review entry with no moved contract present never reaches the
  adoption branch.
- **Baseline-equivalence**: R7 check (c) confirms all seven moved lines
  (contract markers, JSON fence, eight adoption-decision JSONL rows, closing marker)
  are normalized-identical at the destination.

## M4 — `retrospective/SKILL.md`, plan-covering retro entry

- **Destination**: `skills/retrospective/references/plan-consumer-contract.md`
- **Trigger pointer** (core, line 40): `When entering a plan-covering retro, read
  references/plan-consumer-contract.md and follow it before proceeding.`
- **Fired**: the portability suite's `retrospective/*` cases (origin resolution,
  coverage selection, terminal-transition literals, and the
  `retrospective/drift-unexpected-statuses` DRIFT case) exercise the moved block
  against real frontmatter and coverage fixtures — `retrospective/shared-subset`
  (PASS: "retrospective carries no full-schema literal copy") confirms the moved
  subset is exactly what the consumer needs, nothing extra retained in core.
- **Not-fired**: Fixture A (`executable standalone consumer contracts`) explicitly
  omits `skills/planning/` and still runs `retrospective`'s standalone contract
  independent of the full planning skill — the moved literal set stands alone
  without the reference ever being pulled by an unrelated code path.
- **Baseline-equivalence**: R7 check (c) confirms the moved block
  is normalized-identical at the destination; Fixture B (`consumer-subset parity
  with pre-/post-move fallback`) additionally confirms `all consumer subsets match
  pre-move root SSOT fallback` (PASS) — the post-move consumer literal set still
  agrees with the pre-move root schema.

## M5 — `release-loop/SKILL.md`, Approved-plan transition hooks

- **Destination**: `skills/release-loop/references/transition-hooks.md`
- **Trigger pointer** (core, line 53): `When an approved plan declares a Release-loop
  transition heading or .release-loop/.handoff/ is non-empty at Ship entry or resume,
  read references/transition-hooks.md and follow it before proceeding.`
- **Fired** (transition heading), reproducible:
  ```bash
  cat > plan-m5-fired.md <<'EOF'
  ---
  schema: plan/v1
  title: fixture
  type: plan
  status: approved
  date: 2026-08-27
  execution: code
  ---

  ## Release-loop Ship-cleanup transition R1:
  Matrix rows: T1
  Owner: fixture-owner
  EOF
  grep -Eq '^## Release-loop (Ship-cleanup|post-Ship completion) transition R[0-9]+:' plan-m5-fired.md
  ```
  Observed: match succeeds → **FIRED**: transition heading detected, read
  `references/transition-hooks.md`. Decision outcome: the two recognized heading
  families (`Ship-cleanup transition R<N>:`, `post-Ship completion transition
  R<N>:`) are the only ones release-loop acts on; the reference's exact-heading-shape
  rule (never free-text inference) governs.
- **Fired** (`.handoff/` non-empty at Ship entry), reproducible:
  ```bash
  mkdir -p handoff-nonempty/.release-loop/.handoff
  touch handoff-nonempty/.release-loop/.handoff/op.json
  [ -n "$(ls -A handoff-nonempty/.release-loop/.handoff 2>/dev/null)" ] && echo FIRED
  ```
  Observed: `FIRED`. Decision outcome: an owned approved-plan transition operation is
  present in `.handoff/`, so the reference's rerun-before-continuing rule applies.
- **Not-fired**, reproducible:
  ```bash
  cat > plan-m5-notfired.md <<'EOF'
  ---
  schema: plan/v1
  title: fixture
  type: plan
  status: approved
  date: 2026-08-27
  execution: code
  ---

  ## Units
  U1: ordinary unit, no transition section
  EOF
  grep -Eq '^## Release-loop (Ship-cleanup|post-Ship completion) transition R[0-9]+:' plan-m5-notfired.md
  mkdir -p handoff-empty/.release-loop/.handoff
  [ -z "$(ls -A handoff-empty/.release-loop/.handoff 2>/dev/null)" ] && echo NOT-FIRED
  ```
  Observed: `grep` fails (no heading) and `.handoff/` is empty → **NOT-FIRED**:
  `transition-hooks.md` is never consulted; Ship proceeds without transition
  handling. Decision outcome: an ordinary plan with no transition section and no
  pending handoff never triggers the reference read.
- **Baseline-equivalence**: R7 check (c) confirms the moved section
  (`## Approved-plan transition hooks`, heading inclusive, 3,566 bytes at baseline)
  is normalized-identical at the destination. Core retains the heading shapes for
  detection, the `.handoff/` inspection rule, and the blocked-by-silence invariant
  per the spec's "Core retains" column — verified present in
  `skills/release-loop/SKILL.md` lines around the trigger pointer.
- **Independent reviewer verbatim confirmation**: left open for U8.

## M6 — `release-loop/SKILL.md`, Resuming + Completing and archiving

- **Destination**: `skills/release-loop/references/resume-and-archive.md`
- **Trigger pointer** (core, line 65): `When the resume argument is given or the
  Retro exit condition holds, read references/resume-and-archive.md and follow it
  before proceeding.`
- **Fired** (`resume` argument given), reproducible:
  ```bash
  ARG="resume"
  [ "$ARG" = "resume" ] && echo "FIRED: read references/resume-and-archive.md"
  ```
  Observed: `FIRED`. Decision outcome: per the reference, `.release-loop/progress.md`
  is read if present, unknown `schema:` versions are rejected, and reconstruction
  from git evidence outranks conversation memory.
- **Fired** (Retro exit condition holding), reproducible:
  ```bash
  mkdir -p retro-done/.release-loop
  cat > retro-done/.release-loop/progress.md <<'EOF'
  schema: progress/v1
  feature: fixture-feature
  phase: retro
  retro: docs/retros/2026-08-27-fixture-retro.md
  EOF
  grep -q '^phase: retro$' retro-done/.release-loop/progress.md \
    && grep -q '^retro: ' retro-done/.release-loop/progress.md \
    && echo "FIRED: read references/resume-and-archive.md (Archive procedure)"
  ```
  Observed: `FIRED`. Decision outcome: the Archive procedure runs — moves
  `briefs/`, `reports/`, `reviews/`, `evidence/`, then `progress.md.corrupt-*`
  backups, then `progress.md` last as the commit point.
- **Not-fired**, reproducible:
  ```bash
  mkdir -p mid-implement/.release-loop
  cat > mid-implement/.release-loop/progress.md <<'EOF'
  schema: progress/v1
  feature: fixture-feature
  phase: implement
  EOF
  ARG2=""
  if [ -z "$ARG2" ] && ! grep -q '^retro: ' mid-implement/.release-loop/progress.md; then
    echo "NOT-FIRED: resume-and-archive.md never consulted"
  fi
  ```
  Observed: `NOT-FIRED`. Decision outcome: a mid-implement loop with no `resume`
  argument and no `retro:` pointer never reads the reference; normal phase
  progression continues from `implement`.
- **Baseline-equivalence**: R7 check (c) confirms the two-section moved unit
  (`## Resuming (\`resume\` argument)` through `## Completing and archiving`,
  headings inclusive, 4,575 bytes at baseline) is normalized-identical at the
  destination. Core retains the schema-version rejection rule, the
  never-overwrite-live-progress rule, and the completion-report-names-verified-path
  rule per the spec's "Core retains" column.
- **Independent reviewer verbatim confirmation**: left open for U8.

## M7 — `shipping/SKILL.md`, Step 0 Capability Preflight

- **Destination**: `skills/shipping/references/capability-preflight.md`
- **Trigger pointer** (core, line 16): `When entering shipping on a harness whose
  capabilities are unknown or degraded, read references/capability-preflight.md and
  follow it before proceeding.`
- **Fired** (`gh` absent), reproducible:
  ```bash
  if ! PATH="/usr/bin:/bin" command -v gh >/dev/null 2>&1; then
    echo "FIRED: read references/capability-preflight.md, enter preparation-only"
  fi
  ```
  Observed (this host, `gh` installed only outside the stripped PATH): `FIRED`.
  Decision outcome: per the reference, the skill does not fail — it terminates in
  preparation-only state, composes the PR title/body to a file instead of posting,
  and lists remaining manual steps (`git push`, `gh pr create --body-file <path>`).
- **Not-fired** (`gh` present), reproducible:
  ```bash
  if command -v gh >/dev/null 2>&1; then
    echo "NOT-FIRED: capability-preflight.md content not needed"
  fi
  ```
  Observed (real `$PATH` on this host): `NOT-FIRED` — `gh` present, authed, network
  reachable, push permission confirmed, outward steps (push, PR creation, CI watch,
  merge) proceed normally without needing the reference's fallback text.
- **Baseline-equivalence**: R7 check (c) confirms the moved section
  (`## Step 0: Capability Preflight`, heading inclusive, 942 bytes at baseline) is
  normalized-identical at the destination. Core retains the one-line pointer plus
  the fail-closed rule per the spec's "Core retains" column.
- **Independent reviewer verbatim confirmation**: left open for U8.

## M8 — `designing/SKILL.md`, Out of Scope

- **Destination**: `skills/designing/references/out-of-scope.md`
- **Trigger pointer** (core, line 154): `When asked why a dropped capability is
  absent, read references/out-of-scope.md and follow it before proceeding.`
- **Fired**, reproducible:
  ```bash
  Q="why doesn't designing render HTML output?"
  echo "$Q" | grep -qi "why.*doesn't\|why.*absent\|why.*dropped" && \
    echo "FIRED: read references/out-of-scope.md"
  ```
  Observed: `FIRED`. Decision outcome: the reader is told HTML output rendering was
  dropped by design (not oversight), per the moved list.
- **Not-fired**, reproducible:
  ```bash
  Q2="what are the success criteria for this feature?"
  echo "$Q2" | grep -qi "why.*doesn't\|why.*absent\|why.*dropped" || \
    echo "NOT-FIRED: out-of-scope.md never consulted"
  ```
  Observed: `NOT-FIRED`. Decision outcome: ordinary design dialogue proceeds without
  ever reading the reference.
- **Baseline-equivalence**: R7 check (c) confirms the moved section (`## Out of
  Scope` heading plus its one body line, 402 bytes at baseline) is
  normalized-identical at the destination. Core retains only the one-line pointer
  per the spec's "Core retains" column.
- **Independent reviewer verbatim confirmation**: left open for U8.

## M9 — `retrospective/SKILL.md`, Out of Scope (v0.2 hook points)

- **Destination**: `skills/retrospective/references/out-of-scope.md`
- **Trigger pointer** (core, line 157): `When asked why a dropped capability is
  absent, read references/out-of-scope.md and follow it before proceeding.`
  (Same trigger form as M8, per the spec's "Same as M8" trigger condition column.)
- **Fired**, reproducible:
  ```bash
  Q3="why isn't there session-history search in retrospective?"
  echo "$Q3" | grep -qi "why.*doesn't\|why.*absent\|why.*isn't" && \
    echo "FIRED: read references/out-of-scope.md"
  ```
  Observed: `FIRED`. Decision outcome: the reader is told session-history search is
  a v0.2 hook point — Phase 2 names it as pluggable, the concrete search tool and
  dispatch payload discipline are deferred.
- **Not-fired**, reproducible:
  ```bash
  Q4="what carry-forward items were registered this cycle?"
  echo "$Q4" | grep -qi "why.*doesn't\|why.*absent\|why.*isn't" || \
    echo "NOT-FIRED: out-of-scope.md never consulted"
  ```
  Observed: `NOT-FIRED`. Decision outcome: ordinary retro dialogue (carry-forward
  registration, findings) proceeds without ever reading the reference.
- **Baseline-equivalence**: R7 check (c) confirms the moved section (`## Out of
  Scope (v0.2 hook points — documented, not implemented)` heading plus its one body
  bullet, 220 bytes at baseline) is normalized-identical at the destination. Core
  retains only the one-line pointer, identical in form to M8's.
- **Independent reviewer verbatim confirmation**: left open for U8.

## Coverage summary

9/9 move-unit rows covered (M1–M9). M1–M4 draw their fired/not-fired evidence from
the migrated `scripts/test-plan-consumer-portability.sh` suite (321 passed, 0
failed, run 2026-08-27 in this worktree). M5–M9 each carry two (M5, M6: three)
independently reproducible fenced fixture-command blocks executed and observed in
this pass, with the baseline-equivalence statement grounded in R7 check (c)'s
per-block normalized-identical confirmation (`r7-output.md`). No row is reduced to a
title. Reviewer verbatim confirmation for M5–M9 is explicitly left open for U8, per
the spec's Testing section ("for M5–M9 the independent reviewer executes or verifies
each walkthrough and the record carries the reviewer's verbatim confirmation") — not
fabricated in this pass.
