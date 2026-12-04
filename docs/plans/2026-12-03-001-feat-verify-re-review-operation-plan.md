---
schema: plan/v1
title: Packaged verifying re-review operation
type: feat
status: done
completed_by: c56d78b259e2b96f0a006ef1d3288b1672dd27b0
date: 2026-12-03
execution: code
origin: docs/specs/2026-12-03-verify-re-review-operation-design.md
---

# Packaged Verifying Re-Review Operation Plan

## Goal

Ship one packaged `verify-re-review` subcommand on both run-artifact CLIs. It validates a re-review chain against sealed, publisher-owned results and writes `fixed` dispositions, derived counts, `updated`, and one Log line in one file replace. Then point the review contract and the synthetic-review solution doc at it, and run its cases in the commit gate.

The plan implements the approved spec as amended by `docs/deviations/2026-12-03-verify-re-review-after-external-cli-001.md` (status `proposed`; the user decides it at this Plan gate). Where the two differ, the addendum wins.

## Architecture notes

- **One module, two byte-identical copies.** `review_event_core.py` lives in `skills/release-loop/scripts/` and `skills/implementing/scripts/`, the twin pattern of `phase_artifact_core.py`. Edit the release copy, then `cp` it over the implementing copy and `cmp` both. Each copy imports `phase_artifact_core` from its own directory, as both CLIs already do (`run-artifact-integrity.py:21-31`, `phase-artifact-integrity.py:13-19`).
- **Reused helpers, unchanged.** From `phase_artifact_core`: `validate_progress(repo, relative) -> tuple[Path, dict[str, str]]`, `guard(repo, relative, allowed_root, allow_root=False) -> Path`, `read_journal(repo, root) -> tuple[Path, Path, dict[str, object]]`, `ArtifactBlocked`. No signature changes.
- **Own error type.** `class ReviewBlocked(ArtifactBlocked)` with attributes `diagnostic` and `detail`; `str()` is `"<diagnostic>: <detail>"`. Subclassing `ArtifactBlocked` keeps the release CLI from prefixing `filesystem error: ` (`run-artifact-integrity.py:5269-5272` prefixes only exceptions that are not `Blocked` or `ArtifactBlocked`). Mapping of other errors, by where they arise: a plain `ArtifactBlocked` from `validate_progress` or from `guard` on the `.tmp` path becomes `ReviewBlocked("progress-invalid", str(exc))`; a plain `ArtifactBlocked` from `guard` on a `result_path` or from `read_journal` becomes `ReviewBlocked("review-event-integrity", str(exc))`, as spec check 4 requires; `OSError` and `UnicodeError` follow addendum item 8 (ledger → `progress-invalid`, sealed result → `review-event-integrity`). Each mapping wraps only its own call, and a `ReviewBlocked` is never re-wrapped, so both CLIs print the same line.
- **Closed diagnostic set.** `progress-invalid`, `progress-changed`, `event-unknown`, `event-not-complete`, `re-review-source-mismatch`, `re-review-blocked`, `review-event-integrity`, `review-event-conflict`, `legacy-source-unsupported`, `external-cli-unsupported`, `counts-not-derived`, `disposition-conflict`, `finding-fixed-terminal`. Every one has at least one case.
- **Line-preserving ledger model.** The parser records each disposition row's exact source lines and the byte spans of the six `review_counts` totals, the top-level `updated:` line, and the end of the `finding_dispositions` block. The writer replaces only those spans and appends one Log line. Untouched rows, including inline-JSON object rows, are never re-rendered.
- **Fingerprint identity.** A charset token `^[A-Za-z0-9][A-Za-z0-9._/-]*$` is its own key. An inline JSON object with exactly `path`, `line`, `rule_id` is accepted in block-form inventory rows and disposition rows, and keyed as `external-review-state.py` `fingerprint_key` does (`skills/shipping/scripts/external-review-state.py:384-393`, `JOINER = "\u241f"` at line 63): the three values joined by `JOINER`, with `<none>` for null. A flow-form inventory row accepts only a charset token. The command writes only charset tokens.
- **Two sealed wrapper formats.** Detected by the header key set (addendum item 2):
  - Format A, written by `ReviewFixture._wrapper` (`scripts/test-run-artifact-integrity.sh:1626-1638`): header `body_length, body_sha256, event_id, finding_inventory, outcome, re_review_of, reviewed_head, schema`; manifest `schema, outcome, finding_inventory`; rows `fingerprint, severity, source` with `source` in `structured | review-body | outside-diff`; checks as `ReviewFixture._parse_wrapper` (`:1640-1672`).
  - Format B, written by the PR #49 orchestrator: header `body_bytes, body_sha256, event_id, finding_inventory, kind, ordinal, outcome, re_review_of, reviewed_head, schema, subject`; manifest `schema, outcome, findings` with `schema == "review-body/v1"`; header `outcome` == manifest `outcome`; `ordinal` an `int` and not a `bool`; header rows exactly `fingerprint, severity, source`, severity in P0-P3, no repeated fingerprint, `source == event_id`; manifest rows hold at least `fingerprint, severity`; header and manifest inventories equal as multisets of (fingerprint, severity).
  - Any other key set blocks with `review-event-integrity`.
- **Check 6 scope.** The one-result-per-event scan reads only the first-line header `event_id` of each journal-owned file. It never applies check 5 to files outside `E` and its chain (real Format B runs have fix events whose header `reviewed_head` differs from the ledger row).
- **Replay is byte equality.** No receipt. A row counts as already written only when it equals the rendered row byte-for-byte.
- **Write path.** Temporary file `<artifact_root>/.tmp/verify-re-review.progress.tmp`, resolved with `guard`. Write, `os.fsync`, re-read the progress bytes and compare them with the parsed bytes (`progress-changed` otherwise), `os.replace`, fsync the directory. Best-effort concurrency only. A test-only hook, `REVIEW_EVENT_TEST_FAIL=after-parse`, rewrites one byte of the progress file between parse and re-read; any other value of that variable blocks with `progress-invalid`. It follows the `RUN_ARTIFACT_INTEGRITY_TEST_FAIL` pattern in `phase_artifact_core.py:18-19, 236-240`.
- **Log line.** `- <ts> review: verify-re-review <E> (re_review_of <S>) fixed <n> [<fp>, <fp>] still_present <m>`, fingerprints sorted and joined by `, `. Timestamp from `datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")` at write time, also used for `updated:`.
- **Test harness.** New cases go into `REVIEW_CASES` (`scripts/test-run-artifact-integrity.sh:253-283`) and at the end of the `elif name in REVIEW_CASES:` block (`:8762`). Fixtures use `new_repo(tmp, name) -> Path`, `initialize(repo, "alpha") -> Path`, `publish_from_cli(repo, progress_path, relative, content, cli) -> dict`, `reviewer_output(outcome, review_body=(), outside_diff=(), severity="P1", tail=b"") -> bytes`, `run_cli(command, *args, cli=...) -> dict` (raises `Blocked("<stderr line>")` on a nonzero exit; both CLIs' `Parser.error` exits 1), and `git(repo, *args) -> str`. Every new case runs on both `CLI` and `IMPLEMENTING_CLI`.
- **Known pattern.** `docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` is the incident this closes. Its rule 1 stays; rules 4 and 7 and "Current status" name the command.

## Assumption Recheck

Retained spec commands were rerun at `e798427` between `2026-12-03T01:14:16Z` and `01:14:30Z`, and the post-merge anchors at `0907355` at `2026-12-03T02:05:44Z`.

| Approved claim | Fresh command evidence | Outcome |
|---|---|---|
| No packaged script implements verify-re-review | `rg -c 'verify-re-review\|verify_re_review' skills/*/scripts/*.py` at `01:14:16Z` → 0 files; fixture `def verify_re_review` at test line 1842 | match |
| ROADMAP row open | `rg -n 'Review re-review verification' ROADMAP.md` at `01:14:16Z` → line 72, open | match |
| Commit gate omits the reviews group | `rg -n 'test-run-artifact-integrity.sh' scripts/validate.sh` at `02:05:44Z` → only `scope` (1293) and `retro` (1296) | match (lines moved by 1 after the merge) |
| Reviews group cheap and green | `bash scripts/test-run-artifact-integrity.sh reviews` at `01:14:30Z` → rc=0, 29 `ok:`, 13.9 s | match |
| Prior art only on the unmerged orca branch | `git show orca/reproducible-evidence:skills/implementing/scripts/review-event-integrity.py \| rg -n '^import evidence\|^def verify_re_review'` at `01:14:30Z` → 2935 lines; lines 36, 37, 2425 | match |
| Real ledgers use flow and block inventory rows | `rg` over the two named ledgers at `01:14:30Z` → flow rows at 50, 79; 19 block rows | match |
| New scripts need Python-compat registration | `rg -n 'phase_artifact_core' scripts/test-python-compatibility.sh` at `02:05:44Z` → 206, 207, 546, 548, 561, 564 | match |
| Two progress-schema Rules pins | `rg … source-manifest.json \| rg -c progress-schema` at `01:14:30Z` → 2; `test-release-loop-conformance.sh static` at `02:05:44Z` → ok, `source_generation=795ce4414f…` | match |
| (new) Object fingerprints, external-cli adoption fields, and a second wrapper format exist | `git diff 445ff27 851db6b -- skills/release-loop/references/progress-schema.md` and a parse of every `reviews/events/*.md` under `.release-loop` and `.worktrees` at `02:15Z` → Format A 46 files, Format B 41 files (unit, fix, final) | contradiction — resolved by addendum 001 before this plan |
| (new) `fixtures` fails before any change | detached worktree at `851db6b`, `bash scripts/test-python-compatibility.sh fixtures`, `2026-12-03T02:24:09Z`-`02:53:47Z` → rc=1; failed case `validate_all_registered_artifacts` only; 38 inner `FAIL:` lines, all `legacy_archive_recovery_*`; ledger Log line at `02:54:17Z`; full output `/tmp/vrr-base-851db6b.out`. The two earlier runs spanned the merge and are not cited | contradiction with criterion 6 — resolved by addendum 001 item 6 |

## File structure

- Create `skills/release-loop/scripts/review_event_core.py` and its byte-identical copy `skills/implementing/scripts/review_event_core.py`.
- Modify `skills/release-loop/scripts/run-artifact-integrity.py` and `skills/implementing/scripts/phase-artifact-integrity.py`: `verify-re-review` subcommand.
- Modify `scripts/test-run-artifact-integrity.sh`: 43 new `vrr_*` cases (28 in U1a, 15 in U1b) and two fixture helpers.
- Modify `scripts/test-plan-consumer-portability.sh` and `scripts/test-python-compatibility.sh` (fixture copies in U1a; registry rows and count asserts in U3).
- Modify `skills/implementing/SKILL.md`, `skills/reviewing/SKILL.md`, `skills/reviewing/references/merge-pipeline.md`, `skills/release-loop/references/progress-schema.md`: contract text.
- Modify `tests/conformance/release-loop/source-manifest.json`, `baseline-policy.json`, `corpus.json`: repin.
- Modify `docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` and `ROADMAP.md`.
- Modify `scripts/validate.sh`: run the `reviews` group.

## Scenario coverage map

| S-ID | Unit chain | Scenario evidence |
|---|---|---|
| S1: unit re-review clears a finding | U1a → U1b | `vrr_unit_fixed`, `vrr_format_b_unit_fixed` (Covers S1) |
| S2: partial fix | U1a → U1b | `vrr_partial_fix`, `vrr_still_present_deferred_kept` (Covers S2) |
| S3: standalone implementing CLI | U1a → U1b → U3 | every case runs `IMPLEMENTING_CLI`; `test-plan-consumer-portability.sh` runs the copied CLI (Covers S3) |
| S4: replay after interruption | U1b | `vrr_replay_unchanged`, `vrr_resume_leftover_tmp`, `vrr_none_fixed` (Covers S4) |
| S5: hand-written `fixed` row | U1b | `vrr_hand_row_rationale`, `vrr_terminal_fixed_other_event` (Covers S5) |
| S6: forged or tampered inputs | U1a → U1b | the blocking cases listed in U1a and U1b (Covers S6) |

## Implementation Units

## U0: Confirm the fixtures baseline record
Execution note: skip-test-first
Files:
  Test: .release-loop/runs/verify-re-review-operation/progress.md (read only)
Interfaces:
  Consumes: the run ledger Log line written at `2026-12-03T02:54:17Z`
  Produces: the baseline of record used by U3 step 7: failed case `validate_all_registered_artifacts`, 38 inner `FAIL:` lines, all `legacy_archive_recovery_*`
Test scenarios:
  happy: exactly one line matches
  edge: zero lines match, or `/tmp/vrr-base-851db6b.out` no longer exists; then rerun the baseline once in a detached worktree at `851db6b` (`git worktree add --detach /tmp/vrr-base-main 851db6b`, `PYTHON_SUPPORT_FILE=$PWD/schemas/python-support.json bash scripts/test-python-compatibility.sh fixtures > /tmp/vrr-base-851db6b.out 2>&1`, `git worktree remove --force /tmp/vrr-base-main`); append the same Log line shape only when zero lines matched
  error: two or more lines match; set `phase_status: blocked` with `blocked_reason: fixtures-baseline-ambiguous`
  integration: n/a — evidence-only unit
Steps:
  1. Run `rg -c 'plan: fixtures baseline of record at 851db6b' .release-loop/runs/verify-re-review-operation/progress.md` in the worktree.
  2. Require output `1`. Record the inner failing case names from `/tmp/vrr-base-851db6b.out` with `rg '^FAIL: ' /tmp/vrr-base-851db6b.out | sed -E 's/^FAIL: \[[^]]*\] ([^:]+):.*/\1/' | sort -u > /tmp/vrr-base-inner-fails.txt`.
Acceptance: step 1 prints `1`; `/tmp/vrr-base-inner-fails.txt` holds 38 distinct names, all starting `legacy_archive_recovery_`.

## U1a: Ledger grammar and sealed-result checks
Execution note: test-first
Files:
  Create: skills/release-loop/scripts/review_event_core.py, skills/implementing/scripts/review_event_core.py
  Modify: skills/release-loop/scripts/run-artifact-integrity.py, skills/implementing/scripts/phase-artifact-integrity.py, scripts/test-run-artifact-integrity.sh, scripts/test-plan-consumer-portability.sh, scripts/test-python-compatibility.sh
  Test: scripts/test-run-artifact-integrity.sh, scripts/test-plan-consumer-portability.sh
Interfaces:
  Consumes: `validate_progress(repo: Path, relative: str) -> tuple[Path, dict[str, str]]`; `guard(repo: Path, relative: str, allowed_root: str, allow_root: bool = False) -> Path`; `read_journal(repo: Path, root: str) -> tuple[Path, Path, dict[str, object]]`; `ArtifactBlocked`; test helpers `new_repo`, `initialize`, `publish_from_cli`, `reviewer_output`, `run_cli`, `git` with the signatures in Architecture notes
  Produces: `class ReviewBlocked(ArtifactBlocked)`; `parse_ledger(text: str) -> Ledger` where `Ledger` holds `events: list[dict[str, object]]`, `dispositions: dict[str, Row]` keyed by fingerprint key, `counts: dict[str, int]`, and the byte spans named in Architecture notes; `fingerprint_key(value: object) -> str`; `sealed_result(repo: Path, root: str, journal: dict[str, object], event: dict[str, object]) -> tuple[str, list[dict[str, object]]]` returning the sealed outcome and inventory after checks 4-6; `verify_re_review(repo: Path, progress_relative: str, event_id: str) -> dict[str, object]` that in this unit runs checks 1, 1a, 2-7 and then raises `ReviewBlocked("not-implemented", "write path")` (a value outside the closed set, so no U1a case can pass on it); CLI subcommand `verify-re-review --repo --progress-path --event` on both CLIs; test helpers `vrr_ledger(path: Path, events: list[dict], dispositions: list[str], counts: dict[str, int]) -> None` and `vrr_publish_result(repo: Path, path: Path, event: dict, body: bytes, cli: Path, fmt: str = "A") -> str`
Test scenarios:
  happy: `vrr_real_ledger_shapes` — flow and block inventory rows, `[]` forms, and a free-text rationale parse; `parse_ledger` reproduces every input byte when no span is replaced
  happy: `vrr_object_fingerprint_key` — `fingerprint_key` of an object equals `external-review-state.py`'s for the same object, for a null `line` and a non-null one
  edge: `vrr_unsupported_ledger_shape` — a `#` line inside `finding_dispositions` blocks with `progress-invalid: ` and a detail naming the line
  error (each asserts its diagnostic and a byte-identical ledger; Covers S6): `vrr_event_unknown` (`event-unknown`), `vrr_event_started` (`event-not-complete`), `vrr_chain_event_started` (`event-not-complete`), `vrr_fix_event_rejected` (`re-review-source-mismatch`), `vrr_null_source_rejected` (`re-review-source-mismatch`), `vrr_external_cli_rejected` (`external-cli-unsupported`), `vrr_blocked_rereview` (`re-review-blocked`), `vrr_kind_subject_mismatch` (`re-review-source-mismatch`), `vrr_ordinal_gap` (`re-review-source-mismatch`), `vrr_legacy_source` (`legacy-source-unsupported`), `vrr_result_digest_changed` (exact message `review-event-integrity: completed review digest mismatch: <event_id>`), `vrr_result_not_owned` (`review-event-integrity`), `vrr_result_outside_events` (`review-event-integrity`), `vrr_ledger_inventory_forged` (`review-event-integrity`), `vrr_duplicate_fingerprint` (`review-event-integrity`; once in Format A, once in Format B), `vrr_fingerprint_charset` (`review-event-integrity`), `vrr_wrapper_link_mismatch` (`review-event-integrity`), `vrr_format_b_source_mismatch` (`review-event-integrity`), `vrr_format_b_identity_mismatch` (`review-event-integrity`), `vrr_format_b_manifest_mismatch` (`review-event-integrity`), `vrr_format_b_outcome_mismatch` (`review-event-integrity`), `vrr_unknown_wrapper_keys` (`review-event-integrity`), `vrr_duplicate_result_for_event` (`review-event-conflict`), `vrr_counts_not_derived` (`counts-not-derived`, detail names the derived totals). The two contract details `completed review result missing` and `completed review digest mismatch` are always followed by `: <event_id>`.
  integration: `vrr_twin_identical` — `cmp` of the two module copies exits 0; `bash scripts/test-plan-consumer-portability.sh` exits 0 with the module copied
Steps:
  1. In `scripts/test-run-artifact-integrity.sh`, add `vrr_ledger`: it reads `path`, and inserts before the second `---` line a `review_counts:` block (`  completeness: exact`, `  counting_started_at: 2026-08-23T00:00:00Z`, then `  unit_passes`, `fix_rounds`, `final_passes`, `standalone_passes`, `findings_fixed`, `findings_deferred` from `counts`), a `review_events:` block with each event's 14 keys in block form at 2- and 4-space indent (inventory rows in block form at 6- and 8-space indent, or `finding_inventory: []`), and a `finding_dispositions:` block made of the given raw row texts or `finding_dispositions: []`.
  2. Add `vrr_publish_result`. For `fmt="A"` build the wrapper exactly as `ReviewFixture._wrapper` does. For `fmt="B"` build header keys `body_bytes, body_sha256, event_id, finding_inventory, kind, ordinal, outcome, re_review_of, reviewed_head, schema, subject` (header rows carry `source` = the event ID; `ordinal` an int) and the manifest line `{"schema":"review-body/v1","outcome":<same outcome>,"findings":[{"fingerprint":...,"severity":...,"title":"t","file":"f","line":1}]}`. Publish with `publish_from_cli` to `reviews/events/<kind>-<subject>-<ordinal>.md` and return the publisher's `sha256`.
  3. Add the 28 case names under Test scenarios (`vrr_duplicate_fingerprint` is one name that loops over both formats) to `REVIEW_CASES`, and one branch each at the end of the `elif name in REVIEW_CASES:` block. Each branch loops `for endpoint, cli in (("release", CLI), ("implementing", IMPLEMENTING_CLI)):` with `repo = new_repo(tmp, f"{endpoint}-{name}")` and `path = initialize(repo, "alpha")`. Blocking cases record `before = path.read_bytes()`, call `run_cli("verify-re-review", "--repo", str(repo), "--progress-path", path.relative_to(repo).as_posix(), "--event", <id>, cli=cli)` inside `try`/`except Blocked as exc`, assert `str(exc).startswith(<diagnostic> + ":")`, and assert `path.read_bytes() == before`. `vrr_event_started` publishes a Format A wrapper for `E` but leaves `E`'s ledger row `state: started`. `vrr_object_fingerprint_key` loads `skills/shipping/scripts/external-review-state.py` with `importlib.util.spec_from_file_location` and compares its `fingerprint_key` with `review_event_core`'s (load that module the same way from `skills/release-loop/scripts/`).
  4. Run `bash scripts/test-run-artifact-integrity.sh vrr_fix_event_rejected`; it must fail with a `Blocked` whose message names the unknown subcommand (both CLIs' `Parser.error` exits 1).
  5. Write `skills/release-loop/scripts/review_event_core.py`: `ReviewBlocked`; `JOINER = "\u241f"` and `fingerprint_key` copied verbatim from `external-review-state.py:63` and `:384-393`; `parse_ledger` per the spec's Ledger Grammar table plus addendum item 1; checks 1, 1a, 2-7 exactly as the spec and addendum word them, including both wrapper formats and the error mapping of addendum item 8; `verify_re_review` as stated under Produces.
  6. Wire the CLIs. In `run-artifact-integrity.py`: add the `verify-re-review` subparser with required `--repo`, `--progress-path`, `--event`; `from review_event_core import verify_re_review`; and a dispatch branch returning `verify_re_review(repo, arguments.progress_path, arguments.event)`. Because `ReviewBlocked` subclasses `ArtifactBlocked`, `main`'s existing `except` and `isinstance` tuples need no change. In `phase-artifact-integrity.py`: the same subparser via `commands.add_parser`, an `elif args.command == "verify-re-review":` branch, and the import; its `except` tuple already lists `ArtifactBlocked`.
  7. Fixture copies, so the top-level import works where the CLIs are copied: in `scripts/test-plan-consumer-portability.sh` after line 49 add `cp "$ROOT/skills/implementing/scripts/review_event_core.py" "$d/skills/implementing/scripts/review_event_core.py"`; in `scripts/test-python-compatibility.sh` after each of lines 546, 548, 561, 564 add `cp "$ROOT/skills/<owner>/scripts/review_event_core.py" "$destination/skills/<owner>/scripts/review_event_core.py"`, where `<owner>` is `release-loop` after 546 and 561 and `implementing` after 548 and 564.
  8. `cp skills/release-loop/scripts/review_event_core.py skills/implementing/scripts/review_event_core.py`; `cmp` both.
  9. Run the 28 cases by name, then `bash scripts/test-run-artifact-integrity.sh reviews` (57 `ok:`, no `FAIL`), then `bash scripts/test-plan-consumer-portability.sh` (exit 0).
  10. Commit: "feat(review): parse ledgers and verify sealed re-review chains"
  11. Negative controls, after the commit so the spec's Measured-by command runs as written. For each control, apply the one-line mutation to both copies, run its named case and require `FAIL`, then `git checkout -- skills/release-loop/scripts/review_event_core.py skills/implementing/scripts/review_event_core.py`. Controls: (a) skip the ordinal-gap check → `vrr_ordinal_gap`; (c) remove the ledger-to-sealed inventory equality → `vrr_ledger_inventory_forged`; (d) skip the journal-ownership check → `vrr_result_not_owned`; (e) accept a `fix` event → `vrr_fix_event_rejected`; (f) accept a `blocked` outcome → `vrr_blocked_rereview`; (h) skip the counts check → `vrr_counts_not_derived`; (i) skip the one-result-per-event scan → `vrr_duplicate_result_for_event`; (k) drop the wrapper-to-row identity equality → `vrr_wrapper_link_mismatch`; (l) accept any `result_path` in the artifact root → `vrr_result_outside_events`; (n) skip the sealed-fingerprint charset check → `vrr_fingerprint_charset`; (o) skip the external-cli check → `vrr_external_cli_rejected`; (r) skip Format B `source == event_id` → `vrr_format_b_source_mismatch`; (s) skip Format B header-to-manifest inventory equality → `vrr_format_b_manifest_mismatch`; (t) accept any header key set → `vrr_unknown_wrapper_keys`; (u) skip Format B outcome equality → `vrr_format_b_outcome_mismatch`; (v) skip the event state check → `vrr_event_started`. After the last restore, run `git diff --quiet skills/` (exit 0 required) and `bash scripts/test-run-artifact-integrity.sh reviews` (57 `ok:`). Record each control's case and result in the run ledger Log.
Acceptance: `cmp` exits 0; `reviews` exits 0 with 57 `ok:` at the commit and after the controls; the 16 controls each failed their named case; `git diff --quiet skills/` exits 0 after the last restore; `vrr_fix_event_rejected` failed before step 5; `test-plan-consumer-portability.sh` exits 0.

## U1b: Disposition rows, atomic write, and replay
Execution note: test-first
Files:
  Modify: skills/release-loop/scripts/review_event_core.py, skills/implementing/scripts/review_event_core.py, scripts/test-run-artifact-integrity.sh
  Test: scripts/test-run-artifact-integrity.sh
Interfaces:
  Consumes: `ReviewBlocked`, `parse_ledger(text: str) -> Ledger`, `fingerprint_key(value: object) -> str`, `sealed_result(repo, root, journal, event) -> tuple[str, list[dict[str, object]]]`, `verify_re_review(repo, progress_relative, event_id) -> dict[str, object]`, `vrr_ledger`, `vrr_publish_result(..., fmt="A" | "B")`
  Produces: `verify_re_review` complete: checks 8 and 9, data-flow steps 2, 5, 6, 7, the `REVIEW_EVENT_TEST_FAIL=after-parse` hook, and the return value `{"event", "fixed", "progress_path", "source_event", "state", "still_present"}` with `state` in `verified | unchanged | none-fixed` and sorted lists
Test scenarios:
  happy: `vrr_unit_fixed` — unit:U1:1 actionable with `fp-a`, unit:U1:2 clean with `re_review_of: unit:U1:1`; `state: verified`, `fixed: ["fp-a"]`; the ledger gains exactly the rendered row, re-derived totals (`findings_fixed: 1`), the new `updated:`, and one Log line; every other byte is unchanged (Covers S1, Covers S3)
  happy: `vrr_format_b_unit_fixed` — the same chain sealed in Format B (Covers S1)
  happy: `vrr_format_b_mixed_chain` — source in Format A, re-review in Format B
  happy: `vrr_partial_fix` — source `fp-a, fp-b, fp-c`, re-review reports `fp-c`; rows for `fp-a`, `fp-b`; `still_present: ["fp-c"]` (Covers S2)
  happy: `vrr_chain_introduced_by` — `fp-a` in ordinals 1 and 2, absent in 3; verifying ordinal 3 writes `introduced_by: unit:U1:1`
  happy: `vrr_deferred_becomes_fixed` — a `deferred` row is replaced by the rendered row
  happy: `vrr_regressed_finding` — fixed by ordinal 2, reported by 3, absent in 4; verifying 4 replaces the row with `resolved_by: unit:U1:4`
  edge: `vrr_replay_unchanged` — a second run prints `state: unchanged`, ledger byte-identical (Covers S4)
  edge: `vrr_resume_leftover_tmp` — a regular file at `.tmp/verify-re-review.progress.tmp` is removed and the write completes (Covers S4)
  edge: `vrr_none_fixed` — `state: none-fixed`, ledger byte-identical (Covers S4)
  edge: `vrr_still_present_deferred_kept` — a `deferred` row for a still-present fingerprint stays byte-identical (Covers S2)
  edge: `vrr_object_fingerprint_rows_kept` — unrelated block-form rows with inline-JSON object fingerprints stay byte-identical while a unit chain verifies
  error (Covers S5, S6): `vrr_hand_row_rationale` (`disposition-conflict`), `vrr_terminal_fixed_other_event` (`finding-fixed-terminal`), `vrr_progress_changed` (`progress-changed`; run with `REVIEW_EVENT_TEST_FAIL=after-parse` passed through `run_cli`'s `environment_overrides`; asserts the progress file holds the injected bytes and no `fixed` row)
  integration: every case runs on both CLIs
Steps:
  1. Add the 15 case names above to `REVIEW_CASES` with branches in the same pattern as U1a step 3. Success cases parse the JSON line from `run_cli`, then compare the new ledger bytes with the expected bytes: the input with the rendered row block, the six totals, and the `updated:` value replaced, plus one appended line matching `^- \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ review: verify-re-review <E> \(re_review_of <S>\) fixed <n> \[<fp>(, <fp>)*\] still_present <m>$`.
  2. Run `bash scripts/test-run-artifact-integrity.sh vrr_unit_fixed`; it must fail with `not-implemented: write path`.
  3. In the release copy, implement checks 8 and 9 (rows rendered as `  - fingerprint: X` then `    severity`, `status: fixed`, `introduced_by`, `resolved_by`, `rationale: null`, bare scalars), data-flow step 2 (guarded leftover removal), step 5 (`none-fixed`, `unchanged`), step 6 (replace allowed rows, append new rows, rewrite totals and `updated:`, append the Log line; rows for `still_present` untouched), step 7 (the write path and test hook in Architecture notes), and remove the `not-implemented` raise.
  4. Copy over the twin and `cmp`.
  5. Run the 15 cases, then `bash scripts/test-run-artifact-integrity.sh reviews`: 72 `ok:`, no `FAIL`.
  6. Commit: "feat(review): write verified fixed dispositions atomically"
  7. Negative controls, after the commit, each applied to both copies and both restored with `git checkout -- skills/release-loop/scripts/review_event_core.py skills/implementing/scripts/review_event_core.py` after its case: (b) take `fixed` as all of `S`'s inventory → `vrr_partial_fix`; (g) accept an existing row naming `E` without byte equality → `vrr_hand_row_rationale`; (j) set `introduced_by` to `S` → `vrr_chain_introduced_by`; (m) treat every `fixed` row by another event as terminal → `vrr_regressed_finding`; (p) accept only charset fingerprints in the grammar → `vrr_object_fingerprint_rows_kept`; (q) replace every existing row for a source fingerprint → `vrr_still_present_deferred_kept`; (w) skip the pre-replace re-read → `vrr_progress_changed`. Each must print `FAIL`. After the last restore, run `git diff --quiet skills/` (exit 0) and `reviews` (72 `ok:`). Record each control's case and result in the run ledger Log.
Acceptance: `cmp` exits 0; `reviews` exits 0 with 72 `ok:` at the commit and after the controls; the 7 controls each failed their case; `git diff --quiet skills/` exits 0 after the last restore; each CLI's `verify-re-review --help` exits 0.

## U2: Contract text, solution doc, ROADMAP, and conformance repin
Execution note: skip-test-first
Files:
  Modify: skills/implementing/SKILL.md, skills/reviewing/SKILL.md, skills/reviewing/references/merge-pipeline.md, skills/release-loop/references/progress-schema.md, docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md, ROADMAP.md, tests/conformance/release-loop/source-manifest.json, tests/conformance/release-loop/baseline-policy.json, tests/conformance/release-loop/corpus.json
  Test: scripts/test-run-artifact-integrity.sh, scripts/test-release-loop-conformance.sh
Interfaces:
  Consumes: the `verify-re-review` subcommand, its diagnostic set, and the two wrapper formats
  Produces: contract text naming the command; repinned conformance digests
Test scenarios:
  happy: `require_review_contract()` still finds "Only the verifying re-review operation writes `fixed`" (`reviews` group exits 0)
  edge: `bash scripts/test-release-loop-conformance.sh static` exits 0 after the repin
  error: before the repin, `static` fails on a `## Rules` pin of `progress-schema.md`
  integration: n/a — text-only unit; S1-S6 are walked by U1a and U1b
Steps:
  1. `skills/implementing/SKILL.md` step 8: keep "Only the verifying re-review operation writes `fixed`." verbatim; add the two exact invocations (`python3 "$release_loop_skill_root/scripts/run-artifact-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id>`, and `python3 "$implementing_skill_root/scripts/phase-artifact-integrity.py" verify-re-review --repo . --progress-path <progress_path> --event <id>`); state per-finding semantics; replace "Recovery and adopted sources use this same operation." with "Legacy-adopted and `external-cli` sources are not yet verifiable; the command refuses them by name."
  2. `skills/reviewing/SKILL.md` disposition paragraph, and `skills/reviewing/references/merge-pipeline.md` at the generic-disposition paragraph (line 43) and the pre-wrapper paragraph (line 45, "If the source predates wrappers…"): name the command, per-finding absence, and the unsupported-source sentence; at line 45 add that the packaged command refuses such sources with `legacy-source-unsupported` until a binder exists. Leave the PR #49 `external-review-adoption/v1` paragraphs unchanged.
  3. `skills/release-loop/references/progress-schema.md` Rules: in the bullet "Only the verifying re-review operation writes `fixed`…", name the command, per-finding absence, and the unsupported-source sentence; in the bullet "Re-review resolves an adopted source only after…", add that the packaged command refuses such sources with `legacy-source-unsupported` until a binder exists; after the "Frame each `review-result/v1` wrapper…" bullet, add one bullet naming the two accepted header and manifest key sets of the addendum's table.
  4. Solution doc: in rule 4, rule 7, and "Current status", replace "not currently available" / "not yet available" with the command and its trust boundary; keep rule 1 and the "never author a review body" guidance verbatim; add that `external-cli` and legacy-adopted chains still have no packaged path to `fixed`, so the stop rule still applies to them.
  5. ROADMAP: change the row "Review re-review verification must be executable…" to **Partially done** naming this branch and stating the remainder (legacy-adopted and `external-cli` sources); add P2 row "Adopted external-cli P0-P2 findings have no packaged path to `fixed`, so shipping Step 7 item 7 can only clear them by a new external review or a user decision" (trigger: first such finding at a merge gate); add P3 row "Legacy-adoption binder for verify-re-review" (trigger: next legacy-source recovery).
  6. Repin. `static` stops at the first drift, so recompute both `progress-schema.md` `## Rules` pins (`pending-gate-schema` and `recovery-root-family-distinction`) unconditionally with the conformance script's own `heading-section` hashing, write them to `source-manifest.json`, recompute `source_generation` (sha256 of the sorted `id:digest` lines joined with `\n` plus a final `\n`, as `scripts/test-release-loop-conformance.sh:7346` does) and write it to `baseline-policy.json` and `corpus.json`. Run `static`; then `fixture` and `gate` once each. All exit 0.
  7. Run `bash scripts/test-run-artifact-integrity.sh reviews`: 72 `ok:`.
  8. Commit: "docs(review): point the re-review contract at verify-re-review"
Acceptance: `rg -n 'not currently available|not yet available' docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` prints nothing; `rg -n 'verify-re-review' skills/implementing/SKILL.md skills/reviewing/SKILL.md skills/release-loop/references/progress-schema.md` prints a line per file; `rg -n 'Never hand-edit a review-event row' docs/solutions/workflow-issues/synthetic-review-result-manual-ledger-overwrite.md` prints a line; `rg -n 'legacy-source-unsupported' skills/reviewing/references/merge-pipeline.md skills/release-loop/references/progress-schema.md` prints a line per file; conformance `static`, `fixture`, `gate` exit 0.

## U3: Gate wiring and the measured criteria
Execution note: skip-test-first
Files:
  Modify: scripts/validate.sh, scripts/test-python-compatibility.sh
  Test: scripts/validate.sh, scripts/test-python-compatibility.sh, scripts/test-plan-consumer-portability.sh, scripts/test-release-loop-conformance.sh, scripts/test-run-artifact-integrity.sh
Interfaces:
  Consumes: the two module paths; the U0 baseline record and `/tmp/vrr-base-inner-fails.txt`
  Produces: commit-gate coverage of the `reviews` group; registry rows `committed|release-review-event-core|skills/release-loop/scripts/review_event_core.py` and `committed|implementing-review-event-core|skills/implementing/scripts/review_event_core.py`; a recorded run of every success-criterion command
Test scenarios:
  happy: `bash scripts/validate.sh` prints `ALL CHECKS PASSED` and contains a `vrr_unit_fixed` line
  edge: `bash scripts/test-python-compatibility.sh all` lists both new registry labels with `ok:`
  error: `bash scripts/test-python-compatibility.sh fixtures` fails no `Case` name and prints no inner `FAIL:` line beyond the U0 baseline
  integration: `bash scripts/test-plan-consumer-portability.sh` passes with the module copied into its fixture plugin root (Covers S3)
Steps:
  1. `scripts/validate.sh`: after the `retro` block (lines 1296-1298), add `if ! bash "$ROOT/scripts/test-run-artifact-integrity.sh" reviews; then` / `  FAIL=1` / `fi`, the same three-line form.
  2. `scripts/test-python-compatibility.sh`: add the two registry rows from Produces after line 207. The registry then has 11 committed entries, so change the two exact-count asserts from 18 to 22: line 610 (`[[ $count -eq 18 ]]`, message "expected eighteen artifact pass records") to `-eq 22` and "twenty-two", and line 710 (`grep -c 'artifact class=.*status=pass') -eq 18`) to `-eq 22`. In the line 710 block add `assert_contains "$out" 'label=release-review-event-core' 'registered committed artifact' || result=1` and the same for `label=implementing-review-event-core`.
  3. Run `bash scripts/test-python-compatibility.sh all`; exit 0 with both labels.
  4. Run `bash scripts/test-plan-consumer-portability.sh`; exit 0.
  5. Run each success criterion's Measured-by command as written in the spec and addendum, after this unit's edits: criterion 1 (`cmp` of the two copies and each CLI's `verify-re-review --help`), 2 (`bash scripts/test-run-artifact-integrity.sh reviews`, 72 `ok:`), 3 (the 23 controls with `git diff --quiet skills/` ran after the U1a and U1b commits; cite their ledger Log lines), 4 (step 8 below), 5 (`bash scripts/test-release-loop-conformance.sh static`), 6 (steps 3 and 7), 7 (the three `rg` commands in U2's Acceptance). Record each command and result in the run ledger Log.
  6. `rg -n review_event_core scripts/test-python-compatibility.sh` prints 2 registry rows and 4 copy lines.
  7. Run `bash scripts/test-python-compatibility.sh fixtures` in the background, output to `/tmp/vrr-u3-fixtures.out`. Only `validate_all_registered_artifacts` may appear as a failed `Case`. Then run `rg '^FAIL: ' /tmp/vrr-u3-fixtures.out | sed -E 's/^FAIL: \[[^]]*\] ([^:]+):.*/\1/' | sort -u > /tmp/vrr-u3-inner-fails.txt` and `comm -13 /tmp/vrr-base-inner-fails.txt /tmp/vrr-u3-inner-fails.txt`; its output must be empty.
  8. Run `bash scripts/validate.sh` in the background with timeout 3600 s; require `ALL CHECKS PASSED` and a `vrr_unit_fixed` line.
  9. Commit: "chore(validate): run the reviews group and register review_event_core"
Acceptance: steps 3-8 meet their stated results.

## Mutation/failure-state matrix

No stateful ceremony in the deliverable; no mutation/failure-state matrix required.

The command changes one local ledger file inside the run scope and crosses no outward-publication boundary. Its own failure states (pre-write refusal, leftover temporary file, concurrent change) are spec checks with U1a and U1b cases.

## Carry-forward trigger audit

Tracker examined: every open row of `ROADMAP.md` at `0907355` — 14 rows of "Future candidates" (lines 12-25) and 9 open rows of "Carry-forward from retros". Fired state is read first, including latched annotations ("**fired**", "**Fired**", "**Fired again**").

| Tracker row | Trigger class | What fired it | Disposition |
|---|---|---|---|
| Review re-review verification must be executable rather than manual ledger editing | edit-based | this plan changes the reviewing and implementing review-event operations | Fold, partial: U1a and U1b ship the command for Format A and B chains of unit, final, and standalone kinds; U2 step 5 marks the row Partially done and records the external-cli and legacy remainders as new rows |
| Every spec `Measured by` command must execute exactly as written | event-based | this cycle declared measuring commands | Fold: U3 step 5 runs every criterion command as written after the last edit and records each result; U0 and U3 step 7 measure criterion 6 against the recorded baseline |
| Future candidate "Conformance suite" | event-based; latched ("**fired** (structural validation passed 18 retro documents…)") | the latched annotation; U2 repins existing `tests/conformance/release-loop/*` digests | Defer: see Deferred entry 11 |
| Future candidate "Schema validators + fixtures" | event-based; latched ("**fired** (out-of-enum values tracked in a consuming repo, 2026-07-26)") | the latched annotation | Defer: see Deferred entry 12 |
| A final approval can coexist with an unresolved outside-diff finding | edit-based; latched ("**Partially fired again**", "**Fired** again by carry-forward bundle A") | U2 edits `skills/reviewing/references/merge-pipeline.md` | Defer: see Deferred entry 1 |
| Facilitator and reviewer output is never persisted | edit-based; latched ("**Fired** by carry-forward bundle A") | U2 edits `skills/reviewing/SKILL.md` | Defer: see Deferred entry 2 |
| A retro committed on a feature branch must be merged or pushed in the same action | event-based; latched ("**Fired again** after PR #30") | the latched annotation | Defer: see Deferred entry 3 |

Unobservable drift-based rows: none.

Attestation: the other 4 open carry-forward rows (post-Retro criterion, canonical adoption evidence, post-merge raw traces, Fold wording) name `skills/retrospective/`, `scripts/test-body-seal.sh`, the planning contract, or future events this plan does not touch, and carry no latched fired annotation. The other 12 Future candidates rows (session-history search through new-skill distinctness gate) are event-based, carry no fired annotation, and name events this cycle did not produce. None fired.

## Deferred to Follow-Up Work

1. ROADMAP row "A final approval can coexist with an unresolved outside-diff finding…": the remainder is Shipping's per-fingerprint terminal-disposition gate. PR #49 implemented it in `skills/shipping/scripts/external-review-state.py`; this plan does not edit `skills/shipping/`. The row's status update belongs to the next shipping change.
2. ROADMAP row "Facilitator and reviewer output is never persisted…": this plan does not change reviewing's dispatch steps or the interview round contract; the reviewer half is on the unmerged `orca/reproducible-evidence` branch, as the row already states.
3. ROADMAP row "A retro committed on a feature branch must be merged or pushed in the same action…": this run's Retro follows it (push or merge the retro commit and update the ledger pointer in the same action); no unit of this plan changes Retro.
4. Verifying `standalone:external-cli` chains, including object fingerprints in written rows (new ROADMAP row in U2 step 5).
5. Legacy-adoption binder (new ROADMAP row in U2 step 5).
6. Packaged `complete-event` and `defer-finding` commands (spec Open Decision).
7. Reviewer provenance for sealed results (spec Open Decision).
8. Converging the two wrapper formats into one producer contract.
9. The baseline `fixtures` failure at `851db6b`: `validate_all_registered_artifacts`, whose nested `validate.sh` fails 38 `legacy_archive_recovery_*` cases (unrelated; reported, not fixed).
10. Recovery of the blocked `owned-finals-ls-files-batch` run.
11. ROADMAP Future candidate "Conformance suite": this plan only repins two existing `## Rules` digests; building the golden-fixture lifecycle suite the row describes is not in scope.
12. ROADMAP Future candidate "Schema validators + fixtures": this plan adds no plan/v1 or review-envelope/v1 validator; the ledger grammar in `review_event_core.py` validates only the review registries it reads.

## Open unknowns

### Planning-time
None. Addendum 001 is presented at this Plan gate.

### Implementation-time
- Why the nested `validate.sh` in `validate_all_registered_artifacts` fails the `legacy_archive_recovery_*` cases while the top-level `validate.sh` passes. Out of scope; U3 step 7 only checks that nothing new fails.
- Internal helper names in `review_event_core.py` beyond the names under Produces.
- The exact place of the new branch in `run-artifact-integrity.py`'s dispatch chain.
- Gate time added by the `reviews` group in the outer and the dogfood-nested `validate.sh` runs; measured in U3 step 8.
