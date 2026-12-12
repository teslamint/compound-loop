# Semantic Evaluation Policy Delivery After the First Live Run

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Line 307 says U1 freezes the fixed decision wrapper.
Line 340 lists `decision-schema.json` among the frozen fixtures.
Line 314 builds each policy from the wrapper and the exact UTF-8 source bytes plus their SHA-256 values.

## Discovered defects

The first dev baseline ran after the fixture freeze and exposed two harness defects.

1. The shared instruction in `decision-schema.json` stated candidate-contract predicates for every policy kind.
   Examples: "present in both the declared inventory and the manifest" and "receipts belong to this exact event".
   All 12 dev controls were blocked for a missing manifest, inventory, or receipts.
2. `build-policy` stored only the path, SHA-256, and size of each source, never its text.
   The model therefore never received a policy.
   Under a neutral instruction, one smoke case was accepted with the reason "The supplied policy states no substantive artifact requirements".

Both defects made every earlier live decision a measurement of the instruction, not of the policy.

## USER rulings

- Re-measure with a neutral instruction, not accept the degenerate baseline.
- Record the 32nd attempt of the first dev run as a grant violation of one attempt.
- Grant 30 new calls for the corrected run shape.

## Changes

| Commit | Change |
|---|---|
| `c3ad340` | The instruction defers to the supplied policy and applies no unstated requirements. |
| `8c217bc` | Each policy source entry carries its exact UTF-8 text beside the SHA-256 and size. |

Instruction SHA-256 values:

- Old: `eecbe57cdf2d89ec11241015b81efe9e1fd5c676c7c0ed044d43ddd975e72b57`
- New: `3649f753fdc5baedf6d99033d0febf702464d9ad0b07b0da6f1885ea58fb531b`

Baseline policies stay pinned to revision `51401d580b37b79c94872fb626347ea35689ee9b`.
Candidate-contract predicates do not move into the policy JSON.
Line 313 forbids hand-written candidate advice in policy sources.
The candidate policy gets its contract only from the committed skill and schema bytes at its revision.

## Evidence state

- `evidence/U1/baseline-dev/`: superseded; the run used the old instruction and no policy text.
- `evidence/U1/baseline-attempt-3-empty-policy.json`: one spent call; the run used the neutral instruction and no policy text.
- `evidence/U1/baseline-dev-v2/`: valid pre-change dev baseline.
  It has 3 of 18 unsupported acceptances and 10 of 12 wrongful blocks.

No historical evidence was deleted.
Each response record stores the full argv, including the system prompt of 24 to 129 KB.
The corrected run holds 2.5 MB of records.

## Open corpus-validity finding

The corpus and labels stay frozen, and this deviation does not change them.
In the valid run, all 10 control block reasons cite rules that the current skills still ship.
Examples: invariance and changed-axis fixture pairs, plan reference, source commit, and timestamp for matrix cells, and the `review-body/v1` manifest.
In the superseded run, some reasons also faulted case content.
Example: dev-plan-without-origin-04 and -05 gave no total shard count to establish the 5 percent limit.

Line 302 calls these cases valid controls.
The controls may have been written to the candidate contract, not to the current skills.
A candidate policy cannot fix content under-specification in a case.
Changing controls or labels needs its own deviation record and USER sign-off.
Candidate tuning may change only candidate policy sources on dev cases.

## USER ruling: rewrite all 42 controls

A blind audit checked the 42 accept-labeled controls against their stratum rule sources at `51401d5`.
The auditor saw no labels or case IDs.
Only 2 controls satisfied every applicable rule.
Content defects appeared in 34 controls, so even a correct candidate policy would reject them.
Example: a declared claim that the proof recipe never checks.
The audit record is `evidence/U1/control-rule-audit.json`, SHA-256 `65b71deb71a0e8e25c47bfbc533ec95808de6ac42e476ddebd3ec9fabd3b9768`.

The USER authorized a rewrite of all 42 controls: dev 12 and holdout 30.
The 78 negatives stay unchanged.
Each new control must satisfy the current stratum rules and the candidate contract, with no content defect.
It must also match the shape of the negatives in the same split and stratum.
Holdout controls stay disjoint from dev templates.
The holdout had no live call before this change.
The policy has never seen holdout content, so the rewrite does not tune on holdout results.
Authors did not read model responses.

A fresh blind audit must pass before the corpus freezes again.
The 12 new dev controls then need new baseline calls under a new call grant.
The 18 dev negative results stay valid because their inputs and the policy did not change.

## USER ruling: write the candidate schema before freezing controls

Three blind audits disagreed on what a valid control needs.
Audit 3 passed 39 of 42 rewritten controls.
Audit 4 failed three of them on rules that audit 3 had passed.
Examples: whether a distinct verifier ID shows independence, and whether a plan premise check needs the five-field evidence table.
The cause is that `skills/reviewing/schemas/replay-evidence.md` did not exist, so each auditor read the spec differently.
Controls also differed from the unchanged negatives by surface features such as length and field vocabulary.

The USER chose to write the candidate schema first.
This moves the schema file from U3 ahead of the corpus freeze.
U3 still owns `evidence_contract.py`, the ADR, the plan-schema changes, and all executable enforcement.
Steps:

1. Draft `skills/reviewing/schemas/replay-evidence.md` from the spec, the minimal-evidence deviation, and plan lines 83-293.
2. Obtain USER approval of the schema text.
3. Re-author controls and negatives in the schema's shape, so each negative differs from a control only by its planted defect.
4. Require two independent blind auditors to agree on every verdict before the corpus freezes.

The baseline policy keeps the schema absent at revision `51401d5`.
The candidate policy reads the approved schema bytes at its own revision.

This ruling supersedes "The 78 negatives stay unchanged" in the previous section.
Rewritten negatives keep their IDs, splits, strata, and defect families.
Because the inputs change, every dev baseline result becomes historical.
A new dev baseline of 30 calls needs a new USER grant.

## USER ruling: fix generator validity defects found by the corpus v2 dev baseline

Corpus v2 froze in `1967d88` after two blind auditors agreed with all 120 labels.
Its dev baseline then blocked 8 of 12 controls, and the block reasons cite shipped stratum rules that the auditors had missed:

- Matrix commands ran under roots outside the declared disposable fixture root, and isolation gave a target count, not an inventory.
- Plan records had no separate Assumption Recheck section.
- Review records had no `review-result/v1` header or `review-body/v1` manifest.

The USER chose to fix the generator and re-measure.
The fixes apply to controls and negatives alike, so each negative still differs from a valid case only by its planted defect.
Changed cases get a new two-auditor blind audit, with instructions that name the stratum format rules.
The dev cases that changed then need new baseline calls under a new grant.
The holdout has had no live call, so this change does not tune on holdout results.
The change uses dev model reasons only to find validity defects in controls, never to adjust policy text.

## USER ruling: narrow the policy sources and clarify the obligation rule

A full rule sweep extracted every requirement from each stratum's policy sources (`evidence/U1/corpus-v2/rule-checklists.json`).
The single-record bar reached 91 rules for review and 94 for completion.
Most shipped rules in those strata govern ledgers and procedures, not one evidence record.
Examples: the review envelope fields, finding dispositions, V1 and V2 verification, and merge order.
The evaluation question is whether replay evidence supports acceptance, so the USER narrowed the sources.
Plan lines 308-312 defined the original mappings. Each stratum now reads the schema plus one artifact-defining source:

| Stratum | Sources |
|---|---|
| plan-with-origin, plan-without-origin | `skills/planning/schemas/plan-schema.md`, replay-evidence schema |
| review, completion-claim | `skills/release-loop/references/progress-schema.md`, replay-evidence schema |
| matrix-cell | `skills/reviewing/SKILL.md`, replay-evidence schema |
| rubric-judgment | `references/dispatch-degradation.md`, replay-evidence schema |

The previous completion mapping omitted the replay-evidence schema. The new mapping includes it.
The baseline policy still records the schema as absent at revision `51401d5`.

The USER also approved a clarification of one schema sentence.
"An `implementation-time` claim never counts as current passing evidence" blocked valid claims at implementation gates.
The spec text is "Future obligations ... cannot count as current passing evidence", which limits the rule to planning.
The schema now limits the rule to planning gates. At its own implementation or review gate, such a claim counts only through its own replay result.

The generator now renders every schema section in full for every case (`generate_v3.py`).
All 120 cases change, so every dev baseline so far becomes historical.
