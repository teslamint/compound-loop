# Same-Account Writers Are Outside the Certification Claim

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 175: "The harness observer writes selected gate state outside the producer's writable artifact surface; ordinary publisher targets cannot mint it."
Plan line 176: "If the harness cannot separate that authority surface, live human certification is unavailable and blocks."
Plan line 177: "This excludes attacks by the trusted orchestrator, host administrator, or a writer replacing all trust configuration."
Plan line 284: "This relies on the approved trusted-custody prerequisite, not owner-name strings; if producer write exclusion cannot hold, certification is unavailable."
Spec line 81: "A repository writer who can replace all code and trust configuration is outside the cryptographic authenticity claim."

## Discovered conflict

The U7 security review (finding `RE-P1-authority-forgery`) showed a same-account forgery.
A process that runs as the operator's OS account can write the ledger, the publisher journal, the evidence ref, and `.git/config`.
It can also load a hand-written observer object into the operation functions.
With those writes it can produce an `accepted` verdict, including a consumed human approval.
The code never tests whether such a writer exists, so it always offers certification.

Plan line 284 can be read two ways.
Read at the OS level, no same-account agent session has write exclusion, so certification is never available.
Read at the publisher level, the ordinary publisher and CLI cannot mint authority, and direct writes to trust state are "replacing trust configuration" (line 177).

## USER decision

On 2026-09-27 the USER chose to state the boundary and fix the documents.
The rejected alternatives were:
- Sign custody anchors with an operator SSH key and verify them against allowed signers outside the repository.
- Follow the OS-level reading, so `verify` always returns `historical-uncertified`.

## Observable behavior

- Write exclusion means publisher-level exclusion.
  `phase-artifact-integrity.py publish` and every packaged CLI refuse the authority namespace and anchors.
  Their existing tests stay the proof.
- A process that writes trust state directly, or that supplies its own observer object, is a writer replacing trust configuration.
  The certification claim does not cover it.
- `accepted` means that the packaged operations, called by the trusted orchestrator, observed each bound step.
  It is not proof against a hostile process running as the same account.
- `skills/reviewing/schemas/replay-evidence.md` states this boundary where it describes `observer-authority/v1`.
- ADR 0001 stays unchanged.
  Its sentence "Privileged authority records stay separate from producer-writable evidence" is true at the publisher level.

## Carry-forward

ROADMAP records signed custody anchors as the path to a same-account authenticity claim.
