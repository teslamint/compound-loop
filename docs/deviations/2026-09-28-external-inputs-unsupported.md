# External Replay Inputs Are Unsupported

## Original contract

The approved spec is `docs/specs/2026-09-22-reproducible-evidence-design.md`.
Spec line 129: "External/private input records include digest, safe retrieval, authorized verifier access, owner, and retention deadline."
Spec line 252: "External expiry or unavailability blocks current acceptance, even when historical results remain readable."
Spec line 311 (SC5): "Measured by: mutate each bound dependency, expire external retention, and remove external input before its deadline; each blocks and prior records remain byte-identical."
The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 133: "External prerequisites must have verified retrieval and a declared support lifetime. Unavailable dependencies block current acceptance."
Plan line 289: "Recheck actual dependency availability and external deadlines on every acceptance or same-event reuse."

## Discovered conflict

The final branch review (round 1, requirements lane) found that no external input record exists.
`skills/implementing/scripts/evidence_contract.py:529` accepts only the material kinds `owned` and `git`.
A manifest that names any other kind blocks with `manifest-shape`.
So the code has no retrieval, owner, or deadline fields, and no gate rechecks external availability.
The review found no deviation that removed this obligation.

## USER decision

On 2026-09-28 the USER chose to narrow the scope with this deviation.
The rejected alternative was to add an external material kind with retrieval, owner, and deadline fields and a recheck in `verify`.

## Observable behavior

- A replay material is either repository-owned bytes (`owned`) or a committed Git object (`git`).
- A manifest with any other material kind blocks with `manifest-shape`. No external input can reach acceptance.
- SC5 holds for bound owned and Git dependencies: a changed dependency invalidates current acceptance, and historical records stay byte-identical.
- The SC5 measurements that expire external retention or remove an external input have no subject, because no external input can be bound.
- A claim that needs an external or private input cannot be certified. Its author must first capture the bytes as owned material.

## Consequences

The ROADMAP carry-forward row "External replay inputs are unsupported" owns the follow-up.
A future external material kind must record digest, safe retrieval, verifier access, owner, and deadline, and must recheck availability at each gate.
