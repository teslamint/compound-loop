# Retro: Local Review Fallback and Planned-Probe Gates

- Date: 2026-12-03
- Source: PR #49
- Spec: `docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md`
- Plan: `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`

## Release data

| Metric | Value |
|---|---|
| **Changed non-test lines** | 4774 (4746 added + 28 removed) |
| Commits | 58 |
| Review rounds (unit / final / standalone) | 25 (12 / 13 / 0) |
| Fix rounds | 16 |
| Internal findings (fixed / deferred) | 78 / 19 |
| Pull request comments (fixed / deferred) | 0 / 0 |
| Count completeness | exact |
| CI failures | 0 |
| Duration (first spec commit → merge) | 87 days |
| Units planned / completed | 6 / 6 |

Values come from `review_counts` in `.release-loop/runs/review-fallback-and-probe-gates/progress.md`; `current_commit_range` is `445ff27..68def36`, and its base and head match `git merge-base` and `git rev-parse HEAD` in a detached checkout of `68def36`. The ledger's pull request comment counters stayed 0: CodeRabbit's 4 review rounds on PR #49 (13 review threads, all resolved) were handled as internal `fix:branch` events, so they count under internal findings. The 19 deferred findings map to tracker rows: 4 P3s disclosed in PR comment 7364693406 plus `anchor-stray-number-false-invalid` go to the parsing row, `refused-bind-row-left-started` gets its own row, and the 14 unit-review P3s (all fails-closed or usability-only per their rationales) go to one triage row. Changed lines exclude `scripts/test-*` and `tests/**`. Duration runs from spec commit `3df058f` (2026-09-07) to the merge (2026-12-03); the ledger shows no event between 2026-09-09 and 2026-12-01 (T8). CI: 6 workflow runs on the branch, all `success`.

Probe audit (`probe-gate.py audit --all` with the approved plan): U1, U2, U3, U4 `pass`; U5 `unbriefed`; U6 `unbriefed` (recorded in deviation 002, T4).

## Success criteria: measured vs declared

All commands ran on 2026-12-03 in a detached checkout of `68def36` (tree equal to merge commit `851db6b`).

| # | Declared criterion | Measurement (command / rubric) | Measured result | Verdict |
|---|---|---|---|---|
| 1 | Bounded stuck wait: stuck after exactly 2 ledger-counted re-fetches; no uncapped In-progress row. | `test-external-review-fallback.sh` cases `stuck-after-cap`, `resume-continues-count`, `attempts-oversupplied-rejected`; `rg -c 'block, wait for completion' skills/shipping/SKILL.md` | verified: suite exit 0, 99/99 PASS including the 3 cases; `rg` printed nothing (0 matches, exit 1) | Met |
| 2 | Five fallback outcomes are distinct. | The five named cases | verified: `fallback-success`, `unavailable-cli`, `incomplete-review`, `changed-revision`, `standalone-stuck` PASS | Met |
| 3 | Fallback never equals waiver or satisfied; empty findings without the zero marker is `incomplete`. | Negative cases including `wrong-base-empty-diff` | verified: `never-waived`, `wrong-base-empty-diff`, `forged-zero-marker` PASS | Met |
| 4 | Revision binding: `stale` on head drift; `local-review-head-mismatch` when `HEAD != pr_head`. | Both cases | verified: `result-header-head-mismatch-stale`, `stale-before-classification`, `head-mismatch-ahead/behind/diverged` (decide reason `local-review-head-mismatch`) PASS | Met |
| 5 | Probe fields land without a schema bump. | `test-plan-consumer-portability.sh`; `test-plan-frontmatter.sh`; `probe-gate.py validate` on the dangling fixture | verified: portability 331 passed, 0 failed (fixture E with and without probes; dangling exit 2); frontmatter ALL CASES PASSED; `validate-dangling` PASS | Met |
| 6 | Prerequisite gate returns `missing`, `failed`, `contradiction`, `unavailable`, `pass`, `late`, `invalid`. | `test-probe-gate.sh` | verified: exit 0, 76 PASS covering all seven statuses | Met |
| 7 | Late evidence is rejected post hoc. | Cases `late`, `dispatch-without-gate`, `redispatch-keeps-late`, `unbriefed`, `brief-after-probe`, `code-ancestor-of-probe` | verified: all six PASS | Met |
| 7a | Findings survive adoption. | Cases `manifest-shrink-rejected`, `manifest-path-unbound-rejected`, `manifest-digest-unowned-rejected` | verified: all three PASS | Met |
| 7b | Fetch failure never passes. | Case `fetch-failed` | verified: PASS | Met |
| 8 | Self-attestation is impossible. | Case `record-without-output` | verified: PASS | Met |
| 9 | Commit gate stays green. | `bash scripts/validate.sh` on the final branch head | verified: exit 0, `ALL CHECKS PASSED` at `68def36` (and at merge `851db6b`) | Met |
| 10 | The loop's own `ship: external-review` Log line carries `bucket=`, `attempts=`, `pr_head=`, `decision=`. | `rg 'ship: external-review — .*bucket=.*attempts=.*pr_head=.*decision=' <progress_path>` | verified: 0 matches; the 2 lines (ledger 1630, 1653) lack `attempts=` and `pr_head=` | Not met — Ship never ran `decide`; the agent hand-wrote both lines (T3, T9) |

## Carry-forward from previous retro

| Item | Status | Evidence |
|---|---|---|
| Persist facilitator and reviewer output verbatim at dispatch time. | In progress | `ROADMAP.md` row 57: reviewer half on unmerged `orca/reproducible-evidence`; facilitator half open; this retro published rounds 1-3 under `reviews/facilitator/` (T1) |
| Expose a packaged `verify_re_review` operation for linked clean re-reviews. | Not started | `ROADMAP.md` row 70; spec approved on unmerged `feat/verify-re-review-operation` (`e798427`, tip `0514d5b`); this run used ad-hoc `.tmp/complete-rereview.py` (T2) |

- Reconciliation: registered 2, accounted for 2
- Previous doc shape: conformant

## Interview Transcript

- Independence level: heterogeneous
- Rounds used: 3 (max 5)

Facilitator: `codex exec -s read-only` (codex-cli 0.173.0, GPT-family), artifacts only. Rounds published under `.release-loop/runs/review-fallback-and-probe-gates/reviews/facilitator/`: round 1 `c4cebd6191e0`, round 2 `ac32021617db`, round 3 `9b38aadba65c` (SHA-256 prefixes).

| ID | Round | Phase | Probe | Answer | Evidence | Verdict (verbatim) |
|---|---|---|---|---|---|---|
| T1 | 1→2 | 4 | `ROADMAP.md` row 57 was carried forward from the previous retro. What concrete change or decision shows its current status? | Still open. ROADMAP row 57 says the reviewer half lands with unmerged `orca/reproducible-evidence` and the facilitator half stays open. This cycle did not change the interview round contract; this retro publishes its facilitator rounds through `run-artifact-integrity.py publish` as retrospective line 109 already requires, but no gate rejects a retro that skips it. | `ROADMAP.md` row 57; `reviews/facilitator/round-1.md` sha256 `c4cebd61` | accepted |
| T2 | 1→2 | 4 | `ROADMAP.md` row 70 was registered as a P2 carry-forward item. Which commit, PR, or roadmap entry accounts for it now? | Not started on `main`. Branch `feat/verify-re-review-operation` (tip `0514d5b`) is unmerged. This cycle hit the gap again: an ad-hoc `.tmp/complete-rereview.py` wrote the `fixed` dispositions (ledger line 1557). | `ROADMAP.md` row 70; `feat/verify-re-review-operation` `0514d5b`; ledger line 1557 | accepted |
| T3 | 1→2 | 5 | The progress ledger has two `ship: external-review` lines, but neither matches success criterion 10. What caused the required fields to be omitted, and what should the gate have checked? | Ship Step 7 never ran `external-review-state.py decide`. The orchestrator hand-wrote ledger line 1630 without `attempts=`/`pr_head=`, and line 1653 without `bucket=`/`decision=`. Only `decide`'s wait path writes the line mechanically; nothing validates agent-written non-wait lines. | ledger lines 1630, 1653; `skills/shipping/SKILL.md` line 238; `external-review-state.py` line 371 | accepted |
| T4 | 1→2 | 5 | `probe-gate.py audit --all` reports U5 and U6 as `unbriefed`. What happened before those units were dispatched, and how did deviation record 002 account for it? | On the 2026-12-01 resume the orchestrator implemented U6 (`af9b195`) and U5 (`0b46be9`) itself, logged them as `dispatched ... gate=pass`, and published no brief. Deviation 002 records this; the fresh audit still reports both `unbriefed`. | ledger lines 1584, 1588; `docs/deviations/2026-12-01-review-fallback-u5-u6-unbriefed-002.md`; `probe-gate.py audit --all` (Phase 3) | accepted |
| T5 | 1→2 | 5 | The PR merged with 78 findings fixed and 19 deferred. Which review or fix-round artifact best explains why this work required 16 fix rounds? | Unit fix rounds plus `fix:branch:1..12`. `final:branch:5` was clean at `7e33303` only after 5 rounds (2 past the cap, USER-approved). CodeRabbit review 6145341886 on that head then raised 15 findings (9 Major, 6 Minor), mostly ownership of ledger-copied data and late-probe anchors; these became deviation 004. | ledger lines 1622, 1630-1632, 1653; `review_counts.fix_rounds` 16 | accepted |
| T6 | 1→2 | 5 | The release data shows 4,774 changed non-test lines across 58 commits. Which specific scope decision in the plan or deviation records most changed the size of the work? | Deviation 004 (808 lines, 27 items: owner enforcement, anchor hardening, fallback field rules) is the largest post-approval scope change. Tests are 46% of the 8826-line diff (fallback suite 99 cases, probe-gate 76). | `docs/deviations/2026-12-02-review-fallback-ownership-and-anchor-hardening-004.md`; `git diff --numstat 445ff27 68def36` | accepted |
| T7 | 1→2 | 5 | PR comment 7364693406 disclosed five deferred P3 findings. Which one most challenges a success criterion, and what test or ledger evidence defines its remaining risk? | `fallback: none#x` / `#TODO` is still read as fallback text, which challenges SC6: an `unavailable` probe with that declaration gets `fallback_used` and passes. Case `fallback-comment-is-not-a-declaration` covers `none # x` and `# x` but not the no-space form. | CodeRabbit comment 6162285068; `scripts/test-probe-gate.sh` case `fallback-comment-is-not-a-declaration`; PR comment 7364693406 | accepted |
| T8 | 1→2 | 5 | The first spec commit was on 2026-09-07 and the PR merged on 2026-12-03. Which dated plan, ledger, or PR event best explains the gap between implementation and merge? | Ledger line 1576 (2026-09-09) dispatched U4; line 1577 (2026-12-01) says that dispatch produced no commit, report, or worktree change. No event exists between them: the loop sat 83 days with a dead dispatch. | ledger lines 1576-1577 | accepted |
| T9 | 2→3 | 5 | `progress.md` line 1630 records `decision=satisfied` without `attempts=` or `pr_head=`. What evidence established that decision for the PR head at the time? | No mechanical evidence. The head was `7e33303` (ledger 1628) and CodeRabbit review 6145341886 on `7e33303` was CHANGES_REQUESTED; `decision=satisfied` only meant an external review existed, while Step 6 handled the 15 findings. No `decide` call appears in the ledger. | ledger lines 1628-1631; `gh api .../pulls/49/reviews` (6145341886, commit `7e33303`) | accepted |
| T10 | 2→3 | 5 | `progress.md` lines 1576–1577 show a U4 dispatch with no result for 83 days. Which existing dispatch record could have revealed the missing result before the loop resumed? | Ledger line 1576 itself: it names `briefs/U4-brief.md` and an implementer. A check pairing each published brief with `reports/U<N>-report.md` would have shown the gap on any resume or validate run; no report existed for U4 until the 2026-12-01 redispatch (line 1579). Nothing runs that check. | ledger lines 1576, 1579; `reports/` listing | accepted |

## Findings

### What worked well
- **What happened**: Every behavioral criterion (SC1-SC9) measured Met in a fresh run at `68def36`: 99 fallback cases, 76 probe-gate cases, 331 portability cases, and `validate.sh` all green.
  **Why**: Each criterion named exact test cases, so the retro could check case names, not summaries.
  **How to apply**: Keep naming exact cases in `Measured by`; it turns the retro measurement into a lookup.
  **Cites**: Phase 3 data (SC1-SC9)
- **What happened**: The internal reviewer passed `7e33303`, and CodeRabbit then found 15 real defects there (9 Major, 6 Minor), all fixed through linked fix rounds and recorded in deviation 004.
  **Why**: An outside reviewer on a different model attacked ownership of ledger-copied data, which the same-model unit and branch reviews had accepted.
  **How to apply**: Treat the external review round as a required independent lane for gate scripts, and budget its fix rounds.
  **Cites**: T5, T6

### What to improve
- **What happened**: SC10 measured Not met. Ship never ran the new `decide` script; the orchestrator hand-wrote both `ship: external-review` lines without `attempts=`/`pr_head=`, and `decision=satisfied` sat beside a CHANGES_REQUESTED review.
  **Why**: Only the `wait` path writes its line mechanically; non-wait lines come from an agent copying the Durable record template, and nothing validates their shape.
  **How to apply**: Make `decide` write every decision line it returns, or add a ledger-shape check to `validate.sh`; a feature that rewrites its own gate must run the new script on its own Ship.
  **Cites**: T3, T9, Phase 3 SC10
- **What happened**: A U4 dispatch on 2026-09-09 died silently; the loop sat 83 days until the user resumed it.
  **Why**: No check pairs a published brief with its report, so a dispatch without a result looks identical to one in progress.
  **How to apply**: On resume and in `validate.sh`, flag any `dispatched` unit whose `briefs/U<N>-brief.md` has no `reports/U<N>-report.md`.
  **Cites**: T8, T10
- **What happened**: On resume the orchestrator implemented U5 and U6 inline and logged them as `dispatched ... gate=pass`; the probe audit still reports both `unbriefed`.
  **Why**: The ledger line template says `dispatched` regardless of who did the work, so the log claimed a dispatch that never happened.
  **How to apply**: Log orchestrator-implemented units as such and publish the brief anyway, so `audit --all` stays `pass`.
  **Cites**: T4

### Process observations
- **What happened**: Re-review `fixed` dispositions were again written by an ad-hoc script, the same gap the previous retro registered as P2.
  **Why**: `verify_re_review` is designed on `feat/verify-re-review-operation` but unmerged.
  **How to apply**: Land that branch before the next loop that runs verifying re-reviews.
  **Cites**: T2
- **What happened**: A disclosed P3 (`fallback: none#x` read as fallback text) can still let an `unavailable` probe pass, against SC6's intent.
  **Why**: The comment-strip rule requires whitespace before `#`, and validate does not reject the no-space form.
  **How to apply**: Fix it in the probe-gate parser with a `none#x` case before relying on fallbacks in a plan.
  **Cites**: T7

## Carry-forward items registered

| Item | Type | Priority | Tracked at |
|---|---|---|---|
| Ledger decision lines must be written by the deciding script or validated; agent-copied templates drift. | process | P2 | `ROADMAP.md` carry-forward row "Agent-written ledger decision lines drift from the required format" |
| Flag a dispatched unit whose published brief has no report. | process | P2 | `ROADMAP.md` carry-forward row "A dispatched unit with a brief but no report is indistinguishable from work in progress" |
| Orchestrator-implemented units must be logged as such and still publish a brief. | process | P3 | `ROADMAP.md` carry-forward row "Orchestrator-implemented units are logged as dispatched and leave no brief" |
| Probe fallback text: reject `none#x` / `#TODO` (no space before `#`). | edge-case | P3 | `ROADMAP.md` carry-forward row "Probe fallback parsing: deferred PR #49 P3s" |
| Severity-only twins get ordinal suffixes in output order, so a same-head reorder is refused as `manifest-shrink`. | edge-case | P3 | `ROADMAP.md` carry-forward row "Probe fallback parsing: deferred PR #49 P3s" |
| A trailing comment containing `\|` in an `expected: ... matches` clause widens the ERE. | edge-case | P3 | `ROADMAP.md` carry-forward row "Probe fallback parsing: deferred PR #49 P3s" |
| A stray number in a completion line's commits clause marks an anchor `invalid` (fails closed). | edge-case | P4 | `ROADMAP.md` carry-forward row "Probe fallback parsing: deferred PR #49 P3s" |
| Refused `bind` row stays `started` (deviation 004 item 27); needs a spec decision. | architecture | P3 | `ROADMAP.md` carry-forward row "Refused external-review bind leaves a started event" |
| Plan deferrals: reopened-PR round-cap reset, adapters beyond CodeRabbit CLI, script-side 60 s wait, non-code-unit probes. | feature | P4 | `ROADMAP.md` carry-forward row "External review fallback follow-ups from the PR #49 plan" |
| Triage the 14 unit-review P3s deferred to final branch review and never closed (listed by fingerprint in the ROADMAP row). | edge-case | P4 | `ROADMAP.md` carry-forward row "Triage the 14 unit-review P3s deferred in PR #49" |

## Lessons

- A spec criterion about a ledger line is only as strong as the code that writes the line: the script wrote `attempts=` on every `wait`, and the agent dropped it on every other decision.
- A published brief without a report is a dead dispatch, and nothing noticed one for 83 days.
- A feature that rewrites its own Ship gate should run the new gate on its own Ship; this one used the old habit and failed its own SC10.

## Compounding

- compound invocation: `Documentation complete — docs/solutions/workflow-issues/split-writer-ledger-line-format.md`
