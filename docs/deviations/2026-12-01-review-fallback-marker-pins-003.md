---
schema: deviation/v1
title: Adapter completion and zero-findings markers pin substrings on the completion line
date: 2026-12-01
status: proposed
---

# Adapter completion and zero-findings markers pin substrings on the completion line

## Original contract

Approved plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
(U3 step 2) requires `skills/shipping/references/local-review-adapters.md` to
quote a distinct zero-findings line byte for byte, and it forbids defining the
completion line plus an empty block as the marker. The approved spec
(`docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md`, adapter
section) inherits that quotation duty, and the pinned values travel into
`external-review-state.py` as `PINNED_COMPLETION` and `PINNED_ZERO`.

## Discovered contradiction

The only observed zero-findings evidence is the completion line itself:
`{"type":"complete","status":"review_completed","findings":0,"reviewedFiles":["calc.py"]}`
in `evidence/U3/probe-P3-1.raw.txt`. Quoting that line verbatim cannot serve
as a portable constant: `reviewedFiles` is fixture-specific (`calc.py`), so a
literal copy would never match a real run. Conversely, an empty findings set
cannot indicate a zero result on its own because an incomplete run shares it.

The admitted consequence is that the zero marker is recognised as the
substring `"findings":0` only on the line that starts with
`{"type":"complete","status":"review_completed"`. Likewise the completion
marker pins that stable prefix instead of the volatile full line. Neither
choice was authorised by a written deviation; the orchestrator approved both
changes verbally at AUTO gates and recorded them as `finding_dispositions`
rows `zero-marker-substring-not-line` and
`completion-marker-prefix-not-full-line`.

A third, editorial defect rode along: the FINDINGS_DELIMITER paragraph
misattached its justification ("a deliberate deviation from the `not observed`
rule") to the neighbouring sentence, obscuring which noun the deviation
qualifies (deferred row `delimiter-deviation-sentence-misattributes-clause`).

## Resolution

1. `local-review-adapters.md` states plainly that the completion marker is a
   stable prefix and that the zero indicator is matched as a substring on the
   completion line, noting that JSON forbids leading zeros so a nonzero count
   cannot masquerade as the marker.
2. `external-review-state.py` implements exactly that recognition:
   `PINNED_COMPLETION` selects completion lines, and only such a line bearing
   `PINNED_ZERO` credits a zero-findings run on a non-empty diff.
3. The misleading FINDINGS_DELIMITER sentence is rewritten to say there is no
   block delimiter in JSON-lines output and that calling the prefix a
   "delimiter" is a naming concession so U4 can count finding lines. The
   trailing quote remains the exactness witness.
4. No behaviour widens: a run without the completion prefix is still
   `incomplete`, and a completion line with a nonzero count can never satisfy
   the zero branch.

## Observable behavior

- A run whose output lacks the completion prefix yields `incomplete`, even if
  it has no findings.
- A completion line with `"findings":0` and a non-empty diff yields the zero
  branch; any nonzero count on that line cannot match the pinned substring.
- Documentation names both departures and no longer invites a reading where a
  bare empty block constitutes a zero-findings marker.

## Necessity

Quoting the full observed zero line is unimplementable as a constant, and
defining an empty findings block as the marker conflates two observably
different adapter outcomes. Substring-plus-line confinement is the tightest
stable recogniser available from the recorded probes.

## Safety and consent

Detection stays confined to untrusted-data lines: finding prose can never
forge the marker because it is inspected only on completion lines. A mistaken
absence degrades to `incomplete` (blocks), never to a false pass. This record
carries `status: proposed`; the plan reserves plan-deviation approval to the
USER at the Ship gate, where this addendum joins addenda 001, 002.

## Verification changes

- `bash scripts/test-external-review-fallback.sh` covers marker recognition
  through `adopt` on fixture datasets. `fallback-success-zero` credits a
  completion line carrying `"findings":0` on a non-empty diff;
  `incomplete-review` (`agent-no-marker.txt`) yields `incomplete` when no
  completion line exists; `wrong-base-empty-diff` (`agent-empty.txt` on an
  empty diff) yields `incomplete`; and `forged-zero-marker`
  (`agent-forged-zero.txt`) proves a prose-borne `"findings":0` on a
  non-completion line, beside a completion line that spells `"findings": 0`,
  credits nothing and mints no adoption artifact. `scripts/test-probe-gate.sh`
  has no marker cases.
- `verify_adoption_inventory` checks that the adoption's `raw_output_sha256`
  equals the digest of the published raw output, and compares the adopted
  findings (count, path, severity, line hint) with the fixture dataset the
  shim replayed (`agent-empty.txt` for the zero run). It does not read the
  recorded probe output `evidence/U3/probe-P3-1.raw.txt`.

## Traceability

- Plan: U3 step 2
- Deferred ledger rows: `zero-marker-substring-not-line`,
  `completion-marker-prefix-not-full-line`,
  `delimiter-deviation-sentence-misattributes-clause`
- Documents: `skills/shipping/references/local-review-adapters.md`
- Constants: `skills/shipping/scripts/external-review-state.py`
  (`PINNED_COMPLETION`, `PINNED_ZERO`)
