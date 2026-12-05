---
module: scripts
date: 2026-12-05
problem_type: test_failure
component: census-ls-files
severity: medium
symptoms:
  - "A census or timing helper prints passing numbers for a test case that failed"
  - "The helper exits 0 although the measured suite printed FAIL lines"
  - "A failing build makes fewer calls, so a call-count limit passes more easily"
root_cause: "The helper piped the suite through `tail -1` and took its exit status from the last pipeline command (`awk`), so the suite's FAIL lines and non-zero exit were dropped"
resolution_type: code_fix
tags:
  - measurement
  - pipeline-exit-status
  - success-criteria
  - census
---

# Measurement helper reports passing numbers for a failed run

## Problem

`scripts/census-ls-files.sh` counts `git ls-files` calls while one case of `scripts/test-run-artifact-integrity.sh` runs. The owned-finals spec (Success Criterion 2) used its counts as acceptance evidence. The helper ran the suite as `bash … "$1" | tail -1`, then ran `awk` over the call log. When the case failed, the helper still printed a `total=… lsfiles=…` line and exited 0.

## Symptoms

- With a broken core (`1fd4ea9`) in a `/tmp` copy, `bash scripts/test-run-artifact-integrity.sh owned_final_batch_failure_tracked` printed `FAIL: … Traceback …` and exited 1.
- `bash scripts/census-ls-files.sh owned_final_batch_failure_tracked` on the same tree printed only `skipped: 0` and `total=64 lsfiles=14 … publish_lsfiles_max=5`, and exited 0.
- A case that stops early makes fewer calls, so a broken build can meet a call-count limit.

## What Didn't Work

Adding `set -o pipefail` alone is not enough here. The pipeline status is overwritten by the later `awk` and cleanup commands, so the script still exits with the last command's status.

## Solution

Commit `6d81cf6` (PR #55):

- Capture the suite's output to a file and test the suite's own exit status.
- On failure, print the suite's `FAIL` lines and a `no counts reported` line to stderr, and exit 1 before any counting.
- Move temporary-directory cleanup to `trap 'rm -rf "$d"' EXIT`, so every exit path cleans up.

Check both paths once:

- At head: counts printed, exit 0.
- With the `1fd4ea9` core: `FAIL` line, no counts, exit 1.

## Why This Works

The helper's exit status now comes from the measured run, not from the last formatting command. A failed run cannot produce numbers, so a criterion that reads the helper's output cannot pass on a broken build.

## Prevention

- When a success criterion depends on a measurement script, run that script once on a known-failing input and confirm it exits non-zero with no numbers, before using its output as evidence.
- In a measurement script, never take the status from a pipeline whose last stage formats output (`| tail`, `| awk`). Test the measured command's status directly.
- A final-branch reviewer found this defect (P3 `final-census-masks-case-failure`), and CodeRabbit found it independently. Neither the plan nor the unit reviews tested the helper's failure path.
