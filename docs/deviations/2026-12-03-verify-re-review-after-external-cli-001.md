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
  `finding_inventory`, `outcome`, `re_review_of`, `reviewed_head`, `schema`);
  the body manifest has exactly `schema`, `outcome`, `finding_inventory`; each
  inventory row has exactly `fingerprint`, `severity`, `source`, and `source`
  is `structured`, `review-body`, or `outside-diff`.
- Data-flow step 6: "replace each existing `deferred` row for a fixed
  fingerprint, append new `fixed` rows".
- Success criterion 6: `bash scripts/test-python-compatibility.sh fixtures`
  exits 0.

## Discovered contradiction

1. **Two wrapper formats exist in real run ledgers.** The contract text never
   names the header or manifest keys, and two producers chose different ones.

   | | Format A | Format B |
   |---|---|---|
   | Producer | `ReviewFixture._wrapper` (`scripts/test-run-artifact-integrity.sh:1626-1638`) | the PR #49 orchestrator; read by `skills/shipping/scripts/external-review-state.py:419-457` |
   | Header keys | `body_length, body_sha256, event_id, finding_inventory, outcome, re_review_of, reviewed_head, schema` | `body_bytes, body_sha256, event_id, finding_inventory, kind, ordinal, outcome, re_review_of, reviewed_head, schema, subject` |
   | Manifest keys | `schema, outcome, finding_inventory` | `schema, outcome, findings` |
   | Manifest row keys | `fingerprint, severity, source` | `fingerprint, severity, title, file, line` |
   | Header row `source` | `structured`, `review-body`, or `outside-diff` | the event's own ID (for example `unit:U1:1`) |
   | Files observed | 46: 39 in the 2026-08-31 archive, 5 in owned-finals, 2 elsewhere | 41: every event of `.release-loop/runs/review-fallback-and-probe-gates`, kinds unit, fix, and final |

   Observed at `2026-12-03T02:15Z` by parsing every result under those roots.
   In all 41 Format B files the header inventory equals the manifest
   inventory by (fingerprint, severity), and every header row's `source` equals
   the header's `event_id`.

   The approved check 5 accepts Format A only, so `verify-re-review` would
   refuse every chain of a Format B run with `review-event-integrity`, not only
   `standalone:external-cli` chains.
2. **Object fingerprints.** PR #49 (merged `851db6b`) allows an inline-JSON
   object fingerprint in ledger inventory rows
   (`skills/release-loop/references/progress-schema.md:123-124`), and shipping
   Step 7 item 7 requires dispositions for them. Under the approved grammar one
   such row makes every call on that ledger fail with `progress-invalid`.
3. **external-cli sources.** `standalone:external-cli` events carry non-null
   adoption fields (`progress-schema.md` comments on `source_adoption_*`), and
   their findings are object fingerprints. Approved check 4 refuses them as
   `legacy-source-unsupported`, under the wrong name.
4. **Step 6 versus check 9.** Check 9 also replaces a `fixed` row resolved by an
   earlier chain event when the finding regressed; step 6 names only `deferred`
   rows. Neither says what happens to a row whose fingerprint is in
   `still_present`.
5. **Criterion 6 baseline.** `test-python-compatibility.sh fixtures` exits 1
   before any code change. The first two observations spanned the merge of
   `851db6b` into the branch, so they are not a clean baseline. The baseline of
   record is a fresh run in a detached worktree at `851db6b`, recorded in the
   run ledger with its failed case names.

## Necessity

- Items 1-3: the parser must not refuse ledgers that the merged contract and
  real runs declare valid. The user chose, at a blocking question on
  `2026-12-03`, to accept both wrapper formats.
- Item 4: the plan cannot implement step 6 and check 9 both as written.
- Item 5: a criterion that fails before any change cannot measure the change.

## Observable behavior

1. **Fingerprint forms (grammar).** Accept a charset token, or one inline JSON
   object that parses to an object with exactly `path`, `line`, `rule_id`, in
   block-form `finding_inventory` rows and in `finding_dispositions` rows. A
   flow-form inventory row (`- {fingerprint: X, …}`) accepts only a charset
   token, because its `, ` separator cannot hold a JSON object; an object there
   blocks with `progress-invalid`. Compare object fingerprints by the same
   identity as `external-review-state.py` `fingerprint_key`: `path`, `line`,
   `rule_id` joined by its `JOINER` (`"\u241f"`), with `<none>` for null. The
   command never re-renders a row it does not rewrite, so object rows stay
   byte-for-byte.
2. **Two wrapper formats (check 5).** Detect the format from the header key set:
   - Format A: exactly the Format A header keys and manifest keys from the
     table; rows checked as in the approved check 5.
   - Format B: exactly the Format B header keys and manifest keys; manifest
     `schema` is `review-body/v1`; header `outcome` equals manifest `outcome`;
     `body_bytes` is the body length; header `kind`, `subject`, and `ordinal`
     equal the ledger row, with `ordinal` an `int` and not a `bool`; each
     header row has exactly `fingerprint`, `severity`, `source`, severity in
     P0-P3, no repeated fingerprint, and `source` equal to the header
     `event_id`; each manifest row has at least `fingerprint` and `severity`;
     header and manifest inventories are equal as multisets of
     (fingerprint, severity).
   - Any other key set blocks with `review-event-integrity`.
   In both formats the ledger row's `outcome` and `finding_inventory` must
   equal the header's values exactly, including `source`. Check 6 reads only
   the header `event_id` of each owned file; it does not apply check 5 to
   wrappers outside `E` and its chain.
3. **external-cli refused by name (new check 1a).** If `E`'s subject is
   `external-cli`, exit with `external-cli-unsupported` before any other
   check. Check 4's `legacy-source-unsupported` applies to every other subject.
   The diagnostic set gains `external-cli-unsupported`.
4. **Written fingerprints.** Check 5 rejects any sealed fingerprint of a
   non-external-cli chain that is not a charset token, with
   `review-event-integrity`. The command therefore writes only charset tokens.
5. **Step 6 wording.** "Replace each existing row that check 9 allows to be
   replaced (`deferred`, or `fixed` by an earlier chain event for a regressed
   finding), append new `fixed` rows, …". A row of any status whose
   fingerprint is in `still_present` stays byte-identical.
6. **Criterion 6.** `bash scripts/test-python-compatibility.sh all` exits 0;
   `rg -n review_event_core scripts/test-python-compatibility.sh` prints the
   registry rows and copies; and `bash scripts/test-python-compatibility.sh
   fixtures` fails no `Case` name and prints no inner failing case beyond those
   of the baseline of record at `851db6b` (failed case
   `validate_all_registered_artifacts`; 38 distinct inner names, all
   `legacy_archive_recovery_*`). Inner names are extracted with
   `rg '^FAIL: ' <out> | sed -E 's/^FAIL: \[[^]]*\] ([^:]+):.*/\1/' | sort -u`,
   and `comm -13 <baseline> <new>` must print nothing.
7. **Contract sentences about adopted sources.** `merge-pipeline.md` (the
   pre-wrapper paragraph) and the `progress-schema.md` Rules bullet "Re-review
   resolves an adopted source only after …" both gain: the packaged command
   refuses such sources with `legacy-source-unsupported` until a binder exists.
8. **Errors stay inside the closed set.** Inside the command, `OSError` and
   `UnicodeError` from reading the ledger map to `progress-invalid`, and from
   reading a sealed result map to `review-event-integrity`. Both CLIs print
   the same `<diagnostic>: <detail>` line.

## Consequences that stay open

- **Adopted external-cli P0-P2 findings have no packaged path to `fixed`.**
  Shipping Step 7 item 7 still requires a terminal disposition for each, and
  only P3 may be `deferred`. Until a verifier for external-cli chains exists,
  such a finding blocks the merge gate, and resolving it needs a new external
  review that no longer reports it (which the shipping gate already treats as
  coverage) or a user decision. This change records it as a ROADMAP row and
  does not mark the re-review row fully Done.
- **Legacy-adopted sources** stay unsupported, as in the approved spec.

## Safety and consent boundaries

None added. The command still writes only the selected ledger through one
temporary file under `<artifact_root>/.tmp/` and one `os.replace`. No outward
action, credential, or network call.

## Verification changes

New cases in the `reviews` group:

| Case | Proves |
|---|---|
| `vrr_external_cli_rejected` | a `standalone:external-cli` re-review exits `external-cli-unsupported`, ledger byte-identical |
| `vrr_object_fingerprint_rows_kept` | unrelated event and disposition rows with inline-JSON object fingerprints stay byte-identical while a unit chain verifies |
| `vrr_still_present_deferred_kept` | a `deferred` row for a fingerprint in `still_present` stays byte-identical |
| `vrr_format_b_unit_fixed` | a unit chain sealed in Format B verifies and writes the rendered row |
| `vrr_format_b_mixed_chain` | a chain whose source is Format A and whose re-review is Format B verifies |
| `vrr_format_b_source_mismatch` | a Format B header row whose `source` is not the header `event_id` blocks |
| `vrr_format_b_identity_mismatch` | a Format B header whose `subject` differs from the ledger row blocks |
| `vrr_format_b_manifest_mismatch` | a Format B manifest that drops a header finding blocks |
| `vrr_unknown_wrapper_keys` | a header with one extra key outside both formats blocks |
| `vrr_object_fingerprint_key` | the command's object-fingerprint key equals `external-review-state.py` `fingerprint_key` for the same object |
| `vrr_format_b_outcome_mismatch` | a Format B manifest `outcome: blocked` under a header `outcome: clean` blocks with `review-event-integrity` |
| `vrr_event_unknown` | an `--event` ID absent from the ledger blocks with `event-unknown` |
| `vrr_event_started` | `E` with `state: started` and an owned wrapper blocks with `event-not-complete` |
| `vrr_chain_event_started` | a chain event with `state: started` blocks with `event-not-complete` |
| `vrr_progress_changed` | the ledger changes between parse and replace (injected through the test-only environment hook) and the command blocks with `progress-changed`, leaving the changed bytes in place |

Success criterion 2 becomes 72 cases: 29 existing plus 43 new (28 from the
spec, 15 here). `vrr_duplicate_fingerprint` runs once per wrapper format.

New negative controls:

- (o) skip the `external-cli` subject check → `vrr_external_cli_rejected`
- (p) accept only charset fingerprints in the grammar → `vrr_object_fingerprint_rows_kept`
- (q) replace every existing row for a source fingerprint → `vrr_still_present_deferred_kept`
- (r) skip the Format B `source == event_id` check → `vrr_format_b_source_mismatch`
- (s) skip the Format B header-to-manifest equality → `vrr_format_b_manifest_mismatch`
- (t) accept any header key set → `vrr_unknown_wrapper_keys`
- (u) skip the Format B header-to-manifest outcome equality → `vrr_format_b_outcome_mismatch`
- (v) skip the event state check → `vrr_event_started`
- (w) skip the pre-replace re-read → `vrr_progress_changed`

The test-only hook for `vrr_progress_changed` is the environment variable
`REVIEW_EVENT_TEST_FAIL=after-parse`, read only when set, following the
existing `RUN_ARTIFACT_INTEGRITY_TEST_FAIL` pattern in `phase_artifact_core`.
Any other value blocks with `progress-invalid`.

## Traceability

- Approved spec `e798427`; PR #49 merge `851db6b`; branch merge `0907355`.
- Advisory review of the spec (data-flow step 6 versus check 9) and of this
  addendum's first draft (`0514d5b`): Format B on non-external-cli chains,
  baseline spanning the merge, external-cli consequence.
- Independent plan review `PlanReview2` (same model): Format B outcome
  equality (P1-3), diagnostic coverage, adopted-source contract sentences,
  error mapping, check 6 scope.
- User decision: accept both wrapper formats (blocking question, 2026-12-03).
- Decision authority for this addendum: user, at the Plan gate.
