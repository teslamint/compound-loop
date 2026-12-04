---
schema: deviation/v1
title: verify-re-review refuses a planted temporary symlink, and counts after the final review
date: 2026-12-03
status: accepted
---

# verify-re-review refuses a planted temporary symlink, and counts after the final review

## Original contract

- Spec data-flow step 7: write the new bytes to the step-2 `.tmp` path, fsync,
  re-read and compare the progress file, then replace it.
- Addendum 002 (accepted): success criterion 2 is 81 cases (29 existing plus
  52 new); 30 negative controls (16 + 7 for U1a, 7 for U1b).

## Discovered contradiction

Final review `final:branch:1` (independent, claude-opus-5-5) reproduced an
attack. A symlink planted at `<artifact_root>/.tmp/verify-re-review.progress.tmp`
after the step-2 check made `open(..., "wb")` and `os.chmod` follow it. A file
outside the repository was overwritten with the ledger bytes, and
`progress.md` was replaced by a symlink.

## Necessity

Step 7 must not write through a link it did not create. The rest of the
publisher already opens targets with `O_CREAT | O_EXCL | O_NOFOLLOW`.

## Observable behavior

Commit `c0f1fff`:

- `_atomic_write` creates the temporary with
  `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`, mode `0o600`, sets the final mode
  with `fchmod`, and checks that the temporary is a regular file before
  `os.replace`.
- At startup, `_cleared_temporary` removes a leftover regular file at the
  temporary path and refuses a link or any other type.
- After that cleanup, `O_EXCL` refuses any path that becomes occupied again
  (for example a planted link). The command then exits 1 with one
  `progress-invalid` line, and the ledger and any link target stay
  byte-identical.
- New test-only value `plant-tmp-symlink` for `REVIEW_EVENT_TEST_FAIL`, gated
  the same way as `after-parse`.
- New case `vrr_tmp_symlink_planted` (both CLIs).
- Dead helpers removed; the journal is read once.

## Safety and consent boundaries

The change only narrows what the write accepts. No new write path, file, or
outward action.

## Verification changes

Counts replace addendum 002:

- Success criterion 2: 82 cases, 29 existing plus 53 new (37 U1a, 15 U1b,
  1 final fix). `bash scripts/test-run-artifact-integrity.sh reviews` prints
  82 `ok:`.
- Negative controls: 31 (the 30 above plus one: restoring the plain `open()`
  makes `vrr_tmp_symlink_planted` fail).

Evidence at `c0f1fff`: `cmp` of the twin modules 0; `vrr_tmp_symlink_planted`
`ok:`; `reviews` 82 `ok:` 0 `FAIL`; portability 331 passed 0 failed
(orchestrator rerun).

## Traceability

- Final review `final:branch:1` at `30cddea`; fix round `fix:branch:1`,
  commit `c0f1fff`; re-review `final:branch:2`.
- Decision authority: user, at the PR.
