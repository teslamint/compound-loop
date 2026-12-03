---
schema: deviation/v1
title: Units U5 and U6 implemented without published briefs
date: 2026-12-01
status: proposed
---

# Units U5 and U6 implemented without published briefs

## Original contract

The approved plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
runs through the `implementing` skill. Its per-unit step 1 writes the unit's
full text to `<artifact_root>/.tmp/U<N>-brief.tmp` and publishes it to
`<artifact_root>/briefs/U<N>-brief.md` before dispatch. The final branch
review runs `probe-gate.py audit --all`, and an `unbriefed` row blocks a
clean review until a deviation addendum records it.

## Discovered contradiction

The release-loop orchestrator implemented U6 (`af9b195`) and U5 (`0b46be9`)
itself instead of dispatching an implementer. It logged
`implement: U<N> dispatched ... gate=pass` for both units but published no
brief. `probe-gate.py audit --all` at `987472e` reports U5 and U6 as
`unbriefed`; U1 to U4 report `pass`.

## Resolution

Record the breach here. Do not publish briefs after the fact, because a brief
written now would claim an order that did not happen. The unit text that a
brief would have carried is the approved plan section for each unit, which
the unit reviewers received directly:

- U5: plan section for Unit 5, reviewed in `unit:U5:1` and re-reviewed in
  `unit:U5:2` (clean).
- U6: plan section for Unit 6, reviewed in `unit:U6:1` (clean).

## Observable behavior

None. The shipped files are the same as a briefed dispatch would produce; the
missing artifacts are run-local process records under the gitignored
`.release-loop/` tree.

## Necessity

A brief exists so a dispatched worker reads one unit's requirements and not
the session history. No worker was dispatched for U5 or U6, so the brief had
no reader. The `unbriefed` audit row still fires, and only an addendum clears
it.

## Safety and consent

No outward action and no new consent point. Each unit had an independent
reviewer subagent that checked the commit against the plan's Acceptance
section. The plan names the user as the owner of plan deviations, so this
addendum stays `status: proposed` until USER approval at the Ship gate of the
review-fallback-and-probe-gates loop.

## Verification changes

- `probe-gate.py audit --all` keeps reporting U5 and U6 as `unbriefed`; the
  final branch review reads this addendum as the record that clears both rows.
- The U5 Acceptance greps and the U6 acceptance counts were rerun by the unit
  reviewers and are recorded in the sealed review events.

## Traceability

- Audit: `python3 skills/implementing/scripts/probe-gate.py audit --all` at `987472e`
- Ledger lines: `implement: U6 dispatched` (2026-12-01T05:59:59Z) and
  `implement: U5 dispatched` (2026-12-01T06:05:50Z)
- Review events: `unit:U5:1`, `unit:U5:2`, `unit:U6:1`
- Rule: `skills/implementing/SKILL.md` section Final branch review, audit paragraph
