---
schema: deviation/v1
title: verify-re-review does not lock against a concurrent run on the same ledger
date: 2026-12-04
status: accepted
---

# verify-re-review does not lock against a concurrent run on the same ledger

## Original contract

Spec `docs/specs/2026-12-03-verify-re-review-operation-design.md`, data-flow
step 7 and the paragraph after it (lines 199-200): "The orchestrator is the
single ledger writer in the release-loop contract. Step 7 detects a concurrent
writer only on a best-effort basis; it does not lock."

## Discovered contradiction

CodeRabbit's second review of PR 53 (2026-12-04T00:15Z, Major) describes a race
between two `verify-re-review` runs on the same ledger:

- Every run uses the same temporary name, `.tmp/verify-re-review.progress.tmp`.
- Run B's startup cleanup can delete run A's finished temporary file and create
  its own.
- Run A then replaces the ledger with B's file and reports `verified`, although
  its own `fixed` rows were never written.

The spec's step-7 byte comparison does not catch this, because the ledger
itself did not change.

## Necessity

The race needs two concurrent writers on one ledger. The release-loop contract
has one writer, the orchestrator, so this does not happen in the supported
flow. A fix needs a lock or a per-run ownership check, which is new scope.

## Observable behavior

Unchanged. Two concurrent `verify-re-review` runs on the same ledger can leave
the ledger without one run's rows while that run reports success. A single run
is not affected.

## Safety and consent boundaries

No change. The ROADMAP row "Concurrent `verify-re-review` runs on one ledger"
tracks the gap.

## Verification changes

None. The race was not reproduced; it is recorded from the review and from
reading `_cleared_temporary` and `_atomic_write`.

## Traceability

- CodeRabbit second review: `docs/reviews/2026-12-03-pr53-coderabbit-review.md`,
  finding B.
- Decision authority: user, 2026-12-04 (blocking question: record B as an
  addendum and a ROADMAP row; do not fix in this PR).
