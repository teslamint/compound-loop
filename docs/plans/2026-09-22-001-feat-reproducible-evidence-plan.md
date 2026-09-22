---
schema: plan/v1
title: Reproducible Planning and Review Evidence
type: feat
status: approved
body_seal: f5110611061176cdb4a9f3a2f5d2d4742a6cf2cc307a4a14f13028449dc4b409
date: 2026-09-22
execution: code
origin: docs/specs/2026-09-22-reproducible-evidence-design.md
---

# Reproducible Planning and Review Evidence

## Goal

Require restorable, independently replayed evidence before new planning and review acceptances.
Keep existing review events, publisher ownership, human consent, and exact-head gates authoritative.
Complete R1–R5 and all nine Issue 37 criteria without adding a storage service or a second review lifecycle.

## Current evidence placement contract

The USER-directed addendum `docs/deviations/2026-09-22-minimal-gate-evidence.md` supersedes the origin spec's project-sidecar requirements.
The original spec remains unchanged. This draft changes evidence placement and authorship, not R1-R5 or Issue 37 integrity obligations.

## Assumption Recheck

Origin spec retains no live assumptions; no assumption recheck required.

## Planning-time evidence

The mandatory experiments passed independent replay before this draft was written.
They prove bounded feasibility, not production completion.

| Claim | Preserved source and observation | Bound |
|---|---|---|
| P1: complete generations survive removal of original fixture state | `evidence/prototypes/reproducible-evidence/transport.py`; `observations/independent-transport-receipt.json`; `observations/independent-generation-manifest.json` | Local bare remote, explicit evidence-ref fetch, six members, unchanged reviewed HEAD, two rejected mutations. Source commit `1da7a0e7cc327e977818d908ead9f5c0c5423459`; transport bytes remain unchanged in `46ff93ff806e8c640c6ddf07c4276458c1fa69c1`. |
| P2: both engines distinguish an actual kernel effect | `isolation.py`; `observations/independent-kernel-commands.json`; `observations/independent-kernel-result.json` | Source `46ff93ff806e8c640c6ddf07c4276458c1fa69c1`; root writes fail/fail/succeed with read-only on/on/off. Both engines pass 21 other checks per run. Earlier arithmetic observations are superseded. |
| P3: a separately observed human response binds one published challenge | `authority.py`; `observations/user-observed-approval.json`; `observations/independent-authority-verify.json` | Actual interactive approval of manifest `eab3729bb116a694e452c48691da14ad38caa7693cfcd83289a6ef28032420d9`; one positive and 13 negative probes pass. Identity depends on the trusted observer, not receipt strings. |

All abbreviated observation paths above are beneath `evidence/prototypes/reproducible-evidence/`.
`observations/independent-verifier-report.json` retains the verifier's full report, failed attempts, environment, commands, and custody paths.
`docs/reviews/2026-09-22-reproducible-evidence/prototype-invariant-round2.json` records the corrected invariant review.
Its pending human-positive condition was subsequently exercised by the recorded interactive response and independent verifier.
The verifier used only preserved source/image bundles and the declared installed environment.
The current source bundle has SHA-256 `1ad96e894fe6c8c1d7fd7512f2b3b58734a1712e3d3f6e11f2eca070c8b9a9a0`.
The retained image archive has SHA-256 `7439b02a02008c453e53e5d0a453dd4a1db3a95e2e099ddaff9d01815e64ebb7`.
Both live in base-checkout custody outside the disposable Orca worktree; the report names their exact locations.
The prototype event adapter is experimental. U2 must replace that missing packaged operation in production.

Additional pre-approval integration prerequisite: retain initial Claude, Codex, and OMP support.
The user explicitly rejected an OMP-only reduction in the first-hand scope decision recorded under observations/native-harness-scope-user-observation.json.
The OMP native Eval probe observed actual two-engine replay and enforced per-worker tool access without an extension or service.
Main subsequently bound real replay to a Claude native tool call and a fresh Codex app-server thread.
The Codex ungranted case produced no kernel execution; both Codex cases recorded zero hook executions.
See `observations/native-main-claude-positive.json` and `observations/native-main-codex-workers.json`.
Initial native UI attempts produced no approval. A later Claude 2.1.269 form returned a direct USER response bound to its request.
`observations/native-ui-confirmation.json` preserves that positive response and the separate, explicit experiment consent.
Codex connected but listed zero tools. Its second MCP server process failed because both connections shared one exclusive output directory.
`observations/native-ui-multi-connection-regression.json` reproduces the failure and verifies separate connection custody without provider calls.
A later Codex 0.155.1 run registered the tool and returned one direct USER response through two separate MCP connections.
`observations/native-codex-repaired-ui-positive.json` binds the request ID, response hash, connection, consent, and 45.165-second execution.
These observations establish native transport feasibility, not packaged production integration or approval of this plan.
The initial delegated experiments exceeded consent limits; `observations/native-experiment-scope-incident.json` preserves that failure and missing evidence.
Main used the renewed grant without exceeding its limits. Failed or incomplete experiments are not acceptance evidence.
The observer contract below is therefore a pending integration obligation, not an implemented or cross-harness-verified capability.

## Architecture notes

### Existing authority and known patterns

- `skills/implementing/scripts/phase-artifact-integrity.py` initializes standalone implementing scope and invokes the existing publisher.
- Both packaged copies of `phase_artifact_core.py` currently match byte-for-byte. Preserve that existing distribution contract.
- `skills/release-loop/scripts/run-artifact-integrity.py` owns scoped discovery, initialization, restoration, and descriptor-relative recovery patterns.
- `scripts/test-run-artifact-integrity.sh` contains executable review-event behavior in `ReviewFixture`, including `verify_re_review`.
  No production packaged review-event allocator was found. U2 packages those existing semantics; it does not invent another event store.
- `validate-plan-frontmatter.py::compute_body_seal` defines canonical plan-body extraction. Reuse its exact contract.
- `docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` prohibits hand-authored completed events and fixed dispositions.
- `docs/solutions/workflow-issues/procedural-skill-text-stateful-archive-contract.md` requires exact interrupted states and recovery ownership.
- `docs/solutions/workflow-issues/review-introduced-state-machine-deviation.md` governs any post-approval behavior change.
- `CONCEPTS.md` supplies source inventory, discriminating criterion, invariance guard, claim layer, and review event terminology.
- The cycle-specific `skills/release-loop/scripts/regenerate-matrix-evidence.py` remains cycle-specific. Do not generalize it.

### One lifecycle, minimal evidence per approval boundary

Compound-loop derives one canonical manifest for each existing approval event from existing source, tests, commands, and observed outputs.
Consuming projects create no evidence-only files, verification receipts, approval JSON, or dedicated evidence-checking scripts.
Consuming projects must not author evidence-generation plans, including extra sections or checklists in existing plans.
Compound-loop derives collection, preservation, and replay procedures from existing requirements, source, tests, and commands.
Clarification may request missing requirements or existing commands, never delegate evidence-generation planning to the project.
`reproduction-materials/v1` is a harness-generated manifest section, not a tracked project sidecar.
It binds recipes, predicates or rubric bytes, sanitized inputs, environment, controls, and retrieval.
Reuse existing project recipes; capture necessary additional replay instructions inside harness custody, never mandatory project source files.
Every material has a relative path or immutable object reference, SHA-256, size, and role.
Source selectors are full Git object IDs or the literal `reviewed-head`.
Resolve `reviewed-head` only from the allocated event; never from a mutable branch during replay.

After required materials have immutable owned snapshots and content identities, create publisher-owned `replay-manifest/v1` beneath the selected runtime scope.
It binds full baseline/head IDs, resolved source IDs, source inventory/body digest, materials digest, event, requirements, and canonical reviewer class.
It also binds harness-collected changed verification assets, RED/GREEN observations, and a reserved approval-artifact reference.
Derive these values from the committed contract, actual diff, and publisher journal; do not trust manifest-selected authority.
The approval reference names a reserved path, not a self-referential future digest.
Capture required bytes through the scoped publisher; archive them on the existing evidence ref before acceptance, without an evidence-only source commit.
The runtime manifest is the challenge input, not another source of requirements.

Compound-loop derives `claim-inventory/v1` from the authoritative source and retains it as a manifest section.
Reuse existing requirement IDs, anchors, finding fingerprints, and transition IDs; do not require projects to add a duplicate JSON inventory.
Each claim has `id`, `source_anchor`, `statement`, `layer`, `obligation`, `owner`, `gate`, and `required_reviewer_class`.
`obligation` is `planning-time` or `implementation-time`.
Reviewer classes are `independent-agent` and `human`; human requirements dominate defaults.
Missing, unknown, conflicting, or weaker authority fails closed.
An explicit empty inventory requires a reason and independent semantic review.
Finding fingerprints and transition/outcome identities remain their existing stable IDs.
The parser compares exact sets and source identities; an independent reviewer checks omissions from both sets.
Ambiguous source requirements block for clarification, not sidecar creation or invented predicates.

Keep one canonical manifest and one immutable generation per completed approval event, not per worker or micro-task.
Reuse the existing ledger, sealed review result, ownership journal, and privileged authority records; do not create parallel summary documents.
Logical schemas are manifest sections where authority permits, not a requirement for one physical file per schema.
Store identical raw bytes once using Git object identity; retain distinct execution, authorship, outcome, and consent bindings.
Scratch files are not acceptance evidence until captured; final references never depend on `.tmp` or author-local paths.
Failed attempts retain bounded observations within existing event custody, not mandatory per-attempt narrative reports.
No existing evidence is deleted or automatically pruned. Trust-separated authority and immutable history take precedence over reducing file count.

### Minimum sufficient replay closure

Select evidence by the acceptance decision and its replay dependencies, not a target file count.
For every accepted claim, preserve source commit reachability, required input bytes, and exact setup, execution, predicate, and cleanup instructions.
Bind dependency locks, relevant runtime and tool versions, container image identity, and all effect-bearing environment controls.
Retain baseline and corrected-source bindings plus the causal control when the claim depends on their difference.
Preserve bounded actual results, exit status, failure stage, independent assessment, and required native consent provenance.
A digest identifies bytes; it never replaces unavailable input, source, image, or a runnable predicate.
Reuse reachable immutable Git objects for existing source and tests; capture otherwise disposable required bytes in the same generation.
External prerequisites must have verified retrieval and a declared support lifetime. Unavailable dependencies block current acceptance.
Never claim universal hermetic replay or install, pull, or contact a service without the existing authorization.

Do not preserve duplicate prose, whole agent transcripts, unrelated debug dumps, or every intermediate workspace snapshot by default.
Retain failed or cancelled attempt identity and decision-relevant observations; do not hide contradictory results to reduce storage.
Required output that exceeds capture bounds blocks certification rather than passing from a truncated summary.
Material selection itself receives independent completeness review against the original claim and actual execution.
This change minimizes new capture; it authorizes no deletion of existing evidence or automatic garbage collection.

### Reproducible Builds principles within the replay contract

Apply the [definition](https://reproducible-builds.org/docs/definition/) and [environment recording](https://reproducible-builds.org/docs/recording/) principles.
Declare source identity, relevant environment, instructions, and expected outputs before execution.
Record environment facts automatically in the existing manifest, analogous to buildinfo; do not require another project file.
Relevant variation controls include time, locale, timezone, randomness, paths, input ordering, and archive metadata.
Pin these only where they affect the claim; do not record the entire host environment or secrets.

Choose the comparison domain from the source claim before replay:
- A claim of reproducible build output requires byte-identical declared primary artifacts from two fresh builds under the declared environment.
- A behavioral claim uses its recorded predicate and causal controls, not byte-identical logs or timestamps.
- A judgment preserves retrieved evidence, rubric, independent assessment, and disagreement; it does not promise identical model wording.

Different fresh work directories must not introduce an undeclared author-local dependency.
Any broader environment invariance claim requires changing that dimension while preserving the intended inputs.
Do not normalize differences after observing failure or silently downgrade artifact equality to a weaker predicate.
Build-time deterministic controls belong in the declared recipe and must be supported by the existing toolchain.
Raw outputs remain available for inspection; metadata differences alone do not demonstrate the claimed effect.
U3 binds the comparison domain, U5 executes the existing replay interface, and U7 checks matching and deliberately changed outputs.
This borrows reproducibility principles; it does not add a general build service, new dependencies, or mandatory project-wide deterministic-build remediation.

### Packaged boundaries

Use standard-library Python, Git, and the explicitly selected preinstalled container engine.
Do not add dependencies or install, pull, provision, or acquire credentials automatically.

`review-event-integrity.py` packages allocation, manifest binding, completion, linked re-review, defer, set-gate, and verify-gate operations.
It uses the selected progress record, `review-body/v1`, `review-result/v1`, and phase ownership.
It also packages issue/reserve/consume for the narrowly typed `semantic-review-approval` gate.
Actual observer provenance remains an orchestrator responsibility.
Read human observation only from the existing trusted gate receipt created by the first-hand orchestrator.
The producer may submit candidate evidence, but cannot populate that receipt or select its trust source.
No CLI flag turns a submitted digest, role, session name, or file into observed authority.
The harness observer writes selected gate state outside the producer's writable artifact surface; ordinary publisher targets cannot mint it.
If the harness cannot separate that authority surface, live human certification is unavailable and blocks.
This excludes attacks by the trusted orchestrator, host administrator, or a writer replacing all trust configuration.
Bind issued session, nonce, request digest, issued time, and expiry into reservation and consumption.
Answers expire 60 minutes after issue and cannot cross the trusted interaction session before first acceptance.
Check freshness before reservation, consumption, completion for acceptance, and reuse.
Expiry requires a new event/request and actual response; historical approval bytes remain unchanged.
Resumed reservations require first-hand reconciliation, never automatic redelivery.
Test all expiry boundaries with a controlled clock seam.
Production documentation must state this trust boundary explicitly.
Allocation reserves an event ID first. `bind-manifest` atomically binds one canonical manifest and source-inventory digest to that started event.
No dispatch occurs while either binding is absent.
Repeat both digests in the sealed result header; completion, replay, re-review, and gate verification compare them with the event.
Changed digests require a new event, never rebinding.

`replay-evidence.py` is the single replay entrypoint.
Its subcommands are `validate`, `run`, `archive`, `restore`, and `verify`.
`validate`, `run`, `archive`, and active-scope `verify` require exact `--repo`, `--progress-path`, and `--manifest` selectors.
`run` selects `--engine podman|docker` from the orchestrator's trusted installed profiles, never repository instructions.
That outside-repository allowlist fixes executable identity, local socket/context, daemon identity, and approved capability limits.
Reject remote endpoints and manifest endpoint overrides. Clear ambient engine connection variables before invoking the trusted executable.
Verify daemon identity before staging and bind its observed profile into results; mismatch blocks recipe execution.
It validates, stages, probes, executes, evaluates, records, and cleans up in one invocation.
`archive` preserves only already-owned authority; it cannot complete events or approve claims.
`restore` writes an empty owned destination, never an occupied active scope.
`verify` returns `accepted`, `blocked`, or `historical-uncertified`, with named reasons.
The replay and event modules expose `async invoke(argv, observer=None)` and return their declared dictionaries after awaiting native operations.
Live observers are required to mint dispatch, replay, and USER authority, not to read an already anchored authority record.
Read-only verification may accept the same event after controller exit only through the independent custody anchor defined below.
Unanchored receipts and self-consistent caller bundles remain historical-uncertified; they never create authority.
Material restoration and candidate execution alone remain non-certifying.
Consumers may advance only on `accepted`.
Missing output or any other value blocks as `verifier-unresolved` or `verifier-unknown-outcome`.

Exact custody CLI contract:
- `archive --repo R --progress-path P --manifest M [--bundle-out B]` archives locally and optionally exports a complete bundle. Through the native controller with a live observer it also anchors the generation before export; a raw CLI archive never anchors and stays `archived-local`.
- `restore --generation G --destination D --bundle B` restores the named generation from a bundle.
- `restore --generation G --destination D --remote URL --ref refs/notes/compound-loop-evidence` explicitly fetches that ref before restoration.
- Bundle and remote selectors are mutually exclusive. G is a full generation SHA-256; D must be empty and owned.
- Remote retrieval uses only a trusted declared URL and existing authorization; unsupported transport or required new credentials block.
- `verify --repo R --progress-path P --manifest M --restored D` checks matching restoration and all current gate prerequisites.
- Archive JSON contains `state: archived-local`, `generation`, `ref_oid`, `reviewed_head`, and optional `bundle_path`/`bundle_sha256`.
- Restore JSON contains `state: restored`, `generation`, `destination`, `custody_kind`, and verified member/source digests.
- Archive/restore success exits 0 but is not approval. Verify exits 0 only for accepted; blocked or historical-uncertified exits 1.
- Argument errors exit 2. Missing/partial output or unknown states block; no consumer accepts process exit alone.

### Isolation and safe host operations

Initially certify Linux arm64 image execution through the observed Podman/Docker environment.
Declare host OS, architecture, engine version, image archive/digest, runtime, locale, clock policy, randomness, and resource bounds.
Any other environment needs its own successful capability profile before acceptance; never infer portability from CLI availability.
Preserve the repository's CPython 3.9–3.14 support for packaged host code.

Use no network, host namespaces, devices, privileges, ambient environment, or host-directory mounts.
Drop all capabilities, set no-new-privileges, run non-root, and bound processes, CPU, memory, time, output, and scratch space.
The initial capability profile uses the measured limits: one CPU, 128 MiB memory, 64 processes, and 16 MiB no-exec scratch.
Each engine operation has a 60-second deadline; collect at most 1 MiB stdout and 256 KiB stderr per stage.
Oversized output terminates execution and blocks acceptance; never buffer unbounded subprocess output.
Larger resources or executable scratch require a separately validated profile, not an implicit privilege increase.
Stage data into a fresh engine-managed volume through a trusted helper; mount it read-only for the recipe.
For Podman, disable its implicit writable read-only tmpfs behavior explicitly.
The recipe never receives engine sockets or credentials.
Require the same denied-capability probes on both engines before executing any recipe.
Record setup, execution, predicate evaluation, and cleanup separately.
A failed setup is not a reproduced defect.

Host material paths remain relative to an opened owned root.
Acceptance custody comes only from a closed orchestrator-owned profile outside the producer's writable surface.
Caller-selected `--bundle-out` remains available for archived-local export, but cannot select acceptance custody or its authority anchor.
The trusted profile fixes the custody repository, approved bundle root or remote/ref, retention owner, and support-lifetime policy.
Reject temporary/disposable roots, unregistered destinations, foreign collisions, and inaccessible custody before certification.
Use descriptor-relative reads, creates, publication, and cleanup with identity checks.
Reject symlinks, traversal, absolute material paths, hardlinks, devices, archive collisions, and link replacement races.
Validate all archive entries before extraction into a newly owned destination.
Trusted host limits: 1 GiB compressed input, 1 GiB total expansion, 512 MiB per member, and 10,000 members.
Limit paths to 32 components and 1,024 UTF-8 bytes. Count streamed bytes, not only declared sizes.
Abort before over-limit writes; retain failures and clean only the owned partial destination.
Restore Git without unbounded checkout; inspect object sizes and stream selected blobs under these limits.
Apply host limits before engine loading, archive extraction, and output collection.
Harden the existing publisher rather than placing an unsafe path reopen behind a safe staging check.
Keep both distributed phase-core copies synchronized; do not relax tracked-target rejection.

### Durable custody and invalidation

Store complete immutable generations on `refs/notes/compound-loop-evidence` with compare-and-swap updates.
A generation contains manifest, material bytes, observations, sealed outputs, ownership entries, source bindings, and approval references.
Archive commits retain required source commits as parents, so referenced source objects remain reachable.
The ref's tree indexes immutable generations by canonical generation digest.
A previous generation cannot be rewritten; a conflicting writer must revalidate against the new ref before retrying.
The reviewed branch HEAD never moves during archive, export, or receipt publication.

Before acceptance, restore from an explicitly fetched remote ref or a verified durable Git bundle outside the disposable worktree.
The controller restores G into a newly owned scope-relative verification directory after archive/export.
It restores from the profile-selected bundle or explicitly fetched trusted ref, never from the original working output.
It passes that exact destination to `verify --restored D` and requires the returned generation to equal G.
Preserve the resulting verification record through the publisher; remove only the owned restored staging directory after success or named failure.

Authority survives process exit without treating archived bytes as their own trust root.
While its observer is live, the privileged publisher emits one canonical `observer-authority/v1` record.
Bind event, head, manifest/inventory digests, reviewer class, native profile/process/worker identities, stage-result digest, and returned-body hash.
Human-required records also bind the exact USER request, response, native session, requirements/evidence digests, and expiry.
Ordinary candidate publication cannot reserve or write this authority namespace.
The evidence generation contains the authority record and its digest, but not its own authority anchor.
After creating G, the trusted controller appends `{generation_sha256, authority_record_sha256, evidence_ref_oid, event_id}` by CAS to the configured custody index.
Use an anchor namespace on the existing repository-custody evidence ref, outside the generation; evidence_ref_oid identifies the earlier generation-containing commit.
The verifier reads this index independently from the closed custody profile. A copied index inside a bundle has no authority.
No ordinary archive/restore/verify command can import or create an anchor.
Compare every event, source, output, class, and USER binding; absent, conflicting, expired, changed, or unavailable authority blocks current acceptance.
Same-event verification may reuse the immutable anchor without claiming fresh execution. New events require new native observations.
This relies on the approved trusted-custody prerequisite, not owner-name strings; if producer write exclusion cannot hold, certification is unavailable.
Local object existence alone yields `blocked: custody-unproved`.
The helper may prepare exact fetch/push commands; outward execution still needs its own first-hand authorization.
No permission is inherited from evidence or Plan approval.

Recheck actual dependency availability and external deadlines on every acceptance or same-event reuse.
Changes to source, materials, input, environment, predicate, rubric, inventory, requirements, or reviewer class invalidate acceptance.
New events cannot consume old receipts. Same-event reuse cannot claim fresh execution.
Keep historical bytes immutable and readable as historical evidence.
Do not add automatic garbage collection or recertify old records.

### Semantic evaluation before implementation

U1 commits deterministic fixtures, labels, grading rules, and a frozen semantic corpus before production changes.
Use six strata: plans with origin, plans without origin, standalone/loop reviews, matrix cells, completion claims, and rubric judgments.
Development has 18 negative cases and 12 valid controls, balanced across the six strata.
Held-out evaluation has 60 negatives and 30 valid controls, also balanced across strata.
Cases cover joint omissions, irrelevant predicates, hard-coded effects, forged independence, copied receipts, and authority downgrade.
Independent reviewers verify planted labels and valid controls before freeze.
Keep source scenarios disjoint; do not generate holdout variants from observed development errors.

The exact planned harness is `tests/conformance/reproducible-evidence/semantic-eval.py`.
Commands: `check`, `build-policy --repo R --revision OID --kind baseline|candidate --output D`, `run --split dev|holdout --policy D --output O`, and `grade --responses O`.
U1 freezes `policy-sources.json`, six stratum-to-source mappings, and the fixed decision wrapper.
Plan strata use planning/SKILL, plan-schema, reviewing/SKILL, and replay-evidence schema bytes.
Review cases use reviewing/SKILL, implementing/SKILL, progress-schema, review-envelope, and replay-evidence schema bytes.
Matrix cases use planning/SKILL, plan-schema, reviewing/SKILL, and replay-evidence schema bytes.
Completion cases use implementing, reviewing, release-loop, and shipping SKILL bytes, transition-hooks, progress-schema, and review-envelope.
Rubric cases use reviewing/SKILL, dispatch-degradation, and replay-evidence schema bytes.
Resolve paths from File structure. Sources cannot include labels or hand-written candidate advice.
Build canonical JSON from the fixed wrapper and path-sorted exact UTF-8 source bytes plus their SHA-256 values.
Store one policy per stratum and a source manifest under `policies/baseline/` or `policies/candidate/`.
Baseline records the not-yet-existing replay-evidence schema as absent; candidate generation requires it.
Before each run, regenerate from the declared committed revision and require byte equality with the policy artifact.
Any source or policy mismatch blocks; passing a hand-written policy cannot certify shipped consumer bytes.
`run` invokes one fresh OMP process per case with model `openai-codex/gpt-6-astra`.
Use `--print --mode json --no-session --no-tools --no-extensions --no-skills --no-rules --no-lsp --no-pty --no-title`.
Set the frozen policy with `--system-prompt`, use an empty temporary working directory, and pass only that case's input.
The CLI flags were verified with OMP 18.2.7 help; live provider acceptance is not claimed by that inspection.
Reject tool-call events, malformed decisions, changed model routing, missing provenance, and incomplete responses.
Record executable version, actual model identifier, policy/request digests, case ID, raw bounded output, and actual verdict.
The deterministic grader compares independently frozen labels; the candidate never sees labels or grades itself.

Run development once against the pre-change policy, then against the candidate policy.
Freeze the candidate policy after development passes, then run holdout once.
Require zero unsupported acceptances among 60 negatives and zero wrongful blocks among 30 valid controls.
Report raw counts and Wilson 95% intervals, not a universal correctness claim.
Any holdout error blocks acceptance; do not tune on holdout, relax thresholds, or relabel results.
Provider unavailability blocks semantic acceptance.
Obtain separate explicit approval before live calls: up to 150 calls, four concurrent, 120 seconds per call, no tools.
Further development rounds need a new bounded call authorization.

## File structure

| Responsibility | Create | Modify |
|---|---|---|
| Frozen proof and semantic evaluation | `tests/conformance/reproducible-evidence/{corpus.json,labels.json,policy-sources.json,decision-schema.json,semantic-eval.py}`; generated `policies/baseline/` within that directory; `scripts/test-reproducible-evidence.sh` | None before the fixture freeze |
| Existing event operations and USER binding | `skills/implementing/scripts/review-event-integrity.py`; `skills/implementing/scripts/evidence_observer.py`; `skills/implementing/scripts/native-evidence-session.py` | `skills/implementing/scripts/phase-artifact-integrity.py`; `skills/release-loop/references/progress-schema.md`; `scripts/test-run-artifact-integrity.sh` |
| Source inventory and material contracts | `skills/implementing/scripts/evidence_contract.py`; `skills/reviewing/schemas/replay-evidence.md`; `docs/adr/0001-preserve-replay-on-existing-review-events.md` | `skills/planning/schemas/plan-schema.md`; `skills/planning/scripts/validate-plan-frontmatter.py` |
| Host safety and Git custody | `skills/implementing/scripts/evidence_store.py` | Both `skills/{implementing,release-loop}/scripts/phase_artifact_core.py` copies |
| Real container replay | `skills/implementing/scripts/evidence_runner.py`; `skills/implementing/scripts/replay-evidence.py` | New regression driver and corpus fixtures as implementation proceeds; frozen labels remain unchanged |
| Consumer gates | None | `skills/{planning,implementing,reviewing,release-loop,shipping}/SKILL.md`; `skills/release-loop/references/transition-hooks.md`; `schemas/review-envelope.schema.json`; `references/dispatch-degradation.md`; relevant existing consumer test drivers |
| Integration and compatibility | Candidate policy and bounded eval outputs under `tests/conformance/reproducible-evidence/` | `scripts/validate.sh`; `scripts/test-python-compatibility.sh`; release-loop conformance source manifest, baseline policy, corpus, and eight golden fixtures; `README.md`; `CONCEPTS.md`; `ROADMAP.md` dispositions |

Do not modify released CHANGELOG sections, versions, recovery/handoff algorithms, or unrelated local changes.
Prototype source remains a historical experiment, not an imported production implementation.

## Scenario coverage map

| Scenario | Ordered units | Integration evidence |
|---|---|---|
| S1 | U1 → U3 → U2 → U4 → U5 → U6 → U7 | `planning-premise-fresh-clone`: restored inputs and image pass; missing input, unsupported environment, and contradiction block. |
| S2 | U1 → U3 → U2 → U4 → U5 → U6 → U7 | `review-causal-pair`: actual defective/corrected source effect changes; setup-only failure and constant predicates do not certify. |
| S3 | U1 → U3 → U2 → U4 → U5 → U6 → U7 | `custody-after-author-removal`: destroy original fixture, fetch evidence ref, restore every member, replay without original temporary paths. |
| S4 | U1 → U3 → U2 → U4 → U5 → U6 → U7 | `stale-and-copied-receipt`: mutate each bound dependency and event; preserve old bytes while refusing current acceptance. |
| S5 | U1 → U3 → U2 → U4 → U5 → U6 → U7 | `rubric-disagreement`: independently acquire pinned evidence, preserve assessments verbatim, block unresolved disagreement. |

## Source-owned claim inventory

P1, P2, P3, and SC13 are planning-time claims, supported by the committed independent prototype observations above.
All following claims are implementation-time obligations; none currently counts as passing production evidence.

| IDs | Obligation and layer | Owner and gate |
|---|---|---|
| SC1, C1 | Exact source inventory and independently checked semantic completeness; integration | U3/U7; independent review plus frozen semantic gate |
| SC2, C2 | Fresh restoration and named prerequisite failures; end-to-end | U4/U5/U7; independent two-engine replay |
| SC3, C3 | Same-kind invariance and effect-bearing causal pairs; end-to-end | U5/U7; independent replay and semantic gate |
| SC4, C4 | Fresh event-bound execution and genuine observer provenance; integration | U2/U5/U6/U7; independent event review |
| SC5, C5 | Dependency invalidation and immutable history; integration | U4/U6/U7; mutation review |
| SC6 | Standalone/loop/no-plan parity without historical certification; end-to-end | U2/U6/U7; consumer integration gate |
| SC7, C6 | Unchanged reviewed HEAD and canonical-body-only approval transition; integration | U4/U6/U7; independent review |
| SC8 | Both engines enforce the declared boundary; end-to-end | U5/U7; actual engine runs |
| SC9, C7 | Frozen semantic bounds and independent labels; evaluation | U1/U7; held-out semantic gate |
| SC10 | Existing ownership, consent, immutability, and Python support survive; integration | U2–U7; affected suites plus full validation |
| SC11 | Issue 37 AC1–AC9; integration | U2/U3/U4/U6/U7; one fixture per acceptance criterion |
| SC12, C8 | Human-required authority cannot degrade to agent strings or seals; integration | U2/U5/U6/U7; actual USER observation plus mutation probes |
| T0–T20 and each `.success`, `.failure`, `.rerun`, `.compensation`, `.headless`, `.abort` | Exact matrix transition outcomes below; integration | Named row owner; fresh fixture evidence |

SC numbers refer to the origin spec's numbered Success Criteria.
C1–C8 identify this plan's comparison and guard obligations.
The default required reviewer class is independent-agent; SC12/C8 require first-hand human observation for their positive live path.
Future schema syntax does not retroactively certify this bootstrap plan.

## Implementation Units

### U1: Freeze executable proof contracts before production code

Execution note: test-first

Files:
- Create: semantic corpus, labels, baseline policy, decision schema, semantic-eval.py, and `scripts/test-reproducible-evidence.sh`.
- Test: the new driver, plus existing run-artifact tests as behavioral references.

Interfaces:
- Consumes: approved spec, P1–P3 observations, CPython support policy, real packaged CLI exit/output/state contracts.
- Produces: frozen 30-case development and 90-case holdout sets; `check`, `build-policy`, `run`, and `grade` commands described above.
- Driver interface: `bash scripts/test-reproducible-evidence.sh <unit|integration|matrix> [--case NAME] [--transition Tn] [--outcome all|forced-failure] [--fault NAME]`.

Test scenarios:
- happy: grader accepts fully correct recorded decisions with required model/request provenance.
- edge: one unsupported acceptance or one wrongful block fails the exact zero-error threshold.
- error: incomplete, duplicate, unknown, malformed, or label-contaminated responses fail; provider errors never become verdicts.
- integration: instantiate real disposable Git fixtures for all five scenario names; production assertions initially fail because behavior is absent.

Steps:
1. Author synthetic scenarios and explicit planted-defect labels without reading candidate outputs.
2. Obtain independent label/control review; preserve the raw review and resolve disagreements before freezing.
3. Add black-box fixture cases with pinned Git identity, disabled signing, and explicit CRLF configuration.
4. Add deterministic harness grading tests and the no-tools, bounded, fresh-process adapter.
5. Commit corpus, labels, thresholds, request format, and baseline policy before production changes.
6. After separate provider approval, run the development baseline and retain failures verbatim.
7. Commit: `test(evidence): freeze replay and semantic proof contracts`.

Acceptance: corpus `check` passes; grader mutation cases pass; baseline observations exist or production work remains blocked by unavailable/unauthorized evaluation.

### U2: Package existing review events and genuine approval binding

Execution note: test-first

Files:
- Create: `skills/implementing/scripts/review-event-integrity.py`.
- Modify: `skills/implementing/scripts/phase-artifact-integrity.py`, `skills/release-loop/references/progress-schema.md`, and `scripts/test-run-artifact-integrity.sh`.
- Test: `scripts/test-reproducible-evidence.sh unit --case event-authority`.

Interfaces:
- Consumes: exact repo/progress path, review-body/v1, review-result/v1, ownership journal, full head, kind, subject, optional `re_review_of`.
- Produces: `allocate`, `bind-manifest`, `dispatch`, `complete`, `verify-re-review`, `defer`, `set-gate`, `verify-gate`, `issue-approval`, `present-approval`, `reserve-answer`, `consume-answer`, `cancel-approval` subcommands.
- All commands require `--repo` and `--progress-path`; event operations require `--event` after allocation.
- Allocation requires `--kind`, `--subject`, `--head`, and optional `--re-review-of`.
- `bind-manifest --event E --manifest M` persists manifest/source-inventory digests before dispatch; identical retry is idempotent and different binding rejects.
- Approval operations bind `--event`, `--manifest`, and canonical requirements; reservation consumes only the trusted first-hand gate receipt.
- `cancel-approval --event E --reason TEXT` invalidates an unaccepted request with Log evidence; it never claims the user answered.
- Missing trusted observation blocks even when every submitted string and digest is mutually consistent.
- Preserve event states `started` and `complete`, and sealed outcomes `clean`, `actionable`, and `blocked`.
- `clean` may reach acceptance only after all evidence and required approval checks; `actionable` routes to fixes and linked re-review.
- `blocked` stops advancement until its cause resolves. Unavailable execution remains interrupted or records a genuine blocked result, never a new outcome enum.
- Missing output blocks as unresolved; every value outside the known outcome set blocks as unknown.

Command closure:
Every row includes `--repo R --progress-path P`. E is an existing event ID; all artifact paths are validated scope-relative references.
No command accepts caller-selected reviewer identity, producer identity, approval truth, or requirement-class overrides.
Requirements are derived from the committed source or a publisher-owned pre-dispatch `caller-requirements/v1` record.
That record lists `{id, source_ref, source_sha256, required_reviewer_class}` rows; sort by ID and reject duplicates or conflicting classes.

| Command argv after common selectors | Input and success result fields |
|---|---|
| `allocate --kind K --subject S --head H [--re-review-of E] [--source-review-event E]` | K uses existing unit/final/standalone/fix kinds. Fix requires source-review-event; re-review uses re-review-of. Return event_id, ordinal, reviewed_head, result_path. |
| `bind-manifest --event E --manifest M` | M is publisher-owned. Return manifest_path, manifest_sha256, source_inventory_sha256; reject any different prior binding. |
| `dispatch --event E` | Native-only T18 operation. Derive bound manifest, source inventory, head, and task from E. Observe a newly created worker; publish its dispatch receipt and atomically bind it. T18 arms the scoped capability only; it never submits the task or executes replay. Return dispatch_path, dispatch_sha256, attempt, and native_session_ref. The reference is descriptive, never an execution token. |
| `complete --event E [--body-source S]` | S is raw review-body/v1 under selected `.tmp`. Require it before first publication; derive wrapper fields, publish the reserved result, then complete atomically. Return result_path, result_sha256, outcome, finding_inventory. Existing owned result resumes without S; a supplied different body blocks. |
| `verify-re-review --event E [--legacy-adoption A]` | Derive source from E.re_review_of, never a caller replacement. Optional A is an existing publisher-owned legacy adoption checked against the source. Return source_event, fixed_fingerprints, derived_counts. |
| `defer --event E --fingerprint F --reason TEXT` | Require F in the sealed inventory and a nonempty rationale. Return fingerprint, status=deferred, original_severity, derived_counts. No fixed option exists. |
| `set-gate --event E --restored D` | Require clean completed final/standalone E, current exact HEAD, terminal dispositions, matching restored generation and valid observer authority. Return review_gate containing event_id and head. |
| `verify-gate --event E --restored D` | Read-only verification of the same conditions and stored gate. Return review_gate and generation. |
| `issue-approval --event E --manifest M` | Derive requirement set and human class; return gate_id, issued_at, expires_at, nonce, request_sha256, request_path. |
| `present-approval --event E` | Native-only operation. Present the exact issued request through the actual native USER interface. Return request_sha256, observation_ref, and answer_state=observed, declined, or unavailable. Observed requires explicit approval; a negative response is declined. No caller-provided answer or identity is accepted; only observed may proceed to reservation. |
| `reserve-answer --event E` | Read only the live trusted observer's answer for the issued request. Return receipt_path, receipt_sha256, reserved_at; absent observation blocks. |
| `consume-answer --event E` | Validate the exact reservation, current trusted session, expiry, and source bindings. Return approval_path, approval_sha256, consumed_at. Already consumed requests never consume again. |
| `cancel-approval --event E --reason TEXT` | Invalidate only an unaccepted request; return cancelled_request_sha256 and reason. Preserve published records without claiming a USER answer. |

Every response uses `review-event-operation/v1` with operation, state, progress_path, event_id, reused, and result.
Success has state `ok`, exits 0, and contains exactly the operation's result fields above.
A repeatable unchanged operation reports reused=true; a forbidden replay returns blocked, not success.
Named integrity failures have state `blocked`, diagnostic, and bounded detail, exit 1, and the same diagnostic on stderr.
Argument failures have state `argument-error`, diagnostic `invalid-arguments`, and exit 2.
No partial JSON or missing output authorizes a consumer.

Trusted observer boundary:
The same command implementation is callable as `async invoke(argv, observer=None)`; ordinary CLI wrappers own their event loop.
Ordinary CLI invocation has no observer and cannot mint human or independent-agent authority.
Authority-minting commands fail `observer-unavailable` without the live privileged adapter; read-only verification instead requires the independent custody anchor.
The adapter is an in-memory native-harness capability, not a file, environment value, plugin path, or candidate-supplied digest.
It observes actual fresh-worker creation, actual worker-returned bytes, and actual USER question responses.
Before granting replay access, persist its dispatch receipt binding event, manifest, head, native worker handle/session, and excluded producer handles.
Worker exclusions use observed native handles and the fresh-context rule below, never submitted role strings.
The worker's scoped replay capability is armed only after that binding; a pending registration grants no execution authority, and arming does not submit the task.
The bound task is released exactly once by `start_worker` after arming; only then can the worker execute the real runner and record its actual engine invocation and stage-result hashes in the trusted observer.
Completion requires that run receipt as well as the observed worker body; a fresh worker claiming execution without invoking replay still blocks.
Require the sealed body hash to match bytes actually returned through that worker's observed channel.
Missing, mismatched, self-dispatched, reused-context, or substituted worker output blocks independently of semantic evaluation.
Started-event redispatch may append a new observed dispatch receipt only after revoking the previous capability; retain every prior receipt.
This remains metadata within the existing event, not another review lifecycle or storage service.
An unavailable native adapter blocks certification rather than falling back to identity strings.
Fixture observers test protocol only. U7 must exercise the live adapter with an actual fresh worker and actual USER response.
For `present-approval`, declined blocks approval and unavailable waits for restored UI access.
Missing output blocks as unresolved; every other answer-state value blocks as unknown. None may reserve or consume an answer.

Callable adapter and bootstrap ownership:
U2 owns the event operations and observer protocol. U5 implements the native transports after the real runner exists.
`evidence_observer.py` owns `ObserverSession`; it never imports prototype code.
`native-evidence-session.py` owns the bounded Claude/Codex controller and awaits event operations with that live observer.
OMP consumers call `await evidence_observer.step_omp_event(repo, progress_path, event_id, cancel_reason=None)` inside native Eval.
U5 owns this callable and its private in-memory session; U6 owns repeated invocation around native completion notifications.
Resolve actual helpers from the version-pinned runner's `sys.modules['__main__']._STATE.user_ns`, without a caller-supplied bridge.
Let the pinned runner's `_tool_binding_state(user_ns)` initialize its lazy anchor; require its intact result and never write that anchor directly.
Require `__omp_prelude_loaded__ is True` and identity agreement with the runner-owned `_TRUSTED_TOOL_BRIDGE['bridge']`.
Absent or mismatched bindings return blocked: native-runtime-unavailable. Never create a replacement anchor from candidate input.
These private interfaces detect binding mistakes, not hostile same-process code. The approved trusted-orchestrator assumption remains explicit.
There is no public authenticated context getter; a different OMP version requires a new supported profile.
Return `native-session-step/v1` with event_id, state=pending or finished, native_session_ref, deadline_at, and decision.
Pending has decision=null and never advances a gate. Finished carries the ordinary generation-bound verification decision.
Missing output blocks as native-step-unresolved; any other state blocks as native-step-unknown. Neither permits a gate transition.
Keep the same observer in the imported module across steps; descriptive references cannot reconstruct it after kernel loss.
When a worker is pending, return the Eval cell promptly. Resume after a native completion notification using the same event.
Use a nonblocking handle readiness check; never hold the parent kernel waiting for a callback-dependent worker.
The session owns a bounded watchdog using native cancellation; it must work between Eval cells.
Expiry or cancel_reason revokes the scoped callback, cancels the actual handle, and returns a finished blocked decision with the observed reason.
U6 invokes cancellation on user abort. Neither a pending step nor cancellation starts another worker.
The ordinary event CLI remains non-privileged. The session entrypoint gains authority only from operations it actually observes.
No entrypoint loads an observer implementation from a caller path or accepts a ready-made observation.

The CLI controller accepts `--repo R --progress-path P --event E --harness claude|codex`; it derives custody from the trusted profile.
It requires the orchestrator's existing first-hand execution permission before any native client; initialization and failed starts consume the same bounded allowance.
One invocation derives the task from E and then advances one explicit ordered chain:
`dispatch` → `bind` (the T18 receipt binding completes) → `activate_replay` → `start_worker` exactly once → `wait_worker`.
It then issues any required USER request, presents it, reserves and consumes that answer, and completes the event.
It then delegates archive, anchor publication, fresh restoration, and verification to the declared custody operations before returning a decision.
It uses existing event gates for final/standalone acceptance; unit events retain their existing unit-completion semantics.
No outward push occurs. Invalid custody destinations block before replay; unavailable custody blocks acceptance.
A missing visible terminal blocks CLI approval before launch. OMP uses its existing native question tool instead.
The controller never writes a form answer. Missing consent, expired authority, absent UI, or incomplete native output blocks without automatic retry.
One controller retains the observer through its operation chain; process loss invalidates its live capabilities.
Later processes may validate anchored authority, but cannot recreate live capabilities or mint observations from receipt files.

| Observer operation | Inputs, observed action, and result |
|---|---|
| `dispatch(event_binding)` | Create a fresh context without review inputs. For OMP, expose an assignment lookup that immediately returns pending until start_worker releases the task; never block that callback waiting for the parent. Bound retries and the overall deadline; early exit cannot certify. |
| `activate_replay(worker, owned_receipt)` | Verify this observer's worker and the event module's completed atomic binding; arm its scoped capability without submitting the task or permitting pre-start execution. |
| `start_worker(worker, task)` | After activation, release the event-derived task once through the native channel or the worker-scoped assignment lookup. Only the started, bound worker can execute replay. Revoke on interruption; early completion or unsupported ordering blocks. |
| `run_replay(worker, challenge)` | Accept only the bound worker's native callback; execute the real runner and retain its actual stage results. A copied handle or callback from an ungranted worker rejects. |
| `wait_worker(worker)` | Receive bytes from that actual worker channel; return the raw body plus run observation. Never accept a caller-provided body as the observation. |
| `seal_authority(event_binding)` | While the observer is live, emit one canonical `observer-authority/v1` record snapshotting the actual observations (dispatch, run, USER, completion bindings). Completion publishes it only through the privileged publisher into the producer-inaccessible authority namespace. No raw caller bytes, filenames, identity strings, or serialized tokens mint authority. |
| `present_user(issued_request)` | Invoke the real native USER interface with exact bound requirements and evidence; retain the correlated response privately. A supplied JSON answer is not an observation. |
| `revoke(worker)` | Disable its callback before redispatch or shutdown; retain prior receipts and interrupted state. |

Use the measured native surfaces, not an unverified SDK dependency:
The trusted orchestrator profile fixes absolute executable identity, version/digest, configuration roots, and an explicit environment allowlist.
Resolve and verify that profile before launch; never select a client from ambient PATH, caller configuration, or a restored artifact.
Bind the observed process/executable and effective configuration into both dispatch and USER authority records.
Unverifiable identity, unsupported required controls, or a changed profile blocks before replay or approval.
The profile is an explicit operator-owned prerequisite in trusted repository configuration; this feature never auto-registers a candidate-provided profile.
- Claude: a fresh restricted CLI and strict, scoped stdio MCP configuration; correlate actual stream tool-use/result IDs.
- Codex: a fresh ephemeral app-server thread, scoped dynamic replay tool, and actual request/thread/turn IDs; verify effective isolation configuration.
- OMP: a fresh native agent handle with only its scoped callback; retain actual returned bytes through the native handle.
- Claude/Codex USER: native MCP form elicitation in a bounded visible client; independently allocated connection directories preserve duplicate native connections.
The controller allocates fresh attempt custody before launch. MCP connections may share that attempt, but never overwrite each other's observations.
Profiles disable unrelated tools, hooks, plugins, memory, and external MCP servers where supported; unsupported required controls block.
Never resume an existing worker context. New contexts start after the source/event binding, excluding earlier producer conversations by construction.
Record observed parent and known producer handles when available; do not turn caller identity strings into provenance.
Native adapters may use bounded private local IPC; endpoint names and serialized tokens cannot independently mint observer authority.
The event module commits T18, then the U5 controller calls `activate_replay` and `start_worker` in order (T19); interruption or unknown delivery before `start_worker` submits revokes the pending worker before any fresh worker.
The implementation must not add a daemon, global registration, SDK dependency, or second event store.

Test scenarios:
- happy: real allocation, publisher-owned result, completion, linked re-review, and exact-head gate succeed.
- edge: controlled-clock expiry before reservation, between reservation/consumption, and before resumed completion rejects stale authority.
- edge: same interrupted event resumes without another ordinal; only verified linked re-review writes `fixed`.
- error: stale heads, copied results, wrong links, synthetic identities, missing observer provenance, downgraded classes, and double consumption fail.
- error: producer-authored clean results with matching manifest but no observed different worker fail; swapped worker handles and substituted returned bytes also fail.
- integration: each native backend observes a real worker return and its scoped replay; native USER forms correlate exactly one request/response pair.
- error: two MCP connections preserve separate records; existing attempt custody refuses before launch; ambiguous responses never certify.
- error: missing or exhausted execution grants, failed initialization, and unavailable native controls block before further client creation.
- error: PATH/config substitution cannot select another client; copied runtime bridges and unregistered custody paths cannot certify.
- integration: after controller exit, the same event verifies against its independent anchor; a forged self-contained bundle without that anchor cannot certify.
- integration: standalone draft-plan and no-plan review initialize one valid scoped record; loop uses the same operations. Covers S4.

Steps:
1. Turn existing ReviewFixture semantics into black-box packaged-operation regressions; preserve the pre-change failures.
2. Package atomic allocation, pre-dispatch manifest binding, native-only dispatch binding, completion, disposition, and gate behavior using the existing ledger and publisher.
3. Extend standalone initialization explicitly for `--phase plan --plan <draft>` and `--phase review --subject <stable-id>`; preserve old implementing defaults.
4. Add `semantic-review-approval` to existing issue/reserve/consume semantics and progress validation for applicable phases.
5. Define the observer protocol and test its authority checks with labeled protocol fixtures. Compare approval bytes against separately observed provenance; reject candidate-derived trust digests and relayed/headless responses. U5 supplies the live transports before integration.
6. Exercise interruption after each durable write and verify one-use reservation/consumption.
7. Commit: `feat(review): package existing event and approval operations`.

Acceptance: event-authority regressions and existing run-artifact suite pass; no test or live operator hand-writes completed events or fixed dispositions.

### U3: Bind source inventory, materials, and canonical requirements

Execution note: test-first

Files:
- Create: `evidence_contract.py`, replay-evidence schema, architecture decision record.
- Modify: plan schema and validator.
- Test: `scripts/test-reproducible-evidence.sh unit --case source-contract`.

Interfaces:
- Consumes: existing committed source, tests and commands, actual baseline/head diff, and harness-observed result bytes.
- Derives claim-inventory/v1 and reproduction-materials/v1 sections without project-authored evidence files.
- Produces: validated canonical replay-manifest/v1 with exact source/material/requirement/reviewer bindings.
- Python interface: `validate_contract(repo, progress_path, manifest_path) -> dict`; validation failures raise the existing named integrity-error pattern.
- Collector: `collect_contract(repo, progress_path, event_id) -> dict`; resolve event-bound sources and existing commands, capture required bytes through the publisher.
- Return manifest_path, manifest_sha256, and source_inventory_sha256 for bind-manifest; missing or ambiguous source contracts block before dispatch.
- The harness-generated verification section contains `schema`, `baseline`, `head`, `verification_assets`, `requirements`, and bounded result references.
- No project-specific receipt writer or integrity verifier is required; generic code contains no project test names or path constants.
- Generic code validates complete declared coverage; independent review checks project classification against the actual diff.

Test scenarios:
- happy: planning-time and future claims remain distinct; full source/material inventories agree.
- edge: reviewed empty inventory has a reason; no-plan caller requirements are recorded before dispatch.
- error: omitted/extra/duplicate/wrong-source IDs, incomplete asset coverage, conflicting classes, uncaptured material changes, and temporary final references fail by name.
- integration: pre-approval source body and its immutable approval transition retain the same claim meaning; semantic corpus catches joint omissions. Covers S1.

Steps:
1. Write failing consumer cases for inventory and canonical-class mutations before changing validators.
2. Define strict JSON shapes, canonical serialization, stable IDs, named diagnostics, and explicit historical-uncertified handling.
3. Resolve reviewed-head selectors from the event and bind every material path, digest, size, and declared environment dimension.
4. Derive requirement classes from sealed source or pre-dispatch caller requirements; never accept a manifest-selected downgrade.
5. Derive source inventories and add reusable stateful-matrix contracts without requiring duplicate project records or editing historical approved plan bodies.
   Require transition IDs, six outcomes, literal fault controls, mechanism checks, exact partial states, rerun rules, and compensation owners.
   Add future-plan consumer fixtures omitting each required field; each must reject, not merely validate this feature's table.
6. Record the existing-event and separate-evidence-ref decision in the ADR, including rejected parallel authority storage.
7. Commit: `feat(evidence): bind replay to source-owned claims`.

Acceptance: source-contract cases reject each mutation with its named cause; historical plan fixtures remain readable and unchanged.
A project without evidence sidecars remains eligible; the harness collects and seals the required coverage instead.

### U4: Preserve complete generations with race-safe custody

Execution note: test-first

Files:
- Create: `evidence_store.py`.
- Modify: both packaged phase_artifact_core.py copies.
- Test: `scripts/test-reproducible-evidence.sh unit --case custody` and existing publisher tests.

Interfaces:
- Consumes: validated manifest, owned finals/journal, source commits, and the closed custody profile; caller-selected exports remain archived-local.
- Produces: `archive_generation(repo, progress_path, manifest_path) -> dict`, `restore_generation(repo, generation, destination) -> dict`, and native-only `anchor_generation(repo, progress_path, generation, observer) -> dict`.
- `anchor_generation` requires the same live minting observer that produced the generation; it CAS-appends `{generation_sha256, authority_record_sha256, evidence_ref_oid, event_id}` to the configured custody index.
- The observer-backed archive invocation anchors the generation before export; raw CLI `archive` has no observer and never mints an anchor, so its output stays `archived-local`.
- Only the closed orchestrator-owned custody profile is an acceptance source. A caller-selected `--bundle-out` is an archived-local export and cannot carry acceptance authority.
- Result binds generation digest, ref OID, complete member inventory, and verified retrieval source; it never authorizes acceptance alone.

Test scenarios:
- happy: append two generations with CAS, restore all bytes from a fresh clone/bundle, keep reviewed HEAD unchanged.
- edge: identical rerun is idempotent; concurrent ref update requires revalidation; local-only objects cannot claim durable acceptance.
- edge: observer-backed archive anchors before export; raw CLI archive stays archived-local and cannot become acceptance custody.
- edge: while the same observer is live, a retry may revalidate and re-append; after observer exit, no anchor is minted and a fresh review event is required rather than copied authority.
- error: missing members, altered hashes, source loss, symlink races, traversal, hardlinks, device entries, foreign destinations, and cleanup substitutions fail.
- error: absent anchor, conflicting anchor, or a copied index inside a bundle blocks current acceptance; anchored state continues to survive observer exit.
- integration: delete the original fixture before restoring the complete generation, then verify publisher/result bindings. Covers S3 and S4.

Steps:
1. Reproduce publisher path-replacement and archive escape attempts in isolated fixture roots, including mid-operation replacement.
   Include member-count, per-file, total-size, path-depth, and path-length overflow plus interruption halfway through a regular member.
2. Harden publisher and cleanup operations with descriptor-relative ownership checks; preserve existing journal recovery semantics and tracked-target rejection.
3. Store complete immutable generations and source reachability on the notes ref with compare-and-swap.
4. Implement native-only `anchor_generation`: while the minting observer is live, CAS the authority anchor to the closed custody index; raw CLI archive and caller-selected bundle destinations never mint or import one.
5. Export and independently restore a durable bundle outside the disposable fixture; reject incomplete or occupied restoration targets.
6. Add explicit fetch/push preparation without automatic outward execution; preserve exact target/ref values for later consent.
7. Verify prior generation bytes and reviewed branch HEAD remain identical after success and failed mutations.
8. Commit: `feat(evidence): preserve complete replay custody`.

Acceptance: custody and publisher suites pass; actual fresh restoration succeeds without any original `.tmp` path; T20 anchor CAS and its competing-anchor fault produce the declared states, and no anchor means no acceptance.

### U5: Execute real restricted replay through both engines

Execution note: test-first

Files:
- Create: `skills/implementing/scripts/evidence_runner.py`, `skills/implementing/scripts/replay-evidence.py`, `skills/implementing/scripts/evidence_observer.py`, and `skills/implementing/scripts/native-evidence-session.py`.
- Test: `scripts/test-reproducible-evidence.sh unit --case engine-boundary` with actual Podman and Docker.

Interfaces:
- Consumes: validated replay-manifest/v1, restored materials, existing image, exact engine/context, resource/time limits.
- Produces: single-entrypoint replay results with separate setup/execution/predicate/cleanup observations, bounded raw output, and environment provenance.
- `run` returns a candidate observation, never independent acceptance; the event/observer gate remains required.
- Implements dispatch, activate_replay, start_worker, run_replay, wait_worker, seal_authority, present_user, revoke, and the resumable step_omp_event callable.
- `seal_authority` and the observer-supplied `anchor_generation` call require the live minting observer. Loss before anchoring blocks; a controller exit after anchoring leaves the anchored state readable by same-event read-only verify.
- The native controller keeps one observer alive through dispatch, replay, required USER approval, completion, local archive, anchoring, fresh restoration, and verification.
- It delegates event persistence to `review-event-integrity.py`; native transport metadata never becomes a second event authority.

Test scenarios:
- happy: same recipe runs twice invariantly and once with only the declared causal source/input changed.
- edge: identical archive may have different engine image IDs; validate retained archive, rootfs layers, and explicit execution configuration.
- edge: after the observer exits post-anchoring, same-event read-only `verify` returns `accepted` from the independent anchor; before anchoring, observer loss blocks.
- error: missing image/engine, failed capability probe, undeclared environment, timeout, cancellation, output overflow, and setup failure block without accepted results.
- integration: defective/corrected fixture source changes the actual effect; constant predicates and unrelated setup failures cannot close the claim. Covers S1 and S2.
- integration: the packaged controller completes the full chain through each measured native backend; fixture observers cannot substitute for this live proof.
- error: missing mint-time observer, reused context, unbound callback, substituted return, absent required USER response, or loss before anchoring blocks acceptance.
- error: T19 submits once; interrupted or uncertain delivery revokes the worker and retains uncertainty before fresh dispatch, never assumes no delivery.

Steps:
1. Preserve failing actual-engine cases before implementation; do not replace unavailable engines with mocks.
2. Stage only declared files through safe custody and fresh engine-managed volumes.
3. Implement the common restrictive argv contract and all five denied-capability classes.
4. Execute setup, recipe, and predicate with declared limits; preserve bounded sanitized observations for each stage.
5. Remove only owned containers/volumes after normal, failed, timed-out, and interrupted execution; retain failure evidence.
6. Run both engines against the same retained archive and causal/invariance fixtures.
7. Implement the declared native observer and controller against the real runner, including duplicate MCP connections, `seal_authority`, and callback revocation.
8. Exercise the complete native chain under a separate explicit execution grant; retain actual worker and USER observations, and exercise T19 post-binding start plus its before-native-task-submit fault.
9. Commit: `feat(evidence): execute bounded observed replay`.

Acceptance: both actual engine suites and the bounded native chain pass; each negative proves denied behavior or a named block, not expected argv alone; T19 starts exactly once and its interrupted/unknown delivery revokes before a fresh worker.

### U6: Enforce replay at every acceptance consumer

Execution note: test-first

Files:
- Modify: planning, implementing, reviewing, release-loop, and shipping skills; transition hooks; review envelope; dispatch degradation reference.
- Modify: packaged replay/event entrypoints only for the consumer interfaces specified here.
- Test: `scripts/test-reproducible-evidence.sh integration` and affected existing consumer suites.

Interfaces:
- Consumes: verified complete generation, existing event/result seals, independently observed dispatch or USER response, canonical source requirements.
- Produces: accepted/blocked/historical-uncertified decisions consumed consistently by standalone and loop gates.
- Review metadata references generation/event identities; the evidence ref remains archival, never a second issuer.

Test scenarios:
- happy: a fresh independent verifier executes the exact event, preserves raw assessment, and permits the applicable gate.
- edge: unchanged same-event reuse rechecks availability without claiming a fresh run; status/body_seal-only plan approval passes.
- error: author self-attestation, copied receipts, new event, changed body/materials/requirements/class, expired or unavailable inputs, and unresolved disagreement block.
- integration: run every S1–S5 chain, including standalone no-plan review and human-required approval. Covers S1, S2, S3, S4, S5.

Steps:
1. Add consumer regressions that attempt each bypass through the real acceptance entrypoint, not only the manifest parser.
2. After event allocation, invoke collect_contract, bind its canonical manifest, then dispatch fresh verification; publish actual provenance and reviewer bytes.
3. Require source-inventory completeness review and the cheapest conforming counterexample; grade findings against threatened success criteria.
4. Bind genuine first-hand human approval when required; preserve existing USER questions and never infer consent from agent results.
5. Require fresh retrieval/expiry checks before acceptance or exact-event reuse; preserve historical bytes on invalidation.
6. Enforce terminal dispositions for all finding fingerprints, including outside-diff findings, before Shipping's final gate.
7. Commit: `feat(workflow): require independently replayed acceptance`.

Acceptance: five end-to-end scenarios and Issue 37 AC1–AC9 fixtures pass; no production acceptance uses prototype adapters or synthetic human receipts.
Consumers request existing sources and runnable commands, never new project evidence documents, approval files, or evidence-only commits.

### U7: Prove the integrated contract and preserve compatibility

Execution note: test-first

Files:
- Modify: validation and Python compatibility drivers, affected consumer tests, release-loop conformance pins, README, CONCEPTS, ROADMAP.
- Create: frozen candidate policy and bounded semantic evaluation outputs.

Interfaces:
- Consumes: completed production entrypoints, frozen corpus/labels, original baseline observations, exact candidate skill bytes.
- Produces: independent replay evidence, semantic counts/intervals, complete matrix observations, and full validation output.

Test scenarios:
- happy: all five scenario chains pass in fresh contexts; real USER approval passes only its exact production binding.
- edge: every declared verdict and the unresolved/unknown complements receives an explicit fail-closed consumer action.
- error: mutate matching predicates rather than only return values; every security/authority mutation must make a regression fail.
- integration: full matrix, both engines, fresh clone, CPython endpoints, and ordinary repository validation remain green.

Steps:
1. Complete all named regression cases and inject each matrix interruption at its specified durable boundary.
2. Run independent invariant and security review; preserve full responses and correct blocking findings before acceptance.
3. Run candidate development eval; freeze the candidate policy before the authorized held-out run.
4. Grade holdout against unchanged labels and thresholds; preserve failures without relabeling or tuning on holdout.
5. Recompute all three release-loop digest levels from current bytes after verifying pinned semantic clauses still match.
6. Run targeted affected suites, both actual engines, supported Python endpoint checks, then `bash scripts/validate.sh`.
7. Update operator documentation with exact bootstrap, replay, retrieval, blocked states, trust limits, and consent boundaries.
8. Record only evidenced carry-forward dispositions; remove disposable development helpers, not retained proof.
9. Commit: `test(evidence): prove replay gates and compatibility`.

Acceptance: SC1–SC12 and Issue 37 AC1–AC9 have fresh matching-layer proof; SC13 remains the historical planning-time prototype gate.

## Minimal-evidence acceptance controls

U1 freezes these controls in the existing regression driver; U3-U6 implement them and U7 runs the integrated proof.
Use `bash scripts/test-reproducible-evidence.sh integration --case minimal-gate-evidence`.
This is a planned command, not a claim of successful production execution.

- A fresh consuming fixture has only ordinary source, tests, locks, and commands; complete replay without evidence-only project paths or an evidence-generation plan.
- Compare project source-tree paths and reviewed HEAD before and after; permitted writes are existing harness runtime and evidence custody only.
- Run the same approval boundary with one task and twenty tasks; require one canonical manifest per event and no per-task reports.
- Compare metadata cardinality, not nondeterministic timestamps; extra genuine observations remain attributable and are never discarded to meet a count.
- Store identical raw outputs by one content identity while preserving every distinct execution occurrence and review author.
- Remove a required raw object or substitute its digest; acceptance blocks even when the summary remains intact.
- Remove original scratch, author workspace, and unrecorded caches; fresh restoration resolves every reference and actually reruns the recorded predicate.
- Omit each required source, input, recipe, environment prerequisite, and predicate in turn; each omission blocks with its named cause.
- Remove an unrelated debug dump; the same replay remains valid. Evidence selection must distinguish necessary dependencies from incidental output.
- Re-run an unchanged same-event operation; no duplicate narrative or manifest appears and no fresh execution is falsely claimed.
- Human authority remains separate: a compact producer-authored approval field never substitutes for an actual native response.

## Mutation/failure-state matrix

Each row has six required outcomes and one safe executable forced-failure probe.
Run probes as `bash scripts/test-reproducible-evidence.sh matrix --transition Tn --outcome all`.
The driver creates disposable repositories and local bare remotes; it never injects faults into the user's live scope.
The named row owner supplies raw observations to the existing publisher and the applicable approval event's generation.
Unit and transition IDs index records inside that generation; they do not mandate separate evidence files for every task or matrix cell.
No simulated approval in these fixtures counts as actual human approval.

| ID / owner | Pre-state → action → success | Forced failure: exact partial state / injection | Rerun | Compensation owner | Headless | Cancellation or abort |
|---|---|---|---|---|---|---|
| T0 / U2 | No scope → initialize → one valid selected progress record | Interrupt after owned directory creation, before ledger publication: owned empty directory, no ledger or event | Resume only matching owned initialization; foreign collision blocks | U2 removes only owned empty reservation | Allowed initialization; no approval inferred | Before create: absent; after create: same partial state and owned cleanup |
| T1 / U3 | Existing source and commands → capture owned immutable material snapshot → pinned replay inputs, unchanged project tree and HEAD | `before-material-publish`: owned scratch exists, final snapshot absent, project tree unchanged | Revalidate source and exact owned scratch; resume matching publication only | U3 uses existing publisher compensation for owned scratch; never edits project source | Capture allowed without approval; capture is not acceptance | Before publication: owned partial capture; after publication: immutable snapshot retained for the event generation |
| T2 / U2 | Valid scope, no event → allocate → one reserved event and result path | Interrupt after event reservation: started event, no final result, ordinal consumed once | Resume same event, never allocate another ordinal | U2 retains the started event and logs interruption; no invented failed/aborted event state | Independent-agent dispatch allowed; human gate remains blocked | Started event remains auditable; no accepted result |
| T3 / U5 | Valid challenge → stage/run → bounded observations and owned resources removed | Kill recipe after scratch write: partial observation, non-accepted event, owned container/volume may remain | Detect owned stale resources; clean and rerun same interrupted event under existing rules | U5 removes exact owned resources and preserves partial output | Engine replay allowed with existing prerequisites; no USER approval | Same partial state; cleanup failure blocks and names remaining resource |
| T4 / U4 | Staged output → publisher → immutable final plus journal ownership | `publish-after-final`: source absent, final has expected digest, journal retains pending row without final ownership | Existing publisher resumes exact pending identity; foreign bytes block | U4 uses packaged compensation, never deletes unowned final | Publication inside selected scope allowed | Preserve pending journal and final; recover before further publication |
| T5 / U2 | Published manifest → issue USER gate → exact pending semantic gate | Interrupt after issue: pending gate, no answer receipt | Present the same request; changed manifest requires a new request | U2 cancels pending gate through its operation | Stops awaiting actual USER; no receipt | Pending gate becomes explicitly cancelled, not approved |
| T6 / U2 | Pending gate plus observed answer → reserve → one matching answer receipt | Interrupt after reservation: receipt reserved, not consumed, event unaccepted | Resume blocks for first-hand reconciliation; never redeliver or substitute an answer automatically | U2 retains the reservation until reconciled consumption or explicit cancellation | No observed response: reject before reservation | Reserved response remains non-accepted until valid consumption or cancellation |
| T7 / U2 | Reserved matching fresh answer → consume → one consumed binding | Interrupt after consumption record: answer consumed once, event may still be started | Resume only in trusted session before expiry; otherwise new event/request and actual response | U2 preserves consumed history; changed or expired requests need new approval | No new headless answer; missing reconciliation or freshness blocks | Consumption remains historical; no fabricated completed event |
| T8 / U2 | Owned sealed result → complete → immutable completed event; clean acceptance additionally requires its approvals | Interrupt before atomic ledger replacement: old started ledger plus owned sealed final, no half-completed event | Verify and complete same result once | U2 retains valid final or started state; no invented failed event and no result overwrite | Complete genuine actionable/blocked results; human-required clean acceptance still needs consumed approval | Old started state or complete atomic state; inspect before retry |
| T9 / U4 | Complete owned generation → CAS ref update → new immutable archive tip | Competing writer changes ref before CAS: candidate objects exist, live ref points to competitor, reviewed HEAD unchanged | Revalidate current ref and all candidate bindings before append | U4 leaves unreachable candidate objects; never rewrites competitor | Local archive allowed; durable acceptance still unproved | Before CAS: old ref; after CAS: new generation retained, no automatic rollback |
| T10 / U4 | Archived generation → export durable bundle → independently restorable bundle | Interrupt before bundle atomic publication: owned temporary bundle, no final bundle or custody receipt | Validate or remove exact owned temporary, then export | U4 removes only owned incomplete temporary | Local export allowed to declared safe destination | Final absent or fully published; verify before reporting custody |
| T11 / U4 | Exact authorized push packet → push evidence ref → remote contains generation | Local bare remote accepts push, then injected acknowledgement failure: remote updated, local custody receipt absent | Fetch and verify exact remote ref before considering retry | Operator preserves remote generation; no automatic remote deletion | Prepare-only without first-hand outward permission | Before push: unchanged; after remote update: inspect and retain published state |
| T12 / U6 | Named generation → fresh restore/verify → accepted decision for exact event | Interrupt after the first chunk of a regular member: owned partial destination, no accepted decision, source/ref unchanged | Resume only matching owned restoration or clean it first | U4 owns restoration cleanup; U6 owns blocking the gate | Agent class may verify; missing human binding blocks | Partial restoration never becomes accepted; cleanup targets only owned destination |
| T13 / U6 | Accepted draft body plus actual Plan approval → status/seal commit → approved unchanged body | Interrupt after allowed frontmatter write before commit: only status/body_seal dirty, HEAD still reviewed draft | Compare exact body/materials again; commit only same authorized transition | Operator restores only authorized frontmatter or obtains fresh approval for changed content | Without actual Plan approval, no write | Before commit: bounded dirty frontmatter; after commit: immutable approved record retained |
| T14 / U2 | Started unbound event → bind-manifest → one immutable manifest/source binding | Interrupt before atomic replacement: event unbound, owned manifest may exist, dispatch forbidden | Bind same owned manifest once; conflicting binding blocks | U2 retains unbound event and owned manifest | Binding allowed; not approval or dispatch | Unbound or fully bound event, never a partial digest pair |
| T15 / U2 | Undisposed finding → reasoned defer → one disposition plus derived counts | Interrupt before atomic replacement: original dispositions/counts remain | Repeat matching defer only; conflicts require review | U2 keeps prior ledger and source finding | Existing severity rules apply; deferred P0–P2 never pass clean gate | Old or complete disposition atomically; no manual count |
| T16 / U2 | Linked completed re-review with valid evidence → verify-re-review → source findings fixed and counts derived | Interrupt before atomic replacement: prior dispositions/counts remain despite valid new result | Revalidate linkage, inventories, and replay authority; apply once | U2 retains prior state and immutable re-review result | Required reviewer authority must already be valid | Old or complete fixed set atomically, never partially fixed inventory |
| T17 / U2 | Accepted exact final/standalone event → set-gate → event/head gate persisted | Interrupt before atomic replacement: previous gate remains, new gate absent | Recheck HEAD, dispositions, availability, and approval freshness | U2 preserves prior gate or reports it stale | All existing authority required; no human substitute | Old or complete new gate, never partial event/head pair |
| T18 / U2 | Bound event plus observed fresh worker → publish/bind dispatch receipt → scoped replay capability armed (task not submitted) | Receipt published through T4, then interrupt before event binding: owned receipt exists, no capability armed | Bind only the same live observed worker; otherwise revoke it and retain the failed attempt before fresh redispatch | U2 preserves receipt and withholds/revokes capability; no invented worker result | Requires actual native dispatch observation; missing adapter blocks | No capability before full binding; interrupted active capabilities are revoked before retry |
| T19 / U5 | Armed bound worker → submit/release task once → started native worker | Interrupt before native submission: bound and armed worker, zero task deliveries and replay executions | Revoke before fresh dispatch; uncertain delivery never permits resubmission to the same worker | U5 revokes capability, terminates the bounded worker, and retains delivery observations | Native agent task allowed; no USER approval supplied | After possible submission, delivery may be unknown; revoke and retain uncertainty, never fabricate a returned result |
| T20 / U4 | Archived G without an anchor plus its live minting observer → append anchor by CAS → independently anchored G | Competing writer advances custody ref before CAS: G retained, this anchor absent, competitor untouched | Revalidate only while the same observer lives; otherwise retain uncertified G and require a fresh review event | U4 preserves generation and competing ref; never promotes copied anchor bytes | Existing native authority only; no new approval inferred | Before CAS: uncertified G; after CAS: immutable anchor survives controller exit |

### Executable fault controls

The fixture driver accepts the following literal `--fault` names with `--outcome forced-failure`.
It intercepts only the named operation boundary inside disposable fixtures using standard-library test facilities.
Production recipes cannot enable these controls.
Preserve `fault_name`, `mechanism_fired: true`, operation identity, before/after state digests, and actual exit/output.
A failure without its mechanism marker fails as wrong-cause evidence. `all` runs include these faults and exact state assertions.

| Transition | Fault control | Mechanism check |
|---|---|---|
| T0 | `after-owned-directory` | Directory creation returned before intercepted ledger publication. |
| T1 | `before-material-publish` | Existing publisher intercepted before material final publication; owned scratch, absent final, unchanged project tree and HEAD verified. |
| T2 | `after-event-reservation` | Atomic reservation completed; dispatch count remains zero. |
| T3 | `after-scratch-write` | Actual recipe emits scratch sentinel before targeted container termination. |
| T4 | `publish-after-final` | Existing publisher hook fires after rename; pending journal and absent source verified. |
| T5 | `after-gate-issue` | Gate durable; observation adapter never called. |
| T6 | `after-answer-reservation` | Reservation durable; consumption count zero. |
| T7 | `after-answer-consumption` | Consumption durable once; completion has not run. |
| T8 | `before-event-replace` | Intercept progress-file atomic replacement after wrapper validation. |
| T9 | `competing-ref-before-cas` | Second actual Git writer updates fixture ref before expected-old-OID CAS. |
| T10 | `before-bundle-publish` | Valid temporary bundle exists before intercepted final rename. |
| T11 | `after-remote-push-before-ack` | Actual bare-remote ref update verified before acknowledgement interruption. |
| T12 | `restore-mid-member` | First counted chunk of a regular member exists before stream interruption. |
| T13 | `after-frontmatter-before-commit` | Only two allowed frontmatter fields changed; commit has not run. |
| T14 | `before-manifest-binding-replace` | Neither digest persists before intercepted binding replacement. |
| T15 | `before-defer-replace` | Old disposition and counts persist before intercepted replacement. |
| T16 | `before-fixed-replace` | Linked inventories validated; no fixed disposition persists before replacement. |
| T17 | `before-gate-replace` | Acceptance checks pass; exact event/head gate replacement intercepted. |
| T18 | `before-dispatch-binding-replace` | Native handle observed and receipt owned; event binding intercepted and replay capability count remains zero. |
| T19 | `before-native-task-submit` | Bound worker armed; native task submit intercepted, submission count zero, no worker result recorded. |
| T20 | `competing-anchor-before-cas` | Second actual custody writer appends a competing anchor before expected-old-value CAS; index points to competitor. |

Dependency invalidation is read-only: it changes the current decision, not historical evidence.
A subsequent challenge uses T2; it never mutates the old result.
Every comparison uses same-kind artifacts and both an invariance pair and a changed-axis pair.
Causal probes must change the real effect, not a label or metadata field.

## Carry-forward trigger audit

Audited every open row in `ROADMAP.md` at source commit `51aeae99ff71b4e52a40102338e2d680dea2ece4`.
Row numbers identify that snapshot; item names remain the durable identity.
Recorded fired states remain latched.

| Row / item | Class | Observation | Disposition |
|---|---|---|---|
| 12 Conformance suite | event-based | Recorded fired | Defer broad cross-harness suite; this feature adds only its own conformance cases. |
| 13 Schema validators + fixtures | event-based | Recorded fired; review-envelope half open | Defer general envelope validator; validate new evidence fields at their actual consumers. |
| 14 Session-history search | event-based | No history-search requirement in this feature | Defer. |
| 15 compound-refresh auto-apply | event-based | No refresh execution requested | Defer. |
| 16 Cross-round suppression | event-based | No repeat-finding complaint in this cycle | Defer. |
| 17 Demo/evidence capture | event-based | No UI deliverable | Defer. |
| 18 Project lane schema | event-based | No second custom-lane schema adoption | Defer. |
| 19 Ambient compound | event-based | No ambient trigger behavior requested | Defer. |
| 20 Gemini verification | event-based | No Gemini execution claim | Defer. |
| 21 Phase-worker dispatch | event-based | Fired: PR #18 is MERGED and main contains squash commit `792f0ec` | Defer unrelated remaining dispatch/routing work; retain the fired latch. |
| 22 Dev version convention | event-based | No published release in this plan | Defer to release. |
| 23 Evidence-tier vocabulary | event-based | Completion evidence is directly relevant; vocabulary already exists | Fold claim-layer consumption into U3/U6; do not claim historical trigger closure. |
| 24 Skill-level trace evidence | event-based | No per-skill maturity store required | Defer. |
| 25 New-skill distinctness | event-based | No new skill proposed | Not fired; extend existing skills. |
| 55 Post-Retro proof | event-based | No post-Retro success criterion introduced | Not fired. |
| 56 Exact failure matrix | edit-based | Recorded fired; planning contract changes | Fold exact partial states, executable probes, and owners into U3/U7. |
| 57 Verbatim reviewer output | edit-based | Reviewing dispatch changes | Fold publisher-owned raw outputs into U6. |
| 58 Invariant attack | edit-based | Recorded fired; reviewing dispatch changes | Fold cheapest-conforming-counterexample requirement into U6. |
| 59 Severity by criterion | edit-based | Recorded fired; review triage changes | Fold criterion-based severity into U6. |
| 60 Signed dispatched commits | event-based | Recorded fired | Main owns commits in this cycle; defer dispatched-committer protocol rather than claiming closure. |
| 61 Feature-branch retro shipping | event-based | Recorded fired in another recovery | Defer that historical branch action; no outward authorization is implied here. |
| 62 Split merge and cleanup | edit-based | Recorded fired; merge-command sequence is not modified | Defer existing merge-command repair. |
| 63 Atomic adoption publication | edit-based | `test-body-seal.sh` publication is not modified | Not fired; new custody independently uses atomic complete generations. |
| 64 Outside-diff dispositions | edit-based | Recorded partial firing; Shipping gate changes | Fold remaining terminal-disposition gate into U6. |
| 66 Post-merge raw failure | event-based | No merged-result failure yet | Preserve raw outputs here, but defer historical trigger closure until its event occurs. |
| 67 Legacy handoff test names | edit-based | Already implemented: both named cases exist and passed full validation | U7 reconciles the stale row using existing evidence; no duplicate implementation. |
| 68 Mid-directory handoff fault | edit-based | Already implemented: runner and multiple passing cases contain `handoff-after-copy-one-file` | U7 reconciles the stale row with actual mid-copy evidence; no algorithm change. |
| 70 Packaged re-review | edit-based | Review-event operations change | Fold executable verify-re-review into U2. |

No open row is classified as drift-based; no drift observation is invented.
All open tracker rows were classified; every recorded or newly fired trigger has an explicit disposition.
Independent plan reviewers must re-derive this audit from open tracker rows and the final file map, rather than trusting this table.

## Deferred to Follow-Up Work

- Broad conformance-suite and general review-envelope-validator backlog: separate recorded scopes, not prerequisites to validating this feature's fields.
- Session history, refresh automation, repeat-finding suppression, UI capture, custom lanes, ambient triggers, Gemini, and phase-worker routing: unrelated capabilities.
- Release/version work: belongs to release; do not edit CHANGELOG or bump versions here.
- Per-skill maturity records and a new-skill gate: no new skill or maturity database is needed.
- Dispatched-committer socket protocol: Main commits; never mark the fired row closed from that avoidance.
- Historical retro-branch publication and general merge-command cleanup: require separate scope and outward consent.
- Universal provisioning, additional OS/architecture profiles, live-network recipes, and privileged hardware workloads: explicitly unsupported until independently validated.
- Automatic evidence pruning and retroactive certification: excluded by the approved design.

## Open unknowns

### Planning-time

None retained as approval assumptions.
Three mandatory prototype experiments passed independently, including one actual first-hand USER response.
The Plan USER gate remains separate and has not occurred.

### Implementation-time

- Exact internal helper decomposition may change within the declared modules; public CLI and authority contracts remain fixed.
- OMP uses measured private runner bindings, not an authenticated SDK getter; the supported profile must pin and recheck those bindings.
- The nonblocking assignment seam is measured in observations/native-omp-assignment-ordering.json; the production durable chain still requires U5/U7 proof.
- Actual provider availability and candidate semantic performance resolve in U1/U7; absence or failure blocks, never relaxes the frozen bounds.
- Supported engine patch updates require fresh capability results; availability alone is not compatibility evidence.
- Sanitization feasibility is claim-specific. If sanitization removes the claimed condition, block rather than certify a substitute.

## Verification and execution order

U1 precedes every production change.
U3 follows U1 and defines the canonical contract consumed by U2.
U2 follows U3; U4 follows U2 because it hardens the publisher used by event operations.
U5 follows U3/U4. U6 follows U2–U5. U7 closes the integrated proof.
Use fresh reviewers between units. Main performs commits and preserves their raw outputs.
Run targeted tests before full validation; execute actual programs for replay and gate smoke checks.
Do not claim completion from static checks or prototype results.
Any approved behavior change requires the existing deviation-addendum process before implementation proceeds.
