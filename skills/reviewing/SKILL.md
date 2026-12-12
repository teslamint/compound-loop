---
name: reviewing
description: "Multi-lane review: mode:agent JSON (review-envelope.schema.json) or markdown tables, plus consuming others' reviews. /reviewing or $reviewing -- mandatory after subagent tasks, major features, or before merge; optional when stuck, refactoring, after bugfixes, on release-loop's Review phase, or on external feedback needing disciplined evaluation."
---

# Reviewing

Purpose: produce multi-perspective findings that are verified and deduplicated -- or process someone else's findings without performative agreement. Every lane emits the identical `schemas/lane-findings.schema.json` shape so merge logic never special-cases a lane.

## Standalone plan contract

The reviewing consumer accepts only the complete one-time adoption branch below; all other post-approval reseals remain unauthorized.

Plan-consumer contract lives in [references/plan-consumer-contract.md](references/plan-consumer-contract.md).

## Entry / Exit / Gate

- **Entry**: a diff to review (standalone), or all implementation tasks complete (phase-gate, called from `implementing`).
- **Exit**: verdict `clean` | `actionable` | `blocked` (see Output).
- **Gate**: AUTO -- advances on `clean`; `blocked` (open P0/P1) escalates to the caller/user, never silently advances.

## Run artifact scope

When `release-loop` or implementing invokes reviewing, it supplies one exact repo-relative `progress_path`. Validate that record before using it and require `artifact_root = dirname(progress_path)` to match the ledger's `artifact_root`. A missing, ambiguous, mismatched, symlinked, or out-of-root path blocks before any write. Derive every persisted review or evidence target from `artifact_root`. Before its first write, reject any unowned filesystem or tracked target; a valid legacy ledger may update itself, but no sibling target inherits that exemption. A standalone review with no supplied progress record returns its report to the caller and creates no run artifact.

Trigger taxonomy (SP): **Mandatory** -- after each subagent task, after a major feature, before merge. **Optional** -- when stuck, before refactoring, after a complex bugfix.

## Argument Parsing

Parse tokens, stripping each before treating the remainder as a PR number/URL/branch:

| Token | Effect |
|---|---|
| `mode:agent` | Report-only: JSON envelope, no local apply, no lane-selection change |
| `mode:headless` | Deprecated alias for `mode:agent` |
| `mode:report-only`, `mode:autofix` | Deprecated -- silently ignored, normal flow proceeds |
| `base:<ref>` | Explicit diff base on the current checkout; conflicts with a PR/branch target -- stop with a one-line reason if both are given |
| `plan:<path>` | Plan file for Requirements Completeness (Step 2) |

## Two Things This Skill Does

**Producing** -- the flow below: discover scope, dispatch lanes, merge, verify, output. **Receiving** -- when invoked with feedback already in hand (pasted review comments, a GitHub review, another agent's findings) rather than a scope to review: skip straight to `references/receiving.md`, no lane dispatch.

## Two Caller Shapes

- **Standalone**: direct invocation per the trigger taxonomy above.
- **Phase-gate** (`release-loop`'s Review phase): deliberately redundant with `implementing`'s final task-level review -- it catches issues surviving all fix rounds and gives the user a clean checkpoint between "code complete" and "ready to ship." Reuse requires sealed outcome `clean`, a successful exact inventory/disposition clean gate, and a full `reviewed_head` that equals the current full `HEAD`. Persist that event ID and head as `review_gate`. `actionable` and `blocked` never reuse. Any head change clears the gate. Successful phase-gate reuse does not allocate another event or increment a review count.

The gate write is `python3 skills/implementing/scripts/review-event-integrity.py set-gate --repo . --progress-path <repo-relative-progress-path> --event <id> --restored <scope-relative-restored-dir>`. It repeats every acceptance check of `replay-evidence.py verify` and then requires the independent custody anchor; a gate never rests on ledger text, a copied restored directory, or the reviewer's own verdict. A standalone event follows implementing's step 11 before its verdict is reported as accepted. When the envelope names evidence, its `evidence` field only references the event and generation; callers rerun `verify` and advance only on `accepted`.

## Durable standalone event

When a standalone dispatch receives a valid `progress_path`, derive its next sequential ordinal and allocate `standalone:<subject>:<ordinal>`. Persist `state: started`, `outcome: null`, the full reviewed head, and one round-specific result path before any lane dispatch. Only a matching started event resumes with the same ID and path. Duplicate, conflicting, or gapped ordinals block.

Start the merged reviewer body with one canonical `review-body/v1` JSON manifest line. Accept only outcome `clean`, `actionable`, or `blocked`. Derive outcome and the complete P0-P3 inventory only from that manifest. Frame `review-result/v1` as one JSON header line followed by the exact body bytes. The header binds body length and SHA-256, event ID, head, `re_review_of`, outcome, and inventory. Validate header-to-body equality, then publish the wrapper.

On resume, a started event without a final result re-dispatches. A matching journal-owned wrapper completes it only after metadata validation. A foreign or different result blocks with `review-event-conflict`. A complete event with a missing or mismatched result blocks with `review-event-integrity`; never allocate a replacement event.

For a pre-wrapper source, accept only one immutable `review-legacy-source-adoption/v1` artifact. It binds source event, exact legacy path and SHA-256, reviewed head, outcome, and full severity inventory. Preserve the source bytes. Validate the adoption path and digest plus every bound field before using it for re-review.

For a local CLI review adopted by `shipping`, the inputs of standalone subject `external-cli` are one bound immutable `external-review-adoption/v1` artifact plus every other journal-owned adoption on the same PR head. The event row binds the first: `source_adoption_path` and `source_adoption_sha256`, both non-null, written when `shipping` allocates the started event. `shipping` passes the others as the `same_head_adoptions` list (path and SHA-256) that its `bind` printed; they are the journal-owned `evidence/ship/*-adoption.json` files whose `pr_head` equals the bound one. Validate every input the same way before any lane reads it: its path and SHA-256 against the publisher journal, its `pr_head` against the event's reviewed head, and its raw output digest. Each adopted finding passes the `references/receiving.md` skepticism gate: a lane verifies the finding against codebase reality and constructs the cheapest conforming counterexample before it records a disposition. The lane's result must list every fingerprint of every input adoption at a severity greater than or equal to its adoption severity (shipping's `decide` checks all of them). Two runs reword the same defect, so the result often holds two rows for one problem; each row needs its own disposition. The result is graded against the success criterion the finding threatens; a lane may add findings or raise severity, never remove or downgrade one. The adapter raw output and the adoption artifact are preserved verbatim; the lane result is persisted under the `review-result/v1` wrapper like every other event.

A standalone review without `progress_path` remains report-only. It returns the report to its caller and creates no run event or artifact.

The generic disposition operation may record only reasoned `deferred`; it rejects every `fixed` request. Only a packaged verifying re-review command writes `fixed`. Choose it by the ledger's event rows; the commands accept disjoint ledgers and never fall back to each other.

A bound ledger has an event row carrying `requirements_source` (allocated by `review-event-integrity.py allocate`). Run implementing's event command; it also verifies the bound manifest and authority record, and refuses an unbound event with `event-unbound`. It is all-or-nothing: any source finding still present refuses the whole call with `finding-still-present`; otherwise every source finding becomes `fixed` in one atomic edit. Legacy adoption and recovery enter that same verification path through `--legacy-adoption`:

```
python3 "$release_loop_skill_root/../implementing/scripts/review-event-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id> [--legacy-adoption <scope-relative-adoption-path>]
python3 "$implementing_skill_root/scripts/review-event-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id> [--legacy-adoption <scope-relative-adoption-path>]
```

Use the first form under `release-loop` and the second under standalone `implementing`. The bound command refuses `standalone:external-cli` events with `external-cli-unsupported`. Never mix formats in one ledger: neither command can verify a re-review in a ledger that holds both bound and unbound rows, so finish an unbound run with its own commands.

An unbound ledger (no row carries `requirements_source`; pre-cutover runs) uses the caller's own packaged command. Use the first command under `release-loop` and the second under standalone `implementing`:

```
python3 "$release_loop_skill_root/scripts/run-artifact-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id>
python3 "$implementing_skill_root/scripts/phase-artifact-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id>
```

These two refuse a bound ledger with `progress-invalid` and write nothing, and they refuse legacy-adopted and `external-cli` sources by name.

The unbound commands validate the explicit source relationship, both sealed inventories, and finding absence before the write, and judge each finding on its own. A source finding absent from the re-review inventory becomes `fixed`. A finding that is still present stays `still_present` and gains no row. The governing event is the newest complete re-review of the same kind and subject, skipping a blocked one with no findings; a byte-equal replay is never withheld. Any candidate the governing event still reports gets no row; the command returns it in `superseded`. Every owned symlink in the result scan blocks.

## Step 1: Scope Discovery

Resolve `base`/`head`/`mode` with the 3-check test -- all three must hold for `local-aligned`; any failure means `pr-remote`/`branch-remote`, and workspace file contents for changed paths are not trusted:

1. The current checkout's branch equals the target's head branch (or `base:` was given explicitly).
2. The target is not cross-repository (not a fork PR).
3. The target's head commit is an ancestor of HEAD (the tree actually carries it, including unpushed local fixes).

Untracked files: review tracked changes only, list exclusions. No base resolvable: stop -- never fall back to a bare working-tree diff, that silently drops committed work. The resolved mode maps to `schemas/review-envelope.schema.json`'s `scope.mode` enum -- do not invent new mode names.

## Step 2: Intent + Context Discovery

Write a 2-3 line intent summary (PR title/body, commits, `plan:`, conversation) and pass it to every lane -- it shapes depth, not lane selection. Fold the following in as context, never as lanes:

- **Requirements Completeness artifact set**: when review is checking requirements completeness, treat the approved spec, the approved plan, every applicable committed file discovered under `docs/deviations/` whose Original contract and/or Traceability identifies that approved spec and/or plan as its source, and any explicitly handed-off deviation references as one contract set. The link direction is addendum -> approved source: never require or expect approved artifacts to grow backlinks to later addenda. Use `docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md` for the observable-behavior definition, addendum contents, the incomplete-release recovery example that requires an addendum, and the internal-refactor exemption when interfaces, state transitions, persistence, consent boundaries, and terminal behavior are unchanged.
- **Stateful ceremony evidence**: for task review, inspect the approved plan's Mutation/failure-state matrix together with `<artifact_root>/evidence/U<N>/`; for final branch review, inspect that matrix together with every accumulated unit evidence directory. Match one concise sanitized record at `<artifact_root>/evidence/U<N>/<transition-id>-<outcome>.md` to every applicable cell. Each record must identify the plan and matrix row, source commit, fixture identity, and timestamp; prove isolation with the disposable fixture root, complete configured target inventory, applicable stub identity, and a boundary sentinel; and retain pre-state, exact injection or command, exit status, concise output, post-state, relevant next-invocation result, and a mechanism check proving the intended boundary failed rather than setup or unrelated validation. Inspect isolation proof before executing or accepting fixture evidence; evidence must use only disposable local fixtures, local bare remotes, and stubs, remain sanitized, and never reach a real outward or production target. When the approved plan says `No stateful ceremony in the deliverable; no mutation/failure-state matrix required.`, honor that stateless fallback and require no irrelevant evidence records.
- If an immutable supersession is required, accept only one publisher-owned authority manifest. The manifest names one record for every matrix cell.
- The authority manifest binds every stale path and digest to its replacement paths and digests. Reject missing, duplicate, chained, changed, or mismatched entries.
- **Plan discovery**: `plan:` arg > a single unambiguous PR-body match > branch-keyword auto-discovery; tag `plan_source: explicit | inferred`. Feeds Requirements Completeness in Step 8.
- **Learnings**: check `docs/solutions/` for prior issues touching this diff's modules; surface hits as "Known Pattern."
- **Previous comments**: PR-only, and only when prior review threads exist -- fold into context so lanes verify comments were actually addressed, rather than spawning a redundant lane for it.

## Step 3: Lane Selection

4 always-on (correctness, tests, architecture, standards) + 5 conditional (security, adversarial, resilience, api-contract, migration) + N project-defined lanes read from the repo's `AGENTS.md`/`CLAUDE.md` (extension point; free-form, no schema beyond the standard lane-findings output). Full trigger/focus/non-flags per lane: `references/lanes.md`. Announce the team with a one-line justification per conditional/project-defined lane selected -- progress reporting, not a blocking confirmation.

## Step 4: Dispatch

Degradation ladder per `references/dispatch-degradation.md` (plugin root; native parallel -> sequential passes -> single-call fallback; capacity errors are backpressure, never lane failure). **Model tiering**: `correctness`, `security`, and `adversarial` inherit the session model (highest-stakes analysis); every other lane runs on the harness's mid-tier model. The orchestrating pass (this skill) also inherits the session model.

For each integrity mechanism, add one invariant-attack instruction to the dispatch. It asks for the cheapest artifact that satisfies every written check while violating the mechanism's stated guarantee. Keep conformance review as a separate obligation.

For every full review, including every phase-gate review, dispatch the `test-integrity` sub-check as part of the always-on `tests` lane regardless of whether tests change; follow [references/test-integrity.md](references/test-integrity.md). For a phase-gate event, persist its raw evidence and normalized findings in the event-owned record under `<artifact_root>/reviews/events/` before verdict selection. A missing, cancelled, stale-event, stale-head, or malformed record is a degraded lane failure that blocks `clean`; apply the worker-failure rule in [references/merge-pipeline.md](references/merge-pipeline.md).

## Step 5: Merge, Dedup, Confidence Gate

Full pipeline in `references/merge-pipeline.md` (fingerprint dedup, cross-lane promotion, mode-aware demotion, confidence gate last with the P0-at-50 exception, atomic artifact writes). Severity is **P0-P3 everywhere** -- the envelope's critical/important/minor `rollup` is a presentation-only projection, never a second severity scale.

Grade severity by the success criterion the finding threatens, not by the size or reachability of the code path it sits in (`CONCEPTS.md`: threatened-criterion severity). A hole in an integrity mechanism the change exists to build, or a defect that defeats a named success criterion, is never below P1, however narrow its current blast radius.

## Step 6: Verification (dual path)

- **Interactive** (default mode, standalone or phase-gate in a chat session): a validator wave -- one independent validator per surviving finding, budget cap 15 (never drop a P0/P1 to fit the cap; raise it instead). Protocol and infra-failure handling: `references/merge-pipeline.md`.
- **Pipeline / headless / `mode:agent`**: a capped re-review loop instead -- cheaper, same intent (`enforces: P9`). Cap **3 rounds** (review -> fix -> re-review); re-review always receives the **original** findings list to verify each was addressed. After 3 rounds: only minor survivors -> advance; any P0/P1 survivor -> escalate to the caller/user, never silently absorb.

## Step 7: Fix Dispatch (mode-dependent)

- **Interactive**: bias-to-act -- apply clear, reversible improvements without a severity gate; push back and keep the finding when the lane is wrong; commit only when the pre-review tree was clean (`fix(review): <summary>`, or the repo's nearest convention). **Never push, open a PR, or file a ticket** -- outward steps belong to the human (`enforces: P7`).
- **Pipeline**: **ONE** fixer subagent gets the complete findings list -- never one fixer per finding, that rebuilds context and reruns suites redundantly. The fixer reports what changed, tests run, and results.
- Before the pipeline dispatches that fixer, persist one started `fix` event. Bind it to the source review event and reserved report path.

## Step 8: Output

- **Default**: markdown, pipe-delimited finding tables grouped by severity (no `Field:` blocks, no box-drawing separators, ASCII `->` not middot) plus an Actionable Findings summary.
- **`mode:agent`**: one raw JSON object -- no code fence -- matching `schemas/review-envelope.schema.json` exactly. `clean` = no P0-P2 actionable findings; `actionable` = fixable findings present; `blocked` = open P0/P1 the caller must resolve before advancing.

When a ledger-backed event exists, persist this exact output as the event's authoritative immutable result. Do not summarize, normalize, or re-render its bytes before publication.

Requirements Completeness rule: if the diff confirms observable behavior absent from or contradictory to the approved artifact set, and no separate committed deviation addendum records that behavior, the finding stays actionable and the verdict cannot be `clean`. Preserve the existing plan-conflict handling outside this skill's suppression logic: a plan-mandated conflict still goes back to the caller/human rather than being silently authorized by the addendum rule.

Plan-body immutability rule: a plan whose body has been modified post-approval — detected by body_seal mismatch, body diff against the approved commit, or an unauthorized re-seal (any re-seal not performed by interactive deepening or the complete one-time adoption branch) — is an actionable finding that blocks `clean`. Only the complete, baseline-proven, first-hand-approved adoption branch described below can suppress this finding outside interactive deepening.

### Adoption-only review branch

The reviewing consumer may suppress the ordinary unauthorized-reseal finding only for one complete, first-hand-approved adoption migration. The review must verify the exact baseline commit and repo-relative plan path, old and new seals, canonical reproduction command, and byte-identical canonical bodies under the shared UTF-8/universal-newline read and literal extraction. It must also verify that the migration commit changes only `body_seal` and records `(baseline commit, plan path, old seal, new seal)`, the reproduction command, and the approval.

Changed baseline bodies reject with `changed-body`; an unavailable baseline rejects with `missing-baseline`; and missing evidence rejects while naming exactly `approval`, `baseline commit`, `plan path`, `old seal`, `new seal`, or `reproduction command`. A later reseal is still unauthorized and must be rejected with `interactive deepening`. If the transition was interrupted, review requires compensation to a clean target-only state and fresh first-hand approval before any retry.

The review must account for all six durable outcomes: `success` is one clean seal-only commit; `forced-failure` is an unchanged HEAD with one dirty target-plan seal diff and no migration commit; `rerun` fails closed until compensation and fresh approval; `compensation` restores only the target plan while HEAD stays unchanged; `headless` rejects before any write for missing approval; and `cancellation` distinguishes clean pre-write cancellation from post-write forced failure followed by operator-owned compensation. No generic reseal bypass is reviewable.

Outward-publication recognition check: a plan carrying the stateless fallback ("No stateful ceremony") whose units include outward-publication transitions (push to remote, create remote repository, publish to registry, create platform release, change visibility) has a matrix-requirement gap that blocks `clean`.

Stateful ceremony evidence gate: a finding remains actionable and the verdict cannot be `clean` when any applicable matrix cell or corresponding evidence record is missing; isolation is unproved or a real target remains reachable; the observed failure came from the wrong mechanism; or the observed post-state, rerun, rollback or compensation, headless, or cancellation or abort behavior differs from the approved matrix. A post-approval change to a matrix row or outcome is observable behavior and requires item 1's separate committed deviation addendum before review can return `clean`; do not rewrite the approved matrix or treat evidence of the new behavior as authorization.

Layer-mismatch rule: when a completion claim in the reviewed material rests on best evidence sitting below the claim's layer (evidence-tier ladder, claim layer, and layer-mismatch, defined in the repo's `CONCEPTS.md` where present), that is an actionable layer-mismatch finding, and the verdict cannot be `clean` while it stands. When no spec criterion or requirement implies a claim layer, the mismatch test is undecidable -- file an unverifiable-claim finding naming the missing layer instead. Layer-mismatch findings pass through the normal Suppression Policy like any lane finding, with no special exemption. This rule binds findings and verdicts (structured output), not the reviewer's surrounding prose.

## Suppression Policy

Before any finding survives to a report, check it against `references/suppression.md` -- the merged false-positive catalog and protected-artifact list. A finding matching a suppression category is dropped outright, never routed to a soft bucket.

## Receiving a Review

When someone else's feedback is the input, not a diff you're dispatching lanes over: follow `references/receiving.md` in full -- read, verify against codebase reality, evaluate, then respond and implement. Forbidden performative agreement applies regardless of who wrote the feedback.

## Handoff

Standalone: report and stop. Phase-gate: return the verdict to `release-loop`, which advances on `clean` or escalates on `blocked`.
