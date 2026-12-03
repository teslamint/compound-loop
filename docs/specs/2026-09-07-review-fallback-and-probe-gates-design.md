---
title: Local review fallback and planned-probe gates
status: approved
date: 2026-09-07
schema: spec/v1
---

# Local review fallback and planned-probe gates

## Overview

This spec resolves two GitHub issues in one loop because both add a bounded, evidence-backed gate to an existing phase skill and both need the same evidence-record shape.

- **Issue #35 (shipping).** The external review verification gate has an unbounded wait: when a review bot reports `pending/in_progress` with zero artifacts, the decision tree says "block, wait for completion" with no cap and no exit. Cogvault PR #34 sat in that state for seven hours while a local CodeRabbit CLI review finished in under two minutes. The gate needs a bounded wait and an explicit transition to a supported local reviewer, with the result retained as review evidence and invalidated when the reviewed revision changes.
- **Issue #36 (planning + implementing).** A plan can name a probe ("run a real Poppler check before U2") but no field, gate, or evidence path enforces it at the named unit. Cogvault ran that probe at U5, after the dependent implementation, and paid for it with a late deviation. Plans need a probe slot with an owning unit, and implementing needs a gate before dispatch that requires timely evidence.

Both gates share one **evidence record** vocabulary: what was run, against which revision, on which host, what was expected, what was observed, when, and with which outcome. Both reuse existing mechanisms (the four-class evidence fetch, `reviewing`'s durable standalone event and disposition operation, planning's match/contradiction/unavailable classes, implementing's BLOCKED status and deviation addendum, the packaged publisher) instead of adding an execution framework.

An independent critic review of the first draft (this session) found six guarantee bypasses; a second pass on the revision found three more in the seams the closures created (journal has no ordering, count-only inventory guard, reviewing edits outside scope). A third pass found two residual caller-input bypasses (event result path; the dispatched definition used for `late_for`). Closures from the first pass are marked **(R)**, from the second **(R2)**, from the third **(R3)**, where they change a contract.

## User Scenarios

- **S1 — Stuck webhook, CLI available (release-loop shipping).** The orchestrator reaches the shipping merge gate. CodeRabbit's check reports bucket `pending`, zero reviews, zero threads. After 2 re-fetches the class becomes stuck. Shipping verifies local `HEAD` equals the PR head, runs the local CodeRabbit CLI, publishes the raw output and an adoption artifact, and dispatches a `reviewing` standalone event that consumes the adoption artifact. The merge gate continues with decision `local-fallback`. The PR merges only after every finding in that event has a terminal disposition under the existing merge rule.
- **S2 — Stuck webhook, CLI unavailable.** Same start. The CLI is not installed or not authenticated. Shipping records decision `blocked` with reason `external-review-stuck-no-local-reviewer`, does not waive, and presents the existing waive/stop menu to an interactive user. Under `--auto` the loop stops blocked.
- **S3 — Local review incomplete.** The CLI exits non-zero, emits no completion marker, or emits an empty findings block against a non-empty diff without a completion marker. Shipping records the attempt with exit status and output digest, decision `blocked`, reason `local-review-incomplete`. The attempt is never a review.
- **S4 — Revision changed after local review.** A fix commit lands and is pushed. On the next merge-gate evaluation, the PR head no longer equals the record's `subject_head`. The record is marked stale, the gate clears, and classification restarts on the new head. After 3 local-review rounds on one PR the gate blocks with `local-review-round-cap`.
- **S5 — Stuck webhook, standalone shipping.** Shipping was invoked without a `progress_path`. The stuck class resolves to `blocked` with the exact adapter command printed for the user; no local run, no adoption, because there is no run scope to write into.
- **S6 — Probe passes on time.** A plan's U1 owns planned probe `P1`. U3 lists `Prerequisites: P1`. Before dispatching U3 the orchestrator finds a published evidence record for P1 with outcome `match` whose ledger line precedes U3's brief publication. U3 dispatches.
- **S7 — Probe evidence missing.** U3 lists `Prerequisites: P1` but no record exists. The orchestrator runs P1 through `probe-gate.py record` at the U3 gate, which executes the command itself and publishes the record, then dispatches U3. A record published after U3's brief publication is `late` for U3 and the final branch review audit reports it.
- **S8 — Probe contradicts the plan.** P1 ran, its output is decidable, and it disagrees with `expected`. Outcome `contradiction`, unit BLOCKED with `blocked_reason: probe-contradiction`, routed to the deviation-addendum path under `docs/deviations/` before any dependent code change.
- **S9 — Probe failed.** P1 ran and exited non-zero or produced undecidable output. Outcome `failed`, gate status `failed`, unit BLOCKED with `blocked_reason: probe-failed`; the orchestrator may rerun the probe after fixing the environment, never relabel the record.
- **S10 — Probe unavailable.** P1's command cannot run on this host. If the approved plan names a fallback for P1, the record carries `fallback_used: true` and the gate status is `pass`. Otherwise `phase_status: blocked` with `blocked_reason: probe-unavailable`.

## Scope

### In scope

- `skills/shipping/SKILL.md` Step 7 external review verification gate: classification over `gh pr checks --json name,state,bucket`, bounded in-progress wait, `local-fallback` decision, PR-head binding, round cap, `--auto` behavior, standalone behavior, durable Log line format carried on every decision.
- `skills/shipping/references/local-review-adapters.md` (new): closed adapter table (CodeRabbit CLI first), preflight checks, invocation, completion marker and findings-block delimiter pinned per adapter version, adapter-category to P0–P3 severity mapping, output contract **(R2)**.
- `skills/shipping/scripts/external-review-state.py` (new): `decide` (decision over evidence, ledger-derived attempts and rounds, local result, PR head; writes its own `wait` line) and `adopt` (mechanically derives the fingerprinted severity inventory from adapter output and writes the immutable adoption artifact).
- `skills/reviewing/SKILL.md` and `skills/reviewing/references/merge-pipeline.md`: a third input mode, standalone subject `external-cli`, whose input is one immutable `external-review-adoption/v1` artifact; the fingerprint-monotonic inventory guard; the statement that each CLI finding passes the `references/receiving.md` skepticism gate before disposition **(R2)**.
- `skills/planning/schemas/plan-schema.md`: optional `Probes:` block and optional `Prerequisites:` field on both unit templates, placed after `Acceptance:`.
- `skills/planning/SKILL.md`: step 11 sentence making host-observation unknowns become `Probes:`; plan-review mandate to reject host-observation unknowns without a `Probes:` entry.
- `skills/implementing/SKILL.md`: **Prerequisite gate** step between Brief and Dispatch; Dispatch step writes the dispatch Log line; final branch review runs the probe audit.
- `skills/implementing/scripts/probe-gate.py` (new): `validate` (plan fields), `check` (one unit), `audit` (all units, post hoc), `record` (execute and publish).
- Regression coverage: `scripts/test-external-review-fallback.sh` and `scripts/test-probe-gate.sh`, wired into `scripts/validate.sh`; `probe-gate.py validate` wired into `validate.sh` for repo plans that carry `Probes:`.
- `docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md`: align the Pending row with the bounded transition; note that `ACTION_REQUIRED` now lands in bucket `fail` (was the `manual_required → Skipped` row) and that both fire the gate **(R2)**.
- `CONCEPTS.md`: stuck review, local fallback, planned probe (distinct from forced-failure probe), prerequisite gate, evidence record, late evidence, `incomplete` as a gate-only outcome.
- Retire the tracked legacy ledger `.release-loop/progress.md` by renaming it to the schema-recognized `progress.md.corrupt-<timestamp>` name. Justification: `discover` parses that file first and rejects the whole repo with `duplicate top-level field review_rounds` (observed this session before the rename), so no loop can start while it exists. **(R)** One sentence, one unit, no other change.

### Out of scope

- Cogvault runtime code and Cogvault's own docs.
- Changing `plan/v1` to `plan/v2`. New fields are optional and land under R6.
- Making the GitHub webhook itself reliable, or interacting with CodeRabbit's web UI.
- Adapters beyond CodeRabbit CLI. The table is extensible; only one row ships.
- A generic execution framework for probes.
- The webhook-review half of ROADMAP row 64 (see Open Decision 2).

## Assumptions and Preconditions

| Claim | Command | Observed at | Result | Source |
|---|---|---|---|---|
| The In-progress row of the shipping decision tree blocks without a cap | `rg -n 'In progress\*\* -- block, wait for completion' skills/shipping/SKILL.md` | 2026-09-06T15:26:56Z | line 193; no cap on the row | `skills/shipping/SKILL.md:193` |
| The only existing cap is 2 re-fetches at 60 s, on the request-review path, exiting to waive/stop | `rg -n 'Cap 2 re-fetch attempts' skills/shipping/SKILL.md` | 2026-09-06T15:26:56Z | line 199 | `skills/shipping/SKILL.md:199`; `docs/solutions/workflow-issues/coderabbit-review-lifecycle-shipping-gate.md:30` |
| `gh pr checks --json` exposes `state` and `bucket`, not check-run `status`/`conclusion` | `gh pr checks --help` | 2026-09-06T15:50Z | JSON fields: bucket, completedAt, description, event, link, name, startedAt, state, workflow | CLI help |
| No skill or solution doc names a local review CLI | `rg -n -i 'coderabbit review\|coderabbit cli' skills/ references/ docs/solutions/` | 2026-09-06T15:26:56Z | only the doc title matched | grep result |
| Plan-schema unit templates have no `Prerequisites` or `Probes` field | `rg -n 'Prerequisites\|Probes:' skills/planning/schemas/plan-schema.md skills/implementing/SKILL.md` | 2026-09-06T15:26:56Z | zero matches | grep result |
| The per-unit loop goes Brief (1) directly to Dispatch (2), and Brief publishes through the packaged publisher | `rg -n '^1\. \*\*Brief\*\*\|^2\. \*\*Dispatch implementer\*\*' skills/implementing/SKILL.md` | 2026-09-06T15:26:56Z | lines 116–117; brief published to `<artifact_root>/briefs/U<N>-brief.md` | `skills/implementing/SKILL.md:116-117` |
| Unknown plan fields are accepted under R6 | `rg -n 'never unknown fields' skills/planning/schemas/plan-schema.md` | 2026-09-06T15:26:56Z | line 35 | `skills/planning/schemas/plan-schema.md:35` |
| No test script exercises shipping or implementing gate behavior | `rg -n -l 'shipping/SKILL.md\|implementing/SKILL.md' scripts/*.sh` | 2026-09-06T15:26:56Z | digest and clause-text checks only | grep result; critic recheck agrees |
| `external-review-artifact-free` is the only auto-mode reason on this gate | `rg -n 'external-review-artifact-free' skills/shipping/SKILL.md` | 2026-09-06T15:26:56Z | line 203 | `skills/shipping/SKILL.md:203` |
| `blocked_reason` is a free string set atomically with a blocked status | `rg -n 'blocked_reason' skills/release-loop/references/progress-schema.md` | 2026-09-06T15:26:56Z | lines 100, 208 | `progress-schema.md:100,208` |
| Standalone shipping has no run scope; release-loop shipping requires an exact `progress_path` | `sed -n '18p' skills/shipping/SKILL.md` | 2026-09-06T15:50Z | release-loop supplies `progress_path`; standalone keeps the git-dir sink | `skills/shipping/SKILL.md:18,205` |
| Shipping's existing caps: CI 3 attempts, comment rounds 4 | `rg -n -i 'cap' skills/shipping/SKILL.md` | 2026-09-06T15:50Z | lines 119, 136 | `skills/shipping/SKILL.md:119,136` |
| The pre-wrapper adoption artifact `review-legacy-source-adoption/v1` is the only existing adoption shape | `sed -n '226,232p' skills/release-loop/references/progress-schema.md` | 2026-09-06T15:50Z | binds source event, path, digest, head, outcome, inventory | `progress-schema.md:228` |
| CodeRabbit CLI is installed and supports `review --committed --base <branch> --agent`; no output-format flag exists | `coderabbit --version; coderabbit review --help` | 2026-09-06T15:26:56Z | 0.7.6; flags present; `review findings` has no format flag | CLI help |
| The `--agent` output shape (completion marker, findings delimiter) is **not yet observed** | none run | — | unknown | planning-time probe (Open Decision 3) |
| ROADMAP row 56 and row 64 are open and fire on a planning-contract change and on a merge-gate change respectively | `sed -n '56p;64p' ROADMAP.md` | 2026-09-06T15:50Z | both open; 64 re-armed "for the next shipping or release-loop merge-gate change" | `ROADMAP.md:56,64` |
| implementing has a packaged publisher; shipping has no scripts directory | `ls skills/implementing/scripts/ skills/shipping/scripts/` | 2026-09-06T15:26:56Z | implementing: `phase-artifact-integrity.py`, `phase_artifact_core.py`; shipping: none | ls output |
| The publisher journal stores only `{schema, owned: {target: sha256}, pending}` and no sequence or timestamp | `sed -n '124,127p;312,318p' skills/implementing/scripts/phase_artifact_core.py` | 2026-09-06T16:14Z | `empty_journal()` and `write_journal(...)` carry no ordering | `phase_artifact_core.py:126,318` |
| Reviewing accepts three inputs today: a diff, one `review-legacy-source-adoption/v1` artifact, or someone else's feedback via `receiving.md` | `sed -n '18p;57p;141p' skills/reviewing/SKILL.md` | 2026-09-06T16:14Z | all three present; no CLI-adoption mode | `skills/reviewing/SKILL.md:18,57,141` |
| Review-result reuse requires `reviewed_head == HEAD` | `rg -n 'reviewed_head' skills/implementing/SKILL.md skills/release-loop/SKILL.md` | 2026-09-06T15:26:56Z | implementing:110, release-loop:144 | both files |
| `progress.md.corrupt-<timestamp>` is the schema-recognized name for a set-aside ledger | `rg -n 'progress.md.corrupt' skills/release-loop/references/progress-schema.md` | 2026-09-06T15:50Z | line 209 | `progress-schema.md:209` |
| Cogvault evidence: webhook stuck 7 h, CLI finished < 2 min with findings; probe named before U2 ran at U5 | `gh api` reads of the two Cogvault retros | earlier this session | match issue text | Cogvault retros 2026-08-25 line 68, 2026-09-02 lines 65–67 |

Preconditions: feature branch `feat/review-fallback-and-probe-gates` at base `e136d0e2dc7ab09fff2bd3a0e9ebf245a5c601c5`. `bash scripts/validate.sh` on the current tree: ALL CHECKS PASSED, exit 0, observed 2026-09-06T15:47:27Z outside the sandbox (inside the sandbox `mktemp` under `/var/folders` is denied, which is a host restriction, not a repo failure).

## Architecture

Both gates follow one shape:

1. **Declare** the requirement in an approved artifact (the shipping gate is declared by the skill; a planned probe is declared by the plan).
2. **Bound** the wait or the attempt by counting ledger lines, never by a caller-supplied number and never by wall-clock alone.
3. **Execute** a local, non-outward action when the bound expires (local CLI review; probe command). The script that records the outcome is the one that executes the command **(R)**.
4. **Record** one evidence record through the temporary-then-publish path under `artifact_root`, binding revision, host, command, exit status, output digest, and outcome.
5. **Decide** with a pure, testable function whose input is the evidence and whose output is one closed decision value.
6. **Invalidate** when the subject changes (PR head moves; probe evidence postdates the brief that needed it).
7. **Audit** post hoc from journal-owned artifacts so a skipped gate is detectable later **(R)**.

### Evidence record

One markdown file per attempt, published from `<artifact_root>/.tmp/` to `<artifact_root>/evidence/<owner>/<id>.md`, with YAML frontmatter:

```yaml
schema: evidence-record/v1
kind: local-review | planned-probe
id: <adapter-name>-<ordinal> | P<N>
owner: ship | U<N>
subject_head: <full commit reviewed or probed>
pr_head: <full PR headRefOid, local-review only>
base_ref: <PR base branch, local-review only>
base_sha: <full base commit, local-review only>
diff_nonempty: true | false          # local-review only
host: <hostname>:<os>:<arch>
command: <exact command line> | procedure
expected: <expected observation>
observed: <concise sanitized observation>
exit_status: <int> | null            # null only for procedure probes
outcome: match | contradiction | failed | unavailable | incomplete
fallback_used: true | false          # planned-probe only
late_for: [U<N>, ...]                # planned-probe only; units already briefed when this record was executed
raw_output: <sibling path> | null    # null only for procedure probes
artifact_digest: <sha256 of raw_output> | null
observer: <who executed a procedure probe> | null
recorded_at: <UTC timestamp>
```

Outcome definitions:

- `match` — ran, decidable, satisfies `expected`.
- `contradiction` — ran, decidable, disagrees with `expected`.
- `failed` — ran, exit non-zero or output undecidable **(R)**.
- `unavailable` — could not run on this host.
- `incomplete` — local-review only: ran but produced no decidable review result.

A record with `command:` set is written only by the recording script after it executed the command; the script derives `exit_status`, `observed`, `raw_output`, and `artifact_digest` itself. `null` digests are legal only for `procedure` probes, which must name an `observer` **(R)**. The record never contains credentials or unbounded output.

### Ledger interaction

Every execute or decide step writes one Log line in the selected `progress_path` at the moment of the event. Ordering uses line position. New `blocked_reason` values: `external-review-stuck-no-local-reviewer`, `local-review-incomplete`, `local-review-round-cap`, `probe-failed`, `probe-contradiction`, `probe-unavailable`.

## External review fallback (issue #35)

### State classification

The gate classifies from evidence class 1 as actually fetched: `gh pr checks "$PR" --json name,state,bucket`, matched by the existing review-bot name patterns. `bucket` decides the class; `state` is recorded for the Log line. Commit-status contexts, which have no check-run `conclusion`, classify the same way because `gh` assigns them a bucket **(R)**.

| Reviews | Threads | Review-bot `bucket` | Class | Behavior |
|---|---|---|---|---|
| > 0 | any | any | completed | satisfied; continue (unchanged) |
| 0 | > 0 | any | completed | satisfied; continue (unchanged) |
| 0 | 0 | `pass` | artifact-free success | gate fires (unchanged) |
| 0 | 0 | `skipping` | skipped | gate fires (unchanged) |
| 0 | 0 | `fail`, `cancel` | failed | gate fires (unchanged; covers error, rate-limited, unavailable, timed_out) |
| 0 | 0 | `pending`, attempts < 2 | in-progress | wait 60 s, re-fetch, log the attempt |
| 0 | 0 | `pending`, attempts = 2 | **stuck** | fallback path |
| 0 | 0 | no review-bot context, fetch exit 0 | not-applicable | continue (unchanged) |
| any | any | `gh pr checks` exit ≠ 0 | **fetch-failed** | gate fires as failed; never not-applicable **(R2)** |

**Bound.** When `decide` returns `wait` it appends `<ts> ship: external-review — reviewer=<name>; reviews=0; threads=0; status=<state>; bucket=pending; attempts=<n>; pr_head=<sha>; decision=wait` to `progress_path` itself, and refuses to return `wait` when it already wrote one for the same `pr_head` within the last 60 s **(R2)**. `attempts` is derived by counting those lines for the current `pr_head`; a caller-supplied value that disagrees is rejected **(R)**. Resume therefore continues the count instead of resetting it; a rebase changes `pr_head` and legitimately restarts the two-attempt window on the new head. The bound is the same 2 re-fetches at 60 s the request-review path uses.

**Precedence with the request-review path.** When the user chose "Required — request review" and the check is still `pending` after that path's 2 re-fetches, the state routes into the stuck class instead of the waive/stop menu **(R)**. The waive/stop menu is presented only after the fallback path itself ends in `blocked`.

### Fallback transition (release-loop shipping only)

The fallback executes only when shipping holds an exact `progress_path`, because steps 3–5 write into `artifact_root` and dispatch a reviewing event. Standalone shipping has no ledger to count attempts in, so it is bounded by construction: the first `pending` evaluation resolves to `blocked` with reason `external-review-stuck-standalone`, prints the adapter preflight and command for the user, and offers the existing waive/stop menu; the user may rerun shipping after running the adapter by hand **(R2)**.

1. **Bind the revision.** Fetch `pr_head = gh pr view --json headRefOid`, `base_ref`, and `base_sha`. Require `git rev-parse HEAD == pr_head`; otherwise `blocked` with reason `local-review-head-mismatch` and an instruction that distinguishes ahead (push), behind (fetch and checkout), and diverged (stop and ask) **(R2)**. Record `diff_nonempty` from `git diff --stat <base_sha>..<pr_head>` **(R)**.
2. **Preflight** the adapter per `references/local-review-adapters.md`: binary present, authenticated, review subcommand available, adapter version within the pinned range. Failure → outcome `unavailable`, decision `blocked`, reason `external-review-stuck-no-local-reviewer`.
3. **Execute** through `external-review-state.py adopt`, which runs the adapter command (CodeRabbit: `coderabbit review --committed --base <base_ref> --agent`) in the feature checkout, captures stdout, stderr, exit status to `<artifact_root>/.tmp/`, and writes the evidence record.
4. **Classify.** `match` requires all of: exit 0, the adapter's pinned completion marker present, and either a non-empty findings block or (`diff_nonempty` and an explicit zero-findings marker). Anything else is `incomplete` → decision `blocked`, reason `local-review-incomplete` **(R)**.
5. **Adopt.** `adopt` derives the inventory mechanically from the findings block using the adapter's pinned delimiter and the adapter reference's category-to-severity mapping, and writes one immutable `external-review-adoption/v1` artifact binding adapter, version, command, `pr_head`, `base_sha`, raw output path and SHA-256, exit status, and one entry per finding with fingerprint (path, line, adapter rule id) and severity. Shipping then dispatches a `reviewing` standalone event (`standalone:external-cli:<ordinal>`, reviewed head `pr_head`) whose input is that artifact, through reviewing's new `external-cli` input mode. Each finding passes the `receiving.md` skepticism gate (verify against codebase reality) before any disposition. The event's `review-body/v1` manifest must contain every adoption fingerprint at a severity greater than or equal to the adoption severity; a lane may add findings, never remove or downgrade one. `decide` takes only the `event_id`, resolves the event's result path and SHA-256 from the ledger event record, verifies the publisher journal owns that path at that digest, and applies the guard to those bytes; a caller-supplied manifest path is refused **(R3)**. Fingerprints, dispositions, and `fixed` through the verifying re-review follow the existing protocol unchanged **(R)**.
6. **Decide** `local-fallback`. Log line: `<ts> ship: external-review — reviewer=<name>; reviews=0; threads=0; status=<state>; bucket=pending; attempts=2; pr_head=<sha>; decision=local-fallback; adapter=<adapter>@<version>; evidence=<path>; adoption=<path>; event=<id>`.
7. **Dispositions before merge.** The standalone event's inventory feeds Step 6's per-finding fix dispatch as if each finding were a thread. The merge gate applies the existing rule unchanged: no open P0; P1 fixed or deferred with rationale; P2–P3 may be deferred with rationale. Every fingerprint in the event must carry a terminal disposition **(R)**.

Running the local adapter under `--auto` needs no human consent because the change is already on a public PR; the adapter adds no new outward exposure. A `local-fallback` decision satisfies the external review gate only; `--auto` still requires CI green and the merge rule above.

### Invalidation and round cap

At every merge-gate evaluation and every shipping rebase, compare the record's `pr_head` with the freshly fetched `headRefOid`. Inequality logs `... decision=stale; reviewed_pr_head=<old>; pr_head=<new>`, clears the gate, and re-enters classification on the new head. `rounds` is derived by counting `decision=local-fallback` lines for the PR number (not the head) in the ledger; a caller-supplied value that disagrees is rejected **(R2)**. A fourth `local-fallback` on one PR blocks with `local-review-round-cap` and escalates to the user **(R)**.

### What never counts as a review

Timeout, bound exhaustion, adapter unavailability, adapter failure, head mismatch, an empty findings block without the zero-findings marker, and a missing completion marker are never `satisfied`, never `waived`, and never `local-fallback`. Only the user's explicit menu choice produces `waived`, unchanged from today.

### Decision function

`external-review-state.py decide --progress-path <p> --input <json>` reads `{fetch_exit_status, reviews, threads, bot_state, bot_bucket, pr_number, pr_head, local: {available, exit_status, completion_marker, findings_count, zero_findings_marker, diff_nonempty, pr_head, adoption_path, event_id} | null, mode: release-loop | standalone}` and derives `attempts`, `rounds`, and the event's journal-owned result from the ledger. It prints `{class, decision, reason, next}` and, for `wait`, appends the ledger line. Test cases: every table row; fetch-failed; successful fallback; unavailable CLI; incomplete review; changed revision; wrong-base empty diff; attempts or rounds supplied and disagreeing (rejected); resume continues the count; repeated `decide` inside 60 s does not add an attempt; event result that downgrades or drops an adoption fingerprint (rejected); caller-supplied manifest path (refused); event result whose digest the journal does not own (rejected); standalone stuck on first evaluation; round cap.

## Planned-probe gates (issue #36)

### Vocabulary

A **planned probe** is an implementation-time observation the plan requires before dependent code. It is distinct from the **forced-failure probe** of the Mutation/failure-state matrix, which injects a failure into a fixture. `CONCEPTS.md` records both terms **(R)**.

### Plan contract

Two optional fields on both unit templates, placed immediately after `Acceptance:`, accepted under R6 without a schema bump **(R)**:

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

Rules:

- Every probe has exactly one owning unit. The owning unit implicitly lists it as a prerequisite.
- `probe-gate.py validate --plan <path>` rejects: a `Prerequisites:` entry no unit owns, a probe owned twice, a `Probes:` block that does not parse, a `command` probe with `steps`, a `procedure` probe without `steps`. `validate.sh` runs it on every repo plan containing `Probes:` or `Prerequisites:`. At the gate an unparseable block is status `invalid`, never `missing` **(R)**.
- Planning step 11 gains one sentence: every implementation-time unknown that requires a host or environment observation before dependent code becomes a `Probes:` entry on the earliest unit that needs it.
- Plan review gains one mandate, mirroring the trigger-audit re-derive rule: scan Open unknowns and `unavailable` Assumption Recheck rows and reject any host-observation item that has no `Probes:` entry **(R)**.

### Implementing gate

Step **1a. Prerequisite gate**, between Brief and Dispatch. Step 2 Dispatch gains one sentence: write `<ts> implement: U<N> dispatched prerequisites=[...] gate=pass` before sending the prompt **(R)**.

1. Run `probe-gate.py check --repo . --progress-path <p> --plan <approved-plan> --unit U<N>`.
2. `pass` → dispatch.
3. `missing` → run `probe-gate.py record --probe P<N> ...`, which executes the command itself, publishes the record through the packaged publisher, and writes `<ts> implement: probe P<N> outcome=<o> evidence=<path> head=<sha> host=<host>`; then re-run `check`.
4. `failed` → unit BLOCKED, `blocked_reason: probe-failed`. Fix the environment and rerun; never edit the record.
5. `contradiction` → unit BLOCKED, `blocked_reason: probe-contradiction`. Route through the deviation addendum under `docs/deviations/` before any dependent code change. Never edit the approved plan.
6. `unavailable` → with a declared fallback, `record` writes `fallback_used: true` and `check` returns `pass`; without one, `phase_status: blocked`, `blocked_reason: probe-unavailable`.
7. `late` → see below. The unit's acceptance requires a deviation addendum stating the probe ran late; the record cannot be reinterpreted as timely.
8. `invalid` → stop; the plan fields do not parse. This is a plan defect handled through the plan-change process.

Workers never run probes. The orchestrator runs them so the ledger line and the publish happen in the orchestrator's own sequence.

### Late detection

The publisher journal stores ownership (target → digest) and no sequence, so timeliness is decided by existence at execution time, not by comparing positions across files **(R2)**. A unit counts as **dispatched** when any of these holds: a brief target matching `briefs/U<N>-brief*.md` is owned, a `reports/U<N>-report*.md` target is owned, or the ledger `units:` status is anything but pending. `record` and `audit` share this one definition **(R3)**. When `record` executes a probe it reads the journal and ledger first. For every unit whose `Prerequisites:` (or ownership) names the probe and which is already dispatched, `record` stamps that unit into `late_for:` before publishing the record. Because the record is immutable and written by the executing script, the stamp cannot be relabelled. `check --unit U<N>` returns `late` when the record's `late_for` names U<N>. The orchestrator's dispatch line is a secondary signal only: a dispatch line for U<N> that precedes the probe's ledger line also yields `late`; a missing dispatch line is never evidence of timeliness. A re-dispatch after NEEDS_CONTEXT publishes a new brief target under the same glob and does not reset the stamp **(R2)**.

`probe-gate.py audit --all` runs at final branch review and at Retro entry, using the dispatched definition above. `audit` reports `late` for every unit named in a prerequisite record's `late_for`, `missing` for every dispatched unit whose prerequisite has no record, and `unbriefed` for every dispatched unit with no owned brief **(R2)**. `audit` also applies one git anchor that no artifact ordering can forge: for each dependent unit, every commit attributed to it in its report or its ledger `units:` entry must not be an ancestor of the prerequisite record's `subject_head`; an ancestor means the code landed before the probe ran and yields `late` **(R3)**. Any `late`, `missing`, or `unbriefed` blocks `clean` until a deviation addendum records it **(R)**.

### Gate function

`probe-gate.py check` parses the plan body for `Probes:`/`Prerequisites:`, reads `<artifact_root>/evidence/U<owner>/probe-P<N>.md`, and scans the ledger and publisher journal. It prints `{unit, prerequisites: [{id, status, evidence, recorded_at, late_for}], status}` with status in `pass | missing | failed | contradiction | unavailable | late | unbriefed | invalid`. Test cases: missing, failed, contradiction, unavailable with and without fallback, pass, late (brief owned before record), dispatch without gate then late evidence (`late_for` stamped; audit catches it), re-dispatched unit keeps `late`, dispatched unit with no brief (`unbriefed`), brief published after the probe on an already-reported unit (`late` via the shared dispatched definition), unit commit that is an ancestor of the probe's `subject_head` (`late` via the git anchor), record without output (rejected), unparseable block (invalid).

## Testing

- `scripts/test-external-review-fallback.sh`: fixture JSON and fixture ledgers into `external-review-state.py decide` for every classification row plus the named cases above; asserts exact `class`, `decision`, `reason`. Also feeds a fixture adapter output to `adopt` and asserts the derived inventory and the adoption artifact digest binding.
- `scripts/test-probe-gate.sh`: disposable fixture repo with a plan carrying `Probes:`/`Prerequisites:`, a ledger, a publisher journal, and evidence files; runs `validate`, `check`, `audit`, and `record` for every named case.
- Both scripts are added to `scripts/validate.sh`. Existing conformance and portability tests must keep passing; the plan-consumer portability test gains one fixture plan with the new fields and asserts the unchanged result for a plan without them.
- Skill-text changes are covered by the existing digest tests only for drift detection; behavior is covered by the two new scripts.

## Risks

| Risk | Mitigation |
|---|---|
| The local adapter sends code to CodeRabbit's service; a private repo owner may object under `--auto` | Documented in the adapter reference; the PR is already remote. Open Decision 1 lets the user require interactive consent instead. |
| CodeRabbit `--agent` output shape is unobserved; delimiter or completion marker may not exist | Planning-time probe pins the shape before U-work (Open Decision 3). Parse failure is `incomplete`, never a pass. The adapter reference pins the observed version range. |
| A probe command has side effects on the host | Probe commands are declared in the approved plan and run by the orchestrator; plan review attacks them like matrix probes. |
| Two Log lines share a timestamp | Ordering uses line position and the publisher journal, not timestamp comparison. |
| Parsing `Probes:` from markdown is brittle | Fixed block shape; `validate` rejects at plan time; the gate returns `invalid`, never `pass` or `missing`. |
| Each local-review round re-sends the diff to the service | Round cap 3. |
| Scope creep into a probe framework | No runner, scheduler, or registry. One record per attempt; one script per gate. |

## Success Criteria

1. **Bounded stuck wait.** The stuck class is reached after exactly 2 ledger-counted re-fetches and no In-progress row is uncapped. Measured by: `test-external-review-fallback.sh` cases `stuck-after-cap`, `resume-continues-count`, and `attempts-oversupplied-rejected` pass; `rg -c 'block, wait for completion' skills/shipping/SKILL.md` prints 0.
2. **Five fallback outcomes are distinct.** Successful fallback, unavailable CLI, incomplete review, changed revision, and standalone stuck produce five different decision/reason pairs. Measured by: the five named cases pass.
3. **Fallback never equals waiver or satisfied.** No input from a stuck class yields `waived` or `satisfied`; an empty findings block without the zero-findings marker yields `incomplete`. Measured by: negative cases including `wrong-base-empty-diff` pass.
4. **Revision binding.** A local record whose `pr_head` differs from the fetched head yields `stale`; a run with `HEAD != pr_head` yields `local-review-head-mismatch`. Measured by: both cases pass.
5. **Probe fields land without a schema bump.** A plan with the fields validates under `plan/v1`; a plan without them is unchanged. Measured by: `test-plan-consumer-portability.sh` and `test-plan-frontmatter.sh` pass on both fixtures; `probe-gate.py validate` rejects the dangling-prerequisite fixture.
6. **Prerequisite gate blocks dependent dispatch.** The gate returns `missing`, `failed`, `contradiction`, `unavailable`, `pass`, `late`, and `invalid` as specified. Measured by: `test-probe-gate.sh` passes.
7. **Late evidence is rejected post hoc.** A record executed while the dependent unit's brief was already owned carries `late_for` and yields `late` from `check` and from `audit`, including when no dispatch line exists. Measured by: cases `late`, `dispatch-without-gate`, `redispatch-keeps-late`, `unbriefed`, `brief-after-probe`, and `code-ancestor-of-probe` pass.
7a. **Findings survive adoption.** An event result that drops or downgrades an adoption fingerprint is rejected, and the result is resolved from the ledger event record, never from a caller path. Measured by: cases `manifest-shrink-rejected`, `manifest-path-unbound-rejected`, and `manifest-digest-unowned-rejected` pass.
7b. **Fetch failure never passes.** `gh pr checks` exit ≠ 0 yields `fetch-failed`, never not-applicable. Measured by: case `fetch-failed` passes.
8. **Self-attestation is impossible.** `record` without executing a command, or without `--observer` for a procedure, is rejected. Measured by: case `record-without-output` passes.
9. **Commit gate stays green.** Measured by: `bash scripts/validate.sh` exits 0 on the final branch head.
10. **Loop's own gate line uses the new format.** Whatever decision this loop's shipping gate reaches, its `ship: external-review` Log line carries `bucket=`, `attempts=`, `pr_head=`, and `decision=`. Measured by: `rg 'ship: external-review — .*bucket=.*attempts=.*pr_head=.*decision=' <progress_path>` matches at least once.

## Open Decisions

1. **`--auto` consent for the local adapter.** Default: run automatically. Alternative: require an interactive gate before the first local run in a repo. Owner: user at the Design gate.
2. **ROADMAP rows 56 and 64 disposition.** Row 56: `plan-schema.md:243` already requires an executable probe and the exact partial state for forced-failure outcomes; the "invalid shell syntax in Markdown tables" half is not covered. Row 64: this spec gives shipping a per-fingerprint terminal-disposition gate for the local-fallback event only; the webhook review-body half stays open. Plan's trigger audit decides fold-as-unit or Deferred for each. Owner: planning phase.
3. **CodeRabbit `--agent` output shape.** Unobserved. The plan declares it as a planned probe owned by the adapter-reference unit: run `coderabbit review --committed --base main --agent` on a fixture diff, record the completion marker, findings delimiter, and category vocabulary, and pin them plus the category-to-severity mapping. A second probe confirms whether `gh` 2.100 emits bucket `cancel` or folds cancelled runs into `fail` before the classification tests are pinned. This loop dogfoods the mechanism it builds. Owner: planning phase.
4. **Adapter list.** Ship only CodeRabbit CLI now; the table allows more rows later. Owner: resolved by this spec.
5. **Regression harness shape.** Executable decision scripts plus shell tests, because the required scenarios differ in behavior, not in text. Owner: resolved by this spec; reversible at Plan.
6. **Step numbering.** The gate is inserted as step 1a to keep existing numeric references in implementing intact. Owner: resolved by this spec.
