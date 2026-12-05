---
name: planning
description: Turn an approved spec into a plan. /planning or $planning, or the user says "plan this", "write an implementation plan", "break this into tasks", or a designing-phase spec is ready to plan.
---

# Planning

Turns an approved spec into the plan that `implementing` and `reviewing` consume — a decision artifact, never an execution script. `schemas/plan-schema.md` (resolved from this skill's root) is the frontmatter and unit contract; this skill produces documents that satisfy it and never restates its content.

## Entry / Exit / Gate

- **Entry**: an approved spec (`designing`'s output), or a direct user request to plan a change with no spec.
- **Exit**: an approved plan doc committed to `docs/plans/YYYY-MM-DD-NNN-<type>-<name>-plan.md`, or a documented skip to `implementing` per step 1.
- **Gate**: USER. Commit the plan as `status: draft` first. Flip to `status: approved` only after the user confirms the drafted plan, in a separate commit — never combine both in one commit. Downstream consumers (`implementing`, `reviewing`, `release-loop`'s pipeline gating) depend on finding this exact draft-then-approved record.

## Run artifact scope

When `release-loop` invokes planning, it supplies one exact repo-relative `progress_path`. Validate that record before using it and require `artifact_root = dirname(progress_path)` to match the ledger's `artifact_root`. A missing, ambiguous, mismatched, symlinked, or out-of-root path blocks before any write. Derive every sibling artifact target from `artifact_root`; standalone planning creates no run artifact and needs no release-loop sibling.

## 1. Entry check — is a plan doc warranted?

Bias toward writing one: a thin plan for small work is mild ceremony, but skipping a warranted plan costs the implementer real time. Skip the plan doc only when **all** hold:
- The work is atomic — one commit, no unit boundaries worth breaking out.
- No Key Technical Decisions — no choice the implementer needs to be told how to resolve.
- No scope boundaries worth pinning in writing.
- No upstream spec or prior-plan artifact needs traceability through this plan.

Stress-test anything that "looks atomic": "Add caching" hides TTL/invalidation/key-shape decisions; "migrate A to B" hides semantic-difference decisions; "add rate limiting" hides algorithm/scope decisions — all three warrant a plan. Genuine skips: a typo fix, a mechanical rename, a dependency bump with no breaking change.

When skipping, attest that all four conditions hold, citing the work's scope, then hand off directly to `implementing`. When invoked from `release-loop`, also write the skip to the supplied exact `progress_path` Log section with the conditions cited — `plan:` stays `null` (the Log line is the record; a non-path value would break resume's artifact-pointer verification).

## 2. Scope confirmation

One compressed confirmation before spending research or authoring budget: state the scope read from the spec (stated intent plus any material forks) and ask the user to confirm or redirect, using the blocking-question pattern in `references/question-tools.md` at the plugin root. Skip the confirmation only for a trivial, single-unit plan with zero forks — proceed and say so in one line. When invoked as a dispatched phase worker under an AUTO gate (release-loop pipeline), this question is the orchestrator's to ask or waive — state the read scope in the ledger/log and proceed rather than blocking.

## Auto mode contract

When `release-loop` supplies an exact `progress_path`, validate that ledger
before planning. Require its `artifact_root` to match the ledger directory,
reject unsafe paths, and select auto mode only when `flags` contains `--auto`.
Interactive planning keeps its existing contract and approval gate.

For auto mode, write `mode: auto` in frontmatter. Place the following sections
before Architecture notes and Implementation Units:

## Assumptions and Preconditions

Use a five-field evidence table with exact columns `Claim`, `Command`, `Observed at`, `Observed result`, and `Evidence source`. Every live-assumption cell must
be non-empty. If no live assumption exists, write one explicit non-empty
`no-live-assumptions` statement.

## Trade-offs

Use the exact columns `Option`, `Metric it improves`, `Metric it degrades`,
and `Measured cost`. Every data cell must be non-empty, every measured cost
must contain an ASCII digit, and rows must include `Selected:` plus either
`Rejected:` or `No rejected alternative:`.

Retain the separate `Assumption Recheck` section as the fresh-evidence
authority. Record non-goals under `## Non-goals` or `### Out` and residual
risks under `## Residual Risks`, `## Risks`, or `## Risks and Mitigations`.
`## Success Criteria` needs at least one backticked proving command with
arguments or a path, and a `Negative controls:` line that names the controls
that must fail; a value such as `none` or `N/A` fails. The
validator reads only text outside code fences. State the selected option and
why each rejected option loses on its named metric. Set `planning_skill_root`
to the directory containing this loaded `SKILL.md`, then run the standalone
validator before committing:

```sh
python3 "$planning_skill_root/scripts/validate-auto-artifact.py" --mode auto <plan-path>
```

If exact ledger selection, the explicit assumption and trade-off sections,
non-goals, residual risks, or validator controls cannot be preserved, stop and
return to the Design gate. Do not infer either section from arbitrary prose.

## 3. Context research

Plans are written for a zero-context implementer, which makes the planner the one who must carry the context (`enforces: P5` — reuse before new).

**Local research — always runs.** Search for a similar feature and read its implementation end to end before structuring anything; when the work is genuinely greenfield, record the verified absence and read the nearest analogue instead (the search is unconditional, the find is not). Identify the existing patterns, utilities, and conventions units must follow (name them in the units — implementers see only their own unit). Check `docs/solutions/` for prior learnings touching the planned modules and surface hits as "Known Pattern"; read `CONCEPTS.md` if present and use its canonical vocabulary. Any claim that something does not exist in the codebase must be verified against source or labeled an unverified assumption.

**External research — conditional.** Escalate to documentation or web sources only when one holds: the user explicitly asked; the plan makes claims about an unfamiliar library, framework, or API version; or the work touches a high-risk surface with sparse local precedent (fewer than 3 direct examples). Record findings in Architecture notes with sources.

## 4. Assumption recheck

When the plan has an `origin` spec, inspect that approved artifact for retained
live assumptions before mapping files or units. Rerun every retained command
and record the fresh result in the plan's **Assumption Recheck** section using
one outcome per claim:

- **match** — the fresh evidence still supports the approved claim.
- **contradiction** — the fresh evidence disagrees with the approved claim or
  reveals a newly observable contradiction.
- **unavailable** — the command or evidence source cannot be rerun or inspected
  safely at planning time.

For a **contradiction**, preserve the approved spec unchanged and stop plan
finalization and commit until a separate committed addendum exists under
`docs/deviations/`. The addendum's required contents are owned by
`docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md`;
link that authority rather than restating its seven-part contract here.

For **unavailable** evidence, do not invent a contradiction or a clean match.
Record the unavailable result in Assumption Recheck and carry it into Open
unknowns as a planning-time unknown unless the user narrows the claim enough to
remove the missing evidence.

When the plan has **no origin spec**, the Assumption Recheck section must say:
`No origin spec; no approved live assumptions to recheck.`

When the origin spec exists but retains **zero live assumptions**, the section
must say:
`Origin spec retains no live assumptions; no assumption recheck required.`

## 5. File structure

Map files to create or modify before defining units: one responsibility per file, colocate what changes together, split by responsibility rather than technical layer, and follow the existing codebase's scale — don't unilaterally restructure an established large-file convention.

## 5a. Carry-forward trigger audit

When the File structure section is written, list every open row in the durable tracker (ROADMAP, issue tracker, or equivalent — the same tracker `retrospective` pushes carry-forward items to) and classify each row's trigger into exactly one class: edit-based (names a file or section whose touch fires it), drift-based (names a record shape or observable state whose deviation fires it), or event-based (names a future occurrence). Tiebreak: a trigger naming both a file condition and an event resolves to edit-based — the mechanically checkable reading wins.

Read recorded fired-state annotations first (latching): a row whose firing is already recorded in the tracker or a prior retro counts as fired regardless of current observability — an archived or reset record does not un-fire it.

Diff edit-based triggers against the planned file list; check each drift-based trigger's named record where observable at planning time. An unobservable record is recorded as unobservable in the audit section — never given an invented verdict. A row with no classifiable trigger condition is recorded as unclassifiable and handled under the event-based feature-relevance question, never silently skipped.

Every fired trigger gets a disposition in the same planning pass: fold the row in as a unit, or add a Deferred to Follow-Up Work entry naming the row and the reason. Silence on a fired trigger is a plan gap that blocks approval.

Record the result in the plan's Carry-forward trigger audit section per `schemas/plan-schema.md` — fired rows, unobservable rows, and the attestation line.

Reviewer mandate: any independent plan review re-derives this audit — open tracker rows versus the plan's File structure and the audit section's dispositions — rather than trusting the section's claims; an omitted fired row is a blocking finding. Whoever composes a plan-review dispatch prompt carries this re-derive instruction into the prompt verbatim, so the mandate travels with the dispatch. Any independent plan review scans Open unknowns and `unavailable` Assumption Recheck rows and rejects any host-observation item that has no `Probes:` entry. When a later unit depends on a probe's evidence, the review also requires that an earlier unit owns the probe and that the dependent unit lists it in `Prerequisites:`; a unit without that line passes the gate with no evidence, and a unit that lists its own probe is rejected by `validate`.

## 6. Deliverable-type gate

Classify the spec's deliverable once: `code` (source, schema, CLI, API changes) or `non-code` (docs, skill files, config-only). Record it in the plan frontmatter's `execution` field per `schemas/plan-schema.md` — never in a side-channel file. This selects the unit template in step 9.

## 7. Scenario flow analysis

Before cutting units, walk every User Scenario (S-ID) in the spec end to end: what has to exist, in what order, for this scenario to complete? The walkthrough produces two artifacts — the durable record downstream fresh-verification runs against (`enforces: P8`):

- The plan's **Scenario coverage map** (hard-floor section per `schemas/plan-schema.md`): S-ID → ordered unit chain → the integration test scenario(s) that walk it.
- The **integration test scenarios** themselves — derive them from user scenarios first, before inventing technical integration cases. A user scenario no test walks is untested motivation; a scenario no unit chain completes is a plan gap that blocks approval (add the missing unit, or send the scenario back to `designing` for explicit descoping — never silently drop it).

Specs without a User Scenarios section (or plans with no spec) record that fact in the coverage map section explicitly. Decomposition in step 8 takes this walkthrough as input: unit boundaries that would strand a scenario mid-flow are wrong boundaries.

## 8. Decomposition

A unit is the smallest change worth a fresh reviewer's gate — small enough that a reviewer could reject one unit while approving its neighbor, but not a 2–5 minute micro-step. Fold setup and scaffolding into the unit that needs them.

U-IDs follow the stability rule in `schemas/plan-schema.md` (never renumbered on reorder, split, or delete) — this matters most during the deepening pass in step 15, the likeliest accidental-renumber vector.

Smell test: 3–7 units is typical. More than 10 suggests under-decomposition — split the plan or revisit the spec. Fewer than 3 suggests step 1 may have been wrong to write a plan doc at all.

## 9. Unit authoring

Use the code or non-code unit template from `schemas/plan-schema.md` as-is — do not redefine it here. For code units, fill test scenarios by category (happy / edge / error / integration); every category that applies to the unit gets a scenario, right-sized to its risk. Integration scenarios come from step 7's walkthrough first — tag the ones that walk a user scenario with `Covers S<n>`. Link a scenario to a spec acceptance criterion with `Covers AE<n>` only when it directly enforces that criterion — sparse by design, since most scenarios are finer-grained than an AE. A `Covers AE<n>` or `Covers S<n>` naming a nonexistent target is a validation error, not a soft note.

## 10. Mutation/failure-state matrix

A **stateful ceremony** is a workflow whose deliverable can cross an observable side-effect boundary. An **outward-publication boundary** — any action that makes an artifact accessible outside the local repository's default branch (pushing to a remote, creating a remote repository, publishing to a registry, creating a GitHub/platform release, changing repository visibility) — constitutes a stateful ceremony. A plan carrying the stateless fallback whose units include any of these transitions has a recognition error. A **durable transition** is a step that changes persisted or externally observable state across invocations.

If the deliverable contains a stateful ceremony, add a **Mutation/failure-state matrix** plan section. Include one row for every durable transition. Each row must name the transition identity, pre-state, action, expected post-state, owning implementation unit, and evidence owner that will produce disposable fixture evidence under `<artifact_root>/evidence/U<N>/`. Fill all six outcome classes: success; forced failure; rerun; rollback or compensation; headless; and cancellation or abort. Every forced-failure outcome names an executable probe, a safe injection boundary and isolation approach, the exact partial durable state, and its compensation owner. Irreversible transitions describe compensation or explicit manual recovery rather than fictional rollback. Blank cells are invalid; every not-applicable cell gives a concrete reason tied to the interface or irreversibility boundary. Every matrix cell escapes every literal `|` as `\|`, because a Markdown parser otherwise splits the cell at the pipe. A command, probe, or condition may instead live in a fenced code block outside the table that the cell references. Every such command passes `bash -n` after unescaping.

Use `references/stateful-ceremony-matrix-example.md` as the worked example and `docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md` as the deviation authority; link them rather than duplicating their contracts. Changing an approved matrix row or outcome is observable behavior and triggers item 3's deviation-addendum rule before release.

If the deliverable contains no stateful ceremony, write exactly this sentence without a `## Mutation/failure-state matrix` heading; the validator rejects the sentence under that heading:
`No stateful ceremony in the deliverable; no mutation/failure-state matrix required.`

## 11. Planning-time vs. implementation-time unknowns

Split every open unknown by when it can resolve. Planning-time unknowns block approval — resolve them, or ask, before finalizing the plan. Implementation-time unknowns (exact method or helper names, final SQL, runtime-dependent behavior only discoverable once code is touched) are not gaps — record them under the implementation-time half of Open unknowns so they read as deferred-by-design, never as something missed. Every implementation-time unknown that requires a host or environment observation before dependent code becomes a `Probes:` entry on the earliest unit that needs it.

## 12. Anti-expansion

Distinct from step 11: this is *known but tangential* work noticed while planning — an adjacent refactor, a "while we're here" cleanup, a scope-adjacent nice-to-have. Route it to Deferred to Follow-Up Work, never into an active unit (`enforces: P4, P6`). The user's explicit ask overrides this default — if they asked for the refactor, it's in scope, not deferred. Worked example: a version bump or CHANGELOG entry belongs to `shipping`, never to a planning unit.

## 13. No-placeholder rule

Banned in any unit: "TBD", "TODO", "similar to Task N" / "see U3", "as appropriate", "etc.", "add appropriate error handling", steps that describe what to do without showing how, and references to types or functions not defined in any unit. Units may be read out of order by their implementer — repeat content rather than pointing sideways.

## 14. Self-review

Before finalizing, the author (not a subagent) checks:
- **Assumption recheck flows** — walk one match, one contradiction, one
  unavailable result, the no-origin case, and the zero-retained-assumption
  case against the final wording. Confirm contradictions block finalization and
  commit until a separate committed addendum exists, and unavailable evidence
  stays a planning-time unknown unless the user narrows the claim.
- **Spec coverage** — every spec requirement traces to a unit; list gaps. When the spec has a Risks table with mitigations that require a specific deliverable, each such mitigation traces to a unit step or a Deferred to Follow-Up Work entry — an un-traced mitigation is an undelivered promise.
- **Scenario coverage** — re-walk the Scenario coverage map against the final unit set: every S-ID still completes end to end (deepening and unit edits are the likeliest breakage vector), and every map row names real scenario evidence (integration test, or observable verification for non-code plans). `enforces: P8`
- **Verdict coverage** — for every unit that emits a verdict, decision, or
  classification, derive the known value set from the union of the emitting step's
  declared output set and the origin spec's own enumeration — never from recall, and
  never from the narrower of the two. Cover that set's full complement as two
  explicit outcome categories: the measurement fails to resolve, or it resolves to
  any value outside the known set; one representative out-of-set value does not
  cover the rest. Confirm every known value and both complement categories have
  their own value- or category-specific next step; a single catch-all consumer that
  acts on "whatever the verdict says" covers nothing. A value or category with no
  next step is a plan gap, not an implementation-time unknown. A known value
  deliberately out of scope goes to Deferred to Follow-Up Work with its reason, and
  a verdict no unit consumes is itself either a gap or a deliberate Deferred entry.
- **Mutation/failure-state completeness** — when the deliverable contains a stateful ceremony, confirm every durable transition has a row with transition identity, pre-state, action, expected post-state, all six outcome classes, and an implementation-unit/evidence-owner mapping. Confirm irreversible transitions name compensation or manual recovery, every forced failure uses safe isolated injection, and no cell is blank or uses not-applicable without a concrete reason. Confirm no matrix cell holds an unescaped `|`, and every command in a cell or its referenced fenced block passes `bash -n`. Otherwise confirm the exact stateless fallback is present.
- **Placeholder scan** — search for step 13's red flags; fix inline.
- **Type consistency** — do signatures, names, and types agree across units (a function `clearLayers()` in U2 and `clearFullLayers()` in U5 is a bug)?
- **Callers + invariants** — for code units, who calls the functions being changed, and what invariants must still hold afterward?
- **Retro carryover** — re-run the step 5a trigger audit against the final file list (deepening and unit edits are the likeliest divergence vector), confirm the attestation line still names the tracker state actually examined, and keep the feature-relevance question ("does this item belong in this plan?") for event-based triggers only.
- **Architecture-unit clause consistency** — diff every claim in the Architecture notes against the unit steps and interfaces that implement it. A note asserting "X is always Y" while a unit step implements otherwise (or omits the constraint entirely) is a blocking finding.
- **Command closure** — for every shell command in a unit step, verify that every variable it references is assigned or declared within that step or an earlier step in the same unit. A step referencing `$VAR` without a prior assignment is a dataflow gap that step 13's keyword scan cannot catch.
- **Discrimination check** — for every step that compares two things, run the step's own comparison on two controlled fixture pairs. Both pairs use the same comparison domain as the step's real comparands and the same command, pipeline, or computation that actually produces or derives them. When the real comparands are artifacts, both fixture pairs must use the same artifact kinds as the step's real comparands; mixed artifact kinds in the real comparands or either fixture pair fail this check outright: they always differ, so the comparison cannot report anything about the change. The invariance pair runs identical inputs and configuration twice; the changed-axis pair differs only in the input or option whose effect the step exists to detect. Name the effect-bearing signal, field, or subartifact the comparison measures, and record both fixture pairs and both observed results in the step. The invariance pair must compare equal; the changed-axis pair must compare different in that named signal, field, or subartifact. A difference confined to metadata, a receipt, or another output unrelated to the specified effect does not satisfy the changed-axis result. For every guard, run and record one fixture that must pass and one minimally changed fixture that must fail; a guard that accepts both is not a guard.

Fix issues inline; no separate review pass is needed.

## 15. Deepening pass

After self-review, run the confidence check in `references/deepening.md`: six trigger categories score the plan (vague rationale, missing risk treatment, weak sequencing, thin external grounding, unclear verification, thin scenario coverage) — skip deepening entirely when nothing scores. When triggered, dispatch reviewer personas — Architecture and Feasibility always-on, Security/Risk and Scope/Coherence conditional on activation signals — per the dispatch ladder in `references/dispatch-degradation.md` (plugin root; native parallel → sequential passes; correctness never depends on parallelism being available). Change discipline: tightening prose is in scope; writing implementation code is not; U-IDs are never renumbered; superseded text is resolved in place, never stacked as a separate layer.

## 16. Outstanding-question triage

Classify every open question as planning-owned (resolvable from repo context, docs, or a user choice made now) or a product blocker (would change scope, behavior, or success criteria). Never plan over a live product blocker — surface it and either send the user back to `designing` to resolve it, or convert it to an explicit assumption before continuing.

## 17. Commit the plan

Write to `docs/plans/YYYY-MM-DD-NNN-<type>-<name>-plan.md` per the naming rule in `schemas/plan-schema.md`, then `git add` and commit with `status: draft`, following the repo's commit protocol. Run `python3 skills/planning/scripts/validate-plan-frontmatter.py <plan-path>` on the drafted file; exit 0 required before presenting the draft and again before the approved-flip commit; a nonzero exit names the offending field — fix and re-run, never present a failing draft. Present the drafted plan to the user; only after they approve it, commit again — same file, `status: approved` only — per this skill's Gate. In the same commit as the `status: approved` flip, compute `body_seal` per the canonical extraction in `schemas/plan-schema.md` "Body seal" and write the hex digest to the frontmatter. Run the validator on the sealed file. Never commit a plan directly as `approved`; the draft commit is what a reviewer or a later session diffs against. From this point the plan is a decision artifact — `implementing` never edits its body.

When a selected `progress_path` binds this plan and a standalone plan review event holds the USER approval, make the approved flip with `implementing`'s packaged `scripts/review-event-integrity.py approve-plan --repo . --progress-path <progress-path> --event <plan-review-event> --restored <scope-relative-restored-dir>`. It requires that event's accepted decision (fresh custody, clean outcome, consumed first-hand USER approval) for the exact committed draft at `HEAD`. It then writes only `status: approved` and `body_seal`, and commits only the plan path. An interrupted run leaves exactly those two dirty fields; rerun it to commit the same transition, or restore the draft with `git checkout -- <plan-path>`. Any other change to the plan blocks with `plan-transition-conflict` and needs a fresh review and approval. An agent-only review blocks with `plan-approval-required`; never flip the status by hand on that path.

When this plan replaces an earlier plan first committed after the terminal-state contract landed (`schemas/plan-schema.md`'s applicability boundary — plans predating it are never retroactively flipped), flip the predecessor to `status: superseded` with `superseded_by:` naming this plan's path, in the same commit that commits this plan (the predecessor may be `draft` or `approved`); run the validator on the predecessor too.

Do not finalize or commit a plan whose Assumption Recheck contains a
contradiction unless the separate addendum commit already exists.

## 18. Handoff

Offer a 2-option menu: **Subagent-driven** (fresh subagent per unit, review between units — recommended) or **Inline** (execute in this session with checkpoints between units). Fire the chosen path; don't just announce it.

When invoked headless from `release-loop` or any pipeline caller, skip the menu: write the plan's path to the supplied exact `progress_path` `plan:` field and return control to the caller.
