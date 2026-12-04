---
schema: deviation/v1
title: verify-re-review withholds a fixed row the newest re-review still reports
date: 2026-12-04
status: accepted
---

# verify-re-review withholds a fixed row the newest re-review still reports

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

1. **Newest-re-review supersession (changes Check "Fixed set" and the
   interface).** Before planning rows, the command determines the newest
   complete event of the same kind and subject by ordinal, across every ledger
   event rather than only the backwards chain or only events mentioning a
   candidate. Only that newest event's sealed inventory participates. If it
   reports a candidate fingerprint, no row is rendered or replaced for it,
   unless an existing row is already byte-equal to the row this command would
   render for the verified event: that lawful replay row stays and is never
   withheld. An intervening younger event that is not the newest no longer
   hides a fingerprint the newest re-review has retired.
   - The governing event is the newest complete re-review of the same kind and
     subject, skipping a blocked one with no findings; a byte-equal replay is
     never withheld. A blocked review that reports findings therefore governs
     like any other, while a blocked review with an empty sealed inventory
     certifies nothing, so the nearest qualifying older re-review governs
     instead. Governance reads each prospect's sealed outcome and inventory,
     so a ledger outcome that disagrees with its sealed result blocks with
     `review-event-integrity`.
   - Successful output gains one more key, `superseded`, holding the sorted
     withheld fingerprints. `fixed` now means the rows actually written or
     already present.
   - If every candidate is withheld, the command exits zero with
     `state: none-fixed`, an empty `fixed`, the superseded list, and a
     byte-identical ledger.
   - If some candidates remain, they are written normally with
     `state: verified`. With source inventory [`fp-a`, `fp-b`], a clean middle
     re-review, and a newest re-review reporting only `fp-a`, the output is
     `fixed: ["fp-b"]`, `superseded: ["fp-a"]`, and only `fp-b`'s row is
     written.
   - When the newest re-review reports none of the candidates, a stale catch-up
     writes or honours its rows as before and returns `verified` or
     `unchanged`. A row already resolved by that newest event is honoured as
     well, so a replay of an older re-review after a later regression fix
     returns `unchanged` with the fingerprint outside `superseded`.
   - Choosing the governing event introduces no diagnostic of its own, but it
     reads each prospect's sealed result through the same checker, so a ledger
     outcome that disagrees with its sealed result blocks with
     `review-event-integrity`. Reading a governing event's sealed result can
     equally block with that diagnostic when the result is missing or damaged;
     that block is intentional and fail-closed, so an unreadable governor can
     never license a premature fix.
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

Safety and consent boundaries are unchanged: no new file, ledger field, diagnostic,
credential, network, or outward action is added, and superseded fingerprints
stay visible to the operator through the new key.

## Verification changes

Measured on macOS after the fix:

- `bash scripts/test-run-artifact-integrity.sh reviews` — 104 `ok:` lines,
  0 `FAIL` lines, final `skipped: 0`.
- `bash scripts/test-plan-consumer-portability.sh` — 331 passed,
  0 failed.

Contract text gained the same supersession sentence and the owned-symlink
statement in `skills/reviewing/SKILL.md`, `skills/implementing/SKILL.md` step
eight, `skills/reviewing/references/merge-pipeline.md`,
`skills/release-loop/references/progress-schema.md` Rules, and
`docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md`
rule four. The progress-schema `## Rules` pin was rehashed with the conformance
script's `section_text` hashing for both dependent clauses, and
`source_generation` was recomputed into `baseline-policy.json` and
`corpus.json`. `test-release-loop-conformance.sh` `static`, `fixture`, and
`gate` all exit zero; static reports
`source_generation=5ba22e2d5ed854bb209697909c2b321e61bfa956b2de8c02db738202db98ef58`.

Added cases:

- `vrr_superseded_rereview` — the review's exact chain; verifying the stale
  middle event exits zero with `state: none-fixed`, `superseded: ["fp-a"]`,
  and a byte-identical ledger.
- `vrr_superseded_partial` — the [`fp-a`, `fp-b`] / [`fp-a`] chain writes only
  `fp-b` and reports `fixed: ["fp-b"]`, `superseded: ["fp-a"]`.
- `vrr_superseded_blocked_newest` — the review's exact chain extended with a
  fourth, blocked event carrying an empty inventory; verifying the stale
  middle event skips the blocked newcomer, observes that the third event still
  reports `fp-a`, and exits zero with `state: none-fixed`,
  `superseded: ["fp-a"]`, and a byte-identical ledger.
- `vrr_superseded_blocked_with_findings` — a blocked newest review that still
  reports `fp-a` as P1 governs like any other; verifying the stale middle
  event exits zero with `state: none-fixed`, `superseded: ["fp-a"]`, and a
  byte-identical ledger.
- `vrr_superseded_blocked_outcome_mismatch` — flipping the third event's ledger
  outcome to `blocked` while its sealed result says `actionable` makes
  governance read the sealed result and block with `review-event-integrity:
  ledger outcome disagrees with the sealed result: unit:U1:3`, leaving the
  ledger byte-identical.
- `vrr_superseded_replay_after_regression` — verifies the settling event of an
  actionable/clean/actionable/clean chain, then replays the stale middle
  re-review. The newest event reports no finding, so the replay is
  `unchanged`, its row stays, `superseded` is empty, and the ledger is
  byte-identical; the earlier any-younger-event rule instead returned
  `none-fixed`.
- `vrr_superseded_replay_protected` — with a lawful row resolved by the
  replayed event and a newest re-review that reports the fingerprint again,
  the byte-equal replay row is never withheld: `state: unchanged`, the row
  stays, and `superseded` is empty.
- `vrr_sealed_result_helper` — calls `sealed_result()` through both module
  copies on a valid published chain event and asserts `("clean", [])`.
- `vrr_inline_empty_then_rows` — smuggling a rendered row under
  `finding_dispositions: []` exits with `progress-invalid` and leaves the
  ledger untouched.
- `vrr_inline_empty_review_events_then_rows` — placing an indented event-shaped
  line directly after `review_events: []` exits with `progress-invalid` and
  leaves the ledger byte-identical.
- `vrr_events_leaf_symlink_alias` — an owned leaf symlink pointing at a
  wrapper parked in `reviews/events/` exits with
  `owned result is a symbolic link: reviews/other/dup-unit-U1-2.md`.

Kept green: `vrr_superseded_rereview`, `vrr_superseded_partial`,
`vrr_regressed_finding`, `vrr_replay_unchanged`, `vrr_events_symlink_alias`, and
`vrr_unreadable_owned_result_outside_events`.

Copies were restored after each control. Making the blocked skip unconditional
again broke `vrr_superseded_blocked_with_findings`. Reading the ledger outcome
and inventory instead of the sealed result broke
`vrr_superseded_blocked_outcome_mismatch` only after its ledger event was given
an empty inventory: with the ledger inventory still listing `fp-a`, the skip
never applies and the case passed under that mutation (found by
`final:branch:9`, rerun by the orchestrator).
Earlier controls: emptying the superseded filter broke `vrr_superseded_rereview`;
letting a blocked event participate in governing selection broke
`vrr_superseded_blocked_newest`; restoring the any-younger-event rule broke
`vrr_superseded_replay_after_regression`; conditioning the symlink block on
the inside test again broke `vrr_events_leaf_symlink_alias`; deleting the
`finding_dispositions: []` indented-row guard broke `vrr_inline_empty_then_rows`;
and deleting the corresponding `review_events: []` guard broke
`vrr_inline_empty_review_events_then_rows`.

Traceability:

- CodeRabbit second review: `docs/reviews/2026-12-03-pr53-coderabbit-review.md`, findings labelled A, C, D, E, F.
- Concurrency gap kept out of scope: `docs/deviations/2026-12-04-verify-re-review-concurrent-writers-006.md`.
- Gap kept out of scope (CodeRabbit third review of `7589c39`: one Major on the
  release-loop copy, one Minor on the implementing copy): the owned-result duplicate check covers only the verified
  chain, so a duplicate owned result for the governing newest event is not
  checked. Reproduced by the orchestrator on both CLIs: ledger `:1 [fp-a]`,
  `:2 []`, `:3 []` plus a second owned result for `:3`; verifying `:2` returns
  `verified` with no `review-event-conflict`. Exploiting it needs write access
  inside the run folder, as with deviations 004 and 006. The user chose to
  defer it (blocking question, 2026-12-04); a ROADMAP P2 row tracks the fix.
- Decision authority: user. The user approved fixing CodeRabbit findings A, C,
  D, E and F (blocking question, 2026-12-04). The per-finding `superseded`
  rule, the blocked-with-no-findings skip, and blocking every owned symlink
  are the orchestrator's designs; the user accepted them at the PR before
  merge (blocking question, 2026-12-04).
