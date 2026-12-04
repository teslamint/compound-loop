---
schema: deviation/v1
title: verify-re-review withholds a fixed row a later re-review reports again
date: 2026-12-04
status: accepted
---

# verify-re-review withholds a fixed row a later re-review reports again

## Original contract

Spec `docs/specs/2026-12-03-verify-re-review-operation-design.md`, Check "Fixed set": `fixed` equals fingerprints in the source
event's sealed inventory that are absent from the verified event's sealed
inventory. Check "Rows" renders a disposition row for each fingerprint in
`fixed`. Neither check consults an event younger than the verified event.

Interface: a success line carries exactly `event`, `fixed`, `progress_path`,
`source_event`, `state`, and `still_present`.

Addendum `docs/deviations/2026-12-03-verify-re-review-coderabbit-005.md`, item on examining owned entries: whether an owned entry
belongs to `reviews/events/` is decided by directory identity, and a symbolic
link in scope blocks with `review-event-integrity`.

## Discovered contradiction

CodeRabbit's second review recorded in `docs/reviews/2026-12-03-pr53-coderabbit-review.md` reproduced a ledger whose
oldest event is actionable [`fp-a`], whose middle re-review is clean, and whose
youngest re-review is actionable [`fp-a`] again. Verifying the stale middle
event wrote `fp-a` as fixed, although the youngest re-review reports the
finding again. The certificate disagreed with the newest evidence.

Its symlink finding showed a complementary hole in the directory-identity
rule: when the last path component is a symbolic link to a foreign wrapper
inside `reviews/events/`, the leaf escaped the resolution walk, so the alias
could be mistaken for an out-of-scope entry.

Smaller findings noted localized defects: a helper called the private
constructor directly; an indented row after `finding_dispositions: []` or
`review_events: []` was silently ignored; and permission cases returned early
as root while still printing `ok:`.

## Necessity

Without the superseded filter, `verify-re-review` can certify a repair that a
younger, authoritative re-review contradicts. Permissive certification forces
the orchestrator to distrust certificates or rescan younger results by hand.

Making every owned symbolic link fatal closes the leaf-resolution hole without
extending the resolution walk. The publisher never creates a symlinked owned
entry, so a compliant ledger cannot trip it.

## Observable behavior

1. **Per-fingerprint supersession (changes Check "Fixed set" and the
   interface).** Before planning rows, for every fingerprint in the computed
   `fixed` set the command examines every complete event of the same kind and
   subject with a higher ordinal than the verified event, wherever it appears
   in the ledger, not only in the backwards chain. Inventories come from each
   such younger event's sealed result. A fingerprint any younger event reports
   is withheld: no row is rendered or replaced for it.
   - Successful output gains one more key, `superseded`, holding the sorted
     withheld fingerprints. `fixed` now means the rows actually written or
     already present.
   - If every candidate is superseded, the command exits zero with
     `state: none-fixed`, an empty `fixed`, the superseded list, and a
     byte-identical ledger.
   - If some candidates remain, they are written normally with
     `state: verified`. With source inventory [`fp-a`, `fp-b`], a clean middle
     re-review, and a youngest re-review reporting only `fp-a`, the output is
     `fixed: ["fp-b"]`, `superseded: ["fp-a"]`, and only `fp-b`'s row is
     written.
   - A younger event that reports none of the candidates does not interfere; a
     stale catch-up still returns `verified`. The replay path returns
     `state: unchanged`, and the regression replacement path is unchanged.
   - The diagnostic set stays closed and unchanged: supersession filters, it
     never blocks.
2. **Every owned symbolic link blocks (tightens addendum `docs/deviations/2026-12-03-verify-re-review-coderabbit-005.md` for
   symlinks).** During the journal scan, an owned entry whose `lstat` reports a
   symbolic link exits with
   `review-event-integrity: owned result is a symbolic link: <relative>`,
   regardless of whether the entry's ancestors lie inside `reviews/events/`.
   Link targets are not read. Foreign-looking non-regular, unreadable, and
   boundary-crossing entries keep the earlier inside-versus-outside treatment.
3. **Correct helper construction.** `sealed_result()` delegates to
   `_Checker(repo, root, Ledger(""), journal)` instead of allocating it through
   `__new__`. Every CLI path behaves as before.
4. **Empty-list continuity.** An inline `[]` for `finding_dispositions` or
   `review_events` followed by a line that starts with a space exits with
   `progress-invalid`; a following top-level key remains accepted.
5. **Honest skip accounting.** Permission-denied cases raise `CaseSkipped`
   instead of returning, so they no longer masquerade as executed successes.
   The reviews-group runner prints a final `skipped: <n>` tally beside the
   unchanged `ok:` lines.

Safety and consent boundaries are unchanged: no new file, field, diagnostic,
credential, network, or outward action is added, and superseded fingerprints
stay visible to the operator through the new key.

## Verification changes

Measured on macOS after the fix:

- `bash scripts/test-run-artifact-integrity.sh reviews` — 98 `ok:` lines,
  0 `FAIL` lines, final `skipped: 0`.
- `bash scripts/test-plan-consumer-portability.sh` — 331 passed,
  0 failed.

Added cases:

- `vrr_superseded_rereview` — the review's exact chain; verifying the stale
  middle event exits zero with `state: none-fixed`, `superseded: ["fp-a"]`,
  and a byte-identical ledger.
- `vrr_superseded_partial` — the [`fp-a`, `fp-b`] / [`fp-a`] chain writes only
  `fp-b` and reports `fixed: ["fp-b"]`, `superseded: ["fp-a"]`.
- `vrr_sealed_result_helper` — calls `sealed_result()` through both module
  copies on a valid published chain event and asserts `("clean", [])`.
- `vrr_inline_empty_then_rows` — smuggling a rendered row under
  `finding_dispositions: []` exits with `progress-invalid` and leaves the
  ledger untouched.
- `vrr_events_leaf_symlink_alias` — an owned leaf symlink pointing at a
  wrapper parked in `reviews/events/` exits with
  `owned result is a symbolic link: reviews/other/dup-unit-U1-2.md`.

Kept green: `vrr_regressed_finding`, `vrr_replay_unchanged`,
`vrr_events_symlink_alias`, and `vrr_unreadable_owned_result_outside_events`.

Negative controls turned their case red, then were restored in both module
copies: emptying the superseded filter broke `vrr_superseded_rereview`;
conditioning the symlink block on the inside test again broke
`vrr_events_leaf_symlink_alias`; removing the inline-empty boundary guard broke
`vrr_inline_empty_then_rows`.

Traceability:

- CodeRabbit second review: `docs/reviews/2026-12-03-pr53-coderabbit-review.md`, findings labelled A, C, D, E, F.
- Concurrency gap kept out of scope: `docs/deviations/2026-12-04-verify-re-review-concurrent-writers-006.md`.
- Decision authority: user, 2026-12-04 (blocking question: per-fingerprint
  supersession carried in a new `superseded` key rather than a whole-run block,
  and every owned symlink blocks regardless of ancestry).
