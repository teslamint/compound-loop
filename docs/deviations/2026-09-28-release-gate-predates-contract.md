# This Release's Review Gate Predates Its Own Replay Contract

## Original contract

`skills/shipping/SKILL.md:98`: "Shipping proceeds toward push only after a clean final or standalone `review_gate` names the current exact head."
`skills/reviewing/SKILL.md:49`: the phase gate is written only through `review-event-integrity.py set-gate`, which repeats every acceptance check of `replay-evidence.py verify`.
The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 786: "The named row owner supplies raw observations to the existing publisher and the applicable approval event's generation."
Plan line 787: "Unit and transition IDs index records inside that generation; they do not mandate separate evidence files for every task or matrix cell."

## Discovered conflict

This release cannot write its own `review_gate`.

- The run ledger names a plan, so `review-event-integrity.py:408` sets `requirements_source: plan` for every event it allocates.
- The plan frontmatter says `date: 2026-09-22`. The claim-inventory contract starts on 2026-09-23 (`evidence_contract.py:42`).
- `evidence_contract.py:245-246` blocks such a plan with `historical-uncertified`.
  `skills/reviewing/schemas/replay-evidence.md:141` states the same rule: "A plan dated before 2026-09-23 without an inventory is `historical-uncertified`: it stays readable but cannot certify replay."
- The plan body is sealed, so no inventory can be added to it.
- A separate no-plan ledger binds one harness-owned `caller-requirements/v1` record per event.
  Each row's claim statement is the whole text of a committed file (`replay-evidence.md:144`), so every claim needs its own statement file.
  `docs/deviations/2026-09-22-minimal-gate-evidence.md` forbids project-authored evidence files of that kind.

The final branch review (round 1, requirements lane) also reported the T0 to T20 observations as absent.
Plan line 787 places those observations in an approval event's generation, and no such event can be certified for this plan.

## USER decision

On 2026-09-28 the USER chose to use the multi-lane final branch review as this release's Review gate.
The rejected alternative was a separate no-plan standalone ledger, which needs one committed statement file per claim.

## Observable behavior

- The run ledger keeps `review_gate` empty for this release.
- The Review phase is clean only when a lane re-review of the final head reports no P0, P1, or P2 finding.
  Each round's lane reports are kept under `.release-loop/runs/reproducible-evidence/reports/final-review-r<N>-*.json`.
- The Ship phase skips `verify-gate` for this release only.
  It requires instead that the clean lane re-review names the exact current `HEAD`, and that `bash scripts/validate.sh` passes on that head.
- Matrix proof for T0 to T20 is the `matrix` aggregate in `scripts/test-reproducible-evidence.sh`, which `scripts/validate.sh` runs for all six outcomes of each row.
  No generation holds those observations.
- This exception applies only to this plan. A plan dated 2026-09-23 or later still needs a certified `review_gate`.

## Consequences

The release carries no replay certification of its own claims; its evidence is the lane reviews and the validation output.
The first plan dated on or after 2026-09-23 exercises the full gate path.
