---
module: release-loop
date: "2026-08-03"
last_updated: "2026-08-31"
problem_type: workflow_issue
component: loop-archive
severity: medium
applies_when:
  - "procedural skill text authorizes durable local mutation even though the implementation diff is documentation-only"
  - "a resume or retry path must preserve one durable destination across interrupted moves"
  - "planning must make a forced-failure matrix executable and predict its partial durable state"
  - "completion must be verified against the exact current artifact path, not a glob or recency rule"
  - "workspace cleanup can delete the checkout that owns live lifecycle state before the next phase consumes it"
related_components:
  - planning
  - reviewing
  - retrospective
  - shipping
tags:
  - release-loop
  - workflow-contract
  - state-machine
  - documentation-only-diff
  - idempotency
  - persisted-identity
  - archive-integrity
  - state-handoff
---

## Context

PR #3 changed only Markdown contracts.
Its plan therefore declared no stateful ceremony or mutation matrix.

The changed skill text still authorized durable runtime behavior.
It moved local state, recovered partial work, recognized completion, and resumed after interruption.

PR review found six valid findings across five threads.
Addendum 005 recorded the missing runtime contract before corrective implementation.

This guidance complements
`docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md`.
That document governs post-approval deviations.
This document governs the earlier classification mistake that makes such deviations likely.

## Guidance

Classify procedural workflow text by the runtime transitions it authorizes.
Do not classify it only by the edited file type.

1. List every durable state that the procedure creates or recognizes.
2. Add a mutation/failure-state matrix when those transitions cross invocations.
3. Persist the identity required to resume before the first mutation.
4. Make interrupted reruns consume that identity instead of recomputing it.
5. Define explicit predicates for completed, incomplete, corrupt, and ambiguous records.
6. Verify the exact artifact produced by the current run.
7. Record review-introduced observable branches in a committed deviation addendum.
8. Transfer live lifecycle state before deleting the workspace that owns it.
9. Derive test expectations from the same persisted authority record as production.

Each forced-failure outcome must name three things before plan approval:

- the exact probe command or literal injected failure;
- the partial durable state expected after failure; and
- the owner of compensation, cleanup, or explicit manual recovery.

For archive workflows, persist the collision-resolved destination before any move.
Treat that destination as authoritative on every rerun.

When a path contains a date, read that date from the persisted authority record.
Do not use today's date or a parallel fixture constant.

Do not use traversal order, a directory glob, or the newest record as identity.
Those approaches can select an older or incomplete durable record.

## Why This Matters

Documentation can act as executable policy for later agents.
A prose defect can therefore become a data-integrity or security defect.

PR #3 exposed five runtime failure classes:

- raw feature input could escape the declared archive root;
- a rerun could split one loop across two suffixed destinations;
- resume could report an incomplete archive as complete;
- corruption backups could remain in live working state; and
- final verification could pass against an older archive.

All five defects came from missing durable identity or incomplete state predicates.
The Markdown-only diff did not reduce their runtime impact.

## When to Apply

Apply this guidance when procedural text does any of the following:

- moves, renames, archives, or deletes durable local state;
- defines retry, resume, recovery, or reconstruction behavior;
- recognizes prior work from files, logs, or frontmatter;
- reuses a selector, slug, path, or key across invocations;
- allows interruption between a record write and terminal action; or
- treats a Log entry as operational evidence.

Use it before approving changes to lifecycle skills, progress schemas, and recovery contracts.

## Examples

### Classify by runtime effect

The archive plan used `execution: non-code` because its tracked files were Markdown.
The skill still defined a state machine with live, incomplete, completed, corrupt, and interrupted states.

The correct planning question is not "Does this diff contain code?"
Ask "What durable transitions will future agents execute because this text changed?"

### Persist identity before mutation

The archive procedure now writes one canonical
`archive-destination: <path>` marker before it moves any file.

An interrupted rerun reads that path and moves only remaining state.
It never recalculates a collision suffix.

### Verify the current result

The original completion check used a directory glob.
An older archive could satisfy it.

The corrected workflow retains the exact path returned by the current procedure.
It verifies feature identity, terminal state, destination evidence, and retro evidence there.

### Derive fixture paths from persisted authority

The legacy archive recovery fixture expected a literal `2026-08-30` destination.
Production derived the destination from `request.json` fields `issued_at` and `feature`.

Same-day validation passed because the literal matched the request date.
A later validation run crossed the calendar boundary and searched the wrong path.

Commit `6e1411f` changed the fixture to read the persisted request.
The fixture now derives the expected path from the same authority fields as production.

Use a deterministic different-date case when a pure derivation function is available.
This case should prove that the execution date cannot affect the expected path.

### Assign post-Retro proof to the completion gate

The retrospective could not verify its own terminal archive because archiving runs after Retro exits.
The release-loop completion gate retained the exact returned path instead:
`.release-loop/archive/2026-08-03-archive-on-loop-completion`.

That record contains the expected feature, completed phase, executed final action,
retro path, retro commit evidence, and canonical destination Log entry.
The live `.release-loop/progress.md` is absent.

Assign criteria that fire after Retro to this completion gate.
Do not mark them complete from an earlier retrospective measurement pass.

### Transfer state before workspace cleanup

PR #4 ran from an isolated worktree.
After merge, `shipping` needed to remove that worktree before `release-loop` entered Retro.
The live `.release-loop/progress.md` still lived inside the worktree.

The orchestrator first transferred the live loop state to the primary checkout.
It preserved the existing archive directory.
It then removed the worktree and deleted the feature branch.

Treat workspace removal as a state handoff when later lifecycle phases need local records.
Copy or move the durable record to its next owner before cleanup.
Verify the new owner can resume from disk before deleting the old workspace.

### Make forced-failure rows executable

The PR #4 plan injected a non-empty destination into `git worktree add -b`.
It did not predict that Git would create the branch before rejecting the destination.
The same approved evidence table stored a raw shell pipe that broke the table shape.

Deviation 006 retained the orphan-branch state and its manual recovery owner.
Deviation 007 replaced the raw pipe with separate `-e` patterns for future runs.

A complete forced-failure row predicts durable leftovers before execution.
It also stores a command that remains executable in its Markdown location.
Name the phase or unit that owns cleanup so a failed probe cannot orphan state silently.
