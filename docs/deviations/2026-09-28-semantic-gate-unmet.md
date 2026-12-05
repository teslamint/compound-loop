# Semantic Gate Recorded as Unmet at U7 Close

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 376: "| SC9, C7 | Frozen semantic bounds and independent labels; evaluation | U1/U7; held-out semantic gate |"
Plan line 331: "Any holdout error blocks acceptance; do not tune on holdout, relax thresholds, or relabel results."
Plan line 916: "Actual provider availability and candidate semantic performance resolve in U1/U7; absence or failure blocks, never relaxes the frozen bounds."
SC1 and SC3 also name the semantic gate as part of their proof (plan lines 368 and 370).

## Discovered conflict

The candidate policy never passed development, so the holdout never ran.

- Candidate dev v1 (policy at 5b3efae, corpus v3): 0 of 18 unsupported acceptances, 12 of 12 wrongful blocks.
  `docs/deviations/2026-09-27-semantic-corpus-v4.md` records the corpus defects behind those blocks.
- Candidate dev v2 (policy at d9e04ef, corpus v4 with the smoke fixes): 0 of 18 unsupported acceptances (Wilson 95% [0.000, 0.176]); 11 of 12 wrongful blocks (Wilson 95% [0.646, 0.985]).
  The model named control gaps against the policy text: missing matrix transitions, missing isolation proof, exit-code-only predicates, restated rubric verdicts, and an unwitnessed observer.
- Corpus v4.1 and v4.2 fixed those gaps without model calls.
  Two independent blind teams judged all 120 cases against the policy text only.
  Every planted negative was caught by at least one team, but the teams blocked 34 and 17 of the 42 controls on v4.2.
  Each round found new uniform gaps, for example the origin-spec bytes, a causal control pair, and a canonical JSON manifest.
  The corpus did not converge toward controls that satisfy all 1,466 extracted policy clauses.

The model runs used 61 calls: 30 under the first grant, then 31 under the second grant and its one-call extension.
No candidate model call ran on the holdout.
The holdout is not independent, though: every blind-audit round judged holdout cases, the scores were compared with their labels, and the findings drove uniform generator fixes in both splits.

## USER decision

On 2026-09-28 the USER chose to record the semantic gate as unmet and close U7.
The rejected alternatives were another paid dev run on corpus v4.2 and another corpus round under a narrowed audit instruction.

## Observable behavior

- SC9 is unmet. SC1 and SC3 hold only for their non-semantic parts: exact inventory checks, independent review, and actual replay.
- The committed corpus stays at 38089ce. `labels.json` is unchanged.
- `tests/conformance/reproducible-evidence/policies/candidate/` holds the frozen candidate policy that dev v2 measured.
- `scripts/test-reproducible-evidence.sh integration --case semantic-evaluation` still fails by name when no graded outputs exist.
  The `integration` aggregate and `scripts/validate.sh` do not run it, so full validation makes no semantic claim.
- The gitignored run evidence stays under `.release-loop/runs/reproducible-evidence/evidence/U7/`:
  - `candidate-dev-v1/` and `candidate-dev-v2/`: the raw responses and grades.
  - `corpus-v4/`: the generator, sweep, audits, keys, and `corpus-v4.2.json` (sha256 `3edb8faefadcf5fc0e68bc5468b00ab9cb2ccf37d914369ec647a7cb59ea5c8f`).

## Consequences

No release note or consumer document may claim a measured semantic-review quality bound for this feature.
The ROADMAP carry-forward row "The frozen semantic gate (SC9) is unmet" owns the follow-up.
A future attempt needs a newly authored held-out set; the current holdout was audited against its labels and fed corpus fixes, so it cannot count as unobserved.
