# Replay Evidence Schema

This is the contract for approval-bearing evidence in planning, review, matrix, completion, and rubric gates.
The origin spec is `docs/specs/2026-09-22-reproducible-evidence-design.md`.
`docs/deviations/2026-09-22-minimal-gate-evidence.md` amends that spec.
Compound-loop generates every section below from existing source, tests, commands, and observed outputs.
Consuming projects author no evidence files, receipts, approval JSON, verifiers, or evidence-generation plans.

A reviewer accepts an approval-bearing claim only when every rule in "Acceptance rules" holds.
Any unmet rule, unknown value, or missing section blocks acceptance by name.
Report-only observations that do not justify a verdict stay labeled observations and need no replay.

## Sections

One canonical `replay-manifest/v1` exists per approval event.
It holds these sections. Section names are schema identifiers, not file names.

### claim-inventory/v1

The source artifact owns the inventory. The harness derives it; the project does not write a copy.

| Field | Meaning |
|---|---|
| `id` | Existing stable ID: plan claim or criterion ID, finding fingerprint, transition/outcome ID, or source acceptance ID |
| `source_anchor` | Location of the claim in the source artifact at the bound revision |
| `statement` | The claim as the source states it |
| `layer` | Claim layer from `CONCEPTS.md` |
| `obligation` | `planning-time` or `implementation-time` |
| `owner` | Party that must produce the evidence |
| `gate` | Gate that consumes the claim |
| `required_reviewer_class` | `independent-agent` or `human`; human dominates |

An explicit empty inventory requires a reason and an independent semantic review.
At a planning gate, an `implementation-time` claim never counts as current passing evidence.
At the implementation or review gate named in its `gate` field, an `implementation-time` claim counts only through its own replay result.

### reproduction-materials/v1

Each material has a relative path or immutable object reference, `sha256`, `size`, and `role`.
Roles are `recipe`, `predicate`, `rubric`, `input`, `environment`, `control`, and `retrieval`.
Source selectors are full Git object IDs or the literal `reviewed-head`, resolved only from the event.
The environment material records only the dimensions that affect the claim.
Examples: OS and architecture, engine and image digest, tool versions, locale, clock, randomness, and dependency locks.
Every relevant dimension has a prerequisite check. Every excluded dimension has a concrete reason.

### replay-manifest/v1

| Field | Meaning |
|---|---|
| `event_id` | Existing review event, allocated and persisted before dispatch |
| `baseline`, `head` | Full Git object IDs of the reviewed range |
| `source_inventory_sha256` | Digest of the claim inventory |
| `materials_sha256` | Digest of the materials section |
| `requirements` | Requirement IDs bound to this event |
| `required_reviewer_class` | Derived from the sealed source or pre-dispatch caller requirement |
| `verification_assets` | Changed verification paths with their RED and GREEN observations |
| `approval_reference` | Reserved path of the human approval record, when a human is required |

### replay-result/v1

One result exists per claim per event. It records these fields:

- `event_id`, `claim_id`, the resolved source revision, and the material digests.
- `comparison_domain`: `artifact-equality`, `behavioral-predicate`, or `rubric-judgment`. The current runner emits only `behavioral-predicate`; the other two values are declared but not emitted.
- `stages`: setup, execution, predicate evaluation, and cleanup, each with its exit status and a bounded observation.
- `outcome`: `accepted` or `blocked` with a named reason.
- `verifier`: provenance of the party that ran the replay (see Independence).
- `observed_at`: the time the verifier observed the outcome.

For a causal claim, the result holds a control pair from the same recipe.
The pair is defect-bearing versus corrected source, or the single causal input changed.
Setup succeeds in both runs. Only the named effect-bearing observation satisfies the predicate.
For an invariance claim, the result repeats identical declared inputs under a predeclared tolerance.
For an artifact-equality claim, two fresh builds produce byte-identical declared primary artifacts.

`complete` publishes each result at `evidence/replay/<event>/<claim_id>.json` through the owned publisher.
The persisted fields are `schema`, `event_id`, `claim_id`, `source_revision`, `material_digests`, `comparison_domain`, `stages`, `outcome`, `reason`, `run_state`, `verifier`, and `observed_at`.
Each `material_digests` row is `{kind, path, role, sha256}`. `verifier` is `{native_profile, engine}`, where `engine` is the bound engine provenance.
Stage argv values have host paths removed.
A manifest with an empty claim inventory gets one event-level result with `claim_id: "event"`.
The sentinel cannot collide with a claim named `event`: the bound manifest's `requirements` decide the expected IDs, and an empty list is the only case that expects the sentinel.
The runner exposes predicate execution only, so `comparison_domain` is `behavioral-predicate`.
`observed_at` is outside the stage-result digest, which covers only `stages`.
`complete` and `decide` recompute the sealed stage-result digest from these owned bytes; a mismatch blocks.
A blocked run cannot seal a `clean` review (`replay-outcome-mismatch`).
A nonzero predicate exit cannot seal a `clean` review (`replay-predicate-failed`).

### observer-authority/v1

The privileged publisher writes this record while its observer is live.
It binds the event, head, manifest and inventory digests, reviewer class, native dispatch identities, stage-result digest, and returned-body hash.
For a human requirement it also binds the exact request, the response, the native session, the requirement and evidence digests, and the expiry.
The ordinary publisher and every packaged command refuse to write, select, or import this record.
A process that writes trust state directly as the operator's account replaces trust configuration and is outside this claim.
`docs/deviations/2026-09-27-same-account-trust-boundary.md` records this boundary.

## Acceptance rules

1. **Inventory coverage.**
   Manifest claim IDs equal the source inventory exactly: no omission, extra, duplicate, or wrong source.
   The reviewer also reads the full source and confirms that the inventory omits no material claim.
   A claim missing from both the inventory and the manifest still blocks.
2. **Relevant predicate.**
   Each predicate reads the quantity that its claim governs, at the bound source revision.
   A predicate that is always true, compares a value with itself, or compares metadata that the claim does not govern blocks.
   A numeric limit needs the quantities that the predicate compares.
3. **Observed effect.**
   Each claim has a result whose stages ran and whose outcome was observed.
   A result entered from an intended value, copied from fixture text, or asserted without a run blocks.
   Timeout, cancellation, setup failure, missing input, and a failed predicate never produce an accepted result.
4. **Genuine independence.**
   The verifier is a fresh reviewer or first-hand verifier that the orchestrator observed executing this event.
   Its provenance is observed harness dispatch or first-hand human verification, recorded in `observer-authority/v1`.
   A distinct identity string alone is not independence. The evidence author cannot attest their own independence.
   Self-review degradation blocks certification.
5. **Event-bound receipt.**
   A result binds this event, this source revision, this requirement, and these material digests.
   A receipt from another event, revision, or requirement blocks, even when its bytes are otherwise valid.
   One event accepts at most one matching immutable result.
6. **Human authority.**
   When the required reviewer class is `human`, acceptance needs a first-hand interactive approval.
   The approval binds the reviewer, the exact event, baseline and head, requirement set, manifest digest, issued gate, and answer time.
   An agent `clean` result, a reviewer name, a role string, a sealed agent output, or an approval-shaped string is not human approval.
   A relayed, stale, mismatched, headless, or synthetic answer blocks.
7. **Rubric judgment.**
   A rubric claim cites the pinned rubric by path and digest and states its scale.
   An independent assessor, distinct from the material author and from every identity used as evidence for the scored dimension, applies it.
   The assessment and any disagreement are kept verbatim with the pinned evidence.
8. **Custody.**
   Final references resolve without `.tmp`, scratch, or author-local paths.
   Durable acceptance requires retrieval from declared remote custody or a repository-controlled durable bundle.

## Harness derivation

`skills/implementing/scripts/evidence_contract.py` derives and checks these sections. The rules below are mechanical; reviewers still apply "Acceptance rules".

- **Plan source.** The plan's claim inventory is one Markdown table with the header `| ID | Statement | Layer | Obligation | Owner | Gate | Reviewer class |`.
  The harness derives `source_anchor` as `<path>#L<line>`. Layers are `unit`, `integration`, and `end-to-end`.
  An explicit empty inventory is the line `Empty claim inventory: <reason>`. A missing, repeated, or malformed inventory blocks before dispatch.
  Claim-shaped rows outside the table block as ambiguous. Fenced code blocks are ignored.
  A plan dated before 2026-09-23 without an inventory is `historical-uncertified`: it stays readable but cannot certify replay.
- **No-plan source.** A publisher-owned `caller-requirements/v1` record binds the event before dispatch.
  Each row is `{id, source_ref, source_sha256, layer, owner, required_reviewer_class}`, with `source_ref` of the form `reviewed-head:<path>`.
  The collector copies `layer` and `owner`, derives `obligation: implementation-time` and `gate` from the event kind, and reads the claim statement from the referenced text.
  Rows are unique and sorted by `id`. A plan and a record together are ambiguous and block.
- **Materials.** Captured bytes are content-addressed under `evidence/materials/<sha256>` in the event scope. Committed source is a `git` material with a selector.
  A plan source is bound as exactly one `git` `input` material at the reviewed head. At least one `recipe` or `predicate` material is required.
  Exactly one `environment` material holds `replay-environment/v1`: dimensions `{name, value, prerequisite_check}` and exclusions `{name, reason}`.
  `replay-evidence.py run` executes every `prerequisite_check` with `/bin/sh -c` in the replay image after setup and before the recipe. A nonzero exit blocks the run as `environment-unsupported`, and the recipe never runs.
  A repeated `(kind, path, role)` entry blocks.
- **Verification section.** `replay-verification/v1` holds `baseline`, `head`, `verification_assets`, `requirements`, and `result_refs`.
  `verification_assets` lists every path in the actual baseline-to-head diff, each with its RED and GREEN observation references.
  The harness does not classify paths. The independent reviewer checks the classification against the diff and the requirements.
- **Placement.** The manifest is `evidence/manifests/<event>.json`, where `<event>` is the event ID with `:` replaced by `-`.
  When a human is required, `approval_reference` is the reserved path `reviews/approvals/<event>.json`; otherwise it is null.
  Serialization is canonical JSON with sorted keys and sorted lists. A changed digest needs a new event, never a rebinding.
  Replay stage outputs are published under `evidence/replay/<event>/<engine>/`. The event's generation archives every journal-owned file there, so a fresh restore holds the raw observations without the author's scope.

## Derived clauses

Two clauses above are not literal spec text. They derive from spec rules as follows.

- **Rule 2, "A numeric limit needs the quantities that the predicate compares."**
  The spec requires a fresh reviewer to reject predicates that are always true or compare irrelevant metadata.
  A limit such as "at most 5 percent" with no total or observed count cannot be evaluated.
  Such a predicate cannot fail, so it is effectively always true.
  Blind control audits found this defect in 2026-09-23 evaluation cases.
- **Rule 7, "distinct ... from every identity used as evidence for the scored dimension."**
  The spec says the evidence author cannot attest their own independence and that relabeling an identity is insufficient.
  An assessor who also supplies the evidence for a dimension scores their own evidence for that dimension.
  That is self-attestation for the dimension, even when the assessor differs from the material author.
  A blind control audit found this defect in 2026-09-23 evaluation cases.

## Invalidation

A change to source, recipe, input, environment contract, predicate, rubric, inventory, requirements, or reviewer class invalidates dependent acceptance.
A new event cannot consume an old receipt.
Same-event reuse may reference the same completed result, but it cannot claim fresh execution.
External expiry or unavailability blocks current acceptance. Historical records stay immutable and readable.

## Consumer decision

`skills/implementing/scripts/replay-evidence.py verify --repo R --progress-path P --manifest M --restored D` is the one decision every consumer reads.
`D` is a scope-relative directory that holds a fresh restore of the event's generation.
It returns one state:

- `accepted` (exit 0): the event is complete and `clean`, every finding has a terminal disposition, the manifest and materials still validate, and the authority record matches.
  A human-class event also has its consumed USER approval. The restored bytes match the bound artifacts, and the live evidence ref anchors the generation with a durable bundle.
  A final or standalone event also needs its reviewed head to equal `HEAD`.
- `historical-uncertified` (exit 1): the bytes may be readable, but no independent custody anchor or durable bundle proves them (`custody-unproved`), or the plan predates the claim-inventory contract.
- `blocked` (exit 1): any other named diagnostic.

Consumers advance only on `accepted`. A missing envelope, another state, or an exit code alone blocks.
`review-event-integrity.py set-gate`, `verify-gate`, and `approve-plan` repeat these checks before they write or confirm a gate or a plan approval.

Restoration is owned and resumable. `restore` writes a `restore-claim/v1` file beside the destination until every member is written.
A rerun for the same generation replaces its own interrupted destination. `evidence_store.py discard-restore --destination D` removes only a claimed destination.
Any other occupant blocks with `restore-target-occupied` or `restore-target-foreign`.
A claim binds the destination device and inode, the owner UID, and a random nonce marker written inside the held destination.
A claim without a matching nonce, or owned by another UID, never authorizes cleanup.
`verify-remote` contacts the configured remote with `git ls-remote`; it needs first-hand USER consent, because Git may start credential helpers or SSH-agent prompts.

Retention: acceptance never deletes, prunes, or recertifies a generation. Invalidation changes only the current decision.

## Stratum mapping

| Artifact | Claim IDs | Typical comparison domain |
|---|---|---|
| Plan premise, with or without origin | Plan claim and criterion IDs | behavioral-predicate |
| Review finding | Finding fingerprints | behavioral-predicate |
| Stateful matrix cell | Transition and outcome IDs | behavioral-predicate |
| Completion claim | Source acceptance IDs | behavioral-predicate or artifact-equality |
| Rubric judgment | Source claim IDs of the judged items | rubric-judgment |
