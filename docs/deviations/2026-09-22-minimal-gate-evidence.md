# Minimal Gate Evidence Without Project Sidecars

## Original contract

The approved specification is `docs/specs/2026-09-22-reproducible-evidence-design.md`.
Its Materials section requires tracked `evidence/<subject>/` files in consuming repositories.
Its Issue 37 contract requires a project-owned machine-readable verification receipt.
Preserve that approved specification unchanged as historical authority.

## Discovered conflict and directive

The USER now requires minimal evidence per approval boundary and no additional project-authored evidence files.
This supersedes the two placement and authorship requirements above, not their integrity or replay obligations.
The USER requested a plan revision, not production implementation or final plan approval.

## Necessity

Project sidecars duplicate existing source, test, and runner information and distribute generic custody work into each project.
Reducing file count alone cannot establish observation provenance, independent review, or actual human approval.
Move collection and binding into compound-loop rather than remove those checks.

## Observable behavior

Compound-loop builds one canonical manifest per existing approval event from existing source, commands, and actual observations.
Claim inventory, material inventory, and changed-verification coverage become manifest sections, not project-authored sidecars.
The source remains authoritative for requirements and reviewer classes; the generated manifest cannot weaken either.
Capture additional replay recipes in harness-owned storage when existing commands are insufficient; do not require project evidence scripts.
Ambiguous requirements block for clarification, never trigger fabricated predicates or mandatory project sidecar creation.

Reuse existing event ledgers, sealed review results, and separate trusted authority records.
Do not merge producer observations with privileged approval authority to reduce file count.
Store required raw bytes once by content identity using existing Git custody.
Bind every execution occurrence, command, outcome, and author separately even when bytes are shared.
Each approval event references one complete immutable generation; work-item completion does not create another evidence lifecycle.
New or changed approval events retain fresh execution obligations; byte reuse never means execution reuse.

The project source tree gains zero evidence-only files or evidence-only commits.
Compound-loop may write its existing scoped runtime state and evidence ref without moving the reviewed branch.
Existing project test outputs remain ordinary outputs; the harness captures required bytes before they disappear.
All final references must resolve without scratch paths or the author's worktree.
No migration, deletion, pruning, or recertification of existing evidence is authorized.

## Safety and consent boundaries

Human approval remains an actual correlated native response, never a generated JSON assertion.
Independent review, isolation, exact-head binding, immutable history, and trusted custody remain mandatory.
Provider calls, new clients, installation, and outward publication retain their separate consent requirements.
Unresolved, unknown, unavailable, or interrupted outcomes cannot advance approval.

## Verification changes

- Success: accept a boundary using existing project sources and commands with zero new project evidence files.
- Forced failure: remove a required raw object or interrupt publication; acceptance blocks with owned partial state preserved.
- Rerun: unchanged same-event retry reuses canonical metadata without another summary or evidence set.
- Compensation: preserve the old generation and competing writer; never erase historical bytes or unowned files.
- Headless: human-required acceptance blocks without a real response; no synthetic approval file substitutes.
- Cancellation: retain bounded failure and cancellation observations in the event's existing custody.
- Granularity control: splitting identical work into more worker tasks does not add manifests, sidecars, or repeated summaries.
- Byte-sharing control: identical output bytes share storage while distinct execution observations remain distinguishable.
- Restoration: remove original scratch state, fetch the evidence ref, and restore all required bytes independently.

## Traceability

The USER directive in this session governs this revision.
Update the draft plan and its twenty-item assignment packet; keep U1-U7 and all twenty-one transition obligations.
U3 owns collection and manifest sections; U4 owns storage reuse; U5 owns raw capture; U6 owns consumer integration.
U1 defines the controls and U7 proves the complete zero-sidecar workflow.
Production tests have not run because production implementation remains unapproved.

## USER clarification: no project evidence-generation plans

Consuming projects provide neither separate evidence files nor evidence-generation plans.
This includes evidence-specific sections or checklists added to existing project plans.
Compound-loop derives collection, preservation, and replay procedures from existing project information.
Missing requirements or commands may need clarification; the project does not design the evidence workflow.
The zero-sidecar acceptance control must also pass without a project-authored evidence-generation plan.
