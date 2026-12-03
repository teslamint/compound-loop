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
3. **Examining owned entries (CodeRabbit minor finding).** Whether an owned
   entry belongs to `reviews/events/` is decided by directory identity, not by
   spelling: the device/inode pair of the anchored `reviews/events` directory
   is read once per run, and the entry is in scope when that pair appears among
   the ancestors of either its spelled path or the path the filesystem
   resolves for it. Case-, normalisation- and alias-distinguished spellings of
   the same directory therefore remain in scope, and an ancestor that cannot
   be examined for a reason other than absence counts as inside, so the scan
   fails closed. An owned path under `reviews/events/` that the scan cannot
   positively recognize as a foreign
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
   `vrr_events_non_regular_owned`, `vrr_events_guarded_owned`,
   `vrr_events_casefold_key`, `vrr_events_nfd_key` and
   `vrr_unreadable_owned_result_outside_events` (five are skipped when run as
   root; each alias case also skips with an explicit `ok:` note when the
   filesystem keeps the probed spelling as a distinct directory).

Test-only tightening with no behavior change: blocked runs assert exit code 1;
ledger comparisons read bytes; the symlink case asserts the write-stage detail;
the charset case seals a string with a forbidden character; `updated` and the
Log timestamp are checked against `YYYY-MM-DDTHH:MM:SSZ`; the uniqueness scan
reads only the first line of each owned file.

## Safety and consent boundaries

Finding 12 narrows what passes. Finding 3 only changes the diagnostic and adds a
sync. No new write path or outward action.

## Verification changes

These counts reconcile the figures in addendum
`2026-12-03-verify-re-review-final-review-symlink-004.md`, which they supersede.

- Success criterion 2 stands met: `reviews` scope aggregates 93 cases;
  this change adds two of them,
  `vrr_events_symlink_alias` and `vrr_missing_events_dir`, and
  `bash scripts/test-run-artifact-integrity.sh reviews` prints 93 `ok:`
  with 0 `FAIL`.
- Negative controls: 37 (31 carried forward, the four earlier
  controls in this document reinstated below, one string-compare restore, and
  one added here).
  The four earlier controls, formerly dropped from this list, are:
  - the post-replace directory synchronization;
  - the unreadable owned entry;
  - the `is_file` precondition check;
  - the replay directory synchronization.
  Reinstate the former lexical `reviews/events` prefix comparison and both
  new alias cases fail.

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
