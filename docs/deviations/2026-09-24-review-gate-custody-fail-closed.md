# Review Gate Fails Closed Until the Custody Anchor Exists

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Its implementation work packet assigns transition T17 (`set-gate`) to U2.3.
T17 success persists `review_gate {event_id, head}` for an accepted exact final or standalone event.
The U2 command table also requires `set-gate` and `verify-gate` to check "valid observer authority" and a "matching restored generation".

## Discovered conflict

The plan's custody rules (lines 272-285) forbid ordinary publication of authority records.
They require an independent custody anchor that the verifier reads outside the generation.
They state that local object existence alone yields `blocked: custody-unproved`.
U4 owns the privileged publisher, the generation store, and the anchor (work packet: U4 owned files and outputs).
Before U4, the only U2.3 evidence is an ordinarily published authority file and a local restored copy.
Accepting those bytes would let any caller of the ordinary publisher forge acceptance.

## USER decision

On 2026-09-24 the USER chose to keep the gate fail-closed and to finish T17 success in U4.
The alternative was to implement U4's anchor verification before U2.3.

## Observable behavior

`set-gate` and `verify-gate` run every local check first.
These checks cover event state, kind, clean outcome, exact head, terminal dispositions, bound manifest, authority record, human approval, and restored copies.
After all checks pass, both commands block with `custody-unproved` and write nothing.
No `review_gate` is persisted in U2.3, and `gate-absent` is unreachable.
`complete` adopts an owned authority record only when the live observer re-seals identical bytes.

## Verification changes

- T17 success: all local checks pass, the result is `custody-unproved`, and the `review_gate` bytes stay unchanged.
- T17 forced failure, rerun, and abort: the `before-gate-replace` boundary is never reached, and no ledger write occurs.
- T17 headless: human-class events without consumed approval still block `approval-required` before custody.
- U4 must connect anchor verification, persist `review_gate`, and prove T17 success and rerun with all six outcomes.

## Traceability

The USER directive in this session governs this deviation.
The approved plan and work packet stay unchanged as historical authority.
U2.3 records the fail-closed state; U4 carries the remaining T17 obligation.

## Resolution in U4

U4 adds `skills/implementing/scripts/evidence_store.py` and connects the gate to it.
The gate reads the custody anchor from the live `refs/notes/compound-loop-evidence` ref only.
It reads the durable bundle from the closed custody profile in local Git config only.
With a matching anchor and restored generation, `set-gate` persists `review_gate {event_id, head}`.
`verify-gate` requires that stored gate and writes nothing.
Without an anchor, both commands still block with `custody-unproved` and write nothing.
Ordinary publication can no longer write `reviews/authority/`; only `complete` publishes there.
T17 now proves all six outcomes, including success and rerun, in `event-authority-matrix.test.py`.
