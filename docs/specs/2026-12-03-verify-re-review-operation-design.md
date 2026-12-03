---
title: Packaged verifying re-review operation
status: approved
date: 2026-12-03
schema: spec/v1
---

# Packaged Verifying Re-Review Operation Design

_Created 2026-12-03._

## Overview

The review-event contract says that only a verifying re-review may mark a finding `fixed`
(`skills/release-loop/references/progress-schema.md` Rules, `skills/implementing/SKILL.md`
step 8). No packaged command performs that write. The only implementation in `main` is test
code (`ReviewFixture.verify_re_review` in `scripts/test-run-artifact-integrity.sh`), which
works on a JSON test ledger, not on a real `progress.md`. Operators therefore hand-edit
`fixed` rows. `docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md`
forbids that and tells the run to stop. On 2026-12-03 the `owned-finals-ls-files-batch` run
blocked for this reason.

This change adds one packaged command, `verify-re-review`. It reads a real ledger, checks a
re-review event and its chain of source events against their sealed, publisher-owned
results, and writes one `fixed` row for each source finding that the re-review no longer
reports. It writes those rows, the derived `review_counts`, `updated`, and one Log line in
one file replace. It closes the ROADMAP carry-forward row "Review re-review verification
must be executable rather than manual ledger editing".

### Trust boundary

The command proves three things: the sealed results are consistent with each other and
with the ledger rows, the events form a valid re-review chain, and each `fixed` finding is
absent from the re-review's sealed inventory. It does not prove that a reviewer produced
the sealed bytes. The orchestrator frames the wrapper and calls the generic publisher
(`implementing` step 5), so a body the orchestrator wrote itself passes every check here.
The rule "never author a review body or result yourself" stays in force, and the solution
doc keeps it. Reviewer provenance is an Open Decision.

## User Scenarios

### S1: Unit re-review clears a finding (release-loop)

The orchestrator reviewed unit U1 (`unit:U1:1`, actionable, one P2), dispatched a fixer,
then completed re-review `unit:U1:2` with `re_review_of: unit:U1:1` and an empty sealed
inventory. It runs:

```sh
python3 "$release_loop_skill_root/scripts/run-artifact-integrity.py" verify-re-review \
  --repo . --progress-path .release-loop/runs/<run>/progress.md --event unit:U1:2
```

The command writes one `fixed` row (`introduced_by: unit:U1:1`, `resolved_by: unit:U1:2`),
re-derives `review_counts`, appends one Log line, and prints one JSON object with
`state: verified`.

### S2: Partial fix

`unit:U1:1` reported F1, F2, and F3. The fixer cleared F1 and F2. Re-review `unit:U1:2`
reports F3 only. The command writes `fixed` rows for F1 and F2, writes nothing for F3, and
prints `state: verified` with `still_present: ["F3"]`. F3 stays in `unit:U1:2`'s sealed
inventory, so the next re-review (`re_review_of: unit:U1:2`) verifies it, and the clean gate
keeps blocking until then.

### S3: Standalone implementing

A standalone `implementing` run (no release-loop) uses the same subcommand on its own CLI:

```sh
python3 "$implementing_skill_root/scripts/phase-artifact-integrity.py" verify-re-review \
  --repo . --progress-path <progress> --event final:branch:2
```

### S4: Replay after interruption

The command wrote the ledger, but the operator lost its output. Running it again with the
same event re-runs every check, finds every row it would write already present with the
exact bytes it would render, changes no byte, and prints `state: unchanged`. When the
re-review cleared nothing (`fixed` is empty), the command writes nothing and prints
`state: none-fixed` on every run, so a caller can tell it apart from a replay.

### S5: Hand-written `fixed` row

A ledger already has a `fixed` row for a finding of the source, written by hand. If any
field differs from the row the command would render (for example a non-null `rationale`,
another `introduced_by`, or another `resolved_by`), the command exits 1 with
`disposition-conflict` and leaves the ledger byte-identical. A hand-written row that is
byte-equal to the rendered row is indistinguishable from the command's own write; that is
accepted, because the command has just verified the same facts.

### S6: Forged or tampered inputs

A ledger inventory or outcome that disagrees with the sealed result, a result whose digest
changed, a result not owned by the publisher journal, a second owned wrapper for the same
event, a wrong-kind or wrong-subject source, a gapped ordinal, a `blocked` re-review, or a
`fix` event used as the verifier: each exits 1 with a named diagnostic and leaves the
ledger byte-identical.

## Scope

### In

- One new standard-library module, `review_event_core.py`, with two byte-identical copies:
  `skills/release-loop/scripts/` and `skills/implementing/scripts/` (the twin pattern of
  `phase_artifact_core.py`).
- A `verify-re-review` subcommand on both `run-artifact-integrity.py` and
  `phase-artifact-integrity.py`, with the same arguments and output.
- The ledger grammar and renderer in the Ledger Grammar section.
- New cases in the `reviews` group of `scripts/test-run-artifact-integrity.sh` that drive
  both CLIs against real `progress.md` ledgers and publisher-owned results.
- `scripts/validate.sh` runs the `reviews` group, so the commit gate exercises the command.
- `scripts/test-plan-consumer-portability.sh` copies `review_event_core.py` next to
  `phase_artifact_core.py` (lines 48-49).
- `scripts/test-python-compatibility.sh`: two registry rows (lines 198-209) and the two
  fixture copy blocks (lines 546-548 and 561-564).
- Contract text that names the command and its per-finding semantics:
  `skills/implementing/SKILL.md` step 8, `skills/reviewing/SKILL.md` (disposition
  paragraph), `skills/reviewing/references/merge-pipeline.md` line 43, and
  `skills/release-loop/references/progress-schema.md` Rules. Step 8 keeps the exact fragment
  "Only the verifying re-review operation writes `fixed`", which `require_review_contract`
  checks (test script line 1444).
- Conformance repin: the two `## Rules` pins on `progress-schema.md` in
  `tests/conformance/release-loop/source-manifest.json`, and `source_generation` in
  `baseline-policy.json` and `corpus.json`. `bash scripts/test-release-loop-conformance.sh
  static` must pass.
- The solution doc: "Current status" and rules 4 and 7 point to the command; rule 1 and the
  "never author a review body yourself" guidance stay.
- ROADMAP: the carry-forward row moves to Done; a new row records adopted legacy sources as
  unsupported by the packaged operation.

### Out

- Packaged commands for allocating, completing, deferring, or gating review events.
  `implementing` step 6 still has the orchestrator write completion fields. See Open
  Decisions.
- Legacy-adoption sources (`review-legacy-source-adoption/v1`). The command blocks with
  `legacy-source-unsupported` when a source result is not a `review-result/v1` wrapper.
  Binding an adoption needs a packaged binder that does not exist; binding one by hand is
  forbidden by solution rule 1. The contract sentence "Recovery and adopted sources use the
  same path" changes to say adopted sources wait for that binder.
- A head-ancestry rule between source and re-review. The contract has no such rule, and an
  approved history rewrite would make it unsatisfiable.
- Recovering the blocked `owned-finals-ls-files-batch` run. Its rows stay untouched.
- Replacing `ReviewFixture` in the test script; its 29 cases stay as they are.
- Any change to the review-result wrapper, body manifest, or publisher journal formats.

## Assumptions and Preconditions

| Claim | Command | Observed at | Observed result | Evidence source |
|---|---|---|---|---|
| No packaged script implements verify-re-review today | `rg -c 'verify-re-review\|verify_re_review' skills/*/scripts/*.py` | `2026-12-03T00:21:35Z` | no matches; the only implementation is `scripts/test-run-artifact-integrity.sh:1842` | worktree `.worktrees/verify-re-review-operation` at `445ff27` |
| The ROADMAP row is open | `rg -n 'Review re-review verification' ROADMAP.md` | `2026-12-03T00:21:35Z` | row at line 72, priority P2, no Done status | worktree at `445ff27` |
| The commit gate does not run the reviews group | `rg -n 'test-run-artifact-integrity.sh' scripts/validate.sh` | `2026-12-03T00:22:34Z` | only `scope` (line 1292) and `retro` (line 1295) | worktree at `445ff27` |
| The reviews group is cheap and green | `bash scripts/test-run-artifact-integrity.sh reviews` | `2026-12-03T00:22:34Z` | rc=0, 29 `ok:` lines, 11.2 s | worktree at `445ff27` |
| Prior art exists only on an unmerged branch and cannot be merged alone | `git show orca/reproducible-evidence:skills/implementing/scripts/review-event-integrity.py \| rg -n '^from\|^import\|^def verify_re_review'` | `2026-12-03T00:31:49Z` | 2935 lines; imports `evidence_contract` and `evidence_store`; `verify_re_review` at line 2425 returns `reused` when every fixed row names the event, without other evidence | branch `orca/reproducible-evidence` at `439fefe` |
| Real ledgers use both inventory row styles | `rg -n '^      - \{fingerprint' <owned-finals progress.md>; rg -c '^      - fingerprint:' <legacy-handoff archive progress.md>` | `2026-12-03T00:54:50Z` | flow-mapping rows at lines 50 and 79 of the owned-finals ledger; 19 block-mapping rows in the 2026-08-31 archive ledger; both use bare scalars | `.worktrees/owned-finals-ls-files-batch/.release-loop/runs/owned-finals-ls-files-batch/progress.md`; `.release-loop/archive/2026-08-31-legacy-handoff-v1-evidence-worktree/release-loop/runs/legacy-handoff-v1-evidence/progress.md` |
| New scripts must be registered for Python-compatibility checks | `rg -n 'phase_artifact_core' scripts/test-python-compatibility.sh` | `2026-12-03T00:54:50Z` | registry rows 206-207, copies at 546, 548, 561, 564 | worktree at `445ff27` |
| Editing progress-schema Rules changes two conformance pins | `rg -n '"heading": "## Rules"' -B2 tests/conformance/release-loop/source-manifest.json \| rg -c progress-schema` | `2026-12-03T00:54:50Z` | 2 pins; `source_generation` in `baseline-policy.json:6` and `corpus.json:3` | worktree at `445ff27` |

## Alternatives

| Option | Metric it improves | Metric it degrades | Measured cost |
|---|---|---|---|
| Selected: new `review_event_core.py` with only `verify-re-review`, using the orca branch's diagnostic names | merge risk: no new ledger fields, no new dependencies | duplicate logic until the orca branch reconciles | 1 module plus 2 subparsers; the orca module is 2935 lines |
| Rejected: port `review-event-integrity.py` from `orca/reproducible-evidence` | reuse of reviewed code, reviewer provenance records | brings 2 new modules and 3 undeclared ledger fields into `main`; its replay rule accepts hand-written rows | 2935 lines plus `evidence_contract` and `evidence_store`; the branch has 16 known conflicts with `main` |
| Rejected: a verification receipt artifact as replay evidence | replay detection | no authority: any caller can publish the same deterministic bytes | 1 extra artifact family and 2 extra cases for no integrity gain |
| Rejected: keep `fixed` as an orchestrator ledger edit | no new code | integrity: a hand edit is indistinguishable from a verification | 1 blocked run on 2026-12-03 and 1 recorded synthetic edit on 2026-09-19 |

## Architecture

`review_event_core.py` owns all logic. Each CLI adds one subparser and calls
`verify_re_review(repo, progress_relative, event_id)`. The module imports
`phase_artifact_core` from its own directory for `validate_progress`, `guard`,
`read_journal`, and `ArtifactBlocked`.

Data flow for one call:

1. Validate the progress path with `validate_progress`. Its `path boundary`,
   `invalid progress`, `unknown schema`, and `artifact ownership` failures are reported as
   `progress-invalid: <original message>`.
2. Resolve `<artifact_root>/.tmp/verify-re-review.progress.tmp` with `guard()`. If it
   exists as a regular file, delete it; only this command creates that path. Any other
   entry type there blocks with `progress-invalid`. A leftover file from a crash is a
   foreign child for standalone `audit_resume` (`artifact scope collision`); re-running
   this command removes it.
3. Read the progress bytes once and parse them with the Ledger Grammar. Any violation
   blocks with `progress-invalid`.
4. Run the Checks in order. The first failure exits 1 and changes nothing.
5. If `fixed` is empty, print `state: none-fixed` and stop. If every row to write already
   exists byte-equal, print `state: unchanged` and stop.
6. Build the new bytes: replace each existing `deferred` row for a fixed fingerprint, append
   new `fixed` rows, re-render the six `review_counts` totals, replace the top-level
   `updated:` line, and append one Log line at the end of the file. Every other byte,
   including untouched disposition rows, stays the same.
7. Write the bytes to the step-2 `.tmp` path, fsync it, re-read the progress file and
   require its bytes to equal the bytes from step 3 (else `progress-changed`), `os.replace`
   the temporary file over the progress file, and fsync the directory.

The orchestrator is the single ledger writer in the release-loop contract. Step 7 detects a
concurrent writer only on a best-effort basis; it does not lock.

## Ledger Grammar

The command reads only the YAML frontmatter, delimited by the first `---` line and the next
line that is exactly `---`.

| Element | Accepted forms | Anything else |
|---|---|---|
| Top-level `updated:` | exactly one line `^updated: <value>$` at column 0 | `progress-invalid` |
| `review_counts:` | header line, then exactly the 8 keys of `progress-schema.md` at 2-space indent, each `key: <bare scalar>`; the six totals are non-negative integers | `progress-invalid` |
| `review_events:` | `review_events: []`, or header plus rows | `progress-invalid` |
| Event row | `  - id: <id>` then the other 13 keys at 4-space indent, each exactly once, in any order; all 14 keys required | `progress-invalid` |
| Event scalars | bare scalars and `null`; `ordinal` is a positive integer; `id` equals `<kind>:<subject>:<ordinal>` | `progress-invalid` |
| Event `finding_inventory` | `finding_inventory: []`, or the header followed by rows at 6-space indent in either form: flow `- {fingerprint: X, severity: P2, source: structured}` (exactly these three keys, in any order, separated by `, `) or block `- fingerprint: X` with `severity:` and `source:` at 8-space indent (same three keys, any order) | `progress-invalid` |
| `finding_dispositions:` | `finding_dispositions: []`, or header plus rows: `  - fingerprint: X` then `severity`, `status`, `introduced_by`, `resolved_by`, `rationale` at 4-space indent, each exactly once | `progress-invalid` |
| `rationale` | `null` or the rest of the line as an opaque string, kept byte-for-byte | not applicable |
| Fingerprint values | `^[A-Za-z0-9][A-Za-z0-9._/-]*$` | `progress-invalid` |
| Duplicates | one event row per `id`; one disposition row per fingerprint | `progress-invalid` |
| Comment lines (`#`) and blank lines inside the three blocks | not accepted | `progress-invalid` |

Rendered rows use the block form with bare scalars, 2-space and 4-space indents, and the
key order of `progress-schema.md`. A replaced `finding_dispositions: []` becomes a header
plus rows.

## Checks

For re-review event `E` and source `S = E.re_review_of`:

1. **Event.** `E` exists, `state: complete`, kind `unit`, `final`, or `standalone`, and
   `re_review_of` is not null. Otherwise `re-review-source-mismatch` (`fix` kind or null
   source) or `event-not-complete`.
2. **Outcome.** `E`'s sealed outcome is `clean` or `actionable`. `blocked` exits with
   `re-review-blocked`.
3. **Chain.** Starting from `S`, follow `re_review_of` back to the first event with
   `re_review_of: null`. Every event in the chain is complete, has `E`'s kind and subject,
   and has ordinal one less than the event that names it. Ordinals for that kind and
   subject run 1..n with no gap. Otherwise `re-review-source-mismatch`.
4. **Sealed results.** For `E` and every chain event: `result_path` is under
   `<artifact_root>/reviews/events/` (the schema template's location) and not a symlink;
   its SHA-256 equals `result_sha256`; the publisher journal owns it with that digest.
   Otherwise `review-event-integrity`, with the contract's detail strings
   `completed review result missing` and `completed review digest mismatch` for those two
   cases. A result whose first line is not a JSON object with
   `schema: review-result/v1`, or a chain event with non-null `source_adoption_path` or
   `source_adoption_sha256`, exits with `legacy-source-unsupported`.
5. **Wrapper.** The header has exactly the `review-result/v1` field set; its `event_id`,
   `reviewed_head`, and `re_review_of` equal the ledger row; body length and SHA-256 match;
   header outcome and inventory equal the body manifest. Each inventory row has exactly the
   keys `fingerprint`, `severity`, `source`; severity is P0-P3; source is `structured`,
   `review-body`, or `outside-diff`; no fingerprint repeats; every fingerprint matches the
   Ledger Grammar charset, so the command never writes a value its own parser rejects. The
   ledger row's `outcome` and `finding_inventory` equal the sealed values. Otherwise
   `review-event-integrity`.
6. **One result per event.** No other file in the journal's `owned` list, anywhere in the
   artifact root, is a `review-result/v1` wrapper whose `event_id` is `E` or a chain event.
   Otherwise `review-event-conflict`.
7. **Counts.** The stored six totals in `review_counts` equal the totals derived from the
   parsed ledger before any write. Otherwise `counts-not-derived`, with the derived totals
   in the detail so the operator can correct them through `implementing` step 6.
8. **Fixed set.** `fixed` = fingerprints in `S`'s sealed inventory that are absent from
   `E`'s sealed inventory. `still_present` = the rest of `S`'s inventory.
9. **Rows.** For each fingerprint in `fixed`, render the row: `severity` from `S`'s sealed
   inventory; `status: fixed`; `introduced_by` = the earliest chain event whose sealed
   inventory lists the fingerprint; `resolved_by: E`; `rationale: null`. An existing row is
   allowed when it is `deferred` (replaced), byte-equal to the rendered row (replay), or
   `fixed` with `resolved_by` an earlier chain event when a later chain event's sealed
   inventory reports the fingerprint again (a regression; replaced). A `fixed` row resolved
   by any other event exits with `finding-fixed-terminal`; any other existing row exits with
   `disposition-conflict`.

The inventories in checks 8 and 9 come from the sealed results, never from the ledger copy.

## Interface

```text
<cli> verify-re-review --repo <path> --progress-path <repo-relative> --event <kind:subject:ordinal>
```

- Success: exit 0 and one JSON line
  `{"event": E, "fixed": [...], "progress_path": ..., "source_event": S, "state": "verified" | "unchanged" | "none-fixed", "still_present": [...]}`
  with sorted lists.
- Blocked: exit 1 and one stderr line `<diagnostic>: <detail>`. The diagnostic set is
  closed: `progress-invalid`, `progress-changed`, `event-unknown`, `event-not-complete`,
  `re-review-source-mismatch`, `re-review-blocked`, `review-event-integrity`,
  `review-event-conflict`, `legacy-source-unsupported`, `counts-not-derived`,
  `disposition-conflict`, `finding-fixed-terminal`. Errors raised by `phase_artifact_core`
  map to `progress-invalid`. The names follow `review-event-integrity.py` on
  `orca/reproducible-evidence` where one exists.

## Data Model

No new ledger fields and no new artifact families. Written rows follow `progress-schema.md`:

```yaml
finding_dispositions:
  - fingerprint: <id>
    severity: <severity in S's sealed inventory>
    status: fixed
    introduced_by: <earliest chain event that lists the fingerprint>
    resolved_by: <E>
    rationale: null
```

`review_counts` keeps `completeness` and `counting_started_at` and re-derives the six
totals: complete events by kind, and current disposition rows by status. The Log line is
`- <timestamp> review: verify-re-review <E> (re_review_of <S>) fixed <n> [<fingerprints>] still_present <m>`.
The timestamp comes from the system clock at the moment of the write.

## Testing

New cases in the `reviews` group. Each builds a real `progress.md` in the release-loop
ledger shape, publishes real wrappers through the packaged publisher, and runs each CLI as
a subprocess. Every blocking case asserts its diagnostic and a byte-identical ledger.

| Case | Proves |
|---|---|
| `vrr_unit_fixed` | S1 on both CLIs: rows, counts, Log line, every other byte unchanged |
| `vrr_partial_fix` | S2: fixed rows for absent findings, none for the present one, `still_present` |
| `vrr_chain_introduced_by` | a finding first reported in ordinal 1 and verified at ordinal 3 gets `introduced_by` ordinal 1 |
| `vrr_replay_unchanged` | S4: second run byte-identical, `state: unchanged` |
| `vrr_resume_leftover_tmp` | a leftover `.tmp` file from a crash is removed and the write completes |
| `vrr_deferred_becomes_fixed` | a `deferred` row is replaced by the rendered row |
| `vrr_hand_row_rationale` | S5: a `fixed` row with a non-null rationale naming `E` blocks |
| `vrr_terminal_fixed_other_event` | a `fixed` row resolved by another event blocks |
| `vrr_regressed_finding` | a finding fixed at ordinal 2, reported again at ordinal 3, and absent at ordinal 4 gets a replaced row resolved by ordinal 4 |
| `vrr_result_outside_events` | a clean wrapper for `E` published under `evidence/` with `result_path` pointed at it blocks |
| `vrr_wrapper_link_mismatch` | a ledger `re_review_of` that differs from the wrapper header blocks |
| `vrr_fingerprint_charset` | a sealed fingerprint containing `: ` blocks before any write |
| `vrr_none_fixed` | a re-review that clears nothing prints `none-fixed` and writes nothing |
| `vrr_fix_event_rejected` | a `fix` event as verifier blocks |
| `vrr_null_source_rejected` | `re_review_of: null` blocks |
| `vrr_blocked_rereview` | a `blocked` re-review with an empty inventory blocks |
| `vrr_kind_subject_mismatch` | a source of another subject blocks |
| `vrr_ordinal_gap` | a gapped ordinal blocks |
| `vrr_ledger_inventory_forged` | a ledger inventory differing from the sealed one blocks |
| `vrr_result_digest_changed` | a changed result file blocks |
| `vrr_result_not_owned` | a result missing from the journal blocks |
| `vrr_duplicate_result_for_event` | a second owned wrapper for `E` blocks |
| `vrr_duplicate_fingerprint` | a sealed inventory with a repeated fingerprint blocks |
| `vrr_counts_not_derived` | hand-edited totals block |
| `vrr_legacy_source` | a pre-wrapper source result blocks with `legacy-source-unsupported` |
| `vrr_unsupported_ledger_shape` | a comment line inside `finding_dispositions` blocks |
| `vrr_real_ledger_shapes` | flow and block inventory rows and an opaque rationale round-trip byte-for-byte |
| `vrr_twin_identical` | `cmp` of the two `review_event_core.py` copies |

## Risks

- **Fabricated review bodies.** See Trust boundary. The command cannot detect a clean body
  the orchestrator wrote; the solution doc keeps that rule, and provenance is an Open
  Decision.
- **Grammar drift.** A ledger in another YAML style blocks instead of being misread;
  `vrr_unsupported_ledger_shape` and `vrr_real_ledger_shapes` cover both sides.
- **Partial-fix semantics change the contract wording.** "Finding absence" becomes
  "per-finding absence". The reference model's `finding_still_present` case still holds,
  because its single finding is present and no row is written.
- **Commit-gate time.** The `reviews` group adds about 11 s plus the new cases.
- **Twin drift.** `vrr_twin_identical` blocks it.

## Success Criteria

1. Both CLIs expose `verify-re-review`, and the two module copies are identical.
   - **Measured by**: `cmp skills/release-loop/scripts/review_event_core.py skills/implementing/scripts/review_event_core.py` exits 0, and each CLI's `verify-re-review --help` exits 0.
2. All 57 review cases pass: the 29 existing cases and the 28 new cases in the Testing table.
   - **Measured by**: `bash scripts/test-run-artifact-integrity.sh reviews` exits 0 with exactly 57 `ok:` lines and no `FAIL`.
3. Each integrity check is load-bearing.
   - **Measured by**: apply each negative control to both copies, run `bash scripts/test-run-artifact-integrity.sh <case>` for the named case, observe `FAIL`, restore, and confirm `git diff --quiet skills/`.
   - Negative controls: (a) skip the ordinal-gap check → `vrr_ordinal_gap`; (b) take `fixed` as all of `S`'s inventory → `vrr_partial_fix`; (c) remove the ledger-to-sealed inventory equality → `vrr_ledger_inventory_forged`; (d) skip the journal-ownership check → `vrr_result_not_owned`; (e) accept a `fix` event → `vrr_fix_event_rejected`; (f) accept a `blocked` outcome → `vrr_blocked_rereview`; (g) accept an existing row naming `E` without byte equality → `vrr_hand_row_rationale`; (h) skip the counts check → `vrr_counts_not_derived`; (i) skip the one-result-per-event scan → `vrr_duplicate_result_for_event`; (j) set `introduced_by` to `S` → `vrr_chain_introduced_by`; (k) drop the wrapper-to-row identity equality (`event_id`, `reviewed_head`, `re_review_of`) → `vrr_wrapper_link_mismatch`; (l) accept any `result_path` inside the artifact root → `vrr_result_outside_events`; (m) treat every existing `fixed` row by another event as terminal → `vrr_regressed_finding`; (n) skip the sealed-fingerprint charset check → `vrr_fingerprint_charset`.
4. The commit gate runs the new cases.
   - **Measured by**: `bash scripts/validate.sh` prints `ALL CHECKS PASSED`, and its output contains `vrr_unit_fixed`.
5. The conformance pins match the edited contract.
   - **Measured by**: `bash scripts/test-release-loop-conformance.sh static` exits 0.
6. The new module passes the Python-compatibility check.
   - **Measured by**: `bash scripts/test-python-compatibility.sh all` and `bash scripts/test-python-compatibility.sh fixtures` each exit 0, and `rg -n review_event_core scripts/test-python-compatibility.sh` prints the registry rows and copies.
7. No skill or doc text still says the operation is unavailable, and the authoring rule stays.
   - **Measured by**: `rg -n 'not currently available|not yet available' docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` prints nothing; `rg -n 'verify-re-review' skills/implementing/SKILL.md skills/reviewing/SKILL.md skills/release-loop/references/progress-schema.md` prints a line for each file; `rg -n 'Never hand-edit a review-event row' docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` still prints a line.

Negative controls: (a)-(n) in criterion 3 must each fail their named case.

## Open Decisions

- **Reviewer provenance** (owner: user, after this lands). Binding a sealed result to an
  observed reviewer dispatch, as the orca branch does with authority and dispatch records
  (`review-event-integrity.py` lines 1851 and 2019-2040), is not part of this change.
- **Packaged completion and deferral commands** (owner: user, after this lands). Rule 1 of
  the solution doc forbids hand-editing event rows, but `implementing` step 6 still has the
  orchestrator write completion fields.
- **Legacy-adoption binder** (owner: user). Recorded as a new ROADMAP row.
- **Recovery of `owned-finals-ls-files-batch`** (owner: user). Its `fixed` rows carry
  hand-written rationales, so the command will block on them with `disposition-conflict`;
  it will not repair them.
