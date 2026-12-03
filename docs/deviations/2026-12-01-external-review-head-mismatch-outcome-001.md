---
schema: deviation/v1
title: External review adopt head-mismatch outcome and T3 recovery path
date: 2026-12-01
status: accepted
---

# External review adopt head-mismatch outcome and T3 recovery path

## Original contract

The approved plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
gives `external-review-state.py adopt` a closed outcome set: `match`,
`unavailable`, `incomplete`, and `failed`. It says `adopt` "prints nothing else
on stdout and exits 2 on any other condition". The `local` object that `decide`
consumes has no outcome or head-relation field.

The spec requires a run with `HEAD != pr_head` to yield `blocked` with reason
`local-review-head-mismatch`, and the instruction must distinguish ahead
(push), behind (fetch and checkout), and diverged (stop and ask). Spec
Success Criterion 4 measures that case.

The plan's mutation matrix row T3 says that after a `publish-before-finalize`
interruption, the rerun first runs `compensate` and then republishes the
adoption artifact under `<adapter>-<ordinal>-adoption-<attempt>.json`.

## Discovered contradiction

1. Under the plan's contract, a head mismatch in `adopt` produces no stdout.
   A caller then builds `local` only from declared fields, and `decide` returns
   `stale` or `external-review-stuck-no-local-reviewer`, never
   `local-review-head-mismatch`. Unit review `unit:U4:1` finding
   `head-mismatch-needs-undeclared-local-fields` showed this with a
   counterexample. The plan and the spec cannot both hold.
2. `publish-before-finalize` interrupts the publisher after the target is in
   place and before the journal records ownership. The publisher's
   `compensate` operation requires the source to exist and the target to be
   absent, so it refuses this state. Unit review finding
   `t3-recovery-deviates-from-matrix` recorded the mismatch.

## Resolution

1. On `HEAD != pr_head`, `adopt` prints one JSON object with
   `outcome: head-mismatch`, `relation` (`ahead`, `behind`, or `diverged`),
   both heads, and `next` (`push`, `fetch and checkout`, or `stop and ask`).
   It publishes nothing and exits 2. `decide` accepts `local.outcome` and
   `local.head_relation`. `local.outcome: head-mismatch` returns `blocked`
   with `local-review-head-mismatch` and the remedy for the relation.
   `local.outcome: unavailable` returns `external-review-stuck-no-local-reviewer`,
   and `incomplete` or `failed` returns `local-review-incomplete`. The
   head-mismatch tests build `local` and the fetched PR head only from what
   `adopt` printed.
2. The T3 recovery reruns `publish` for the same pending source and target.
   The publisher's existing resume branch verifies the target digest against
   the pending record and records ownership. `compensate` is the recovery only
   when the staged source exists and the target is absent, which is the
   `publish-after-prepare` state of row T2. Row T9's `publish-after-final`
   leaves the target in place like row T3, so it recovers through the same
   `publish` rerun. No `-adoption-<attempt>` name is produced, because the
   original target is finalized in place and no event ordinal was allocated.
3. The plan derives `rounds` as the count of `decision=local-fallback` lines
   for the PR. Re-evaluating one completed event can log that line more than
   once, so a line count reaches the cap without three real rounds (unit
   review `unit:U5:1` finding `fallback-round-cap-counts-reevaluations`).
   `decide` counts the distinct events named by earlier `local-fallback`
   lines, excluding the current `local.event_id`; a line without an `event=`
   field counts as its own round. The cap stays at three earlier rounds.

## Observable behavior

- `adopt` has one new stdout shape, `{"outcome": "head-mismatch", "relation",
  "pr_head", "head", "next"}`, on an exit-2 path that publishes nothing.
- `decide` has one new input field pair, `local.outcome` and
  `local.head_relation`, and returns `local-review-head-mismatch`,
  `external-review-stuck-no-local-reviewer`, or `local-review-incomplete`
  from a declared outcome before it checks individual fields.
- After a `publish-before-finalize` or `publish-after-final` interruption,
  the recovery command is a `publish` rerun, not `compensate`.
- The round cap fires on the fourth distinct reviewing event, not on the
  fourth `local-fallback` line.

## Necessity

Resolution 1 is the only way to satisfy spec Success Criterion 4 through the
declared caller path. Resolution 2 uses the publisher behavior that exists;
changing `compensate` is outside this plan's file list.

## Safety and consent

Resolution 1 adds one stdout shape on an exit-2 path and blocks in every case.
It never produces `satisfied`, `waived`, or `local-fallback`. Resolution 2
finalizes only a target whose SHA-256 equals the pending record. Resolution 3
keeps the cap at three rounds and counts a malformed line as a round, so it
can only block earlier, never later. No resolution adds an outward action or
a new consent point. The plan names the user as the owner of plan deviations,
so this addendum stays `status: proposed` until USER approval at the Ship gate
of the review-fallback-and-probe-gates loop.

## Verification changes

- Success and forced failure, head mismatch: cases `head-mismatch-ahead`,
  `head-mismatch-behind`, and `head-mismatch-diverged` run `adopt` on a
  fixture whose `HEAD` differs from the shimmed PR head, assert the printed
  shape, exit 2, and no published artifact, then feed that output to `decide`.
- Declared outcome: case `declared-incomplete-outcome` asserts
  `local-review-incomplete` for an exit-0 run whose finding count disagrees.
- Round cap: cases `round-cap`, `round-cap-counts-events`, and
  `round-cap-excludes-current-event` cover a fourth event, repeated lines
  for one event, and the current event's exclusion.
- Recovery: `evidence/U4/T3-forced-failure-4.md` records the interrupted
  post-state (target present, staged source absent, pending set), the
  refused `compensate` precondition, and a `publish` rerun that clears
  `pending` and owns the target at its digest.
- Headless: both resolutions run without a prompt; no case needs input.

## Traceability

- Review events: `unit:U4:1` findings `head-mismatch-needs-undeclared-local-fields` and `t3-recovery-deviates-from-matrix`; `unit:U4:2` findings `declared-local-outcome-ignored-except-head-mismatch` and `deviation-addendum-misstates-t9-compensate`
- Fix events: `fix:U4:1`, `fix:U4:2`
- Implementation: `skills/shipping/scripts/external-review-state.py`
- Regression harness: `scripts/test-external-review-fallback.sh`
- Publisher resume branch: `skills/implementing/scripts/phase_artifact_core.py` `publish`
