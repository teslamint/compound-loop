# Retro: legacy-archived-incomplete-recovery

- Date: 2026-08-31
- Source: PR #30
- Spec: `docs/specs/2026-08-29-legacy-archived-incomplete-recovery-design.md`
- Plan: `docs/plans/2026-08-30-001-fix-legacy-archived-incomplete-recovery-plan.md`

## Release data

| Metric | Value |
|---|---|
| **Changed non-test lines** | 5,205 (5,060 added + 145 removed) |
| Commits | 9 working commits; 1 landed squash commit (`fe16edd`) |
| Review rounds (unit / final / standalone) | blocked — stale-commit-range (`d969e8e` candidate-ledger head; `6e1411f` branch head) |
| Fix rounds | blocked — stale-commit-range |
| Internal findings (fixed / deferred) | blocked — stale-commit-range |
| Pull request comments (fixed / deferred) | 0 / 0 |
| Count completeness | blocked — the candidate ledger declares `exact` since `2026-08-30T05:04:50Z`, but its commit range is stale |
| CI failures | 0 remote check failures; 1 local pre-merge gate failure fixed in `6e1411f` |
| Duration (first spec commit → merge) | 1.48 days |
| Units planned / completed | 4 / 4 |

The scoped ledger failed the commit-range check and was not selected as authority.
This retrospective therefore runs in standalone PR-merge mode and embeds facilitator bytes here.

## Success criteria: measured vs declared

| # | Declared criterion | Measurement (command / rubric) | Measured result | Verdict |
|---|---|---|---|---|
| 1 | The pre-change failure is reproducible, and ordinary completion stays blocked without declared-contract acceptance. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; missing-contract and terminal-evidence rejection cases passed (integration tier) | Met |
| 2 | One eligible archive completes through approval, backup, audit, restore, legacy-equivalent validation, supersession, and final archive. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; lifecycle and success cases passed the ordered recovery path (integration tier) | Met |
| 3 | Backup, restored, and re-archived bytes remain accountable. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; payload, control digest, and tree-digest assertions passed (integration tier) | Met |
| 4 | Unsafe path, plan, authority, receipt, and executor states fail before unauthorized restore mutation. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; attack cases preserved archives, backups, and external sentinels (integration tier) | Met |
| 5 | The four CLI commands have deterministic output and stable diagnostics. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; command-shape and diagnostic assertions passed (integration tier) | Met |
| 6 | An absent pre-archive contract has exactly one additional terminal acceptance route. | `bash scripts/test-release-loop-conformance.sh` | unverified: the declared command exited 2 with usage; supplemental `transition` mode exited 0 with 11 controls and 21 negative cases | Partially met — behavior has supplemental evidence, but the declared measurement cannot execute without an argument |
| 7 | Recovery never overlaps an audit or second executor. | `bash scripts/test-run-artifact-integrity.sh` | verified: exit 0; serialization and repeated-claim cases passed (integration tier) | Met |
| 8 | Existing lifecycle contracts remain green. | `bash scripts/validate.sh` and `bash scripts/test-plan-consumer-portability.sh` | verified: validation reported `ALL CHECKS PASSED`; portability reported 322 passed and 0 failed (full-suite tier) | Met |

## Carry-forward from previous retro

| Item | Status | Evidence |
|---|---|---|
| Two spec-declared test case names (`legacy_handoff_source_changed`, `legacy_handoff_complete_rerun`) were never implemented; add them to close the SC3/SC4 gap. | Not started | Edit-based: the named harness changed, but both cases remain absent; plan U4 omitted their exact proof. `ROADMAP.md` row remains open. (T1) |
| Add a mid-directory-copy fault injection (`handoff-after-copy-one-file`) to exercise partial-directory recovery directly. | In progress | Edit-based: recovery code changed and gained an archive-restore boundary. Legacy handoff still uses a top-level hook and manual deletion. `ROADMAP.md` row remains open. (T2) |
| Structured review events must be populated when `completeness: exact` — either use the event system or downgrade to `partial`. | Not started | Event-based: a review phase occurred, but the candidate ledger still declares `exact` with `review_events: []`. Its range is also stale. `ROADMAP.md` remains open. (T3) |

- Reconciliation: registered 3, accounted for 3
- Previous doc shape: conformant

## Interview Transcript

- Independence level: same-model fresh-context
- Rounds used: 4 (max 5)

### Facilitator round artifacts (verbatim)

```text
ROUND 1
T1 | phase 4 | The plan said to fold the P2 carry-forward for `legacy_handoff_source_changed` and `legacy_handoff_complete_rerun` into U4, yet both fixtures remain absent. Which concrete scope or implementation decision caused U4 to omit them, and what exact tracker update or code action should now close the item? Cite the plan row, repository search evidence, and the responsible file or commit.
T2 | phase 4 | The plan treated the `handoff-after-copy-one-file` carry-forward as folded into U2 through archive-restore copy granularity, but the registered item specifically targets partial legacy-handoff recovery and remains absent. Did U2 satisfy, partially satisfy, or miss the original item? Cite the implemented fault hook or hooks, the partial state each can produce, and the exact next action.
T3 | phase 5 | The previous retro warned that `completeness: exact` with empty `review_events` was invalid process evidence; the current ledger repeats that shape even though the plan’s trigger audit claimed no review phase would set exact completeness. What initialization or transition path caused this contradiction, and what durable change would prevent another recurrence? Cite the responsible files, lines, or commit.
T4 | phase 5 | The cross-date validation failure exposed a hardcoded archive date even though recovery identity was supposed to derive from `request.json`. Which planning or fixture assumption allowed that hardcode, why did earlier checks not expose it, and what regression design would catch the same class of temporal coupling elsewhere? Cite commit `6e1411f` and the relevant fixture and contract locations.
```

```text
ROUND 2
T1 | accepted
T2 | rejected: The proposed hook inside `copy_missing()` cannot interrupt the initial directory transfer because a missing child uses `legacy_copy_child()`; the revised fixture would still not naturally create partial state. | Specify whether to refactor `legacy_copy_child()` through the instrumented per-file copier or instrument both initial-copy and resume loops.
T3 | accepted
T4 | accepted
```

```text
ROUND 3
T2 | rejected: `handoff-after-copy-one-file` remains absent from `TEST_FAILURES`, so `test_failure()` rejects it as an invalid failure before the proposed callback runs. | Add the hook to `TEST_FAILURES`, then run `bash scripts/test-run-artifact-integrity.sh legacy_handoff_partial_directory_rerun` and assert the exact naturally interrupted manifest before rerun.
```

```text
ROUND 4
T2 | accepted
```

| ID | Round | Phase | Probe | Answer | Evidence | Verdict (verbatim) |
|---|---|---|---|---|---|---|
| T1 | 1→2 | 4 | Why did U4 omit two carried test cases, and what closes them? | The plan used “where applicable” instead of copying both test names into U4. Commit `8bdab6f` followed the narrower recovery-root scope. Keep the tracker row open and implement both exact cases. | Plan lines 172–191 and 216; `ROADMAP.md`; test registry; commit `8bdab6f` | accepted |
| T2 | 1→4 | 4 | Did U2 close the requested per-file legacy-handoff fault boundary? | It only covered an analogous archive-restore boundary. Register the new failure. Route initial and resumed directory copies through one callback-capable copier. Assert the naturally partial manifest and the completed rerun. | Plan lines 146 and 217; `run-artifact-integrity.py` copy paths; partial-directory fixture; `ROADMAP.md` | accepted |
| T3 | 1→2 | 5 | Why did `exact` plus empty review events recur, and what prevents it? | Initialization creates that shape, but the production CLI cannot allocate or complete events. Add publisher-owned event commands or initialize as `partial`. Require a current clean review gate before Ship. | `phase-artifact-integrity.py` lines 244–284; implementing contract lines 94–107; candidate scoped ledger; plan line 218 | accepted |
| T4 | 1→2 | 5 | Why did a hardcoded archive date survive earlier checks, and how should tests prevent recurrence? | Earlier runs shared the literal date. Commit `6e1411f` now reads the request timestamp and feature. Add a deterministic different-date case and reuse an authority-derived expectation helper. | Commit `6e1411f`; production destination function; success fixture; plan timestamp rules | accepted |

## Findings

### What worked well

- **What happened**: Seven criteria passed their declared measurements. The recovery suite covered success, interruption, mutation, concurrency, and path attacks.
  **Why**: The implementation used one integrated artifact suite with named changed-axis cases.
  **How to apply**: Keep state-recovery acceptance in executable, end-to-end cases with preserved-state assertions.
  **Cites**: Phase 2–3 data
- **What happened**: A local pre-merge gate found the date-bound fixture before merge. Commit `6e1411f` replaced the literal with request authority.
  **Why**: Validation ran after the calendar date changed, so accidental agreement ended.
  **How to apply**: Derive expected paths from persisted authority records. Add a deterministic different-date case for pure derivation logic.
  **Cites**: T4; Phase 2–3 data

### What to improve

- **What happened**: Criterion 6 named a command that exits with usage unless the caller supplies an undocumented mode.
  **Why**: The design named the script, but it did not validate the script's invocation contract.
  **How to apply**: Execute every `Measured by` command before design approval. Reject usage-only exits.
  **Cites**: Phase 3 data
- **What happened**: The plan declared two prior items folded, but neither exact obligation became a unit proof.
  **Why**: “Where applicable” and an analogous subsystem replaced traceable test names and failure semantics.
  **How to apply**: Permit `Fold` only when a unit names the exact observable obligation and measurement.
  **Cites**: T1; T2

### Process observations

- **What happened**: The candidate ledger became stale and still declared exact zero review events after independent reviews occurred.
  **Why**: Initialization can create the registry, but the production CLI cannot perform review-event transitions. The reviews bypassed manual ledger edits.
  **How to apply**: Add mechanical event transitions. Gate Ship on a current range and a clean event-backed review gate.
  **Cites**: T3; Phase 2 data

## Carry-forward items registered

| Item | Type | Priority | Tracked at |
|---|---|---|---|
| Permit `Fold` only when an implementation unit names the exact carried obligation and its proof. | process | P2 | `ROADMAP.md` Carry-forward from retros |
| Require every spec `Measured by` command to execute exactly as written before approval. | process | P2 | `ROADMAP.md` Carry-forward from retros |

## Lessons

- A carry-forward item is not folded until a unit names its exact observable proof; “where applicable” preserves ambiguity.
- A derived-path test must read the same persisted authority record as production; matching today's date is accidental.
- A measurement command with an undocumented required argument is not an executable acceptance contract.

## Compounding

- compound invocation: `Documentation complete — docs/solutions/workflow-issues/procedural-skill-text-stateful-archive-contract.md`
