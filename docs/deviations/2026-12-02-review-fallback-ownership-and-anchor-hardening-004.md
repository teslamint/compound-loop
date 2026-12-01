---
schema: deviation/v1
title: Decide and the probe anchor consult owned bytes instead of caller-editable ledger copies
date: 2026-12-02
status: proposed
---

# Decide and the probe anchor consult owned bytes instead of caller-editable ledger copies

## Original contract

Spec `docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md` and
plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
require, in outline:

- R3 (monotonic guard): `decide` verifies the publisher journal owns the
  result path at that digest and "applies the guard to those bytes"; an
  adopted finding dropped or downgraded blocks with `manifest-shrink`.
- Invalidation compares the record's `pr_head`; no caller-supplied value may
  decide the outcome.
- Probe attribution (R3) anchors a unit's commits through "its report or its
  ledger `units:` entry", and any attributed commit ancestral to a
  prerequisite's `subject_head` yields `late`.
- Published probe records inherit the publisher's timeliness guarantee: the
  stamp cannot be relabelled after publication.

Self-review fixture 3 promises that a post-publish severity edit to the
adoption artifact yields `manifest-digest-unowned` before any fingerprint
comparison. The plan enumerates the eight `check` statuses including
`invalid`.

## Discovered contradiction

Counterexamples reproduced by final branch review `final:branch:1` against
four artefacts jointly believed immutable:

1. `decide` read `source_adoption_path` straight from disk. Editing severity,
   dropping a finding, or emptying the list after `adopt` turned a violating
   lane into `local-fallback`, defeating the very guarantee the guard exists
   for. `source_adoption_sha256` stayed `null` and was never consulted.
2. Classification honoured only the caller-built `local.pr_head`. Keeping a
   head-A event and adoption while presenting a head-B `local` and fetched
   head satisfied the gate, because `adoption.pr_head` and
   `event.reviewed_head` were never compared with the fetched head.
3. Although the owned result digest was checked, the guard drew its inventory
   from the ledger's caller-editable `finding_inventory`. A clean owned body
   plus a hand-expanded ledger invented credit.
4. `parse_adapter_output` stamped every `rule_id` as `null`, so two adapter
   findings sharing one `path`/`line` received one fingerprint. Ordinary
   adapter output therefore met the contract's prohibition on duplicate
   fingerprints, and a conformingly deduplicated lane could never satisfy
   `manifest-shrink`'s multiplicity check: a permanent false block. The same
   defect motivated deferred row `adoption-fingerprint-vs-existing-contract-wording`,
   which observed that lane fingerprints obeying `merge-pipeline.md:47` never
   equalled the adoption key.
5. Attribution mined every forty-character-hexadecimal-looking token from report
   prose. Seven-character SHAs escaped (missed `late`), while a report merely
   citing its base-before-unit — often equal to `subject_head` — manufactured
   `late`. Arbitrary prose cannot distinguish "cited base" from "landed
   commit", so widening the regex only worsens the false positives.
6. `latest_record` read frontmatter without verifying `sha256(file)` against
   the journal. Relabelling `late_for` flipped `late` to `pass`.

Together these defeated every stated assurance while all headline tests were
green: the guarantees rested on artefact properties the readers never read.

## Resolution

Normative for this loop:

1. **Adoption ownership precedes parsing.** After confining the adoption path
   to the run scope, require its journal key to exist and its SHA-256 to equal
   the journal digest; when present, also require the event's
   `source_adoption_sha256` to match. Violations return `blocked` /
   `manifest-digest-unowned` before any finding comparison, fulfilling
   self-review fixture 3.
2. **Heads are welded.** Having loaded the owned adoption, require
   `adoption.pr_head == fetched pr_head == event.reviewed_head`. Drift returns
   `stale` with all three values disclosed, directing re-entry on the fetched
   head. A review of another head can never certify this one.
3. **Bytes govern.** Parse the owned result as a `review-result/v1` header line
   plus a `review-body/v1` line, reduce both to comparable fingerprint/
   severity multiplicities, and require the ledger inventory to equal the
   header exactly. A mismatch returns `blocked` /
   `manifest-digest-unowned`; the guard's severity pool comes from the owned
   rows only.
4. **Identity is compositional.** Each adopted finding receives
   `rule_id = "adoption-<ordinal>"` in adoption order. The merge pipeline
   honours that component verbatim (§§2, 7), so coincidence in path and line
   no longer erases distinct findings, while honest omission or downgrade
   still trips `manifest-shrink`.
5. **Ledger attribution, base excluded.** Anchoring harvests
   `Unit <N>: complete (commits ...)` from the progress ledger only. Entries
   may be single revisions, comma lists, or `A..B` ranges in either
   orientation; abbreviated revisions resolve through `git rev-parse`, ranges
   expand through `git rev-list` from the older to the newer tip, and the
   older base never contributes. Report prose confers no attribution —
   reports may still inform humans but cannot testify to unit ownership.
6. **Records attest themselves.** `latest_record` returns a damaged marker
   unless the record file is a regular non-symlink whose SHA-256 equals the
   journal digest; `check` and `audit` then report prerequisite status
   `invalid` (highest precedence), so a doctored `late_for` or `outcome`
   cannot buy a pass.

Items 2, 4, 5 and 6 are behavioural refinements absent from the sealed plan;
item 5 narrowly narrows the spec's "report or its ledger" attribution source,
explained in Discovered contradiction point 5.

## Observable behavior

- Edited-after-publish adoption (severity, dropped row, emptied list):
  `blocked` / `manifest-digest-unowned`, never `local-fallback`, and never
  fingerprinted.
- Event or adoption belonging to another head: `stuck` / `stale`, even when a
  freshly built `local` presents the current head.
- Owned result inventory disagreeing with the ledger: `blocked` /
  `manifest-digest-unowned`; malformed or body-less result documents likewise.
- Two same-line adopted findings possess distinct non-empty `rule_id`s; a
  conforming lane inventory containing both yields `local-fallback`, and
  removing either yields `blocked` / `manifest-shrink`.
- Completed unit with abbreviated or spelled-out commit lists/ranges:
  ancestors among the expressed commits yield `late`; a range base equal to
  the probe's `subject_head` yields `pass`; report-only citations yield no
  `late`.
- Journal/disk mismatch on a published probe record: prerequisite status
  `invalid` dominating lesser statuses.

## Necessity

These readers sit closest to the assurances the feature sells; repairing the
guards is cheaper and truer than relaxing the spec. Alternatives rejected:
keeping ledger inventory as authority reintroduces caller-controlled evidence;
continuing prose mining cannot discriminate bases from landed commits;
serialising rule identity as nullable forfeits the pipeline's cardinality
semantics; and treating an unexplained digest mismatch as `failed` hides a
possible tamper behind a retry cue.

## Safety and consent

Everything tightened here fails closed: the weakest outcome is `stale`,
`invalid`, or a block; no path waives review, promotes severity downward, or
widens credit. Digest comparisons are exact, read once from the same bytes,
confined to the run scope, and resist symlink substitution. Public outward
effects are nil, so no consent surface grows. As with its siblings this record
is `status: proposed`; the plan delegates deviation approval to the USER at
the Ship gate of the review-fallback-and-probe-gates loop.

## Verification changes

Added to `scripts/test-external-review-fallback.sh` (named cases, each
demonstrated red on `4bc1af2` and green after this change):

| Concern | Cases |
|---|---|
| adoption ownership | `adoption-post-publish-severity-edit`, `adoption-post-publish-dropped-finding`, `adoption-post-publish-emptied-findings` |
| head welding | `adoption-head-rebinding-rejected` |
| result-byte governance | `result-bytes-dominate-ledger-inventory` |
| rule identity | `same-line-findings-need-distinct-rule-ids`, `same-line-dropped-finding-{-0,-1}-still-blocks` |

Added to `scripts/test-probe-gate.sh`:

| Concern | Cases |
|---|---|
| ledger attribution breadth | `abbreviated-anchor`, `anchor-excludes-base`, upgraded `code-ancestor-of-probe` |
| record self-attestation | `record-digest-enforced` |

Cross-cutting gates: `bash scripts/test-external-review-fallback.sh`,
`bash scripts/test-probe-gate.sh`,
`bash scripts/test-plan-consumer-portability.sh`,
`bash scripts/test-release-loop-conformance.sh static`, and
`bash scripts/test-release-loop-conformance.sh gate` all pass.

## Traceability

- Review event: `final:branch:1` (`4bc1af2`), fingerprints
  `adoption-artifact-digest-unverified`,
  `adoption-pr-head-not-bound-to-fetched-head`,
  `guard-reads-ledger-inventory-not-result-bytes`,
  `adoption-fingerprint-collides-same-line`,
  `anchor-ignores-abbreviated-and-ledger-commits`,
  `probe-record-digest-unverified`; absorbed deferred row
  `adoption-fingerprint-vs-existing-contract-wording`
- Seal precedent: plan self-review fixture 3 (`manifest-digest-unowned` before
  fingerprint comparison)
- Implementation: `skills/shipping/scripts/external-review-state.py`,
  `skills/implementing/scripts/probe-gate.py`
- Doctrine: `skills/reviewing/references/merge-pipeline.md` §§2, 7 (adoption
  exemption); `skills/shipping/SKILL.md` Step 6
- Companions: `docs/deviations/2026-12-01-external-review-head-mismatch-outcome-001.md`,
  `docs/deviations/2026-12-01-review-fallback-u5-u6-unbriefed-002.md`,
  `docs/deviations/2026-12-01-review-fallback-marker-pins-003.md`
