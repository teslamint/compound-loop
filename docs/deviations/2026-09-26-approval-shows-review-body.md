# USER Approval Shows the Review It Approves

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Its command table defines `present-approval` as: "Present the exact issued request through the actual native USER interface."
The issued request binds the event, reviewed head, requirements, human requirements, and manifest.
The spec (Issue 37, AC6) states: "Human approval binds reviewer, baseline/head, requirements, and manifest."
Neither text requires the approval screen to show the reviewer's result.

## Discovered conflict

In the U6 live E2E batch on 2026-09-26, the USER approved an OMP chain without seeing its review.
All three native approval surfaces showed only the request:
- OMP ask: "Approve review event <id> for manifest <sha>?"
- Claude and Codex forms: the event, request SHA-256, challenge, and request JSON.

A USER who cannot read the review cannot give a first-hand semantic judgment.
The approval then certifies a request, not the reviewer's result.

## USER decision

On 2026-09-26 the USER chose to fix the approval screen before the Codex and Claude live runs.
The alternatives were to proceed with the review shown only in chat, or to stop the live runs.

## Observable behavior

- `ObserverSession.present_user` finds the one live worker for the request's event with an observed returned body.
  It passes those exact bytes to the transport's `ask_user(payload, review)`.
- With no such worker, it refuses `approval-review-unobserved`, and no native question opens.
- Every native surface shows the review body verbatim and its SHA-256 before the request.
- The observed answer keeps the presented body digest in memory.
  `seal_authority` refuses `authority-unobserved` when the sealed worker body differs from the presented body.
- Persisted schemas, the approval request, receipts, and the observer authority record do not change.

## Verification changes

- native-session: approval without an observed body refuses before the transport; the presented bytes equal the worker body; a seal for a different body refuses.
- native-claude, native-codex, native-omp: the native question or form contains the body text and its digest.
- Live: the Codex and Claude chains in the same batch run with the new screen.
  The OMP chain ran before this change; its new screen has no live run in this batch.

## Traceability

- Live evidence: ledger `.release-loop/runs/reproducible-evidence/progress.md`, 2026-09-26 live launch 2/6 entry.
- ROADMAP row: reproducible-evidence E2E (P1).
