# 1. Preserve replay evidence on existing review events

## Status

Accepted

## Context

Planning and review acceptances need evidence that a fresh verifier can restore and replay.
Compound-loop already has review events, sealed review results, a publisher ownership journal, and exact-head review gates.
The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
`docs/deviations/2026-09-22-minimal-gate-evidence.md` forbids project-authored evidence files and evidence-generation plans.
A second place to record authority would let two records disagree about the same acceptance.

## Decision

Each approval event keeps its existing review-event identity in the progress ledger.
The harness derives one canonical `replay-manifest/v1` per event from committed source, captured materials, and the actual diff.
`evidence_contract.py` publishes that manifest and its materials through the existing phase publisher.
Plans dated on or after 2026-09-23 carry one claim-inventory table: ID, statement, layer, obligation, owner, gate, and reviewer class.
The origin spec requires new plans to give IDs to each criterion and verification obligation, so this table records requirements, not evidence steps.
The planning skill writes it; consuming projects add no evidence section. Older plans without it are `historical-uncertified`.
The manifest binds the event ID, full baseline and head, source inventory digest, materials digest, requirements, and reviewer class.
Requirement classes come only from the committed source or a publisher-owned `caller-requirements/v1` record.
Durable custody uses one separate evidence ref, `refs/notes/compound-loop-evidence`, and never moves the reviewed branch.
Privileged authority records stay separate from producer-writable evidence.

## Rejected alternatives

- A parallel authority store or a second review-event lifecycle. It duplicates state that the ledger already owns.
- Project sidecars, receipts, approval JSON, or evidence-generation plans in consuming repositories. The deviation forbids them.
- A manifest that selects its own requirements or reviewer class. It would allow a silent downgrade from human to agent review.
- One manifest per worker task. Evidence granularity follows the approval event, not task decomposition.

## Consequences

Event operations (U2), custody (U4), replay (U5), and consumer gates (U6) all read the same manifest.
A change to source, materials, inventory, requirements, or reviewer class needs a new event.
Historical events without a manifest stay readable but uncertified.
The plan claim table and the caller-requirements record become the only inputs that set reviewer classes.
