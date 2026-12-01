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
   with `local-review-head-mismatch` and the remedy for the relation. Tests
   feed `decide` only from what `adopt` printed.
2. The T3 recovery reruns `publish` for the same pending source and target.
   The publisher's existing resume branch verifies the target digest against
   the pending record and records ownership. `compensate` remains the recovery
   only when the source exists and the target is absent (rows T2 and T9). No
   `-adoption-<attempt>` name is produced, because the original target is
   finalized in place and no event ordinal was allocated.

## Necessity

Resolution 1 is the only way to satisfy spec Success Criterion 4 through the
declared caller path. Resolution 2 uses the publisher behavior that exists;
changing `compensate` is outside this plan's file list.

## Safety and consent

Resolution 1 adds one stdout shape on an exit-2 path and blocks in every case.
It never produces `satisfied`, `waived`, or `local-fallback`. Resolution 2
finalizes only a target whose SHA-256 equals the pending record. The
release-loop orchestrator approved both at the fix-round AUTO gate for
`fix:U4:1` on 2026-12-01.

## Traceability

- Review event: `unit:U4:1` findings `head-mismatch-needs-undeclared-local-fields` and `t3-recovery-deviates-from-matrix`
- Fix event: `fix:U4:1`
- Implementation: `skills/shipping/scripts/external-review-state.py`
- Regression harness: `scripts/test-external-review-fallback.sh`
- Publisher resume branch: `skills/implementing/scripts/phase_artifact_core.py` `publish`
