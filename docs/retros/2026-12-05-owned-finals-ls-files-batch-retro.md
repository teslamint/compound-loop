# Retro: Batch the owned-final git index check

- Date: 2026-12-05
- Source: PR #55
- Spec: `docs/specs/2026-12-02-owned-finals-ls-files-batch-design.md`
- Plan: `docs/plans/2026-12-02-001-refactor-owned-finals-ls-files-batch-plan.md`

## Release data

| Metric | Value |
|---|---|
| **Changed non-test lines** | 72 (68 added + 4 removed) |
| Commits | 11 |
| Review rounds (unit / final / standalone) | 7 (5 / 2 / 0) |
| Fix rounds | 3 |
| Internal findings (fixed / deferred) | 5 / 1 |
| Pull request comments (fixed / deferred) | 1 / 1 |
| Count completeness | exact |
| CI failures | 0 |
| Duration (first spec commit → merge) | 3 days |
| Units planned / completed | 2 / 2 |

Review values come from `review_counts` in `.release-loop/runs/owned-finals-ls-files-batch/progress.md`. Changed non-test lines are the two core twins (+23/−2 each) and the new `scripts/census-ls-files.sh` (+24) in squash `376912c`; the spec and plan (+279) and the test file (+82) are excluded. Commits count `c56d78b..6d81cf6`. The pull request comments are CodeRabbit's census exit-code finding (fixed in `6d81cf6`) and one SonarCloud injection thread (replied as a false positive, left unresolved). CI failures count required checks only; the non-required SonarCloud Code Analysis check failed on duplication of the byte-identical twins. The run was blocked from 2026-12-03 to 2026-12-04, waiting for PR #53.

`current_commit_range` reads `445ff27..6d81cf6`. The branch merged `main` at `385ca8c`, so `git merge-base main 6d81cf6` no longer returns `445ff27`, and `HEAD` is now the squash `376912c`. The counts above are not affected: they come from review events, not from the commit range.

## Goal coverage

The goal: a publish no longer starts one `git ls-files` per owned final. The population is every phase-artifact publish that the commit gate runs: the `scope`, `retro` and `reviews` groups of `scripts/test-run-artifact-integrity.sh`. Archive publishes (`validate_archive_publication`) are a spec Non-goal and are not in this population.

A PATH shim tagged each git call with its parent publish process. The old core (`c56d78b`) and the new core (`376912c`) ran on the same tree, in a `/tmp` archive copy, on 2026-12-05.

| Group | Publishes | `ls-files` calls, old → new | Most calls in one publish, old → new | Publishes over 6 calls, old → new |
|---|---|---|---|---|
| scope | 242 | 3899 → 1096 | 77 → 7 | 90 → 2 |
| retro | 65 | 405 → 313 | 9 → 5 | 29 → 0 |
| reviews | 337 | 1583 → 1530 | 7 → 5 | 9 → 0 |

- Over-limit publishes fell from 128 of 644 to 2 of 644, a 98.4% reduction.
- Both remaining publishes are `owned_final_tracked_second`. That case tracks one owned final on purpose, so the batch prints output and the per-key loop runs: 4 fixed calls, 1 batch call, and 2 per-key calls. This is the designed fallback (T10).
- `scope` check: in the first `/tmp` copy (`git archive` plus `git init`, no history), `scope` exited 1 for both versions with 116 `legacy_archive_recovery_*` failures on `git show 295909c:…`. A rerun of `scope` under the same shim in a `git clone` of `376912c` exited 0 with no failures and gave the same new-core counts: 242 publishes, 1096 calls, at most 7, 2 over 6. So the failing cases made no publishes before they stopped, and the new-core `scope` row is complete. The old-core `scope` row comes only from the copy without history; its publish count (242) matches (T9).
- The 17 ownership journals on this machine hold 1 to 125 owned finals, and none of them is in the index. `.release-loop/` is gitignored, so this result is close to certain and is not evidence of publish coverage.

## Success criteria: measured vs declared

All commands ran on 2026-12-05 against squash `376912c`, in `/tmp` archive copies, unless the row says otherwise.

| # | Declared criterion | Measurement (command / rubric) | Measured result | Verdict |
|---|---|---|---|---|
| 1 | Rejection preserved; negative controls (a)–(d) each fail at least one case. | `bash scripts/test-run-artifact-integrity.sh <case>` for the 7 `owned_final_*` cases; each control applied to both twins, then restored | verified: 7/7 rc=0; (a) fails 4 cases, (b) 1, (c) 1, (d) 1 | Met |
| 2 | Calls reduced: `ls-files` ≤ 700, ≤ 6 per publish, total excluding `ls-files` ≤ 1600. | `bash scripts/census-ls-files.sh matrix_evidence_regeneration` | verified: 535; max 5; 2135 − 535 = 1600. Old core: 3163 and max 77, which fails both limits | Met |
| 3 | Wall time: median of 3 runs under 141.9 s. | 3 runs, interleaved new/old, started after `validate.sh` exited | verified: new 54.9 / 55.9 / 55.4 s, median 55.4; old core on the same tree 86.1 s median (85.8–87.2) | Met: the limit holds. The change itself saves 30.7 s, so it clears a 30 s improvement by 0.7 s; the 171.9 s baseline predates `b332e5f` (T2, T5) |
| 4 | Twin parity. | `cmp skills/release-loop/scripts/phase_artifact_core.py skills/implementing/scripts/phase_artifact_core.py` | verified: exit 0 | Met |
| 5 | No regression. | `bash scripts/validate.sh` in the base checkout at `376912c` | verified: rc=0, `ALL CHECKS PASSED` | Met |

## Carry-forward from previous retro

| Item | Status | Evidence |
|---|---|---|
| `fixtures` fails 38 nested cases from a linked worktree (detached or on a branch) and passes in the base checkout; cause not separated. | Not started | `ROADMAP.md` row 86; squash `376912c` touches no `test-python-compatibility.sh` or legacy archive recovery file, and no `fixtures` run happened (T1) |

- Reconciliation: registered 1, accounted for 1 (T1)
- Previous doc shape: conformant

## Interview Transcript

- Independence level: heterogeneous
- Rounds used: 3 (max 5)

Facilitator: `codex exec -s read-only` (codex-cli 0.173.0, GPT-family), artifacts only. The rounds are published under `.release-loop/runs/owned-finals-ls-files-batch/reviews/facilitator/`: round 1 `48d0b6d23a98`, round 2 `e7e547743007`, round 3 `5da74fda7d37` (SHA-256 prefixes). Verdicts below are translated from the facilitator's Korean; the published rounds hold the original text.

| ID | Round | Phase | Probe | Answer | Evidence | Verdict (verbatim) |
|---|---|---|---|---|---|---|
| T1 | 1→2 | 4 | How was the previous retro's one carry-forward item handled? | Not started; this change does not touch its files and no `fixtures` run happened. | `ROADMAP.md` row 86; `git log 376912c^..376912c -- scripts/test-python-compatibility.sh` = 0 | accepted |
| T2 | 1→2 | 3 | Why Met for SC3, when 171.9 s predates a separate speed-up? | The limit holds at 55.4 s. The change-only delta is 30.7 s on medians; the worst new run against the best old run gives 29.9 s. | Interleaved runs, timestamps 10:18–10:24 after `validate.sh` exited | accepted |
| T3 | 1→2 | 5 | How far is F1 proven? | The sealed `unit:U2:1` records the old-vs-new CLI comparison; the new case is RED on the `1fd4ea9` core, green at head and on `385ca8c`. | `reviews/events/unit-U2-1.md`, `unit-U2-2.md`; 7 cases rc=0 at `376912c` | accepted |
| T4 | 1→2 | 5 | Was the census masking and its fix shown on a real failing run? | Before: `total=64 …`, rc=0 for a failing case. After `6d81cf6`: FAIL line, no counts, rc=1. CodeRabbit and `final:branch:1` name the same line. | `final-branch-1.md`, `final-branch-2.md` | accepted |
| T5 | 1→2 | 5 | Why can 55.7 s not be credited to this change? | `b332e5f` is not an ancestor of `445ff27` and is an ancestor of the merge `385ca8c`, under `1fd4ea9`. | `git merge-base --is-ancestor`; `reports/U2-report.md` | accepted |
| T6 | 1→2 | 4 | Is F4's recovery boundary exact? | U1 event rows are byte-identical before and after recovery; only the dispositions were re-derived. The event hashes match the sealed files. | `diff` of the pre-recovery copy; SHA-256 of 5 wrappers | accepted |
| T7 | 1→2 | 5 | Do artifacts confirm that the orchestrator implemented U2? | No dispatch Log line and no worker report exist; the author of the uncommitted diff is not recorded. | `briefs/U2-brief.md`; Log line 251 | accepted — F5 must not name the author of the uncommitted change; limit it to the procedural observation that no U2 implementer dispatch is recorded and that the orchestrator committed the existing change and wrote the report. |
| T8 | 1→2 | 3 | Are conditions missing from SC1, SC2, SC4, SC5? | Each condition and its arithmetic, as in the criteria table. | Phase 3 runs | accepted |
| T9 | 3 | 3 | Coverage table and the 128 → 2 conclusion. | As in Goal coverage. | Shim runs over `scope`, `retro`, `reviews` | accepted — over 644 measured publishes, over-limit publishes fell from 128 to 2, a 98.4% reduction. Because some `scope` cases fail early in the `/tmp` copy, this number must not be used as a complete result for the whole publish population. |
| T10 | 3 | 3 | Are the 2 remaining publishes the designed fallback? | Yes: a tracked owned final makes the batch print output, and the per-key loop runs. | Logged calls for both publishes | accepted — the remaining 2 are cases that fell back to the per-key check after the batch check because of a tracked owned final. This matches the behaviour stated in the spec. |
| T11 | 3 | 5 | Wording of F6. | The spec measured one case, not the publish population. | Spec Success Criteria | accepted — F6 is accurate as "the spec's performance criteria measured one case and did not check coverage of the publish population; the retro measured it afterwards." The scope limit from the early `scope` failures must be stated. |

## Findings

### What worked well
- **What happened**: The first U2 review found a P2 that the plan and all six characterization cases missed: a NUL or lone-surrogate journal key made `subprocess.run` raise `ValueError` before an earlier key could be rejected, and the NUL case leaked a traceback.
  **Why**: The reviewer ran the old and the new core side by side through both CLIs, instead of only rerunning the listed cases. The plan had reasoned the failure branch unreachable for git failures and never considered argument errors.
  **How to apply**: For a change that claims "identical for every input", ask the reviewer to diff old and new behaviour on malformed inputs, not only on the plan's cases.
  **Cites**: T3
- **What happened**: Removing the 2 hand-written `fixed` rows let `verify-re-review` re-derive both, and later replays returned `unchanged`.
  **Why**: The command derives `fixed` only from sealed results and refuses rows it did not write.
  **How to apply**: Recover hand-written dispositions by deleting them and re-running the command, never by editing them to match.
  **Cites**: T6

### What to improve
- **What happened**: `scripts/census-ls-files.sh`, the tool that criterion 2 relies on, printed passing call counts with exit 0 for a failing case.
  **Why**: `tail -1` dropped the suite's `FAIL` lines, and the script's exit status came from `awk`.
  **How to apply**: A measurement helper that a criterion relies on must exit non-zero when the measured run fails; test that path once before using its numbers.
  **Cites**: T4
- **What happened**: The U2 report credited 55.7 s to this change, but the run had merged `main`'s shim speed-up `b332e5f` first. The change alone saves 30.7 s, which clears the intended 30 s by 0.7 s.
  **Why**: The timing was taken after the merge with no paired old-core run on the same tree.
  **How to apply**: After merging the base into a feature branch, re-measure the baseline on the merged tree before citing an improvement.
  **Cites**: T2, T5
- **What happened**: The spec's performance criteria measured one test case. No criterion checked how many publishes the batch actually helps, and the retro measured that afterwards: 128 → 2 over-limit publishes out of 644.
  **Why**: Criteria were written for the case that motivated the work, not for the publish population.
  **How to apply**: For a performance goal, define the population of calls it covers and set a coverage floor with its sample and command in the spec.
  **Cites**: T9, T10, T11

### Process observations
- **What happened**: U2 has no implementer dispatch record and no worker report. The orchestrator committed an uncommitted diff left from the blocked run and wrote the report itself.
  **Why**: The resumed run treated the existing diff as finished work.
  **How to apply**: When resuming, log the pre-existing diff as such and dispatch a worker (or record an orchestrator-implemented unit) before committing.
  **Cites**: T7
- **What happened**: The recovery kept the U1 event completion fields that had been written by hand. They were checked against the sealed wrappers' SHA-256 but not regenerated.
  **Why**: No packaged command completes an event row (spec open decision "Packaged completion and deferral commands").
  **How to apply**: Treat event completion fields as checked, not derived, until that command exists.
  **Cites**: T6

## Carry-forward items registered

| Item | Type | Priority | Tracked at |
|---|---|---|---|
| Performance specs need a population coverage floor, not one case. | process | P3 | `ROADMAP.md` carry-forward row "Performance spec criteria measured one case" |
| `_any_tracked` fallback paths not exercised: `audit_resume` (`phase-artifact-integrity.py`) and an `OSError` from a pathspec list over `ARG_MAX`; SonarCloud thread on PR #55 left open with a false-positive reply. | edge-case | P4 | `ROADMAP.md` carry-forward row "Owned-final batch fallbacks not exercised" |

The deferred P3 `final-timing-evidence-base-confounded-by-merge` is closed by this retro: criterion 3 records the paired same-tree measurement (30.7 s). It needs no row.

## Lessons

- A performance change that passes every criterion can still miss the population: here one case was measured, and only the retro counted 644 publishes.
- A measurement helper that exits 0 on a failed run turns a broken build into passing numbers.
- A merge into the feature branch moves the baseline; a pre-merge baseline overstates the change.

## Compounding

- compound invocation: `Documentation complete — docs/solutions/test-failures/measurement-helper-masks-failed-run.md`
