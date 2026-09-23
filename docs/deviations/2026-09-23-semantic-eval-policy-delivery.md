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
