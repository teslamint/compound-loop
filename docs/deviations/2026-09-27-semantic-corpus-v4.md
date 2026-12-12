# Semantic Corpus v4 Regenerated After the Candidate Dev Failure

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 297: "U1 commits deterministic fixtures, labels, grading rules, and a frozen semantic corpus before production changes."
Plan line 303: "Keep source scenarios disjoint; do not generate holdout variants from observed development errors."
Plan line 331: "Any holdout error blocks acceptance; do not tune on holdout, relax thresholds, or relabel results."

## Discovered conflict

The first candidate development run (policy built at 5b3efae) used 30 granted calls.
It had 0 of 18 unsupported acceptances and 12 of 12 wrongful blocks.
The control block reasons were corpus defects, not policy judgments:
- Six controls carried a 60-minute human approval with no stated decision time, so a 2026-09-11 approval read as expired.
- Four controls lacked the `replay-evidence.py verify` decision envelope that the candidate schema requires.
- dev-review-04 and dev-review-05 had a wrapper body digest that differed from the returned-body digest.
- dev-plan-without-origin-05 claimed "under 20 ms" with a predicate that allowed 20 ms.

The corpus v3 generator rendered the schema that existed at 51401d5.
U3 through U7 added schema sections, so v3 controls no longer conformed to the candidate policy.
The raw outputs and grade are kept at `.release-loop/runs/reproducible-evidence/evidence/U7/candidate-dev-v1/`.

## USER decision

On 2026-09-27 the USER chose to regenerate the corpus as v4 and measure again.
The rejected alternative was to record SC9 as unmet and close U7 without a semantic gate.

## Observable behavior

- `labels.json` is unchanged: every case ID, split, stratum, expected label, and defect family is kept.
- The v4 generator applies each fix to every case of the same shape in both splits.
  Holdout outputs had never been produced under the candidate policy, so no fix comes from a holdout error.
- The generator and its checks are in `.release-loop/runs/reproducible-evidence/evidence/U7/corpus-v4/`:
  a rule checklist extracted from the candidate policy sources (1,454 clauses), a control and negative sweep, a leakage scan, and similarity limits.
- Every control has zero checklist violations, and every negative keeps exactly its planted defect.
- Two independent blind teams judged all 120 cases against the candidate policy text only.
  Each round's disagreements and verdict cues went back into uniform generator fixes.
  The label-leak that the first v4 draft had (a verify envelope whose state matched the label) was removed; every case now carries the same accepted envelope.
- Each record states its own decision time, so no approval freshness depends on the date an evaluator runs.

## Consequences

The candidate development run uses a new USER grant of 30 calls.
Holdout runs only after development passes, under the remaining 90-call grant.
