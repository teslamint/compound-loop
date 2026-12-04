# Retro: Packaged Verifying Re-Review Operation

- Date: 2026-12-04
- Source: PR #53
- Spec: `docs/specs/2026-12-03-verify-re-review-operation-design.md`
- Plan: `docs/plans/2026-12-03-001-feat-verify-re-review-operation-plan.md`

## Release data

| Metric | Value |
|---|---|
| **Changed non-test lines** | 5149 (5115 added + 34 removed) |
| Commits | 34 |
| Review rounds (unit / final / standalone) | 18 (8 / 10 / 0) |
| Fix rounds | 10 |
| Internal findings (fixed / deferred) | 34 / 3 |
| Pull request comments (fixed / deferred) | 0 / 0 |
| Count completeness | exact |
| CI failures | 0 |
| Duration (first spec commit -> merge) | 1 day |
| Units planned / completed | 5 / 5 |

Values come from `review_counts` in `.release-loop/runs/verify-re-review-operation/progress.md`. `current_commit_range` is `f2bb8f2..02e8a36`: the branch merged `main` three times, so `git merge-base` gives `f2bb8f2`, and `02e8a36` descends from the recorded head `7589c39`. Changed lines and commits are counted over `16fad05..c56d78b` without merges, excluding paths that match `test-` or `tests/`. CodeRabbit's three reviews were handled as internal `fix:branch` events, so the pull request comment counters stay 0. The required check `reject-fixture-identity` passed on every head; the SonarCloud Quality Gate is not required and failed on every head and on `main`. The first spec commit is `f90e64e` (2026-12-03T01:12Z); the merge is `c56d78b` (2026-12-04T08:03Z).

## Goal coverage

The goal: operators no longer hand-edit `fixed` rows, because a packaged command verifies a re-review chain and writes them. The population is every re-review event (`re_review_of` not null) in every release-loop ledger on this machine: 5 archives, the live run, and the `owned-finals-ls-files-batch` worktree run that blocked on 2026-12-03. Each ledger was copied into a scratch repository at its recorded `artifact_root`, and `run-artifact-integrity.py verify-re-review` ran once per event at `c56d78b`. Raw output: `evidence/retro/vrr-population-c56d78b.txt` in the run folder.

| Population | Events | Handled (`verified` / `none-fixed` / `unchanged`) | Blocked |
|---|---|---|---|
| Ledgers written before this command existed | 27 | 19 (70%): 4 / 1 / 14 | 8 (30%) |
| This run | 13 | 13: 0 / 3 / 10 | 0 |
| The incident ledger (`owned-finals-ls-files-batch`) | 3 | 3 `unchanged`: the command reproduces the 4 hand-written `fixed` rows | 0 |

The 8 blocks are fail-closed refusals of malformed or conflicting ledgers, not misses: 2 rows without a `rationale`, 2 invalid fingerprints, 3 hand-written rows that differ from the verified row, and 1 row already `fixed` by another event. No event was refused because the command could not walk its chain. The spec has no coverage floor; this table is the first coverage measurement and is not a criterion.

## Success criteria: measured vs declared

All commands ran on 2026-12-04 on `main` at `c56d78b` in the base checkout unless the row says otherwise.

| # | Declared criterion | Measurement (command / rubric) | Measured result | Verdict |
|---|---|---|---|---|
| 1 | Both CLIs expose `verify-re-review`; the two module copies are identical. | `cmp` of the two `review_event_core.py` copies; each CLI's `verify-re-review --help` | verified: `cmp` exit 0; both `--help` exit 0 | Met |
| 2 | All 57 review cases pass. | `bash scripts/test-run-artifact-integrity.sh reviews`: exit 0, exactly 57 `ok:`, no `FAIL` | verified: exit 0, 104 `ok:`, 0 `FAIL`. Addenda 002, 005 and 007 added accepted cases; none updated the number | Partially met |
| 3 | Each integrity check is load-bearing. | Controls (a)-(n) on both copies in a scratch clone; named case; restore; `git diff --quiet skills/` | verified: 14/14 turned `FAIL`, every restore clean. (a), (e) and (n) fail with a neighbouring message; (l) fails only when the `len(path.parts) < 3` guard is removed with the ancestry check | Met |
| 4 | The commit gate runs the new cases. | `bash scripts/validate.sh` prints `ALL CHECKS PASSED` and contains `vrr_unit_fixed` | verified: both | Met |
| 5 | Conformance pins match the edited contract. | `bash scripts/test-release-loop-conformance.sh static` | verified: exit 0 | Met |
| 6 | The module passes the Python-compatibility check. | `test-python-compatibility.sh all` and `fixtures` exit 0; `rg -n review_event_core` prints the registry rows | verified: `all` exit 0; registry rows present; `fixtures` exit 0, 0 `FAIL` (2001 s). In a detached linked worktree at the same commit `fixtures` exits 1 with the 38 baseline failures (1884 s) | Met (base checkout); worktree failure open, `ROADMAP.md` row 86 |
| 7 | No text still says the operation is unavailable; the authoring rule stays. | The three `rg` checks | verified: all three hold | Met |

## Carry-forward from previous retro

| Item | Status | Evidence |
|---|---|---|
| Ledger decision lines must be written by the deciding script or validated. | Not started | `ROADMAP.md` row 78; no commit in `6e10f47..c56d78b` touches `external-review-state.py` or shipping Step 7 (T2) |
| Flag a dispatched unit whose published brief has no report. | Not started | `ROADMAP.md` row 79 (T2) |
| Orchestrator-implemented units must be logged as such and still publish a brief. | Not started | `ROADMAP.md` row 80; `c56d78b` changes implementing step 8 only (T2) |
| Probe fallback text: reject `none#x` / `#TODO`. | Not started | `ROADMAP.md` row 81; `probe-gate.py` unchanged (T2) |
| Severity-only twins refused as `manifest-shrink` on reorder. | Not started | `ROADMAP.md` row 81 (T2) |
| `\|` in a trailing comment widens the ERE. | Not started | `ROADMAP.md` row 81 (T2) |
| A stray number in a commits clause marks an anchor `invalid`. | Not started | `ROADMAP.md` row 81 (T2) |
| Refused `bind` row stays `started`. | Not started | `ROADMAP.md` row 82 (T2) |
| Plan deferrals from PR #49. | Not started | `ROADMAP.md` row 83 (T2) |
| Triage the 14 deferred unit-review P3s. | Not started | `ROADMAP.md` row 84 (T2) |

- Reconciliation: registered 10, accounted for 10 (T1)
- Previous doc shape: conformant

## Interview Transcript

- Independence level: heterogeneous
- Rounds used: 5 (max 5)

Facilitator: `codex exec -s read-only` (codex-cli 0.173.0, GPT-family), artifacts only. Prompts and raw replies are published under `.release-loop/runs/verify-re-review-operation/retro-interview/`: round 1 `c4ed935cc45f`, round 2 `a78d5aebc452`, round 3 `9524cdad3e27`, round 4 `50ba1552b6df`, round 5 `be40b75d10f9` (SHA-256 prefixes of `round-N.raw`).

| ID | Round | Phase | Probe | Answer | Evidence | Verdict (verbatim) |
|---|---|---|---|---|---|---|
| T1 | 1→2 | 4 | Match the previous retro's 10 items to `ROADMAP.md:78-84`. | Items 1-3 map to rows 78-80; the four parsing items to row 81; items 8-10 to rows 82-84. None missing or added. | Previous retro lines 116-125; ROADMAP 78-84 | accepted |
| T2 | 1→2 | 4 | Did any row's trigger fire? `implementing/SKILL.md` changed in `c56d78b`. | Only step 8 changed (+8/-1, the two `verify-re-review` commands). No row trigger fired. | `git diff 6e10f47 c56d78b -- skills/implementing/SKILL.md`; `git log` on the named paths | accepted |
| T3 | 1→2 | 3 | Spec requires 57 `ok:`; 104 measured. Why Met? | Not Met: Partially met. The behaviour held; addenda 002, 005, 007 added cases without updating the number. | `reviews` run; addenda status lines | accepted |
| T4 | 1→2 | 3 | What did control (l) prove? | Removing both path guards is caught; the ancestry check alone is not shown load-bearing, because line 765 rejects the same input. | SC3 table; `review_event_core.py:760-766` | accepted |
| T5 | 1→4 | 3 | Base checkout passes `fixtures`; earlier worktrees failed 38. Environment or code? | A detached linked worktree at `c56d78b` fails the same 38 (`cmp` 0 against the U0 list); the base checkout passes. Four message kinds (30/5/2/1). One case per kind passes when run directly in four setups. Variable not separated. | `evidence/retro/fixtures-*`; ROADMAP 86 | rejected (r2, r3), accepted (r4) |
| T6 | 1→2 | 5 | Show the "6 of 10 final reviews found a P2" tally per review. | Reviews 1, 3, 4, 5, 7, 8 found a P2; only review 8 was a regression. Review 3's gap fails with module code from `c0f1fff`, `5d1d3ce` and `f8a45ec`. | `reviews/events/final-branch-N.md`; case `vrr_unreadable_events_subdir` replayed per commit | accepted |
| T7 | 1→3 | 5 | Where was an implementer report accepted without a check? | Addendum 007 Control 2 at `8e31431`: ledger 865 lists only gate reruns; the mutation first ran at 870 after an advisory and refuted the claim; fixed in `7589c39`. | `progress.md:865,870` | rejected (r2), accepted (r3) |
| T8 | 1→2 | 5 | Quote the decision wrongly attributed to the user. | At `7c5dd76` addendum 007 read `status: accepted` with "Decision authority: user … per-fingerprint supersession … every owned symlink blocks"; the user had decided neither. `a1fe16f` reset it to `proposed`; `02e8a36` records the user's acceptance at the PR. | `git show 7c5dd76:docs/deviations/2026-12-04-verify-re-review-stale-rereview-007.md` | accepted |
| T9 | 1→2 | 5 | Which gate result was discarded, and in what order did merge steps run? | The `fixtures` run at `a1fe16f` (two runs wrote one output file). Merge 08:06Z, then merged-result `validate.sh`, then handoff; the merge command was persisted late and the remote branch deleted early. | `progress.md:861,873-876` | accepted |
| T10 | 1→2 | 5 | What risks remain beyond F1-F8? | ROADMAP 73-77: `external-cli` findings, legacy binder, reviewer identity (deviation 003), concurrent writers, newest-event duplicate. No case exercises them. | `ROADMAP.md:73-77` | accepted |
| T11 | 2→4 | 3 | Where is the raw `bg_182` evidence? | `evidence/retro/fixtures-worktree-c56d78b.out` and the inner-failure list. | Run folder | rejected (r3), accepted (r4) |
| T12 | 2→3 | 5 | Which record shows no independent check before addendum 007? | Ledger 865 lists no Control 2 mutation; 870 is the first. | `progress.md:865,870` | accepted |
| T13 | 3→5 | 3 | Correct the message distribution and name the tracking row. | 30/5/2/1; ROADMAP 86. | `uniq -c` over the FAIL lines | rejected (r4), accepted (r5) |
| T14 | 4→5 | 3 | Narrow "each case passes" to what was run. | ROADMAP 86 now names the four cases run directly (16 runs, 16 `ok:`) and states the other 34 were not. | ROADMAP 86 | accepted |

## Findings

### What worked well
- **What happened**: Every final review after a fix found the next gap in the same class (tmp symlink, unreadable subfolder, case-folded name, symlink alias, blocked newest event), and only one of six P2s was a regression.
  **Why**: Each reviewer replayed the old head beside the new one, so it could say whether a gap was new.
  **How to apply**: Keep requiring an old-head comparison in final-review briefs for guard code.
  **Cites**: T6
- **What happened**: The new command reproduces all 4 hand-written `fixed` rows in the incident ledger and refuses, rather than overwrites, 3 hand-written rows elsewhere that disagree with the sealed results.
  **Why**: It derives `fixed` from sealed results and blocks on any differing row.
  **How to apply**: Use `verify-re-review` for every new `fixed` row; treat its `disposition-conflict` blocks as ledger defects to inspect.
  **Cites**: Goal coverage table

### What to improve
- **What happened**: Addendum 007 shipped a negative-control claim (Control 2) that a mutation later refuted, and at `7c5dd76` it credited the user with two design decisions the user had not made.
  **Why**: The orchestrator copied the implementer's report into the deviation and set its status and authority line without rerunning the control or asking.
  **How to apply**: Rerun every control a deviation cites before committing it, and leave `status: proposed` until the user's decision is recorded.
  **Cites**: T7, T8, T12
- **What happened**: The U0 baseline and the PR said the 38 `fixtures` failures "already fail on `main`"; they fail from linked worktrees (detached at U0 and in the control, on the feature branch at ledger lines 838, 854, 865) and pass in the base checkout. Other setups were not measured.
  **Why**: The baseline was taken once, in a worktree, with no base-checkout control.
  **How to apply**: Take any "already fails on main" baseline in the base checkout too, and record both locations.
  **Cites**: T5, T11, T13, T14
- **What happened**: Criterion 2 fixed an exact case count that three accepted addenda made stale.
  **Why**: Addenda added cases without amending the criterion's number.
  **How to apply**: State count criteria as a floor plus named cases, or have each addendum restate the count.
  **Cites**: T3

### Process observations
- **What happened**: Control (l) could not tell which of two path guards does the work.
  **Why**: The length guard and the ancestry check reject the same input.
  **How to apply**: When a control survives, add an input that only the removed check rejects.
  **Cites**: T4
- **What happened**: The merge command was persisted after the merge, and the remote branch was deleted before merged-result verification.
  **Why**: The orchestrator ran shipping Steps 7-8 from memory.
  **How to apply**: Re-read shipping Step 7-8 at the merge gate and persist `final_action` first.
  **Cites**: T9

## Carry-forward items registered

| Item | Type | Priority | Tracked at |
|---|---|---|---|
| `fixtures` fails 38 nested cases from a linked worktree (detached or on a branch) and passes in the base checkout; cause not separated. | edge-case | P2 | `ROADMAP.md` carry-forward row "`test-python-compatibility.sh fixtures` fails 38 nested `legacy_archive_recovery_*` cases" |

## Lessons

- A deviation's negative-control claim is untested until the orchestrator reruns the mutation; one was refuted the first time it ran.
- "Already fails on main" measured only in a worktree is a claim about the worktree.
- A count criterion goes stale the moment an addendum adds a case.

## Compounding

- compound invocation: `not attempted - no reusable lesson this cycle`
