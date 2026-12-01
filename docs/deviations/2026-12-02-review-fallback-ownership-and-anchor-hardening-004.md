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

Counterexamples reproduced by final branch reviews `final:branch:1` (points
1–6) and `final:branch:2` (points 7–10) against artefacts jointly believed
immutable:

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
7. The fix for point 3 checked only the count of the `review-body/v1`
   manifest's rows. A header listing every adopted row at its adopted
   severity over a body that downgraded every row to P3, or named unrelated
   fingerprints, still returned `local-fallback`; the reviewer's verdict was
   never compared.
8. `decide` never compared the owned result header's `event_id` and
   `reviewed_head` with the event and the fetched head. An event for head B
   whose ledger `result_path`/`result_sha256` named event 1's owned head-A
   result returned `local-fallback`.
9. The fix for point 4 used `rule_id = "adoption-<ordinal>"`, a position in
   one adapter run. Head A's Alpha and Beta, neither carrying a line hint,
   were `adoption-1` and `adoption-2`; after Alpha was fixed, head B's Beta
   became `adoption-1`, Alpha's fingerprint, so Alpha's `fixed` disposition
   could answer for an open Beta.
10. The fix for point 5 stopped parsing a commits clause at the first token
    that did not resolve and dropped the left token of a range whose `..`
    carried spaces. `commits deadbee, <pre-probe code>`, `commits b .. c`,
    `commits c...c`, and `commits HEAD~0` all attributed nothing, and the
    gate returned `pass` without a diagnostic. A tampered record that no unit
    lists as a prerequisite also vanished from its owner's `owner_stamped`
    in `audit` with the owner row still `pass`.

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
2. **Heads are welded.** The owned result header must name this event:
   `header.event_id` other than the event's `id` returns `blocked` /
   `manifest-digest-unowned` with `result_event_id` disclosed, and
   `header.reviewed_head` other than the fetched `pr_head` returns `stale`
   with `result_pr_head` disclosed. Having loaded the owned adoption, require
   `adoption.pr_head == fetched pr_head == event.reviewed_head`. Drift returns
   `stale` with all three values disclosed (`reviewed_pr_head`,
   `event_pr_head`, `pr_head`), directing re-entry on the fetched head. A
   review of another head can never certify this one.
3. **Bytes govern.** Parse the owned result as a `review-result/v1` header line
   plus a `review-body/v1` manifest line that starts the body. When the header
   carries `body_bytes` or `body_sha256`, each must equal the length or
   SHA-256 of the bytes after the header line. Reduce the header inventory and
   the manifest's `findings` to fingerprint/severity multiplicities and
   require them equal, then require the ledger inventory to equal the header
   exactly. Any mismatch returns `blocked` / `manifest-digest-unowned` with a
   `next` naming the failed comparison; the guard's severity pool comes from
   the owned rows only.
4. **Identity derives from content.** Each adopted finding receives
   `rule_id = "adoption-<h>"`, where `<h>` is the first 16 hexadecimal
   characters of the SHA-256 of the finding line's JSON object re-serialised
   with sorted keys and no whitespace. Byte-identical lines within one
   adapter run take `adoption-<h>-2`, `adoption-<h>-3`, and so on in output
   order. The same finding line keeps its fingerprint across adoptions, and
   different finding lines receive different fingerprints, so a later
   adoption never reuses an earlier finding's fingerprint. The merge
   pipeline honours that component verbatim (§§2, 7), so coincidence in path
   and line no longer erases distinct findings, while honest omission or
   downgrade still trips `manifest-shrink`. A finding whose adapter text
   changes between runs receives a new fingerprint.
5. **Ledger attribution, base excluded, fail closed.** Anchoring harvests the
   commits clause of `Unit <N>: complete` lines from the progress ledger only.
   The clause runs to `)`, `;`, or the first comma-separated item that is
   prose. Items may be single revisions, comma lists, or `A..B` ranges in
   either orientation with optional whitespace around `..`; abbreviated
   revisions resolve through `git rev-parse`, ranges expand through
   `git rev-list` from the older to the newer tip, and the older base never
   contributes. An item that is not hexadecimal (a symbolic ref such as
   `HEAD~0`), an `A...B` range, or a revision that does not resolve is skipped
   while the remaining items still attribute. When any item is skipped, the
   clause names no commit, or the completion line carries no commits clause,
   `check` and `audit` report the unit `invalid` with a `reason` quoting the
   clause. Only a unit that lists `Prerequisites:` consults its anchor. Report
   prose confers no attribution — reports may still inform humans but cannot
   testify to unit ownership.
6. **Records attest themselves.** `latest_record` returns a damaged marker
   unless the record file is a regular non-symlink whose SHA-256 equals the
   journal digest; `check` and `audit` then report prerequisite status
   `invalid` (highest precedence) with a `reason` naming the probe and the
   failed check, so a doctored `late_for` or `outcome` cannot buy a pass. In
   `audit`, a damaged record of a probe the unit owns is listed in the row's
   `owner_invalid` field and sets the row `invalid` instead of dropping out
   of `owner_stamped`.

Items 2, 4, 5 and 6 are behavioural refinements absent from the sealed plan;
item 5 narrowly narrows the spec's "report or its ledger" attribution source,
explained in Discovered contradiction point 5. Item 6's `owner_invalid` field
and the `reason` field on `check` rows are additions to the plan's output
shapes.

## Observable behavior

- Edited-after-publish adoption (severity, dropped row, emptied list):
  `blocked` / `manifest-digest-unowned`, never `local-fallback`, and never
  fingerprinted.
- Event or adoption belonging to another head: `stuck` / `stale`, even when a
  freshly built `local` presents the current head. Either half alone (an
  adoption head or an event `reviewed_head` other than the fetched head)
  suffices.
- Owned result header naming another event: `blocked` /
  `manifest-digest-unowned`, `next` "the bound result belongs to another
  event; publish and bind this event's own result", with
  `result_event_id` disclosed. Owned result header naming another reviewed
  head: `stuck` / `stale` with `result_pr_head` disclosed.
- Owned result inventory disagreeing with the ledger, a body manifest
  disagreeing with the header, or `body_bytes`/`body_sha256` disagreeing with
  the body: `blocked` / `manifest-digest-unowned`; malformed or body-less
  result documents likewise.
- Two same-line adopted findings possess distinct non-empty `rule_id`s; a
  conforming lane inventory containing both yields `local-fallback`, and
  removing either yields `blocked` / `manifest-shrink`. The same finding line
  adopted again on a later head keeps its `rule_id`.
- Completed unit with abbreviated or spelled-out commit lists/ranges:
  ancestors among the expressed commits yield `late`; a range base equal to
  the probe's `subject_head` yields `pass`; report-only citations yield no
  `late`. A commits clause with a stale SHA, a symbolic ref, an `A...B` range,
  or no commit yields `invalid` with a `reason` quoting the clause.
- Journal/disk mismatch or symlink on a published probe record: prerequisite
  status `invalid` dominating lesser statuses; on an owned probe, `audit`
  lists it in `owner_invalid` and the row is `invalid`.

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
and confined to the run scope. A probe record that is a symlink is refused;
an adoption path that is a symlink resolves to its target, which must be the
journal-owned path, and the digest is taken of the owned bytes, so aliasing
cannot substitute content. Public outward effects are nil, so no consent
surface grows. As with its siblings this record is `status: proposed`; the
plan delegates deviation approval to the USER at the Ship gate of the
review-fallback-and-probe-gates loop.

## Verification changes

Added to `scripts/test-external-review-fallback.sh` (named cases; the
`final:branch:1` cases were demonstrated red on `4bc1af2`, and the
`final:branch:2` cases marked † red on `4fa238b`, each green after this
change; unmarked `final:branch:2` cases pass on `4fa238b` and are pinned by
mutation: disabling the named guard alone fails them):

| Concern | Cases |
|---|---|
| adoption ownership | `adoption-post-publish-severity-edit`, `adoption-post-publish-dropped-finding`, `adoption-post-publish-emptied-findings`, `unowned-adoption-copy-rejected`, `event-adoption-digest-mismatch-rejected`† |
| head welding | `adoption-head-rebinding-rejected`, `adoption-head-only-mismatch-stale`, `event-head-only-mismatch-stale`, `result-header-head-mismatch-stale`† |
| result-byte governance | `result-bytes-dominate-ledger-inventory`, `body-manifest-downgrade-rejected`†, `body-manifest-foreign-rows-rejected`†, `body-digest-mismatch-rejected`†, `body-length-mismatch-rejected`†, `result-of-another-event-rejected`† |
| rule identity | `same-line-findings-need-distinct-rule-ids`, `same-line-dropped-finding-{-0,-1}-still-blocks`, `adoption-rule-id-stable-across-adoptions`† |

Added to `scripts/test-probe-gate.sh`:

| Concern | Cases |
|---|---|
| ledger attribution breadth | `abbreviated-anchor`, `anchor-excludes-base`, upgraded `code-ancestor-of-probe`, `code-ancestor-of-probe-single-commit`, `code-ancestor-of-probe-commit-list`, `anchor-spaced-range`† |
| fail-closed clause parsing | `anchor-stale-sha-first-invalid`†, `anchor-three-dot-range-invalid`†, `anchor-symbolic-ref-invalid`†, `anchor-clause-without-commit-invalid`† |
| record self-attestation | `record-digest-enforced`, `record-symlink-rejected`, `audit-owner-row-shows-invalid-record`† |

Cross-cutting gates: `bash scripts/test-external-review-fallback.sh`,
`bash scripts/test-probe-gate.sh`,
`bash scripts/test-plan-consumer-portability.sh`,
`bash scripts/test-release-loop-conformance.sh static`, and
`bash scripts/test-release-loop-conformance.sh gate` all pass.

## Traceability

- Review events: `final:branch:1` (`4bc1af2`), fingerprints
  `adoption-artifact-digest-unverified`,
  `adoption-pr-head-not-bound-to-fetched-head`,
  `guard-reads-ledger-inventory-not-result-bytes`,
  `adoption-fingerprint-collides-same-line`,
  `anchor-ignores-abbreviated-and-ledger-commits`,
  `probe-record-digest-unverified`; absorbed deferred row
  `adoption-fingerprint-vs-existing-contract-wording`. `final:branch:2`
  (`4fa238b`), fingerprints `result-body-manifest-unverified`,
  `result-header-not-bound-to-event`,
  `adoption-rule-id-ordinal-reused-across-adoptions`,
  `anchor-unparseable-commit-list-fails-open`,
  `audit-owner-row-hides-invalid-record`, plus test-only fingerprints
  `head-binding-halves-untested`, `anchor-single-commit-form-untested`,
  `ownership-guard-mutants-survive`
- Seal precedent: plan self-review fixture 3 (`manifest-digest-unowned` before
  fingerprint comparison)
- Implementation: `skills/shipping/scripts/external-review-state.py`,
  `skills/implementing/scripts/probe-gate.py`, `skills/implementing/SKILL.md`
  Step 1a `invalid` and the Final branch review audit paragraph
- Doctrine: `skills/reviewing/references/merge-pipeline.md` §§2, 7 (adoption
  exemption); `skills/shipping/SKILL.md` Step 6
- Companions: `docs/deviations/2026-12-01-external-review-head-mismatch-outcome-001.md`,
  `docs/deviations/2026-12-01-review-fallback-u5-u6-unbriefed-002.md`,
  `docs/deviations/2026-12-01-review-fallback-marker-pins-003.md`
