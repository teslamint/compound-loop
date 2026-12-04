---
schema: deviation/v1
title: Under --auto the local review adapter runs without consent only for a public repository
date: 2026-12-02
status: accepted
---

# Under --auto the local review adapter runs without consent only for a public repository

## Original contract

Spec `docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md`:

- Line 177: "Running the local adapter under `--auto` needs no human consent
  because the change is already on a public PR; the adapter adds no new
  outward exposure."
- Risk table (line 255): "The local adapter sends code to CodeRabbit's
  service; a private repo owner may object under `--auto`".
- Open Decision 1 (line 280): "`--auto` consent for the local adapter.
  Default: run automatically. Alternative: require an interactive gate
  before the first local run in a repo. Owner: user at the Design gate."

Plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
carried the default into `skills/shipping/SKILL.md` Step 7 ("needs no human
consent because the change is already on a public PR") and the
`references/local-review-adapters.md` Privacy note.

## Discovered contradiction

PR #49 review thread r4765230114 (CodeRabbit review 6145341886 at
`7e33303`): no step checks whether the repository is public. Shipping Step
7, the adapter preflight, and `external-review-state.py` never read the
repository visibility, so a private repository whose external review stalls
under `--auto` sends its diff to the adapter service without anyone's
consent. The premise "already on a public PR" holds only for a public
repository.

## Resolution

The user resolved Open Decision 1 in the PR #49 round 1 instructions:
under `--auto`, run the local adapter without consent only when
`gh repo view --json visibility --jq .visibility` returns `PUBLIC`. Any
other value, or a failed query, blocks with a named reason until the user
consents.

The check lives in `external-review-state.py adopt`, which already owns
every adapter preflight:

1. `adopt --auto` runs `gh repo view --json visibility --jq .visibility`
   in the repository immediately before the adapter: after the ledger is
   validated, the `--pr-number` and `--adapter` arguments are checked,
   `gh pr view` pins the PR head, the local `HEAD` matches it, and the
   adapter preflight (`auth status`, `review --help`, `--version`) runs.
   The answer therefore covers the head the adapter sends. A head mismatch
   returns `head-mismatch` without querying visibility.
2. Output `PUBLIC` (after trimming whitespace) continues to the normal
   `adopt` flow.
3. Any other output, or a nonzero exit, publishes nothing, exits 2, and
   prints `{"outcome": "consent-required", "reason":
   "external-review-adapter-consent-required", "visibility", "observed",
   "next"}`, where `visibility` is the printed value or `null` for a failed
   query and `observed` the trimmed output or stderr.
4. Shipping Step 7 step 3 names this `consent-required` shape beside
   the success and `head-mismatch` shapes, so it is never routed to
   `adopt-unusable`. Under `--auto` the run logs
   `decision=blocked; reason=external-review-adapter-consent-required`,
   sets `phase_status: blocked` with `blocked_reason:
   external-review-adapter-consent-required`, and stops. After the user consents, `adopt`
   runs without `--auto`; interactive runs never query visibility.

`skills/shipping/SKILL.md` Step 7 and the adapter reference's Privacy note
state this rule; neither claims that every PR is public any more.

## Observable behavior

- `adopt --auto` on a `PUBLIC` repository: unchanged (`match` on a
  conforming adapter run).
- `adopt --auto` on `PRIVATE`, `INTERNAL`, or any other value: exit 2,
  outcome `consent-required`, reason
  `external-review-adapter-consent-required`, no adapter run, nothing
  under `<artifact_root>/evidence/ship/`.
- `adopt --auto` when the visibility query fails: the same block, with
  `visibility: null`.
- `adopt --auto` whose local `HEAD` differs from the PR head: outcome
  `head-mismatch`, whatever the visibility; visibility is not queried.
- `adopt` without `--auto`: no visibility query; unchanged.

## Necessity

The default in the spec depended on a premise the system never checked.
Requiring consent in every `--auto` run would block public repositories,
where the diff is already public, for no privacy gain; checking visibility
keeps the default where its premise holds and fails closed elsewhere.

## Safety and consent

Fail-closed: an unknown, empty, or unreadable visibility is treated as not
public. The only new outward call is a read-only `gh repo view`, made
immediately before the adapter and only under `--auto`, so a repository
made private between the PR head pin and the adapter run is still caught. No diff leaves the machine
without either a `PUBLIC` repository or the user's consent. This record is
`status: proposed`; the plan delegates deviation approval to the USER at
the Ship gate of the review-fallback-and-probe-gates loop.

## Verification changes

Added to `scripts/test-external-review-fallback.sh`, each through the `gh`
shim (`ERF_REPO_VISIBILITY`, `ERF_REPO_VIEW_EXIT`) with no network:
`auto-private-repo-needs-consent`, `auto-internal-repo-needs-consent`,
`auto-visibility-query-failed-needs-consent`, and the control
`auto-public-repo-runs-adapter`. All four are red on `7e33303`, where
`adopt` has no `--auto` flag: argparse rejects `--auto` as an unrecognized
argument with exit 2 before any subcommand code runs, so the adapter never
runs and no `outcome` is printed.

PR #49 review round 2 (CodeRabbit review 6151982649 at `185bfe9`): the
shim now writes one line per invocation to `ERF_CALL_LOG`. The three
consent-required cases assert that `coderabbit review` was never invoked,
and `auto-public-repo-runs-adapter` asserts it was invoked once. These
four pass on `185bfe9`, which already refused before the adapter; removing
the refusal alone fails the three consent-required cases.
`auto-head-mismatch-before-visibility` (a private repository whose `HEAD`
is ahead of the PR head returns `head-mismatch` with no `gh repo view`
call) and `auto-visibility-after-head-pin` (the call order is `gh pr
view`, the preflight, then one `gh repo view`) are red on `185bfe9`,
where the visibility query ran first.

## Traceability

- Review thread: PR #49 r4765230114 (CodeRabbit review 6145341886)
- Decision: spec Open Decision 1, resolved by the user for PR #49 round 1
- Review event `final:branch:6` (`6335789`), fingerprints
  `consent-required-misrouted-as-adopt-unusable` (Step 7 step 3 now names
  the shape; the `--auto mode` list gains the reason) and
  `addendum-005-red-and-order-claims-inexact` (Resolution item 1 and
  Verification changes corrected)
- Implementation: `skills/shipping/scripts/external-review-state.py`
  (`adopt --auto`), `skills/shipping/SKILL.md` Step 7 local review fallback
  steps 2 and 3, the paragraph after step 7, and the `--auto mode`
  `blocked_reason` list, `skills/shipping/references/local-review-adapters.md`
  Privacy note
- PR #49 review round 2 (CodeRabbit review 6151982649 at `185bfe9`):
  body items "consent tests must assert the adapter was not invoked" and
  "move the `--auto` visibility check to immediately before the adapter"
- Companion: `docs/deviations/2026-12-02-review-fallback-ownership-and-anchor-hardening-004.md`
