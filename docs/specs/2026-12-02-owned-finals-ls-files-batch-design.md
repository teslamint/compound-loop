---
title: Batch the owned-final git index check
status: approved
date: 2026-12-02
schema: spec/v1
---

# Batch the owned-final git index check Design

_Created 2026-12-02._

## Overview

`validate_owned_finals` in `phase_artifact_core.py` runs one `git ls-files -- <path>` subprocess per owned final on every publish. A run with N owned finals therefore pays N git process starts per publish, and N grows with the run. This design adds one batched pre-check. When it proves that no owned final is tracked, the per-key index calls are skipped. In every other case the code falls back to today's loop unchanged. For every input, the first rejection and its message are the same as today.

## User Scenarios

### S1: Long run publishes many artifacts
A release-loop run that has already published 70 artifacts publishes one more. Today this check starts 70+ git processes before the publish writes anything. After the change it starts one.

### S2: A tracked file sits in an owned path
An owned final is also in the git index. The publish must still reject with `artifact ownership: owned final invalid <key>`, naming the same key as today, which is the first failing key in journal order.

### S3: Matrix evidence regeneration test
`bash scripts/test-run-artifact-integrity.sh matrix_evidence_regeneration` makes 91 publish calls, and each later call carries more owned finals. Its `ls-files` count and wall time drop.

## Scope

### In
- `validate_owned_finals` in `skills/release-loop/scripts/phase_artifact_core.py` and its byte-identical twin in `skills/implementing/scripts/phase_artifact_core.py` (the suite asserts the two files are byte-equal at `scripts/test-run-artifact-integrity.sh:8050`).
- One new private helper in that file for the batched call. The existing `git_tracked(repo, relative)` keeps its signature, because `run-artifact-integrity.py:24` imports it by name.
- Characterization tests for the rejection through `publish`.
- One committed census script, `scripts/census-ls-files.sh`, so criterion 2 can be rerun.

### Out
See Non-goals.

## Assumptions and Preconditions

| Claim | Command | Observed at | Observed result | Evidence source |
|---|---|---|---|---|
| Per-key `ls-files` calls dominate the case's git traffic, and their count per publish grows with the run. | `bash scripts/census-ls-files.sh matrix_evidence_regeneration` (shim on PATH that logs each git call, tags it by whether its parent is a `run-artifact-integrity.py publish` process, and execs the resolved real git) | 2026-12-02T23:12:19Z (started 23:08:44Z) | total=4763, ls-files=3163; 91 publish processes made 3064 `ls-files` calls, at most 77 in one | Feature worktree at `445ff27`; script held in `scripts/census-ls-files.sh` (committed with this spec) |
| The independent reviewer's census reproduces the same totals. | Reviewer's own PATH shim on the same case | Reported by the spec review on 2026-12-02 | base 4763 / 3163 `ls-files`; prototype of this design 2135 / 535 | Review output (session agent SpecReview) |
| Wall-time baseline on this branch. | 3 plain runs of `bash scripts/test-run-artifact-integrity.sh matrix_evidence_regeneration` | 2026-12-02T22:50:31Z | median 171.9 s, range 171.3–173.0 s | Feature worktree at `445ff27` |
| One plain batched call is much cheaper than 73 per-key calls. | Python loop in a throwaway repo with 73 untracked files: 73 × `git ls-files -- <p>` vs one `git ls-files -- <73 paths>`, 5 runs each | 2026-12-02T23:04:15Z | per-key median 451.2 ms (range 449.8–458.3); batched median 6.1 ms (range 6.0–7.1) | Disposable repo `/tmp/olfb-m2/r`, removed after |
| A plain batched call reports a tracked member among untracked ones. | `git ls-files -- s/evidence/f2.md s/evidence/f1.md` with only f1 staged | 2026-12-02T23:04:18Z | Output `s/evidence/f1.md`, rc=0 | Same disposable repo |
| A batched call with no tracked member prints nothing. | `git ls-files -- e/x.md e/none.md` with neither tracked | 2026-12-02T22:29:09Z | Empty output | Disposable repo `/tmp/olfb-probe`, removed after |
| Pathspecs are glob-interpreted, so output lines cannot be mapped back to keys in general. | `git ls-files -- 'e/a*.md'` with `e/ab.md` tracked; then the same with `--literal-pathspecs` | 2026-12-02T22:29:09Z | Glob form prints `e/ab.md`; literal form prints nothing | Same disposable repo |
| An empty pathspec list lists the whole index, so zero keys must not issue the call. | `git ls-files --` | 2026-12-02T22:29:09Z | Lists every tracked file | Same disposable repo |
| A path through a symlink, even one leaving the repo, does not make `ls-files` fail, so the batched call can run before any `guard`. | Reviewer probe: `ls-files` on a path under a symlinked directory and under a symlink to outside the repo | Reported by the spec review on 2026-12-02 | rc=0, empty output in both cases | Review output (session agent SpecReview) |
| Every pathspec starts with the artifact root, so no key can start with `:` pathspec magic. | Read `canonical_artifact_key` and `validate_progress` in `phase_artifact_core.py` | 2026-12-02 | Root is `.release-loop` or `.release-loop/runs/<slug>`; paths are `f"{root}/{key}"` | Feature worktree at `445ff27` |
| The two core copies exist, are byte-identical, and both have call sites. | `rg -c 'git_tracked\(\|validate_owned_finals\(' <four files>` | 2026-12-02T22:30:23Z | 9 / 9 / 6 / 4 matches | Feature worktree at `445ff27` |
| Existing coverage of the rejection is via archive, not publish. | `rg -c 'owned final invalid' scripts/` | 2026-12-02T22:30:23Z | 2 matches, both archive-path assertions in `test-run-artifact-integrity.sh` (lines 3325, 3417) | Feature worktree at `445ff27` |

## Trade-offs

| Option | Metric it improves | Metric it degrades | Measured cost |
|---|---|---|---|
| Selected: one batched `git ls-files -- <all keys>` as a pre-check; skip per-key index calls only when it returns rc=0 and empty output; otherwise run today's loop unchanged | `ls-files` calls in the case: 3163 → 535 (reviewer prototype) | Code size: one helper and one branch; when some owned final is tracked or the index is broken, the check costs N+1 calls instead of N | +1 subprocess only on paths that already end in rejection |
| Rejected: guard every key first, then batch (the first draft's design) | Same call reduction | Changes the first reported error when a later key fails `guard` before an earlier key fails another check | Reviewer differential: 2 of 10 fixtures reported a different error |
| Rejected: batch with `--literal-pathspecs` and map output lines to keys | Same gain, also on the reject path | Changes rejection semantics: a key containing `*`, `?`, or `[` would stop matching tracked siblings it matches today | Behavior change in 1 of 5 probe cases (glob vs literal) |
| Rejected: drop the index check, rely on `.release-loop/` being gitignored | Removes all calls | Loses the guard the 2026-08-23 run-artifact-integrity design added for already-tracked files | Removes 1 of the 4 per-key checks (tracked, symlink, regular file, digest) |
| Rejected: cache tracked state across publishes | Fewer calls across processes | Each publish is a separate process, and a cache would need invalidation when the index changes | No measured gain without a persistent store; 0 implementations to reuse |

## Non-goals

- The same per-key pattern in `validate_archive_publication` (`run-artifact-integrity.py:4753-4769`). In the reviewer's prototype, the up-to-15-call stretches that remained came from this loop.
- The single-path `git_tracked` calls in `publish`, `journal_paths`, `validate_pending_files`, and `compensate`. They run a fixed number of times per publish and do not grow with N.
- The test's fake-git cost and the probes' own git work. This design does not bring `matrix_evidence_regeneration` under 30 s.
- Changing pathspec semantics (glob vs literal).
- A dependency on the separate fake-git speed-up on `perf/validate-timing` (`32c01c4`). That branch is not merged. Every criterion below is measured on this branch's own base.

## Residual Risks

- Argument-length limit: one call carries every key. At 73 keys of about 100 bytes that's about 7 KB, against `getconf ARG_MAX` = 1048576 on this macOS host (also measured by the reviewer). `[INFERENCE]` A run would need about 10,000 owned finals to approach it. Linux `ARG_MAX` was not measured. If the call fails for this reason, it returns non-zero, and the design falls back to the per-key loop, so the result is correct but slow.
- `phase-artifact-integrity.py:153` (`audit_resume`) also calls `validate_owned_finals`. It gets the same change and has no separate test. Its results are identical by construction, because the function's output does not change for any input.

## Architecture

`validate_owned_finals(repo, root, state)`:
1. If `state["owned"]` is empty, run nothing and return, as today.
2. Build the pathspecs as `f"{root}/{key}"` strings for every owned key, in journal (dict) order. Do not call `guard` here.
3. Run `git ls-files -- <pathspecs...>` once, through a new private helper.
4. Set `index_clean = (returncode == 0 and stdout is empty)`.
5. For each key, in journal order, run today's checks exactly: `guard`, then tracked, symlink, regular file, digest. When `index_clean` is true, the tracked check is `False` without a subprocess. Otherwise it calls today's `git_tracked`, including its `git index unavailable` rejection.

A batched failure never rejects by itself. It only turns off the shortcut, so a broken index produces today's error at today's point. Apply the change to both core copies byte-identically.

## Testing

Add characterization tests to `scripts/test-run-artifact-integrity.sh`. They pass on today's code and pin its behavior. Each publishes three artifacts, alters state, then publishes a fourth and checks the exact stderr:

| Case | State before the 4th publish | Required rejection |
|---|---|---|
| T-a | `git add -f` the 2nd owned final | `owned final invalid <2nd key>` |
| T-b | change the 1st owned final's bytes, and `git add -f` the 2nd | `owned final invalid <1st key>` |
| T-c | replace a parent directory of the 2nd owned final with a symlink, and delete the 1st owned final | `owned final invalid <1st key>` (today's loop reaches the 1st key's file check before the 2nd key's `guard`) |
| T-d | an owned key containing `*` in its name, with a tracked sibling the glob matches | `owned final invalid <that key>` |

Each case also asserts that the journal and the source file are unchanged.

## Success Criteria

1. Rejection preserved. `bash scripts/test-run-artifact-integrity.sh <each of T-a..T-d>` exits 0, both before the change (characterization) and after it.
   Negative controls, each must fail at least one case: (a) treat every key as untracked; (b) on a non-empty batch output, reject the first key in journal order; (c) guard all keys before checking any; (d) batch with `--literal-pathspecs` and map lines to keys.
2. Calls reduced. `bash scripts/census-ls-files.sh matrix_evidence_regeneration` reports `ls-files` ≤ 700 (baseline 3163, reviewer prototype 535) and at most 6 `ls-files` calls in any one publish process (baseline 77). The total excluding `ls-files` must not rise above its baseline of 1600.
   Negative control: the unchanged code reports 3163 and 77, so it fails both limits.
3. Wall time. The median of 3 plain runs of `bash scripts/test-run-artifact-integrity.sh matrix_evidence_regeneration` on this branch is at least 30 s below the baseline median of 171.9 s, so under 141.9 s. Report median and range.
   Negative control: the unchanged branch measures 171.9 s.
4. Twin parity. `cmp skills/release-loop/scripts/phase_artifact_core.py skills/implementing/scripts/phase_artifact_core.py` exits 0.
5. No regression. `bash scripts/validate.sh` prints `ALL CHECKS PASSED`.

## Stop condition

Deferred to implementation: the test case names, the helper's name, and nothing else. Any new measurement after approval goes into the plan, not this spec.

## Open Decisions

None.
