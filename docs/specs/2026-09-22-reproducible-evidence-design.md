---
title: Reproducible Planning and Review Evidence
status: approved
date: 2026-09-22
schema: spec/v1
---

# Reproducible Planning and Review Evidence Design

## Overview

Require independently replayable evidence for claims used to approve plans and reviews.
Preserve reproduction materials in Git. Store final receipts on a separate Git evidence ref without changing the reviewed HEAD.
Use Podman or Docker isolation. Declare supported environments and block unmet prerequisites.
Reproduce observations and evaluate predicates; do not promise identical LLM wording or exhaustive bug discovery.

## User Scenarios

### S1: Recheck a planning premise

A new planner retrieves the repository without author-local temporary files or shell state.
The planner restores declared inputs, runs the recorded recipe, and checks the claim predicate.
A missing input, unsupported environment, or contradiction prevents approval.

### S2: Reproduce a review finding

A fresh reviewer retrieves the exact source revision and committed reproduction materials.
The reviewer replays the same case in a fresh container against defect-bearing and corrected source.
Only the intended causal difference may change the predicate. Unrelated setup failure proves nothing about the defect.

### S3: Recover evidence after cleanup

A second person clones the repository and explicitly fetches the named evidence ref after the author's worktree disappears.
Recipes, predicates, sanitized inputs, source retrieval instructions, and independent receipts remain available.
Missing external bytes block replay; their digest never substitutes for availability.

### S4: Reject stale acceptance

A source, input, environment contract, recipe, or predicate changes after acceptance.
The consumer rejects the stale receipt and issues a new replay challenge.
Copying an old successful receipt into another gate cannot authorize acceptance.

### S5: Reassess a judgment

A fresh reviewer retrieves cited material and applies the pinned architectural rubric.
The receipt preserves that assessment and any disagreement verbatim.
The gate verifies evidence acquisition and the independent decision; it does not claim deterministic semantic truth.
Unresolved disagreement on a required claim blocks acceptance.

## Scope

### In

- R1: Map each approval-bearing claim to stable source identity and a falsifiable predicate or pinned judgment rubric.
- R2: Preserve source, environment, inputs, setup, and reset materials sufficient for independent replay.
- R3: Supply one executable replay entrypoint with prerequisite checks, isolated execution, observations, and cleanup.
- R4: Require fresh-context independent replay before the applicable approval gate accepts evidence.
- R5: Preserve evidence, declare its support lifetime, and invalidate acceptance when dependencies change.
- Cover standalone planning/reviewing and release-loop callers, including implementing's evidence production.
- Preserve existing runtime artifact ownership, consent, and approved-plan immutability.

### Out

- Universal OS/cloud/hardware provisioning or installing container engines automatically.
- Implicit credential acquisition, image downloads, permission grants, remote publication, or live-service access.
- Identical LLM text, timestamps, or numerical outputs beyond a declared tolerance.
- Historical artifact rewrites or retroactive replay certification.
- A new storage service, review framework, or package dependency beyond the explicitly selected container-engine prerequisite.

## Assumptions and Preconditions

No live execution assumptions are retained as design premises.
The following are selected product decisions, not claims that a replay already passed:

- Declare supported environments; unmet prerequisites block.
- Preserve sanitized reproduction materials in Git by default.
- Store independent results on a separate Git evidence ref.
- Support Podman and Docker isolation with one common restricted execution contract.

The container engine, kernel, repository custody, and orchestration identity source are trusted prerequisites.
A repository writer who can replace all code and trust configuration is outside the cryptographic authenticity claim.
Independent provenance is established by observed harness dispatch or first-hand human verification, never an identity string alone.

## Alternatives and Decision

A prose checklist cannot mechanically reject omitted declared claims, stale receipts, or missing inputs.
A universal hermetic platform exceeds the requested minimum.
Use a shared contract and small packaged replay/validation entrypoint, integrated into existing approval paths.
Reuse scoped publication for runtime copies. Use Git for durable material and receipt custody.
Do not generalize the existing cycle-specific matrix regenerator into a universal workflow engine.

## Architecture and Claim Inventory

Flow: source claims -> tracked manifest/materials -> gate challenge -> independent replay -> durable receipt -> approval.
Planning validates current premises and verification methods, not yet-unimplemented feature outcomes.
Future obligations name their implementation owner and review gate; they cannot count as current passing evidence.

Use source-local stable claim IDs. The source artifact, not the replay manifest, owns the inventory.
For new plans, require IDs on each retained live-assumption row, acceptance/success criterion, and comparison or guard verification obligation.
Each receives either a planning-time evidence obligation or an explicitly future implementation/review obligation.
Approval-bearing factual assertions elsewhere in a plan must reference one of those IDs or introduce an identified claim.
An explicit empty inventory needs a reviewed reason, not an absent section.

For reviews, use existing finding fingerprints for findings; use transition/outcome IDs for matrix cells.
Completion claims use their source acceptance IDs. Standalone findings without a plan use their review fingerprint.
Other factual assertions used to justify the verdict require source-local claim IDs.
Report-only observations not used for acceptance remain labeled observations, not certified evidence.
No-plan implementation still produces the review-side inventory; skipping a plan cannot skip evidence.

The validator compares manifest IDs against the source-owned inventory and rejects omissions, extras, duplicates, and wrong sources.
A fresh independent reviewer additionally derives claims from the full source artifact and checks that the inventory itself omits nothing material.
Semantic completeness is a reviewer obligation, not a theorem proved by matching two author-controlled lists.
A rubric assessment certifies that the rubric was independently applied; disagreement remains explicit.

## Materials and Supported Environment

Use `evidence/<subject>/` for tracked manifests, recipes, predicates, and sanitized inputs in consuming repositories.
Reject conflicting existing content; do not overwrite or adopt it by path alone.
The manifest binds each material by digest and records source revision, claim layer, gate, owner, and predicate.
Bind relevant OS/architecture, engine/image digest, runtime/tool versions, locale, time, randomness, and dependency locks.
Every relevant dimension has a prerequisite check; every excluded dimension needs a concrete reason.
Use a pre-existing digest-pinned container image. A tag alone or author-local image name is insufficient.
The image must have retained retrievable custody, such as a digest-pinned registry object or an archived OCI image.
No automatic pull occurs during replay. Missing images or unsupported environments block by name.

Retain source through a fetchable immutable Git reference, committed source fixture, or digest-verified source archive.
A local object ID without retrieval is insufficient, especially after squash merges.
Recipes cannot depend on author-home paths, undeclared environment variables, old temporary directories, or ambient credentials.
External/private input records include digest, safe retrieval, authorized verifier access, owner, and retention deadline.
Recheck actual accessibility at each gate. A promised deadline does not prove bytes still exist.
Claims requiring support-lifetime replay require repository-controlled retained bytes or archives, not an external availability promise.
Never commit secrets or private identifying data. Sanitized input cannot prove a condition that sanitization removed.

Host-side staging, restoration, publication, and cleanup use the same containment discipline as runtime artifact custody.
Reject absolute paths, parent traversal, symlink components, archive hardlinks, device entries, and ownership collisions before accessing material.
Extract only regular files and directories into a newly owned root; validate archive entries before extraction.
Use descriptor-relative operations or equivalent race-safe containment; a resolve-then-reopen path check is insufficient.
Apply the boundary before container launch and during output collection, not only inside the container.
Mutation probes cover traversal, symlink escape, link replacement, archive hardlinks, and foreign cleanup targets.

## Replay and Isolation

One entrypoint performs validation, prerequisite checks, fresh-state creation, execution, predicate evaluation, result capture, and cleanup.
Podman and Docker implement the same restricted container contract. Explicit engine selection prevents silent fallback.
Use digest-pinned images, no network, no host namespaces, no devices, no privileged mode, dropped capabilities, and no-new-privileges.
Mount only read-only staged source/inputs and a fresh bounded writable scratch/output area.
Do not mount the home directory, credentials, engine socket, or arbitrary host paths.
The trusted parent invokes the engine; the untrusted recipe cannot access its control socket.
Use an explicit environment allowlist, process/time/resource limits, and container removal after completion or interruption.
Both engines must pass the same capability probes before recipe execution.
Probe denied network, filesystem, credential, process/namespace, and device capabilities; omitted classes and failed probes block.
These checks establish a supported isolation boundary, not protection against container-runtime or kernel exploits.
OS-specific, device, live-network, or credential-dependent claims outside this boundary block; do not substitute simulated success.

Record setup, recipe execution, predicate evaluation, and cleanup separately.
Timeout, cancellation, setup failure, missing inputs, and failed predicates never create accepted results.
Retain bounded sanitized failure observations without modifying original evidence.
For causal claims, run a control pair with the same recipe: defect-bearing versus corrected source, or the single causal input changed.
Setup must succeed in both. Only the named effect-bearing observation may satisfy the causal predicate.
For invariance claims, repeat identical declared inputs and compare under the predeclared tolerance.
A fresh reviewer rejects always-true predicates, fixture-label hard-coding, and comparisons of irrelevant metadata.

## Independent Gate and Durable Receipts

Use the existing review event as the replay challenge, bound to subject, source identity, and evidence manifest digest.
Persist that event before dispatch. Do not introduce a parallel challenge or approval lifecycle.
The orchestrator observes a fresh reviewer or first-hand verifier executing that event and retains provenance.
The evidence author cannot attest their own independence. Relabeling a producer ID is insufficient.
Self-review degradation blocks certification; it never silently becomes independent acceptance.
One event accepts at most one matching immutable result. Old receipts cannot satisfy a new event.
Interrupted execution follows existing event resume rules and never manufactures another accepted observation.
Existing exact-head phase reuse may reference only the same completed event and manifest, after fresh availability and expiry checks.
It allocates no event, accepts no new receipt, and claims no fresh execution.
A new event, changed requirement set, different reviewer class, or new human approval obligation requires fresh matching evidence.

Preserve `review-body/v1`, `review-result/v1`, and phase-artifact ownership as the authoritative lifecycle.
Store byte-identical evidence and the event/journal bindings on `refs/notes/compound-loop-evidence` for durable transport.
This ref is an archive of existing authority, not another issuer of approval.
Records have content-addressed immutable identities; append with compare-and-swap and reject conflicting writes.
Do not move the reviewed branch when storing a receipt.
Standalone certification explicitly creates or selects a valid scoped progress record using existing initialization.
It then uses the same publisher and review-event operations as loop callers; no parallel standalone event store exists.
A standalone report without scoped custody remains uncertified and cannot satisfy an approval gate.

Archive all referenced evidence bytes, manifest, sealed review output, ownership entries, and approval references as one complete generation.
Restoration into an empty disposable location verifies that generation; it never imports authority into an occupied active scope.
A missing member or mismatched binding blocks verification. The original `.tmp/` directory is never needed.
Results bind event, source, material digests, observed environment, bounded observations, predicate, verifier provenance, and timestamp.
For rubric claims, preserve the independent assessment verbatim alongside its pinned evidence.
Fetch instructions explicitly name the evidence ref; a default clone does not fetch it.
Publication requires the same first-hand outward-action consent as other Git pushes.
Before durable acceptance, prove retrieval from declared remote custody or a repository-controlled durable Git bundle outside the disposable worktree.
Local-only preparation is not durable acceptance. Missing custody or publication consent blocks this gate, not permission checks.

## Issue 37: Baseline-Aware Evidence and Human Approval

Issue: https://github.com/teslamint/compound-loop/issues/37

Compound-loop owns generic evidence custody and event binding.
Consuming repositories own test inventories, lint rules, report semantics, and the machine-readable project verification receipt.
The generic implementation must contain no consuming project's test names, lint rules, or source-path constants.

Publish each RED/GREEN output and project verification receipt from the selected scope's `.tmp/` through the existing publisher.
Final targets live under `evidence/<unit>/`; register every final path and digest in `.phase-artifact-ownership.json`.
The canonical manifest binds schema, unit, review event, full baseline/head identities, changed verification-asset paths, and requirement references.
It also binds RED/GREEN final paths and hashes, project receipt path/hash, required reviewer class, and approval event/artifact reference.
Final references to `.tmp/`, missing bytes, unowned targets, path substitutions, and hash mismatches fail with named diagnostics.
The project receipt supplies the verification-asset inventory; the generic checker validates its binding and complete declared changed-path coverage.
Project-specific classification remains outside compound-loop. Empty or incomplete coverage cannot pass by omitting paths from both records.
Independent review compares the project inventory with the actual baseline-to-head diff and declared requirements.

The sealed source plan declares the canonical required reviewer class for each applicable requirement.
The consumer derives that class from the approved contract set and deterministically compares it with the manifest.
The manifest cannot choose or downgrade it. Missing, unknown, conflicting, or weaker classes block by name.
A source-plan human requirement plus an agent-class manifest must fail even with a sealed clean agent result.
Without a plan, bind reviewer class to the explicit caller requirement recorded before dispatch; absent direction defaults to independent agent review.
Human approval requirements in the caller or applicable approved contract always take precedence over that default.
An agent `clean` result, reviewer name, role string, or sealed review output is not human approval.
The orchestrator records a first-hand interactive approval for the exact event, reviewed baseline/head, requirement set, and manifest digest.
The approval artifact binds the reviewer, those values, the issued gate, and answer timestamp.
Use existing USER-gate issue/reservation/consumption semantics; add a narrowly typed semantic-review gate rather than a second approval framework.
Relayed, stale, mismatched, missing, headless, or synthetic fixture answers cannot authorize live acceptance.
Fixtures test rejection and valid protocol shape only; they never prove a person approved real work.

Issue acceptance mapping:

1. Publisher accepts only selected `.tmp/` sources and immutable `evidence/<unit>/` targets.
2. The journal records every published final and digest.
3. Fresh-clone verification retrieves the complete durable generation without original temporary files.
4. Missing, unowned, mismatched, or temporary references fail by name.
5. Agent-only clean results fail when independent human approval is required.
6. Human approval binds reviewer, baseline/head, requirements, and manifest.
7. Mutations cover missing files, substituted paths, changed digests, incomplete coverage, and forged approval-shaped strings.
8. Generic code contains no consuming project's test names, lint rules, or source paths.
9. Existing review seals, event lifecycle, and ownership remain authoritative; the Git ref only preserves and transports their bytes.

## Plan Approval and Exact-Head Rules

Plan acceptance binds the committed draft revision and canonical immutable body digest before approval.
The approval transition verifies that body again and permits only the existing authorized status/body_seal changes to the plan.
Changes to the body, other frontmatter, or bound reproduction materials require fresh evidence.
The receipt remains bound to the reviewed draft body and the verified approval transition, avoiding a self-referential commit cycle.
Review receipts live on the separate evidence ref, so the existing exact-HEAD review gate remains unchanged.
An evidence receipt is not permission to push, merge, or supersede an approved spec.

## Retention and Invalidation

Preserve tracked materials and evidence-ref objects while their dependent claims remain supported.
Archive local runtime state using existing custody; it must not be the only copy of reproducibility materials or final results.
Verify source and evidence refs remain retrievable before pruning pre-squash branches.
Changing source, recipe, input, environment contract, predicate, or required claim inventory invalidates dependent acceptance.
External expiry or unavailability blocks current acceptance, even when historical results remain readable.
Only repository-controlled bytes receive the support-lifetime retention guarantee; external metadata records historical observation, not continued availability.
Keep prior records immutable. Introduce no automatic deletion or historical recertification.

## Mandatory Planning-Time Prototype Gate

After Design approval, Planning must demonstrate the load-bearing replay assumptions before plan approval.
This gate is mandatory, independent of whether the normal planning deepening triggers fire.
Prototype code is disposable experimental code, not authorization to start production implementation.
Preserve its source, inputs, environment requirements, exact commands, bounded observations, and predicates as committed reproduction materials.
Run three bounded experiments:

1. Preserve a complete evidence generation through a local bare remote and the evidence ref.
   Remove the original disposable temporary state. A fresh clone must fetch and validate every preserved byte and binding.
2. Run one causal control pair and denied-capability probes through both Podman and Docker.
   Both engines must distinguish the causal change while setup succeeds. Missing engines or isolation failures block plan approval.
3. Exercise existing publisher/review-event primitives with a prototype of the proposed evidence bindings.
   Reject missing evidence, altered digests, wrong event/baseline, human-to-agent downgrade, and forged approval strings.
   Observe one first-hand human approval for the exact prototype manifest and reject its use with a changed manifest.
   Synthetic approvals remain protocol tests only and cannot replace that first-hand observation.

A fresh verifier must reconstruct and rerun all three experiments using only the preserved materials and declared supported environment.
The verifier records actual outputs and failed attempts, not an endorsement of the author's summary.
Use existing custody and current first-hand gate machinery as the bootstrap authority; never assume the unimplemented replay gate already exists.
The experimental verifier must execute real local primitives, not mocks that echo expected acceptance.
Record prototype-only code separately from existing primitives and explicitly bound what the experiment proves.
No network publication, installation, or permission grant is implied by this gate.

Failure, unavailable environments, missing inputs, or unsuccessful independent replay block plan approval.
Resolve the cause or return to Design for an explicit requirement change; do not relabel the blocker as implementation-time work.
Prototype success establishes feasibility of these paths, not completion of R1-R5, Issue 37, or the production implementation.
Production behavior still requires its own regression tests, independent reviews, and semantic evals.

## Testing and Eval Contract

Use disposable repositories and existing Python/shell test conventions. Test actual consumers, not prose substrings.
Before implementation, commit deterministic fixtures and a versioned semantic-evaluation corpus with labels and grading rules.
The corpus covers plans with/without origin, standalone/loop reviews, matrix cells, completion claims, and rubric judgments.
Include joint source-inventory/manifest omission, irrelevant or always-true predicates, hard-coded effects, forged independence, and copied receipts.
Labels come from explicit planted defects and independently checked controls, not the candidate reviewer's verdict.
Use disjoint development and held-out sets. Freeze the held-out set and thresholds before changing prompts.
On the held-out set, require zero unsupported acceptances across at least 60 negative cases and zero wrongful blocks across at least 30 valid controls.
Report raw counts and Wilson 95% intervals; these are finite-corpus acceptance bounds, not universal semantic completeness claims.
Any observed failure blocks this change; no post-hoc threshold relaxation or relabeling to fit results.
Run deterministic gates in ordinary validation and semantic evals when affected skill/contract behavior changes.
Require recorded model/version, prompt digests, and bounded per-case outputs; missing provider availability blocks semantic acceptance.
Planning specifies the exact executable harness and command before implementation, using the existing conformance conventions where applicable.

## Success Criteria

1. R1: Required claims cannot disappear from declared inventory acceptance.
   - Measured by: real consumer fixtures reject omitted, extra, duplicate, and wrong-source IDs. Semantic evals reject a claim omitted from both inventory and manifest.
2. R2: A fresh verifier restores materials without author-local state.
   - Measured by: fresh-clone replay plus explicit evidence-ref fetch after author-workspace removal; missing source, image, input, and engine prerequisites block by name.
3. R3: Replay establishes the claimed effect rather than an unrelated failure.
   - Measured by: causal control pairs and setup-only failures through the same entrypoint; hard-coded and always-true recipes fail semantic evaluation.
4. R4: Acceptance requires independent challenge-bound execution.
   - Measured by: actual gate fixtures reject copied valid receipts, producer self-attestation, wrong challenge/source, missing provenance, and interrupted runs; independent controls pass.
5. R5: Changes and unavailable dependencies invalidate acceptance without rewriting history.
   - Measured by: mutate each bound dependency, expire external retention, and remove external input before its deadline; each blocks and prior records remain byte-identical.
6. Standalone and loop consumers enforce the same contract without retroactive certification.
   - Measured by: standalone plan, standalone review, no-plan implementation handoff, and loop cases; historical records remain readable but uncertified.
7. Receipt storage terminates without relaxing exact-head review.
   - Measured by: publish a receipt on the evidence ref and verify branch HEAD remains unchanged; approved-plan status/body_seal-only transition passes, body mutation blocks.
8. Both supported engines enforce the declared isolation contract.
   - Measured by: identical Podman/Docker capability probes and replay cases; unsupported or unavailable engine blocks before recipe execution.
9. Semantic evidence meets the frozen eval bounds.
   - Measured by: at least 60 held-out negative and 30 valid controls with zero errors, per-case outputs, and reported Wilson intervals.
10. Existing ownership, consent, plan immutability, and Python support remain intact.
    - Measured by: targeted affected suites followed by `bash scripts/validate.sh`; no tracked-target bypass in the existing scope publisher.

11. All nine Issue 37 acceptance criteria hold without project-specific lifecycle duplication.
    - Measured by: real publisher/verifier fixtures map one-to-one to the nine criteria above, including fresh-clone recovery and every listed mutation.
12. Required human semantic approval cannot be replaced by an agent seal.
    - Measured by: human-to-agent class downgrade, missing/unknown/conflicting classes, and missing, relayed, stale, wrong-baseline, wrong-requirement, wrong-manifest, or forged-string approvals fail. An observed first-hand approval passes its exact binding; synthetic fixtures prove protocol behavior only.

13. Planning cannot approve feasibility claims before the three mandatory prototypes pass independent replay.
    - Measured by: committed prototype materials and fresh-verifier results for all three experiments. Missing, failed, author-only, or unavailable results block plan approval; future production obligations remain distinct.

## Risks

- Structural equality cannot prove arbitrary prose complete. Semantic evals bound observed performance; independent reviewers retain responsibility.
- Container engines are trusted dependencies. Unsupported recipes block rather than gaining extra privileges.
- Notes refs require explicit fetch/push and may face remote policy restrictions. Detect unavailable custody and report local-only status.
- Private evidence may be impossible to sanitize faithfully. Block the claim rather than disclose it or change its meaning.
- New verdict requirements are a behavior change. New acceptances use the new contract; historical records remain historical.

## Open Decisions

Planning owns exact JSON field names, packaged command syntax, fixture implementation, and unit boundaries.
It must preserve the source-ID mapping, notes-ref custody, challenge protocol, isolation contract, and eval bounds defined here.
