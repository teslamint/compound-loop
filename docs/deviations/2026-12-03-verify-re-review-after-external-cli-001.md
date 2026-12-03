---
schema: deviation/v1
title: verify-re-review after the external-cli review fallback landed
date: 2026-12-03
status: proposed
---

# verify-re-review after the external-cli review fallback landed

## Original contract

Spec `docs/specs/2026-12-03-verify-re-review-operation-design.md`, approved in
`e798427`, defines:

- Ledger Grammar: a fingerprint value matches `^[A-Za-z0-9][A-Za-z0-9._/-]*$`;
  anything else blocks with `progress-invalid`.
- Check 4: a chain event with non-null `source_adoption_path` or
  `source_adoption_sha256` exits with `legacy-source-unsupported`.
- Check 5: the wrapper header has exactly the `review-result/v1` field set of
  `ReviewFixture._wrapper` (`body_length`, `body_sha256`, `event_id`,
  `finding_inventory`, `outcome`, `re_review_of`, `reviewed_head`, `schema`), and
  inventory rows carry `fingerprint`, `severity`, and `source`.
- Data-flow step 6: "replace each existing `deferred` row for a fixed
  fingerprint, append new `fixed` rows".
- Success criterion 6: `bash scripts/test-python-compatibility.sh fixtures`
  exits 0.

## Discovered contradiction

1. PR #49 merged as `851db6b` after approval. It added a second review-result
   producer for `standalone:external-cli` events:
   - `skills/release-loop/references/progress-schema.md:123-124` allows an
     object fingerprint spelled as one inline JSON object, for example
     `- fingerprint: {"path":"calc.py","line":4,"rule_id":"adoption-<h>"}`.
   - The same file (`source_adoption_path` and `source_adoption_sha256`
     comments) requires both fields to be non-null on `standalone:external-cli`
     events.
   - `skills/shipping/scripts/external-review-state.py:444-452` reads a result
     header with `body_bytes` (not `body_length`) and a body manifest whose
     inventory key is `findings` (not `finding_inventory`). Its fixture
     (`scripts/test-external-review-fallback.sh:432-446`) writes manifest rows
     without `source`.
   - Shipping Step 7 item 7 requires every fingerprint of that event to carry a
     terminal disposition, so `finding_dispositions` can hold object
     fingerprints.
   Under the approved grammar, any ledger holding one object fingerprint blocks
   every `verify-re-review` call with `progress-invalid`, including calls for
   unrelated unit and final chains.
2. Data-flow step 6 and check 9 disagree: check 9 also replaces a `fixed` row
   resolved by an earlier chain event when the finding regressed. Step 6 names
   only `deferred` rows. Neither says what happens to a `deferred` row whose
   fingerprint is in `still_present`.
3. `bash scripts/test-python-compatibility.sh fixtures` already exits 1 on the
   unmodified branch: `1 python compatibility fixture case(s) failed.`, rc=1,
   1601.7 s, observed `2026-12-03T01:16:08Z`-`01:42:51Z` at `f90e64e` (no code
   change on the branch). Criterion 6 cannot pass as written, independent of
   this change.

## Necessity

- Item 1: the ledger parser must not refuse ledgers that the merged contract
  declares valid. Verifying `external-cli` chains would need a second wrapper
  parser with different field names and no `source`; that is a separate
  contract decision, not a parser detail.
- Item 2: the plan cannot implement step 6 and check 9 both as written.
- Item 3: a success criterion that fails before any change cannot measure the
  change.

## Observable behavior

1. Ledger Grammar, fingerprint values: accept either the approved charset token
   or one inline JSON object that `json.loads` parses to an object with exactly
   the keys `path`, `line`, `rule_id`. Both forms are accepted in
   `finding_inventory` rows and `finding_dispositions` rows. The command keeps
   every row it does not rewrite byte-for-byte, so object rows are never
   re-rendered.
2. New check 1a, before check 2: if `E`'s subject is `external-cli`, exit with
   `external-cli-unsupported` and change nothing. The diagnostic set gains
   `external-cli-unsupported`. Check 4's `legacy-source-unsupported` rule is
   unchanged for every other subject.
3. Check 5 additionally rejects any sealed fingerprint that is not a charset
   token with `review-event-integrity`. The command therefore never writes an
   object fingerprint.
4. Data-flow step 6 reads: "replace each existing row that check 9 allows to be
   replaced (`deferred`, or `fixed` by an earlier chain event for a regressed
   finding), append new `fixed` rows, …". A row of any status for a
   fingerprint in `still_present` is left byte-identical.
5. Success criterion 6 reads: `bash scripts/test-python-compatibility.sh all`
   exits 0, `rg -n review_event_core scripts/test-python-compatibility.sh`
   prints the registry rows and copies, and
   `bash scripts/test-python-compatibility.sh fixtures` reports the same failed
   case names as on `origin/main` at the plan's base commit, with no new
   failure.

## Safety and consent boundaries

None added. The command still writes only the selected ledger through one
temporary file under `<artifact_root>/.tmp/` and one `os.replace`. No outward
action, credential, or network call.

## Verification changes

New cases in the `reviews` group:

| Case | Proves |
|---|---|
| `vrr_external_cli_rejected` | a `standalone:external-cli` re-review exits `external-cli-unsupported`, ledger byte-identical |
| `vrr_object_fingerprint_rows_kept` | a ledger whose unrelated event and disposition rows hold inline-JSON object fingerprints verifies a unit chain, and those rows stay byte-identical |
| `vrr_still_present_deferred_kept` | a `deferred` row for a fingerprint in `still_present` stays byte-identical |

Success criterion 2 becomes 60 cases: 29 existing plus 31 new.

New negative controls:

- (o) skip the `external-cli` subject check → `vrr_external_cli_rejected`
- (p) accept only charset fingerprints in the grammar → `vrr_object_fingerprint_rows_kept`
- (q) replace every existing row for a source fingerprint → `vrr_still_present_deferred_kept`

## Traceability

- Approved spec `e798427`; PR #49 merge `851db6b`; merge into this branch
  `0907355`.
- Advisory review of the spec (data-flow step 6 versus check 9).
- Baseline fixture failure: background job output recorded in the run ledger.
- Decision authority: user, at the Plan gate.
