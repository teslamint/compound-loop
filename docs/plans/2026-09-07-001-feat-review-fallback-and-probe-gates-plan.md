---
schema: plan/v1
title: Local Review Fallback and Planned-Probe Gates
type: feat
status: draft
date: 2026-09-07
execution: code
origin: docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md
---

# Local Review Fallback and Planned-Probe Gates Implementation Plan

## Goal

Bound the shipping external-review wait to two ledger-counted re-fetches and fall back to a local CodeRabbit CLI review whose result is adopted as a durable reviewing event.
Give plans a `Probes:`/`Prerequisites:` contract and give implementing a prerequisite gate that refuses to dispatch a unit before its probe evidence exists and is timely.
Both gates share one `evidence-record/v1` shape, one temporary-then-publish path, and one closed decision function each, covered by two new shell test scripts wired into `scripts/validate.sh`.

## Architecture notes

- Two decision scripts, one per gate: `skills/implementing/scripts/probe-gate.py` (`validate`, `check`, `audit`, `record`) and `skills/shipping/scripts/external-review-state.py` (`decide`, `adopt`). Each script executes the command it records; no caller-supplied attempt, round, manifest path, or outcome is accepted.
- Bootstrap order. U1 builds the probe gate script with no probes of its own. U2 lands the plan fields and the implementing step 1a text. U3 owns probes P1 and P2. U4 and U5 list them as prerequisites. Therefore U1 and U2 are dispatched under the current implementing text (Brief, Dispatch, no gate). From U3 on, the orchestrator applies step 1a exactly as written in this branch's `skills/implementing/SKILL.md`, reading the worktree file by absolute path because the plugin loader serves the base checkout's text.
- This loop's own Ship step reads the worktree's revised `skills/shipping/SKILL.md` and invokes the worktree's `skills/shipping/scripts/external-review-state.py` by absolute path so the loop's own `ship: external-review` Log line carries `bucket=`, `attempts=`, `pr_head=`, and `decision=` (SC10). This is recorded again under Open unknowns, Implementation-time.
- `external-review-state.py` reuses the implementing publisher without a third copy: it inserts `Path(__file__).resolve().parents[2] / "implementing" / "scripts"` at the front of `sys.path` and imports `publish`, `read_journal`, `validate_progress`, and `sha256` from `phase_artifact_core`. A missing sibling path is a fail-closed error naming the path. `scripts/test-python-compatibility.sh` keeps its two pinned copies unchanged.
- Adoption artifacts and ship-owned evidence live under the publisher's `evidence/` prefix: `<artifact_root>/evidence/ship/<adapter>-<ordinal>.md` (evidence record), `<artifact_root>/evidence/ship/<adapter>-<ordinal>.raw.txt` (raw output), `<artifact_root>/evidence/ship/<adapter>-<ordinal>-adoption.json` (`external-review-adoption/v1`). `TARGET_PREFIXES` in `phase_artifact_core.py` already allows `evidence/`.
- Dispatched definition (shared by `record`, `check`, and `audit`). `progress-schema.md` has no `units:` map. A unit U<N> counts as dispatched when any of these holds: the journal owns a target matching `briefs/U<N>-brief*.md`; the journal owns a target matching `reports/U<N>-report*.md`; the ledger `current_unit` equals `U<N>`; the ledger Log contains `Unit <N>: complete`; the ledger Log contains `implement: U<N> dispatched`. U2 writes this same list into the implementing skill text.
- Unknown `bucket` values (anything outside `pass`, `skipping`, `fail`, `cancel`, `pending`) classify as `failed` in `decide` and fire the gate. The gate never returns `not-applicable` when a review-bot context exists.
- Tests never sleep. `decide` never waits; fixture ledgers pre-populate `decision=wait` lines with controlled timestamps, and the 60 s refusal is tested with a `--now` override that `decide` accepts only under `EXTERNAL_REVIEW_STATE_TEST_NOW` set by the test script.
- Tests never reach the network. `scripts/test-external-review-fallback.sh` prepends a shim directory containing an executable named `coderabbit` to `PATH`; the shim prints a fixture output file selected by `CODERABBIT_SHIM_FIXTURE` and exits with `CODERABBIT_SHIM_EXIT`.
- Every dispatched implementer that commits receives `SSH_AUTH_SOCK` explicitly in its environment, and each unit report records `git log -1 --format=%G?` per commit (ROADMAP row 60 fold).
- `scripts/validate.sh` already has two `# 16.` headers. New checks are numbered `# 17. Probe gate fixtures` (U1) and `# 18. External review fallback fixtures` (U4); the `probe-gate.py validate` call is added inside the existing check 10 plan loop (U2).
- Known Pattern: `docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md` records the seven-hour stuck state this plan bounds.
- Known Pattern: `docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md` is the authority for the deviation addendum path that `contradiction` and `late` outcomes route through.
- No dependency is added. Python standard library only; shell tests use `git`, `python3`, `mktemp`, `rg`.

## Assumption Recheck

All 22 approved rows were rerun on 2026-09-07T00:48:02Z at `b61ddd9` (ledger Log line 00:55:21Z). Network reads (`gh api`, `coderabbit`) were run once during that rerun and are not rerun for this table.

| Approved claim | Fresh command evidence | Outcome |
|---|---|---|
| The In-progress row blocks without a cap | `rg -n 'In progress\*\* -- block, wait for completion' skills/shipping/SKILL.md` prints line 193 | match |
| The only existing cap is 2 re-fetches at 60 s on the request-review path | `rg -n 'Cap 2 re-fetch attempts' skills/shipping/SKILL.md` prints line 199 | match |
| `gh pr checks --json` exposes `state` and `bucket` | `gh pr checks --help` lists JSON fields bucket, completedAt, description, event, link, name, startedAt, state, workflow | match |
| No skill or solution doc names a local review CLI | `rg -n -i 'coderabbit review\|coderabbit cli' skills/ references/ docs/solutions/` matches only the solution doc title | match |
| Plan-schema unit templates have no `Prerequisites` or `Probes` field | `rg -n 'Prerequisites\|Probes:' skills/planning/schemas/plan-schema.md skills/implementing/SKILL.md` prints nothing | match |
| Brief (1) goes directly to Dispatch (2); Brief publishes through the packaged publisher | `rg -n '^1\. \*\*Brief\*\*\|^2\. \*\*Dispatch implementer\*\*' skills/implementing/SKILL.md` prints lines 116 and 117 | match |
| Unknown plan fields are accepted under R6 | `rg -n 'never unknown fields' skills/planning/schemas/plan-schema.md` prints line 35 | match |
| No test script exercises shipping or implementing gate behavior | `rg -n -l 'shipping/SKILL.md\|implementing/SKILL.md' scripts/*.sh` lists only digest, copy, and clause-text checks | match |
| `external-review-artifact-free` is the only auto-mode reason on this gate | `rg -n 'external-review-artifact-free' skills/shipping/SKILL.md` prints line 203 | match |
| `blocked_reason` is a free string set atomically with a blocked status | `rg -n 'blocked_reason' skills/release-loop/references/progress-schema.md` prints lines 100 and 208 | match |
| Standalone shipping has no run scope; release-loop shipping requires an exact `progress_path` | `sed -n '18p' skills/shipping/SKILL.md` shows release-loop supplies `progress_path`; standalone keeps the git-dir sink | match |
| Shipping's existing caps are CI 3 attempts and comment rounds 4 | `rg -n -i 'cap' skills/shipping/SKILL.md` prints lines 119 and 136 | match |
| `review-legacy-source-adoption/v1` is the only existing adoption shape | `sed -n '226,232p' skills/release-loop/references/progress-schema.md` shows one adoption shape | match |
| CodeRabbit CLI 0.7.6 supports `review --committed --base <branch> --agent`; no output-format flag | `coderabbit --version; coderabbit review --help` printed 0.7.6 and the `--agent` flag ("Emit structured findings for agents") | match |
| The `--agent` output shape is not yet observed | none run; still unobserved, pinned by probe P1 | match |
| ROADMAP rows 56 and 64 are open and fire on planning-contract and merge-gate changes | `sed -n '56p;64p' ROADMAP.md` shows both open; 64 re-armed for the next merge-gate change | match |
| implementing has a packaged publisher; shipping has no scripts directory | `ls skills/implementing/scripts/ skills/shipping/scripts/` lists `phase-artifact-integrity.py`, `phase_artifact_core.py`; shipping: no such directory | match |
| The publisher journal stores only ownership and no sequence | `sed -n '124,127p;312,318p' skills/implementing/scripts/phase_artifact_core.py` shows `empty_journal()` and `write_journal()` without ordering | match |
| Reviewing accepts three inputs today | `sed -n '18p;57p;141p' skills/reviewing/SKILL.md` shows diff, legacy adoption, and `receiving.md`; no CLI mode | match |
| Review-result reuse requires `reviewed_head == HEAD` | `rg -n 'reviewed_head' skills/implementing/SKILL.md skills/release-loop/SKILL.md` prints implementing:110 and release-loop:144 | match |
| `progress.md.corrupt-<timestamp>` is the schema-recognized set-aside name | `rg -n 'progress.md.corrupt' skills/release-loop/references/progress-schema.md` prints line 209; `git ls-files .release-loop/progress.md.corrupt-2026-09-06T15-25-05Z` prints the tracked path | match |
| Cogvault evidence: webhook stuck 7 h, CLI finished under 2 min; probe named before U2 ran at U5 | `gh api repos/teslamint/cogvault/contents/docs/retros` lists `2026-08-24-f18-external-review-gate-retro.md` and the 2026-09-02 retro; content matches the issue text | match |

No row is `contradiction` or `unavailable`. No addendum commit is required.

## File structure

| File | Responsibility |
|---|---|
| `skills/implementing/scripts/probe-gate.py` | New. `validate`, `check`, `audit`, `record` for planned probes; parses `Probes:`/`Prerequisites:`; executes and publishes probe records; stamps `late_for`; applies the git anchor. |
| `scripts/test-probe-gate.sh` | New. Disposable fixture repo, plan, ledger, journal, and evidence for every named probe-gate case. |
| `skills/planning/schemas/plan-schema.md` | Optional `Probes:` block and `Prerequisites:` field on both unit templates after `Acceptance:`; rules paragraph. |
| `skills/planning/SKILL.md` | Step 11 sentence (host-observation unknowns become `Probes:`); plan-review mandate rejecting host-observation unknowns without a `Probes:` entry. |
| `skills/implementing/SKILL.md` | Step 1a Prerequisite gate; Dispatch line sentence; final branch review runs `probe-gate.py audit --all`; dispatched definition. |
| `scripts/test-plan-consumer-portability.sh` | Two fixture plans (with and without `Probes:`/`Prerequisites:`) asserting validator and initialize behavior. |
| `scripts/validate.sh` | Check 10 loop runs `probe-gate.py validate` on plans carrying the fields; check 17 runs `test-probe-gate.sh`; check 18 runs `test-external-review-fallback.sh`. |
| `skills/shipping/references/local-review-adapters.md` | New. Closed adapter table (CodeRabbit CLI), preflight, invocation, pinned completion marker, findings delimiter, category-to-severity mapping, output contract, version range. |
| `skills/shipping/scripts/external-review-state.py` | New. `decide` (classification, ledger-derived attempts and rounds, wait-line append, event result guard) and `adopt` (adapter execution, evidence record, adoption artifact). |
| `scripts/test-external-review-fallback.sh` | New. PATH shim for `coderabbit`; fixture JSON, ledgers, journals; every classification row and named case. |
| `skills/shipping/SKILL.md` | Step 7 external review gate rewritten around `bucket`, bounded wait, `local-fallback`, head binding, round cap, standalone behavior, Log line format. |
| `docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md` | Pending row aligned with the bounded transition; `ACTION_REQUIRED` lands in bucket `fail`. |
| `skills/reviewing/SKILL.md` | Third input mode `external-cli` consuming one `external-review-adoption/v1` artifact; skepticism gate statement. |
| `skills/reviewing/references/merge-pipeline.md` | Fingerprint-monotonic inventory guard for adopted findings. |

Files run without planned edits: `skills/implementing/scripts/phase_artifact_core.py`, `skills/implementing/scripts/phase-artifact-integrity.py`, `skills/planning/scripts/validate-plan-frontmatter.py`, `scripts/test-planning-schema-portability.sh`, `scripts/test-release-loop-conformance.sh`, `scripts/test-signal-drift.sh`, `scripts/test-python-compatibility.sh`, `scripts/test-plan-frontmatter.sh`, `CONCEPTS.md`, `.release-loop/progress.md.corrupt-2026-09-06T15-25-05Z`.

## Requirements-to-units trace

| Spec requirement | Units |
|---|---|
| SC1 Bounded stuck wait (`stuck-after-cap`, `resume-continues-count`, `attempts-oversupplied-rejected`; zero matches for `block, wait for completion`) | U4, U5 |
| SC2 Five fallback outcomes distinct | U4 |
| SC3 Fallback never equals waiver or satisfied (`wrong-base-empty-diff`) | U4, U5 |
| SC4 Revision binding (`stale`, `local-review-head-mismatch`) | U4, U5 |
| SC5 Probe fields land without a schema bump | U2 |
| SC6 Prerequisite gate blocks dependent dispatch | U1, U2 |
| SC7 Late evidence rejected post hoc | U1 |
| SC7a Findings survive adoption | U4, U6 |
| SC7b Fetch failure never passes | U4 |
| SC8 Self-attestation impossible (`record-without-output`) | U1 |
| SC9 Commit gate stays green | U1, U2, U4 (wiring); every unit |
| SC10 Loop's own gate line uses the new format | U5 (text), Ship phase of this loop (Open unknowns, Implementation-time) |
| In scope: `local-review-adapters.md` | U3 |
| In scope: reviewing `external-cli` mode and merge-pipeline guard | U6 |
| In scope: solution doc Pending row and `ACTION_REQUIRED` note | U5 |
| In scope: `CONCEPTS.md` terms | Already present at `b61ddd9` (`CONCEPTS.md` lines 100-110); no unit |
| In scope: retire the legacy ledger by rename | Already done at `b61ddd9` (`.release-loop/progress.md.corrupt-2026-09-06T15-25-05Z` tracked, commit 3df058f); U7 folded, no unit |
| Open Decision 1 (`--auto` runs the adapter without consent) | U4, U5 |
| Open Decision 2 (rows 56, 64) | Carry-forward trigger audit |
| Open Decision 3 (probes P1, P2) | U3 |
| Risks table rows 1-7 | Row 1: U3, U5; row 2: U3, U4; row 3: U2 (plan-review mandate), this plan's review; row 4: U1, U4 (line position); row 5: U1; row 6: U4; row 7: U1, U4 |

## Scenario coverage map

| S-ID | Unit chain | Integration test scenario |
|---|---|---|
| S1 Stuck webhook, CLI available | U3 → U4 → U6 → U5 | `test-external-review-fallback.sh` case `fallback-success` (decide returns `local-fallback` after `adopt` on shim output) |
| S2 Stuck webhook, CLI unavailable | U3 → U4 → U5 | case `unavailable-cli` |
| S3 Local review incomplete | U3 → U4 → U5 | cases `incomplete-review`, `wrong-base-empty-diff` |
| S4 Revision changed after local review | U4 → U5 | cases `changed-revision`, `round-cap` |
| S5 Stuck webhook, standalone shipping | U4 → U5 | case `standalone-stuck` |
| S6 Probe passes on time | U1 → U2 | `test-probe-gate.sh` case `pass` |
| S7 Probe evidence missing | U1 → U2 | cases `missing`, `dispatch-without-gate`, `late` |
| S8 Probe contradicts the plan | U1 → U2 | case `contradiction` |
| S9 Probe failed | U1 → U2 | case `failed` |
| S10 Probe unavailable | U1 → U2 | cases `unavailable-with-fallback`, `unavailable-without-fallback` |

## Implementation Units

Order: U1 (probe gate script and tests), U2 (plan and skill contracts for probes), U3 (adapter reference, owns P1 and P2), U4 (external review decision script and tests, prerequisites P1 and P2), U5 (shipping Step 7 rewrite, prerequisite P2), U6 (reviewing `external-cli` mode). U7 (retire the legacy ledger) is already satisfied at `b61ddd9`: `.release-loop/progress.md.corrupt-2026-09-06T15-25-05Z` is tracked and the old `.release-loop/progress.md` no longer exists. U7 is folded; six active units; U-IDs are not renumbered.

Every shell command below assumes `cd` to the repository root of this worktree, `/Users/teslamint/workspace/compound-loop/.claude/worktrees/feat+review-fallback-and-probe-gates`, unless the step defines another variable.

## U1: Probe gate script and fixture tests

Execution note: test-first

Files:
- Create: `skills/implementing/scripts/probe-gate.py`
- Create: `scripts/test-probe-gate.sh`
- Modify: `scripts/validate.sh` (add `# 17. Probe gate fixtures` after the `test-run-artifact-integrity.sh retro` block)
- Test: `scripts/test-probe-gate.sh`

Interfaces:
- Consumes: `phase_artifact_core.publish`, `read_journal`, `validate_progress`, `sha256` (direct import, same directory); the approved plan body (`Probes:`/`Prerequisites:` blocks); the ledger at `--progress-path`; the journal `<artifact_root>/.phase-artifact-ownership.json`; `git merge-base --is-ancestor` for the anchor.
- Produces: CLI `python3 skills/implementing/scripts/probe-gate.py validate --plan <path>` (exit 0 or exit 2 with one reason line per defect); `check --repo . --progress-path <p> --plan <plan> --unit U<N>` printing `{"unit": "U<N>", "prerequisites": [{"id", "status", "evidence", "recorded_at", "late_for"}], "status": <s>}` with `<s>` in `pass | missing | failed | contradiction | unavailable | late | unbriefed | invalid`; `audit --repo . --progress-path <p> --plan <plan> --all` printing one row per unit with the same statuses; `record --repo . --progress-path <p> --plan <plan> --probe P<N> [--observer <name>]` executing the probe command, writing `<artifact_root>/.tmp/probe-P<N>.md` and `<artifact_root>/.tmp/probe-P<N>.raw.txt`, publishing both to `<artifact_root>/evidence/U<owner>/probe-P<N>.md` and `.raw.txt`, and appending `<ts> implement: probe P<N> outcome=<o> evidence=<path> head=<sha> host=<host>` to the ledger. Evidence record fields follow `evidence-record/v1` exactly as the spec lists them (`kind: planned-probe`, `owner: U<N>`, `fallback_used`, `late_for`, `observer`).
- Produces: the dispatched definition as one function `dispatched(unit)` used by `check`, `audit`, and `record`: journal owns `briefs/U<N>-brief*.md`, OR journal owns `reports/U<N>-report*.md`, OR ledger `current_unit` equals `U<N>`, OR Log contains `Unit <N>: complete`, OR Log contains `implement: U<N> dispatched`.
- Produces: status precedence in `check` for one unit with several prerequisites: `invalid` > `late` > `contradiction` > `failed` > `unavailable` > `missing` > `unbriefed` > `pass`. `unbriefed` is emitted by `audit` only (dispatched unit with no owned brief); `check` never emits it because the unit under check is not yet dispatched.

Test scenarios:
- happy: `pass` — record with `outcome: match`, no `late_for`, unit not dispatched → `pass`. Covers S6.
- happy: `unavailable-with-fallback` — record with `outcome: unavailable`, `fallback_used: true`, plan declares `fallback:` → `pass`. Covers S10.
- edge: `missing` — no record → `missing`; then `record` executes a fixture command (`printf 'marker-ok\n'`), publishes, appends the ledger line, and `check` returns `pass`. Covers S7.
- edge: `late` — brief target `briefs/U3-brief.md` owned before `record` runs → record carries `late_for: [U3]`; `check --unit U3` returns `late`. Covers S7.
- edge: `dispatch-without-gate` — no dispatch line, brief owned, record later → `late_for` stamped; `audit --all` reports `late`. Covers S7.
- edge: `redispatch-keeps-late` — second brief `briefs/U3-brief-2.md` published after the record → `check` still `late`.
- edge: `unbriefed` — ledger `current_unit: U3`, no owned brief → `audit` reports `unbriefed`.
- edge: `brief-after-probe` — `reports/U3-report.md` owned before the record, brief published after → `late` through the shared dispatched definition.
- edge: `code-ancestor-of-probe` — report names commit C; C is an ancestor of the record's `subject_head` → `audit` reports `late`.
- edge: `unavailable-without-fallback` — record `outcome: unavailable`, no `fallback:` → `unavailable`. Covers S10.
- error: `failed` — record `outcome: failed` → `failed`. Covers S9.
- error: `contradiction` — record `outcome: contradiction` → `contradiction`. Covers S8.
- error: `record-without-output` — `record` with a command that produces no stdout and no stderr, exit 0 → rejected, exit 2, no record published; `record --probe P2` for a `procedure` probe without `--observer` → rejected.
- error: `invalid` — plan block with a tab-indented `Probes:` child → `check` returns `invalid`, never `missing`.
- error: `validate` rejections — dangling `Prerequisites: P9`; P1 owned by two units; `command` probe with `steps:`; `procedure` probe without `steps:`; each exits 2 with a reason line.
- integration: `validate.sh` check 17 runs the script and fails the gate on any case failure. Covers S6-S10 end to end through the fixture repo.

Steps:
1. Write `scripts/test-probe-gate.sh` first. Define `ROOT="$(cd "$(dirname "$0")/.." && pwd)"`, `FIXTURE="$(mktemp -d "${TMPDIR:-/tmp}/probe-gate.XXXXXX")"`, `GATE="$ROOT/skills/implementing/scripts/probe-gate.py"`, `PUBLISHER="$ROOT/skills/implementing/scripts/phase-artifact-integrity.py"`. Create the fixture repo with `git -C "$FIXTURE" init -q`, one base commit, a plan `docs/plans/2026-09-07-001-feat-fixture-plan.md` whose U1 owns `P1` (`command: printf 'marker-ok\n'`, `expected: stdout contains marker-ok`, `fallback: none`) and `P2` (`command: procedure`, `steps:` two numbered lines, `fallback: none`), and whose U3 lists `Prerequisites: P1, P2`. Initialize the run scope with `python3 "$PUBLISHER" initialize --repo "$FIXTURE" --plan <plan>` and capture `PROGRESS=.release-loop/runs/2026-09-07-001-feat-fixture-plan/progress.md`. Write one function per named case; each asserts the exact `status` string from `check` or `audit` JSON and the expected ledger line. Run it: every case fails because the script does not exist.
2. Write `probe-gate.py`: parser for the fixed block shape (two-space indentation, keys `command`, `steps`, `expected`, `fallback`, `evidence`); `validate`; `dispatched(unit)`; `check`; `audit` with the git anchor (`git -C <repo> merge-base --is-ancestor <commit> <subject_head>`); `record` with `subprocess.run(command, shell=True, capture_output=True, timeout=600)`, rejection when both stdout and stderr are empty, `late_for` computation before publish, publish through `phase_artifact_core.publish`, ledger append. Run the test script until every case passes.
3. Add to `scripts/validate.sh` after the `test-run-artifact-integrity.sh retro` block: a `# 17. Probe gate fixtures` comment and `if ! bash "$ROOT/scripts/test-probe-gate.sh"; then FAIL=1; fi`.
4. Run `bash scripts/test-probe-gate.sh` (exit 0) and `bash scripts/validate.sh` (exit 0). Record both exit codes in the unit report.

Acceptance:
- `bash scripts/test-probe-gate.sh` exits 0 with one PASS line per named case: `pass`, `unavailable-with-fallback`, `missing`, `late`, `dispatch-without-gate`, `redispatch-keeps-late`, `unbriefed`, `brief-after-probe`, `code-ancestor-of-probe`, `unavailable-without-fallback`, `failed`, `contradiction`, `record-without-output`, `invalid`, `validate-dangling`, `validate-double-owned`, `validate-command-with-steps`, `validate-procedure-without-steps`.
- `rg -c 'test-probe-gate.sh' scripts/validate.sh` prints 1.
- `bash scripts/validate.sh` exits 0.
- SC6, SC7, SC8 measured as named.

## U2: Plan-schema probe fields and implementing prerequisite gate text

Execution note: test-first

Files:
- Modify: `skills/planning/schemas/plan-schema.md` (both unit templates; rules paragraph)
- Modify: `skills/planning/SKILL.md` (step 11 sentence; plan-review mandate sentence next to the trigger-audit reviewer mandate at line 91)
- Modify: `skills/implementing/SKILL.md` (step 1a; Dispatch sentence; final branch review sentence; dispatched definition)
- Modify: `scripts/test-plan-consumer-portability.sh` (two fixture plans)
- Modify: `scripts/validate.sh` (check 10 loop)
- Test: `scripts/test-plan-consumer-portability.sh`, `scripts/test-planning-schema-portability.sh`, `scripts/validate.sh`

Interfaces:
- Consumes: U1 CLI `probe-gate.py validate --plan <path>` and `check`/`record`/`audit` names.
- Produces: plan-schema text after `Acceptance:` on both templates, verbatim:

```markdown
Probes:                             # optional; this unit owns each listed probe
  P<N>:
    command: <exact command> | procedure
    steps: <numbered steps, procedure only>
    expected: <observation that counts as match>
    fallback: <fallback the plan already allows when unavailable> | none
    evidence: <artifact_root>/evidence/U<owning>/probe-P<N>.md
Prerequisites: P<N>, P<M>           # optional; probes whose pass evidence must exist before dispatch
```

- Produces: implementing step `1a. **Prerequisite gate**` between Brief and Dispatch with the eight outcomes (`pass` dispatch; `missing` run `record` then re-check; `failed` BLOCKED `probe-failed`; `contradiction` BLOCKED `probe-contradiction` via deviation addendum; `unavailable` fallback or BLOCKED `probe-unavailable`; `late` deviation addendum; `invalid` stop), the sentence "Workers never run probes.", the dispatched definition list from Architecture notes, and in step 2 the sentence "Write `<ts> implement: U<N> dispatched prerequisites=[...] gate=pass` to the ledger before sending the prompt." Final branch review gains: "Run `python3 "$implementing_skill_root/scripts/probe-gate.py" audit --repo . --progress-path <progress_path> --plan <approved-plan> --all`; any `late`, `missing`, or `unbriefed` row blocks `clean` until a deviation addendum records it."
- Produces: planning step 11 sentence: "Every implementation-time unknown that requires a host or environment observation before dependent code becomes a `Probes:` entry on the earliest unit that needs it." Plan-review mandate: "Any independent plan review scans Open unknowns and `unavailable` Assumption Recheck rows and rejects any host-observation item that has no `Probes:` entry."
- Produces: `validate.sh` check 10 loop addition, inside the existing `for f in "$ROOT"/docs/plans/*.md` loop: `if grep -q 'Probes:\|Prerequisites:' "$f"; then if ! python3 "$ROOT/skills/implementing/scripts/probe-gate.py" validate --plan "$f"; then fail "[probe-gate] $f"; fi; fi`.

Drift and pin maintenance for this unit:
- `scripts/test-planning-schema-portability.sh` line 184 pins nine occurrences of `schemas/plan-schema.md` in `skills/planning/SKILL.md`. Neither new sentence mentions `schemas/plan-schema.md`; the count stays 9. Lines 185-190 (deepening 1, matrix example 1, validator 1, schema-to-validator 2, schema-to-matrix-example 1) are untouched.
- `scripts/validate.sh` check 16 requires exactly one `- **Discrimination check**` bullet in `skills/planning/SKILL.md` with four clauses and a contiguous step numbering (`check_contiguity`). The new sentences add no step and do not touch that bullet.
- `scripts/test-plan-consumer-portability.sh` lines 2651-2657 pin the fragments `validated approved-plan filename stem`, `.release-loop/runs/<plan_filename_stem>/progress.md`, `<artifact_root>/briefs/U<N>-brief.md`, `<artifact_root>/reports/U<N>-report.md`, `<artifact_root>/reviews/U<N>-diff.txt` in implementing and `<artifact_root>/evidence/U<N>/`, `executable probe`, `exact partial durable state`, `compensation owner` in the schema. All stay verbatim.
- `scripts/test-release-loop-conformance.sh` pins none of these three files; `scripts/test-signal-drift.sh` pins line numbers only in compound, compound-refresh, retrospective, and release skill files. No pin update.

Test scenarios:
- happy: fixture plan with `Probes:` on U1 and `Prerequisites: P1` on U2 passes `validate-plan-frontmatter.py`, passes `probe-gate.py validate`, and `phase-artifact-integrity.py initialize` succeeds. Covers S6.
- edge: fixture plan without the fields produces byte-identical validator output and the same initialize result as before this unit (asserted against a saved expected string).
- error: fixture plan with `Prerequisites: P9` and no owner fails `probe-gate.py validate` with exit 2 and reason `dangling prerequisite P9`.
- integration: `bash scripts/validate.sh` check 10 runs `probe-gate.py validate` on this plan (`docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`, the first real fixture) and passes.

Steps:
1. Add the two fixture plans to `scripts/test-plan-consumer-portability.sh` using the existing `write_plan` helper (line 233): `with-probes` and `without-probes`; assert validator exit 0 on both, `probe-gate.py validate` exit 0 on `with-probes`, and exit 2 on a third `dangling` variant. Run the script: the `dangling` and `with-probes` assertions fail because the schema text and validator wiring do not exist yet (probe-gate.py exists from U1).
2. Edit `skills/planning/schemas/plan-schema.md`: insert the block above into both templates after `Acceptance:`; add a rules paragraph with the five rejection rules and "At the gate an unparseable block is status `invalid`, never `missing`."
3. Edit `skills/planning/SKILL.md` step 11 and the review mandate. Run `bash scripts/test-planning-schema-portability.sh` and confirm the count 9 pin holds.
4. Edit `skills/implementing/SKILL.md`: step 1a, step 2 sentence, final branch review sentence.
5. Edit `scripts/validate.sh` check 10 loop.
6. Run `bash scripts/test-plan-consumer-portability.sh`, `bash scripts/test-planning-schema-portability.sh`, `bash scripts/test-plan-frontmatter.sh` (manual harness, unchanged, must still pass), `python3 skills/implementing/scripts/probe-gate.py validate --plan docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`, and `bash scripts/validate.sh`. All exit 0.

Acceptance:
- `rg -c 'Prerequisites: P<N>, P<M>' skills/planning/schemas/plan-schema.md` prints 2.
- `rg -n '^1a\. \*\*Prerequisite gate\*\*' skills/implementing/SKILL.md` prints one line; `rg -c 'implement: U<N> dispatched prerequisites=' skills/implementing/SKILL.md` prints at least 1; `rg -c 'probe-gate.py" audit' skills/implementing/SKILL.md` prints 1.
- `rg -c 'becomes a `Probes:` entry' skills/planning/SKILL.md` prints 1; `rg -c 'has no `Probes:` entry' skills/planning/SKILL.md` prints 1; `rg -c 'schemas/plan-schema.md' skills/planning/SKILL.md` prints 9.
- `rg -c 'probe-gate.py" validate' scripts/validate.sh` prints 1.
- `bash scripts/test-plan-consumer-portability.sh`, `bash scripts/test-planning-schema-portability.sh`, `bash scripts/test-plan-frontmatter.sh`, `bash scripts/validate.sh` all exit 0. SC5 measured as named.

## U3: Local review adapter reference

Execution note: skip-test-first

Files:
- Create: `skills/shipping/references/local-review-adapters.md`
- Test: n/a — leaf unit (behavior is covered by U4's `test-external-review-fallback.sh` which pins the same marker, delimiter, and mapping strings)

Interfaces:
- Consumes: probe records `<artifact_root>/evidence/U3/probe-P1.md` and `probe-P2.md` (published by `probe-gate.py record`, orchestrator-run, before this unit's dispatch as its own owner).
- Produces: one Markdown reference with sections `## Adapter table` (one row: `coderabbit`, version range `>=0.7.6,<0.8`, invocation `coderabbit review --committed --base <base_ref> --agent`), `## Preflight` (binary on PATH; `coderabbit auth status` exit 0; `coderabbit review --help` lists `--agent`; version in range), `## Output contract` (pinned completion marker string, findings-block delimiter, per-finding line shape with path, line, rule id, category, exactly as observed by P1; zero-findings marker exactly as observed by P1), `## Category to severity` (adapter category → P0-P3; unknown category → P1 so a lane may only raise it, never a silent downgrade), `## Bucket vocabulary` (`gh pr checks` buckets `pass`, `skipping`, `fail`, `cancel`, `pending` as observed by P2, and the rule that any other bucket classifies as `failed`), `## Privacy note` (the diff is already on a public PR; the adapter adds no new outward exposure; `--auto` runs it without a new consent gate per Open Decision 1).
- Produces: the strings `COMPLETION_MARKER`, `FINDINGS_DELIMITER`, `ZERO_FINDINGS_MARKER` in fenced code blocks that U4 copies verbatim into `external-review-state.py`.

Test scenarios: n/a — leaf unit

Steps:
1. Read `<artifact_root>/evidence/U3/probe-P1.md` and `probe-P1.raw.txt`; copy the observed completion marker, delimiter, finding line shape, and category vocabulary into the reference. If the raw output shows no zero-findings marker, write the section "Zero-findings marker: none observed; an empty findings block is `incomplete`" and U4 treats `zero_findings_marker` as always false for this adapter.
2. Read `<artifact_root>/evidence/U3/probe-P2.md`; write the bucket vocabulary from the observed `gh pr checks --help` bucket enumeration; record whether `cancel` appears as its own bucket.
3. Write the remaining sections. Self-review against the spec's In-scope bullet for this file (closed table, preflight, invocation, marker, delimiter, mapping, output contract, version range).
4. Run `bash scripts/validate.sh` (exit 0; no test pins this file).

Acceptance:
- `rg -c 'COMPLETION_MARKER|FINDINGS_DELIMITER|ZERO_FINDINGS_MARKER' skills/shipping/references/local-review-adapters.md` prints at least 3.
- `rg -n 'cancel' skills/shipping/references/local-review-adapters.md` prints at least one line stating whether `cancel` is a distinct bucket.
- Every string pinned in the reference matches the corresponding `observed:` field of `probe-P1.md` or `probe-P2.md` byte for byte.

Probes:
  P1:
    command: bash -c 'set -e; R="$(mktemp -d "${TMPDIR:-/tmp}/p1.XXXXXX")"; cd "$R"; git init -q -b main; git config user.email p1@example.invalid; git config user.name p1; printf "def add(a, b):\n    return a + b\n" > calc.py; git add calc.py; git commit -q -m base; git checkout -q -b probe; printf "import os\ndef add(a, b):\n    os.system(\"echo \" + str(a))\n    return a - b\n" > calc.py; git commit -q -am defect; coderabbit review --committed --base main --agent'
    expected: exit 0; stdout contains one terminal completion line and at least one finding entry naming calc.py; the completion line text, the findings delimiter text, and each finding's category token are recorded verbatim in observed
    fallback: none
    evidence: .release-loop/runs/review-fallback-and-probe-gates/evidence/U3/probe-P1.md
  P2:
    command: gh pr checks --help
    expected: stdout lists a JSON field named bucket and enumerates its values; observed records the enumeration verbatim and states whether cancel is listed as a distinct value
    fallback: read the bucket enumeration from the same gh pr checks --help text already captured in the spec Assumptions table (row 3) and record fallback_used true
    evidence: .release-loop/runs/review-fallback-and-probe-gates/evidence/U3/probe-P2.md

## U4: External review decision script and fallback tests

Execution note: test-first

Files:
- Create: `skills/shipping/scripts/external-review-state.py`
- Create: `scripts/test-external-review-fallback.sh`
- Modify: `scripts/validate.sh` (add `# 18. External review fallback fixtures` after check 17)
- Test: `scripts/test-external-review-fallback.sh`

Interfaces:
- Consumes: `phase_artifact_core` via `sys.path` insertion of `Path(__file__).resolve().parents[2] / "implementing" / "scripts"` (fail-closed when absent); the pinned strings from U3; the ledger at `--progress-path`; the ledger `review_events` record for `event_id` (`result_path`, `result_sha256`); the journal for ownership of `result_path`; `gh pr view --json headRefOid,baseRefName` and `git rev-parse HEAD` in `adopt` only (never in `decide`).
- Produces: `decide --progress-path <p> --input <json>` printing `{"class", "decision", "reason", "next"}`; classes `completed | artifact-free-success | skipped | failed | in-progress | stuck | not-applicable | fetch-failed`; decisions `satisfied | fired | wait | local-fallback | blocked | stale`; reasons as spec names (`external-review-stuck-no-local-reviewer`, `local-review-incomplete`, `local-review-round-cap`, `local-review-head-mismatch`, `external-review-stuck-standalone`, `attempts-supplied`, `rounds-supplied`, `manifest-path-refused`, `manifest-digest-unowned`, `manifest-shrink`, `fetch-failed`, `unknown-bucket`). For `wait`, `decide` appends `<ts> ship: external-review — reviewer=<name>; reviews=0; threads=0; status=<state>; bucket=pending; attempts=<n>; pr_head=<sha>; decision=wait` and refuses a second `wait` within 60 s for the same `pr_head` (returns the same `wait` decision with `next: "re-fetch after 60 s"` and writes nothing). `attempts` = count of `decision=wait` lines for `pr_head`; `rounds` = count of `decision=local-fallback` lines for `pr_number`; the fourth round blocks with `local-review-round-cap`. Input keys `attempts`, `rounds`, or `manifest_path` present → exit 2, reason `attempts-supplied` / `rounds-supplied` / `manifest-path-refused`.
- Produces: `adopt --repo . --progress-path <p> --pr-number <n> --adapter coderabbit` running preflight, binding `pr_head`, `base_ref`, `base_sha`, `diff_nonempty`, executing the adapter, writing `<artifact_root>/.tmp/coderabbit-<ordinal>.raw.txt`, `.tmp/coderabbit-<ordinal>.md` (`evidence-record/v1`, `kind: local-review`, `owner: ship`), `.tmp/coderabbit-<ordinal>-adoption.json` (`external-review-adoption/v1`: adapter, version, command, pr_head, base_sha, raw_output path, raw_output_sha256, exit_status, findings `[{fingerprint: {path, line, rule_id}, severity}]`), publishing all three under `<artifact_root>/evidence/ship/`, and printing `{"outcome", "evidence", "adoption", "findings_count"}`.
- Produces: the `local` object consumed by `decide` (`available`, `exit_status`, `completion_marker`, `findings_count`, `zero_findings_marker`, `diff_nonempty`, `pr_head`, `adoption_path`, `event_id`).
- Produces: Log line formats for `local-fallback` (`<ts> ship: external-review — reviewer=<name>; reviews=0; threads=0; status=<state>; bucket=pending; attempts=2; pr_head=<sha>; decision=local-fallback; adapter=<adapter>@<version>; evidence=<path>; adoption=<path>; event=<id>`) and `stale` (`<ts> ship: external-review — reviewer=<name>; reviews=<n>; threads=<n>; status=<state>; bucket=<bucket>; attempts=<n>; pr_head=<new>; decision=stale; reviewed_pr_head=<old>; pr_head=<new>`, the spec's exact suffix; both `pr_head` fields carry the freshly fetched head), written by the shipping skill text (U5) from `decide` output; `decide` itself writes only `wait` lines.

Test scenarios:
- happy: `fallback-success` — stuck input, `adopt` on shim fixture `agent-two-findings.txt` (exit 0), ledger event `standalone:external-cli:1` whose owned result manifest lists both fingerprints at equal severity → `decision=local-fallback`. Covers S1.
- happy: classification rows `completed-reviews`, `completed-threads`, `artifact-free-success`, `skipped`, `failed-fail`, `failed-cancel`, `in-progress-first` (attempts 0 → `wait`, line appended), `in-progress-second` (attempts 1 → `wait`), `stuck-after-cap` (attempts 2 → `stuck`), `not-applicable`.
- edge: `resume-continues-count` — fixture ledger with two `decision=wait` lines for `pr_head` from a prior session → `stuck` on first call.
- edge: `repeat-inside-60s` — ledger `wait` line at `--now` minus 10 s → no new line, attempts unchanged.
- edge: `changed-revision` — `local.pr_head` differs from input `pr_head` → `decision=stale`. Covers S4.
- edge: `round-cap` — ledger has three `decision=local-fallback` lines for `pr_number` → `blocked`, `local-review-round-cap`. Covers S4.
- edge: `standalone-stuck` — `mode: standalone`, bucket `pending` → `blocked`, `external-review-stuck-standalone`, `next` contains the adapter command. Covers S5.
- edge: `unknown-bucket` — bucket `mystery` → class `failed`, `decision=fired`, reason `unknown-bucket`.
- error: `fetch-failed` — `fetch_exit_status: 1` → `fetch-failed`, `fired`. Covers SC7b.
- error: `unavailable-cli` — shim removed from PATH → `adopt` outcome `unavailable`; `decide` `blocked`, `external-review-stuck-no-local-reviewer`. Covers S2.
- error: `incomplete-review` — shim fixture `agent-no-marker.txt` exit 0 without completion marker → `incomplete`; `blocked`, `local-review-incomplete`. Covers S3.
- error: `wrong-base-empty-diff` — shim fixture `agent-empty.txt`, `diff_nonempty: false` → `incomplete`, `blocked`, `local-review-incomplete`. Covers S3, SC3.
- error: `head-mismatch-ahead`, `head-mismatch-behind`, `head-mismatch-diverged` — fixture repo where `HEAD` differs from the fixture `pr_head` → `blocked`, `local-review-head-mismatch`, `next` names push, fetch-and-checkout, or stop. Covers SC4.
- error: `attempts-oversupplied-rejected`, `rounds-oversupplied-rejected` — input with `attempts: 1` or `rounds: 0` → exit 2.
- error: `manifest-shrink-rejected` (event result omits one fingerprint), `manifest-downgrade-rejected` (P1 → P2), `manifest-path-unbound-rejected` (`manifest_path` in input), `manifest-digest-unowned-rejected` (journal digest differs from `result_sha256`) → all `blocked` with the named reason. Covers SC7a.
- error: `never-waived` — every stuck-class fixture asserts `decision` is neither `waived` nor `satisfied`. Covers SC3.
- integration: `adopt` derived inventory equals the expected JSON for `agent-two-findings.txt` and `raw_output_sha256` equals `shasum -a 256` of the published raw file. `validate.sh` check 18 runs the script.

Steps:
1. Write `scripts/test-external-review-fallback.sh` first. Define `ROOT="$(cd "$(dirname "$0")/.." && pwd)"`, `FIXTURE="$(mktemp -d "${TMPDIR:-/tmp}/erf.XXXXXX")"`, `SHIM="$FIXTURE/shim"`, `STATE="$ROOT/skills/shipping/scripts/external-review-state.py"`, `PUBLISHER="$ROOT/skills/implementing/scripts/phase-artifact-integrity.py"`. Create `$SHIM/coderabbit` as an executable shell script that on `auth status` exits 0, on `--version` prints `0.7.6`, on `review --help` prints a line containing `--agent`, and on `review` prints the file named by `CODERABBIT_SHIM_FIXTURE` and exits with `CODERABBIT_SHIM_EXIT`; run every case with `PATH="$SHIM:$PATH"`. Never call the real `coderabbit` binary and never make a network call; the `unavailable-cli` case runs with `PATH="$FIXTURE/empty:$PATH"` and `CODERABBIT_SHIM_FIXTURE` unset. Create shim fixtures `agent-two-findings.txt`, `agent-no-marker.txt`, `agent-empty.txt` from the P1 pinned strings in U3. Initialize a run scope with `python3 "$PUBLISHER" initialize --repo "$FIXTURE" --plan <fixture-plan>`; pre-populate ledger `wait`/`local-fallback` lines per case; for event cases write a `review_events` record and publish a fixture result through `$PUBLISHER publish`. Run the script: every case fails because the state script does not exist.
2. Write `external-review-state.py`: `decide` (pure classification over the input plus ledger-derived counts, journal-verified event result, monotonic fingerprint guard; `--now` accepted only under `EXTERNAL_REVIEW_STATE_TEST_NOW`) and `adopt` (preflight, head binding with ahead/behind/diverged detection via `git merge-base --is-ancestor`, adapter execution with `subprocess.run(command, shell=False, capture_output=True, text=True, timeout=1200)`, classification, inventory derivation with U3's delimiter and mapping, three-artifact publish). Run the tests until every case passes.
3. Add to `scripts/validate.sh` after check 17: `# 18. External review fallback fixtures` and `if ! bash "$ROOT/scripts/test-external-review-fallback.sh"; then FAIL=1; fi`.
4. Run `bash scripts/test-external-review-fallback.sh` and `bash scripts/validate.sh`; both exit 0. Record exit codes and the shim path in the unit report.

Acceptance:
- `bash scripts/test-external-review-fallback.sh` exits 0 with one PASS line per case named in Test scenarios, including `stuck-after-cap`, `resume-continues-count`, `attempts-oversupplied-rejected`, `fallback-success`, `unavailable-cli`, `incomplete-review`, `changed-revision`, `standalone-stuck`, `wrong-base-empty-diff`, `fetch-failed`, `manifest-shrink-rejected`, `manifest-path-unbound-rejected`, `manifest-digest-unowned-rejected`, `round-cap`.
- `rg -c 'test-external-review-fallback.sh' scripts/validate.sh` prints 1.
- `rg -c 'coderabbit' scripts/test-external-review-fallback.sh` is at least 1 and `rg -c 'https?://' scripts/test-external-review-fallback.sh` prints 0.
- `bash scripts/validate.sh` exits 0. SC1, SC2, SC3, SC4, SC7a, SC7b measured as named.

Prerequisites: P1, P2

## U5: Shipping Step 7 rewrite and solution doc alignment

Execution note: skip-test-first

Files:
- Modify: `skills/shipping/SKILL.md` (Step 7 `### External review verification gate` subsection only)
- Modify: `docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md` (Guidance row 2; new sentence on `ACTION_REQUIRED`)
- Test: `scripts/validate.sh` check 16 (clause pins), `scripts/test-release-loop-conformance.sh gate` (pin `pending_gate.id: ship-approval` count 1)

Interfaces:
- Consumes: U4 CLI names and output keys; U3 reference path `references/local-review-adapters.md`; U6 `external-cli` standalone subject name.
- Produces: Step 7 text with: evidence fetch class 1 changed to `gh pr checks "$PR_NUMBER" --json name,state,bucket`; the classification table keyed on `bucket` with the nine spec rows (completed ×2, artifact-free success, skipped, failed, in-progress, stuck, not-applicable, fetch-failed) and the sentence "Any bucket value outside `pass`, `skipping`, `fail`, `cancel`, `pending` classifies as failed."; the bound paragraph (`decide` writes its own `wait` line; attempts derived from the ledger; rebase restarts on the new head); the precedence paragraph (request-review path stuck after 2 re-fetches routes into the stuck class); the seven-step fallback transition invoking `python3 "$shipping_skill_root/scripts/external-review-state.py" adopt --repo . --progress-path <progress_path> --pr-number <number> --adapter coderabbit` and then `decide`, dispatching `reviewing` standalone subject `external-cli` with the adoption artifact as input; invalidation and round cap; "What never counts as a review"; standalone behavior (`external-review-stuck-standalone`, printed adapter command, waive/stop menu); `--auto` sentence ("Running the local adapter under `--auto` needs no human consent because the change is already on a public PR."); the durable record line carrying `bucket=`, `attempts=`, `pr_head=`, `decision=` on every decision, plus the `local-fallback` and `stale` extensions.
- Produces: solution doc Guidance row 2 replaced by: "**Pending** (bucket `pending`) — gate waits 60 s and re-fetches, at most 2 ledger-counted attempts; on the third evaluation the state is stuck and shipping runs the local CodeRabbit CLI fallback per `skills/shipping/references/local-review-adapters.md`; waive/stop is offered only after the fallback ends blocked." and one added sentence after row 1: "`ACTION_REQUIRED` now lands in bucket `fail` (formerly the `manual_required → Skipped` row); both fire the gate."

Drift and pin maintenance for this unit:
- `scripts/validate.sh` check 16 requires exactly one operative `## Step 7: Merge Gate` section, one `**Persist before the gate resolves**:` paragraph with its five clauses and exactly one `merged-result-verification-command`, and the Step 8 cleanup contract. The rewrite touches only the `### External review verification gate` subsection and the `Release-loop pending disposition` subsection stays verbatim.
- `scripts/test-release-loop-conformance.sh` line 7455 pins `"skills/shipping/SKILL.md": "pending_gate.id: ship-approval"` with count exactly 1; lines 133, 139, 150, 330, 6626, 6679 pin the same id. The rewrite keeps one occurrence.
- `scripts/test-plan-consumer-portability.sh` line 2648 pins ``exact repo-relative `progress_path` `` and ``artifact_root = dirname(progress_path)`` in shipping; both stay.
- `scripts/test-signal-drift.sh` pins no shipping line numbers.

Test scenarios: n/a — leaf unit

Steps:
1. Replace the `### External review verification gate` subsection body (current lines 148-211) with the text described under Produces; keep the review-bot detection table; delete the old decision tree row `**In progress** -- block, wait for completion`.
2. Edit the solution doc rows.
3. Run `rg -c 'block, wait for completion' skills/shipping/SKILL.md` (must print 0), `rg -c 'pending_gate.id: ship-approval' skills/shipping/SKILL.md` (must print 1), `bash scripts/test-release-loop-conformance.sh gate`, and `bash scripts/validate.sh`; all exit 0.

Acceptance:
- `rg -c 'block, wait for completion' skills/shipping/SKILL.md` prints 0 (SC1 text half).
- `rg -c 'external-review-state.py' skills/shipping/SKILL.md` is at least 2 (`adopt` and `decide`).
- `rg -c 'decision=local-fallback' skills/shipping/SKILL.md` is at least 1; `rg -c 'decision=stale' skills/shipping/SKILL.md` is at least 1; `rg -c 'external-review-stuck-standalone' skills/shipping/SKILL.md` is at least 1.
- `rg -c 'bucket `fail`' docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md` is at least 1.
- `bash scripts/validate.sh` exits 0.

Prerequisites: P2

## U6: Reviewing external-cli input mode and monotonic inventory guard

Execution note: skip-test-first

Files:
- Modify: `skills/reviewing/SKILL.md` (Durable standalone event section, after the legacy adoption paragraph at line 57)
- Modify: `skills/reviewing/references/merge-pipeline.md` (section 7, after the legacy adoption paragraph)
- Test: `scripts/validate.sh` (no test pins these paragraphs; `test-plan-consumer-portability.sh` line 2648 pins ``exact repo-relative `progress_path` `` and ``artifact_root = dirname(progress_path)`` in reviewing, both untouched)

Interfaces:
- Consumes: `external-review-adoption/v1` artifact shape from U4; standalone subject `external-cli`.
- Produces: reviewing SKILL.md paragraph: "For a local CLI review adopted by `shipping`, accept exactly one immutable `external-review-adoption/v1` artifact as the input of standalone subject `external-cli`. Validate its path and SHA-256 against the publisher journal, its `pr_head` against the event's reviewed head, and its raw output digest before any lane reads it. Each adopted finding passes the `references/receiving.md` skepticism gate: a lane verifies the finding against codebase reality and constructs the cheapest conforming counterexample before it records a disposition. The lane's result must list every adoption fingerprint at a severity greater than or equal to the adoption severity, graded against the success criterion the finding threatens; a lane may add findings or raise severity, never remove or downgrade one. The adapter raw output and the adoption artifact are preserved verbatim; the lane result is persisted under the `review-result/v1` wrapper like every other event."
- Produces: merge-pipeline.md section 7 paragraph: "If the source is an `external-review-adoption/v1` artifact, require the inventory to contain every adoption fingerprint with severity greater than or equal to the adoption severity. A dropped or downgraded fingerprint blocks with `manifest-shrink`. Compare fingerprints by exact `path`, `line`, and `rule_id`."

Test scenarios: n/a — leaf unit

Steps:
1. Insert the reviewing SKILL.md paragraph after line 57.
2. Insert the merge-pipeline.md paragraph after the legacy adoption paragraph in section 7.
3. Run `bash scripts/validate.sh` and `bash scripts/test-plan-consumer-portability.sh`; both exit 0.

Acceptance:
- `rg -c 'external-review-adoption/v1' skills/reviewing/SKILL.md` prints 1; `rg -c 'external-cli' skills/reviewing/SKILL.md` prints at least 1; `rg -c 'cheapest conforming counterexample' skills/reviewing/SKILL.md` prints 1.
- `rg -c 'manifest-shrink' skills/reviewing/references/merge-pipeline.md` prints 1.
- `bash scripts/validate.sh` exits 0.

## Mutation/failure-state matrix

Forced-failure injections reuse real hooks: publisher transitions use `RUN_ARTIFACT_INTEGRITY_TEST_FAIL` with one of the `FAILURES` values in `phase_artifact_core.py` (`publish-before-prepare`, `publish-after-prepare`, `publish-after-final`, `publish-before-finalize`); adapter and command boundaries use the PATH shim (`CODERABBIT_SHIM_EXIT`, `CODERABBIT_SHIM_FIXTURE`) or a fixture command. Boundary sentinel: local-only; no fixture touches a hosted remote or the CodeRabbit service. Each forced-failure evidence file retains transition ID, outcome class, fixture root, injection hook, pre-state fingerprint (ledger line count and journal digest), exit status, sanitized output, post-state inspection, and the mechanism check.

| Transition | Success | Forced failure with expected post-state | Rerun | Rollback or compensation | Headless | Cancellation or abort | Owner / evidence |
|---|---|---|---|---|---|---|---|
| **T1 — `decide` wait-line append** | One `decision=wait` line appended to the fixture ledger; `attempts` in output equals the line count for `pr_head`. | Injection: ledger path made read-only (`chmod 0444`) before `decide`. Expected post-state: exit 2, no line appended, output `decision` absent; ledger byte-identical to pre-state digest. | Rerun after restoring mode appends exactly one line; a rerun inside 60 s appends nothing and reports the same attempts. | No compensation; a partial write is impossible because the append is one `write` of one line; the pre-state digest proves no bytes changed. | Runs headlessly; no outward target. | Abort (SIGTERM during the test) leaves either zero or one full line; the test asserts the ledger parses. | U4 / `.release-loop/runs/review-fallback-and-probe-gates/evidence/U4/T1-success.md`, `T1-forced-failure.md` |
| **T2 — Evidence record publish (`adopt`, `record`)** | `.tmp/` source removed, `evidence/<owner>/<id>.md` and `.raw.txt` exist, journal owns both targets at their SHA-256. | Injection: `RUN_ARTIFACT_INTEGRITY_TEST_FAIL=publish-after-prepare`. Expected post-state: exit 2, journal `pending` names the target, target absent, `.tmp/` source retained; the publisher's `compensate` subcommand is the documented recovery. | Rerun of `record`/`adopt` after `compensate` publishes cleanly and the ledger line is written once. | `python3 skills/implementing/scripts/phase-artifact-integrity.py compensate --repo . --progress-path <p>` clears `pending` and restores the source. | Headless. | Abort between prepare and finalize leaves `pending` set; the next `check`/`decide` reads `pending` and reports the record as absent, never as pass. | U1 (`record`), U4 (`adopt`) / `evidence/U1/T2-success.md`, `evidence/U1/T2-forced-failure.md`, `evidence/U4/T2-success.md`, `evidence/U4/T2-forced-failure.md` |
| **T3 — Adoption artifact write and reviewing event allocation** | `evidence/ship/<adapter>-<ordinal>-adoption.json` owned by the journal; ledger `review_events` gains `standalone:external-cli:<ordinal>` with `state: started`, reviewed head `pr_head`, `source_adoption_path` set. | Injection: `RUN_ARTIFACT_INTEGRITY_TEST_FAIL=publish-before-finalize` on the adoption publish. Expected post-state: no `review_events` entry allocated (allocation follows a successful publish), journal `pending` set, `decide` with that `event_id` returns `blocked` reason `manifest-digest-unowned`. | Rerun after `compensate` allocates the next ordinal; the failed ordinal is never reused. | `compensate` for the artifact; the event ledger entry, if any, stays `started` and is completed only by a journal-owned result. | Headless. | Abort after publish but before allocation: `decide` finds no event for the adoption path → `blocked`, `manifest-path-refused` is not applicable, reason `manifest-digest-unowned`; shipping re-allocates on resume. | U4 / `evidence/U4/T3-success.md`, `evidence/U4/T3-forced-failure.md` |
| **T4 — Probe record and `late_for` stamp** | Record published with `late_for` equal to the dispatched dependents at execution time; ledger line `<ts> implement: probe P<N> outcome=<o> evidence=<path> head=<sha> host=<host>` appended after publish. | Injection: fixture command `sh -c 'exit 3'` (exit non-zero) and, separately, the `record-without-output` command. Expected post-state: non-zero → record published with `outcome: failed`; no-output → exit 2, nothing published, no ledger line. | Rerun after fixing the command publishes a new record under the same path only if the prior publish did not own it; an owned record is never overwritten (`artifact target collision`). | No rollback; an immutable `failed` record stays; the orchestrator reruns to a new ordinal path only via a deviation addendum. | Headless. | Abort during command execution: no record, no line; `check` returns `missing`. | U1 / `evidence/U1/T4-success.md`, `evidence/U1/T4-forced-failure.md` |
| **T5 — Dispatch line** | `<ts> implement: U<N> dispatched prerequisites=[...] gate=pass` appended before the prompt is sent; `check` returned `pass`. | Injection: `check` fixture returns `late`; the orchestrator text forbids the dispatch line. Expected post-state: no dispatch line, unit not dispatched, `blocked_reason` per outcome. Test asserts `audit` catches a dispatch line written despite `late` as `late`. | Rerun writes a second dispatch line only after a new `check` pass; earlier lines remain history. | None; the line is append-only history. | Headless. | Abort after the line but before the prompt: the unit counts as dispatched; a later probe record stamps it `late_for`. | U2 (text), U1 (`audit`) / `evidence/U1/T5-success.md`, `evidence/U1/T5-forced-failure.md` |
| **T6 — Adapter call across the service boundary** | Shim exits 0 with completion marker and findings; `adopt` classifies `match`. | Injection: `CODERABBIT_SHIM_EXIT=2` and `CODERABBIT_SHIM_FIXTURE=agent-no-marker.txt`. Expected post-state: record published with `outcome: incomplete`, `exit_status: 2`, raw output digest recorded; `decide` returns `blocked`, `local-review-incomplete`; no adoption artifact, no event. | Rerun executes the adapter again to the next ordinal; the incomplete record stays. | None; the PR is already public, the local run has no outward side effect to undo. | Under `--auto` the call runs without consent (Open Decision 1); under standalone shipping it never runs (`external-review-stuck-standalone`). | Abort mid-run (timeout 1200 s) records `outcome: failed`, exit status `null` replaced by the timeout code 124, and blocks. | U4 / `evidence/U4/T6-success.md`, `evidence/U4/T6-forced-failure.md` |

## Release-loop pre-merge verification V1: Produce the approved generation

Matrix rows: T3

Owner: U4 (`skills/shipping/scripts/external-review-state.py adopt` and the reviewing event allocation it feeds). The first-hand release-loop orchestrating session runs this section after Review returns `clean` and before invoking `shipping`.

State: `.release-loop/runs/review-fallback-and-probe-gates/evidence/v1/` holds the generation manifest (`generation-manifest.json`: the list of every U1-U6 evidence and report path with SHA-256), the pilot approval packet and receipt, and the full packet and receipt. No credential, no unbounded output.

Precondition: U1 through U6 are committed; `bash scripts/validate.sh` exits 0 on the branch head; `bash scripts/test-external-review-fallback.sh` and `bash scripts/test-probe-gate.sh` exit 0.

Action:
1. Pilot: run `bash scripts/test-external-review-fallback.sh` under a fresh `mktemp` root, capture the `fallback-success` case's published adoption artifact digest, and present the pilot packet (script path, fixture root, digest) for a current-session USER approval; write the receipt.
2. Full: run `bash scripts/validate.sh`; build `generation-manifest.json` from every `<artifact_root>/evidence/U*/` and `reports/U*-report.md` path; present the full packet (manifest SHA-256, validator exit code) for a separate current-session USER approval; write the receipt.
3. Persist V1 start and acceptance in `progress.md` with the exact manifest SHA-256 in the `pre_merge_verification` block. That block is the sole acceptance authority; the `v1` block records ownership paths and digests.

Acceptance: `pre_merge_verification` accepted with the manifest SHA-256 equal to `shasum -a 256` of the manifest file; matrix row T3's success evidence `evidence/U4/T3-success.md` is listed in the manifest. Missing, failed, interrupted, stale, or unverifiable state blocks Ship before the merge gate. Resume retains completed calls but never reuses a receipt from another session.

## Carry-forward trigger audit

Audited `ROADMAP.md` at `b61ddd9`: 28 open rows, 11 fired, 0 unobservable.

| Tracker row | Trigger class | What fired it | Disposition |
|---|---|---|---|
| 12 Conformance suite | event-based (latched **fired**) | Latched from 2026-08-14 and PR #15 | Not folded; this plan adds behavioral scripts (U1, U4), consistent with the row's direction. Row stays open. |
| 13 Schema validators + fixtures | event-based (latched **fired**) | Latched 2026-07-26; review-envelope half open | Not folded; U2 adds plan fields without a validator change; review-envelope half untouched. Row stays open. |
| 14 Session-history search | event-based | Not fired | None. |
| 15 compound-refresh headless auto-apply | event-based | Not fired | None. |
| 16 Cross-round deepening suppression | event-based | Not fired | None. |
| 17 Demo/evidence capture | event-based | Not fired | None. |
| 18 Project-defined lane schema | event-based | Not fired | None. |
| 19 Ambient compound triggers | event-based | Not fired | None. |
| 20 Gemini support verification | event-based | Not fired | None. |
| 21 Release-loop phase-worker dispatch | event-based (after the instruction-payload-slimming cycle merges) | Not fired; that cycle has not merged | None. |
| 22 Pre-release / dev version convention | event-based (first published release after a dev-tag cycle) | Not fired; this loop publishes no release | None. |
| 23 Evidence-tier vocabulary | event-based | Not fired | None. |
| 24 Skill-level trace evidence | event-based | Not fired | None. |
| 25 New-skill distinctness gate | event-based (14th skill) | Not fired; no new skill | None. |
| 55 Post-Retro success criterion | event-based | Not fired; SC10 is measured at this loop's Ship, before Retro | None. |
| 56 Forced-failure matrices | edit-based (next planning-contract change) | **Fired**: U2 edits `skills/planning/schemas/plan-schema.md` | Folded: the matrix contract already carries the reusable requirement (`executable probe`, `exact partial durable state`, `compensation owner`, pinned by `test-plan-consumer-portability.sh` line 2660); U2 leaves it intact. Shell-syntax half → Deferred. |
| 57 Reviewer output persisted verbatim | edit-based (next change to reviewing's dispatch steps) | **Fired**: U6 adds an input mode to reviewing | Folded for the CLI path: U6 preserves adapter raw output and adoption artifact verbatim and persists the lane result under `review-result/v1`. Interview-protocol half → Deferred. |
| 58 Review attacks the invariant | edit-based (next change to reviewing's dispatch contract) | **Fired**: U6 | Folded: U6 text requires each lane to construct the cheapest conforming counterexample per adopted finding. |
| 59 Severity vs threatened success criterion | edit-based (next change to the review triage contract) | **Fired**: U3 mapping and U6 guard change triage for adopted findings | Folded: U6 text grades adopted findings against the threatened success criterion and permits raise-only. |
| 60 `SSH_AUTH_SOCK` for dispatched committers | event-based (next dispatched-committer cycle) | **Fired**: U1-U6 are dispatched implementers that commit | Folded as an Architecture note: pass the socket explicitly; each report records `%G?` per commit. |
| 61 Retro on a feature branch | event-based (latched **fired**) | Latched from the run-artifact-integrity recovery | Not folded; this loop's Retro follows the row's rule (push or merge with the ledger pointer in the same action). Row stays open. |
| 62 `gh pr merge --delete-branch` split | edit-based (next shipping merge-command change; latched **fired**) | Latched; U5 changes the review gate, not the merge command | Not folded; the merge command line is untouched by U5. Row stays open. |
| 63 Adoption evidence publication | edit-based (next change to `scripts/test-body-seal.sh`) | Not fired; file untouched | None. |
| 64 Per-fingerprint disposition gate | edit-based (next shipping or release-loop merge-gate change) | **Fired**: U5 rewrites the Step 7 gate | Folded for the local-fallback event (U4 guard, U5 step 7 dispositions, U6 monotonic guard). Webhook review-body half → Deferred. |
| 66 Post-merge fix raw traces | event-based | Not fired | None. |
| 67 Legacy handoff test case names | edit-based (legacy handoff tests or spec measurement contract) | Not fired; untouched | None. |
| 68 `handoff-after-copy-one-file` | edit-based (handoff fault injection or recovery code) | Not fired; untouched | None. |
| 69 Structured review events with `completeness: exact` | event-based (next review phase that sets `completeness: exact`) | **Fired**: this run's ledger has `review_counts.completeness: exact` and `review_events: []` | Folded: this loop's Review phase allocates durable events; U6's `external-cli` mode allocates one per local fallback. |

## Deferred to Follow-Up Work

- ROADMAP row 64 webhook half: a per-fingerprint terminal-disposition gate for webhook review-body findings in shipping; this plan covers only the `external-cli` event.
- ROADMAP row 56 shell-syntax half: rejecting invalid shell syntax inside Markdown tables of the matrix.
- ROADMAP row 57 interview-protocol half: persisting facilitator output verbatim in the interview round contract.
- Reopened-PR round-cap reset (critic residual): `rounds` counts `decision=local-fallback` lines per PR number; a closed and reopened PR keeps its count. A reset rule needs a design decision.
- Adapters beyond CodeRabbit CLI (spec Open Decision 4).
- A 60 s wait implemented by the script itself; today the skill text waits and the script only refuses an early `wait`.
- `probe-gate.py` support for probes owned by non-code units in plans with `execution: non-code` beyond the shared template text (no fixture in this cycle).

## Open unknowns

### Planning-time

None. The CodeRabbit `--agent` output shape and the `gh` bucket vocabulary are declared as probes P1 and P2 owned by U3, so they are implementation-time observations with a gate, not planning-time unknowns.

### Implementation-time

- SC10 absolute-path invocation: the plugin loader serves the base checkout's shipping text, so this loop's Ship step must read `/Users/teslamint/workspace/compound-loop/.claude/worktrees/feat+review-fallback-and-probe-gates/skills/shipping/SKILL.md` and invoke `/Users/teslamint/workspace/compound-loop/.claude/worktrees/feat+review-fallback-and-probe-gates/skills/shipping/scripts/external-review-state.py` by absolute path; whether the loader exposes `$shipping_skill_root` for the worktree is resolved at Ship.
- The spec's dispatched definition names a ledger `units:` status that `progress-schema.md` does not define; U1 implements the five-clause definition in Architecture notes (`current_unit`, `Unit <N>: complete`, `implement: U<N> dispatched`, owned brief, owned report). Reported to the user as a decision not fixed by the task.
- Exact helper and function names inside `probe-gate.py` and `external-review-state.py`.
- Whether P1's raw output contains a zero-findings marker; U3 step 1 defines both branches.
- The exact ordinal format for `standalone:external-cli:<ordinal>` follows reviewing's existing sequential allocation; the first event in this run is `standalone:external-cli:1`.

## Self-review discrimination fixtures

- Probe evidence digest (U3 acceptance, U4 shim fixtures): invariance pair — `probe-P1.raw.txt` compared with a byte-identical copy → `shasum -a 256` prints two equal digests, observed as `equal`; changed-axis pair — the same file with one finding line's category token altered → two different digests, observed as `different`. Both pairs are raw text files; the effect-bearing signal is the category token U3 pins.
- Plan body digest (U2 check 10 wiring): invariance pair — this plan file and a copy with only the `status:` frontmatter field changed → the body extraction in `plan-schema.md` "Body seal" prints equal digests, observed as `equal`; changed-axis pair — this plan and a copy with `Prerequisites: P1, P2` on U4 changed to `Prerequisites: P1` → different digests, observed as `different`, and `probe-gate.py validate` still exits 0 on both (no dangling entry), which proves the digest and not the validator carries that change.
- Adoption artifact digest (U4 `manifest-digest-unowned-rejected`): invariance pair — the published adoption JSON and its journal-recorded SHA-256 → `decide` reaches the fingerprint guard, observed as `blocked` only when a fingerprint is missing, otherwise `local-fallback`; changed-axis pair — the same JSON with one `severity` value edited after publish → journal digest differs, `decide` returns `blocked` with `manifest-digest-unowned`, observed as `different` before any fingerprint comparison runs.

## Deepening record

Always-on personas: Architecture (bootstrap ordering, publisher reuse without a third copy, `evidence/` prefix ownership) and Feasibility (no network in tests, no sleeps, 60 s refusal under a test-only `--now`). Conditional persona: Security/Risk activated by the new external integration (CodeRabbit CLI adapter). Findings integrated in place: the adapter runs only in the feature checkout on a public PR (Architecture notes, T6 Headless cell); credentials never enter a record (`evidence-record/v1` rule); unknown categories map to P1 raise-only (U3); unknown buckets classify as failed (Architecture notes, U4 `unknown-bucket`); the shim, not the binary, runs in every test (U4 steps). Category scored: thin external grounding on the unobserved `--agent` shape, resolved by P1 as a gated probe rather than an assumption. `deepened:` is not set because this record is the first pass and the plan is still a draft.
