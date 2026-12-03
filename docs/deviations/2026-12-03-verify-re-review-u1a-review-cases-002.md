---
schema: deviation/v1
title: verify-re-review case counts after the U1a review fix round
date: 2026-12-03
status: proposed
---

# verify-re-review case counts after the U1a review fix round

## Original contract

Plan `docs/plans/2026-12-03-001-feat-verify-re-review-operation-plan.md`,
approved in `2802680`, and addendum 001
(`docs/deviations/2026-12-03-verify-re-review-after-external-cli-001.md`)
fix these counts:

- U1a: 28 new `vrr_*` cases; `reviews` group prints 57 `ok:` (plan lines 114,
  120, 123).
- U1b: 15 new cases; `reviews` prints 72 `ok:` (plan lines 153, 156, 178).
- Success criterion 2 (addendum 001 line 176): 72 cases, 29 existing plus 43
  new.
- File structure (plan line 59): 43 new cases, 28 in U1a.

## Discovered contradiction

The unit review `unit:U1a:1` (other model) found that six existing checks in
`review_event_core.py` could be removed while every U1a case still passed, and
that three inputs left the closed diagnostic set or the byte-exact read. Fix
round `fix:U1a:1` (commit `5147ab8`) added nine cases to close these gaps. The
approved counts no longer match the executed suite.

## Necessity

The nine cases are the only evidence that the checks they cover are
load-bearing. Dropping them to keep the old numbers would re-open the review
findings.

## Observable behavior

New cases, all in `VRR_CASES`, each run on both CLIs except `vrr_bad_repo`
(drives both CLIs itself):

| Case | Proves | Diagnostic |
|---|---|---|
| `vrr_ordinal_skip` | a chain link that skips an ordinal blocks while siblings stay contiguous | `re-review-source-mismatch` |
| `vrr_wrapper_head_mismatch` | header `reviewed_head` must equal the ledger row | `review-event-integrity` |
| `vrr_wrapper_event_id_mismatch` | header `event_id` must equal the ledger row | `review-event-integrity` |
| `vrr_ledger_outcome_mismatch` | ledger `outcome` must equal the sealed outcome | `review-event-integrity` |
| `vrr_adoption_field_set` | a wrapped chain source with adoption fields set blocks | `legacy-source-unsupported` |
| `vrr_sealed_severity_not_string` | a non-string sealed severity gives one diagnostic line, no traceback | `review-event-integrity` |
| `vrr_crlf_ledger_rejected` | the ledger is read as bytes once; CRLF blocks | `progress-invalid` |
| `vrr_complete_null_outcome` | a `complete` event with `outcome: null` blocks in the ledger grammar | `progress-invalid` |
| `vrr_bad_repo` | a bad `--repo` prints the same single line on both CLIs | `progress-invalid` |

Two behavior changes outside the case list:

1. The ledger grammar rejects `state: complete` with `outcome: null`.
2. Both CLIs dispatch `verify-re-review` before their own `--repo`
   resolution, so a bad `--repo` maps to `progress-invalid` instead of the
   release CLI's `filesystem error: ` prefix. Other subcommands are unchanged.

`vrr_kind_subject_mismatch`, `vrr_null_source_rejected`, and
`vrr_real_ledger_shapes` were reworked in place; their names and diagnostics
are unchanged.

## Safety and consent boundaries

No new write path, outward action, or file outside the plan's U1a write set.

## Verification changes

Counts replace the plan and addendum 001 values everywhere they appear:

- U1a: 37 new cases; `reviews` prints 66 `ok:`.
- U1b: 15 new cases (unchanged); `reviews` prints 81 `ok:`.
- Success criterion 2: 81 cases, 29 existing plus 52 new (37 U1a, 15 U1b).
- U1a negative controls: the 16 approved controls plus 7 more (kind/subject,
  ordinal adjacency, `reviewed_head`, `event_id`, ledger outcome, adoption
  field, complete-null-outcome), each turning its case `FAIL`.

Evidence at `5147ab8`: `bash scripts/test-run-artifact-integrity.sh reviews`
exit 0, 66 `ok:`, 0 `FAIL`; `bash scripts/test-plan-consumer-portability.sh`
`Summary: 331 passed, 0 failed`; `cmp` of the twin modules exit 0 (orchestrator
rerun).

## Traceability

- Approved spec `e798427`; approved plan and accepted addendum 001 `2802680`.
- Review `unit:U1a:1` (`ReviewU1a`, claude-opus-5-5; author model
  deepseek-v4.1-flash): 5 P2 + 3 P3.
- Fix round `fix:U1a:1`, commit `5147ab8`.
- Decision authority: user, before the U1b brief.
