---
schema: deviation/v1
title: verify-re-review changes after the CodeRabbit review of PR 53
date: 2026-12-03
status: proposed
---

# verify-re-review changes after the CodeRabbit review of PR 53

## Original contract

- Spec Ledger Grammar: "The command reads only the YAML frontmatter, delimited
  by the first `---` line and the next line that is exactly `---`." The spec
  sets no line-ending rule for the body.
- Spec Check 6: a second owned wrapper for the same event blocks with
  `review-event-conflict`. The spec does not say what happens when an owned
  file cannot be read.
- Spec data-flow step 7: replace, then sync the directory. The spec gives one
  failure diagnostic for the whole step.
- Addendum 004: success criterion 2 is 82 cases (53 new); 31 negative controls.

## Discovered contradiction

CodeRabbit (PR 53, review at 2026-12-03T16:01Z) raised 12 Minor findings.
Triage: `docs/reviews/2026-12-03-pr53-coderabbit-review.md`. Three of them
change observable behavior or depart from the spec text.

## Necessity and observable behavior

1. **Carriage returns (finding 5, kept as built).** The command rejects a
   carriage return anywhere in the ledger with `progress-invalid`, not only in
   the frontmatter. The command appends a Log line to the body, so a CRLF body
   would end up with mixed line endings. The U1a review required whole-file
   rejection, and `vrr_crlf_ledger_rejected` pins it. This is a deliberate
   departure from the spec's frontmatter-only wording.
2. **Directory sync after replace (finding 3).** If the directory `fsync`
   fails after `os.replace` succeeded, the command exits 1 with
   `progress-invalid: ledger replaced; directory sync failed: <reason>`. The
   ledger already holds the new rows. A later run of the same event returns
   `state: unchanged` and syncs the directory before it returns. New case
   `vrr_dir_fsync_failure`, through the test-only hook value `fail-dir-fsync`,
   gated like `after-parse`.
3. **Examining owned entries (CodeRabbit minor finding).** An owned path under
   `reviews/events/` that the scan cannot positively recognize as a foreign
   wrapper blocks with `review-event-integrity` and a reason that names the
   relative path, because it could conceal a second wrapper for a checked
   event. The blocked reasons are: the path fails the artifact guard
   (`owned result crosses the artifact boundary`); it is a symbolic link
   (`owned result is a symbolic link`); it is not a regular file
   (`owned result is not a regular file`); or it cannot be queried or read
   (`owned result is unreadable`), including one inside an unsearchable
   subdirectory. Under `reviews/events/` the scan still skips an entry whose
   first line is not JSON, whose header is not a `review-result/v1` wrapper,
   or whose event id is not watched. Owned paths outside `reviews/events/`
   keep the former skip-everything behaviour, so one unrelated bad file
   cannot block every run. New cases `vrr_unreadable_owned_result`,
   `vrr_unreadable_events_subdir`, `vrr_events_symlink_owned`,
   `vrr_events_non_regular_owned`, `vrr_events_guarded_owned` and
   `vrr_unreadable_owned_result_outside_events` (three are skipped when run as
   root).

Test-only tightening with no behavior change: blocked runs assert exit code 1;
ledger comparisons read bytes; the symlink case asserts the write-stage detail;
the charset case seals a string with a forbidden character; `updated` and the
Log timestamp are checked against `YYYY-MM-DDTHH:MM:SSZ`; the uniqueness scan
reads only the first line of each owned file.

## Safety and consent boundaries

Finding 12 narrows what passes. Finding 3 only changes the diagnostic and adds a
sync. No new write path or outward action.

## Verification changes

Counts replace addendum 004:

- Success criterion 2: 89 cases, 29 existing plus 60 new.
  `bash scripts/test-run-artifact-integrity.sh reviews` prints 89 `ok:`.
- Negative controls: 35 (the 31 above; removing the post-replace sync handling;
  removing the unreadable-file block; restoring the old `is_file` pre-check,
  which lets `vrr_unreadable_events_subdir` verify; removing the replay-path
  directory sync, which lets `vrr_dir_fsync_failure` accept a failed sync).

Evidence (orchestrator runs): at `5d1d3ce`, `cmp` 0 and `reviews` 85 `ok:`;
at `cafaeae`, `cmp` of the twin modules 0, `reviews` 89 `ok:` 0 `FAIL`, and
portability 331 passed 0 failed.

Not changed: CodeRabbit findings 1 (the approved plan's U0 rerun command; the
baseline of record was produced in the detached worktree) and 6 (spec S5 names
one diagnostic for two cases; Check 9 and the test table already separate
them). Approved documents are not edited.

## Traceability

- CodeRabbit review of PR 53 (raw text) and its triage:
  `docs/reviews/2026-12-03-pr53-coderabbit-review.md`.
- Fix commit `5d1d3ce`.
- Decision authority: user, at the PR.
