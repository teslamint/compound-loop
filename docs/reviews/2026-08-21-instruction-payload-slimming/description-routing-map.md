# U5 Description-Routing Map — Instruction Payload Slimming

_Reconstructed post-hoc for the reopened U5 deliverable (2026-08-26 cycle resume). U5's commit `01c3cb3` ("refactor(skills): compress description fields, preserve triggers and routing") changed the ten multi-clause `description:` fields but never created this map, which the U5 brief (`.release-loop/briefs/U5-brief.md`) requires as the deliverable's second artifact._

- **Baseline source:** `docs/reviews/2026-08-21-instruction-payload-slimming/baseline.md` section (c), "SC3 baseline side — description fields at `f2efda9` (verbatim)", captured by U1 at skills-text baseline `f2efda9` (equal to suite-floor baseline `0a64fc1` per Addendum 015's empty `git diff f2efda9..0a64fc1 --stat -- skills/`).
- **Current source:** `description:` field of each `skills/<name>/SKILL.md` at the HEAD of `feat/instruction-payload-slimming` (commit `dc26c46`), i.e. after U5 (`01c3cb3`) and the subsequent U6–U9 fixups. Descriptions were not touched by any commit after `01c3cb3`, so "current" here equals U5's post-state.
- **Row unit:** one row per baseline trigger phrase, routing clause, or negative/scoping clause, exactly as baseline.md section (c) enumerates them per skill — including skills where baseline records an *implied* entry (e.g. `implementing`) rather than a quoted phrase.
- **`reviewer-verdict`:** every row is seeded `pending`; this document does not adjudicate semantic non-inversion or same-skill fidelity — that is the reviewing phase's job (per the U5 brief's acceptance note and spec attack class (e)).

## Scope note

Baseline.md section (c) covers all **thirteen** skills, but only **ten** of them received a `description:` edit in commit `01c3cb3` (`compound`, `compound-refresh`, `debugging`, `designing`, `planning`, `release`, `release-loop`, `retrospective`, `reviewing`, `shipping`). The remaining three (`implementing`, `tdd`, `worktree-isolation`) have identical `description:` text at baseline and current — no diff touches them. Per the brief's instruction to build "one row per trigger phrase and per negative/routing clause, per skill" from baseline section (c), all thirteen skills are represented below; the three untouched skills show trivial identity survival (survival text = baseline text, unchanged).

## Routing map

| # | Skill | Category | Baseline entry (verbatim, from U1 §c) | Current survival text (verbatim substring of current description) | reviewer-verdict |
|---|---|---|---|---|---|
| 1 | `compound-refresh` | Trigger | `/compound-refresh` (Claude Code), `$compound-refresh` (Codex) | /compound-refresh or $compound-refresh | pending |
| 2 | `compound-refresh` | Trigger | direct request phrases ("refresh my learnings", "audit docs/solutions/", "clean up stale docs", "consolidate overlapping docs") | direct request ("refresh my learnings", "audit docs/solutions/", "clean up stale docs", "consolidate overlapping docs") | pending |
| 3 | `compound-refresh` | Trigger | "when compound flags an older doc as a refresh candidate" | when compound flags an older doc as a refresh candidate | pending |
| 4 | `compound-refresh` | Negative/routing | "Do not trigger for general refactor or code-review work unless the user explicitly points at docs/solutions/." | Do not trigger for general refactor or code-review work unless the user explicitly points at docs/solutions/. | pending |
| 5 | `compound` | Trigger | `/compound` (Claude Code), `$compound` (Codex) | /compound or $compound | pending |
| 6 | `compound` | Trigger | "right after verifying a fix" | right after verifying a fix | pending |
| 7 | `compound` | Trigger | "when retrospective invokes it in mode:headless with a qualifying finding" | when retrospective invokes it in mode:headless with a qualifying finding | pending |
| 8 | `compound` | Trigger | direct request phrases ("document this", "compound this fix") | on direct request ("document this", "compound this fix") | pending |
| 9 | `debugging` | Trigger | "when debugging errors, investigating test failures, reproducing bugs from issue trackers, or when stuck after failed fix attempts" | when debugging errors, investigating test failures, reproducing bugs from issue trackers, or stuck after failed fix attempts | pending |
| 10 | `debugging` | Trigger | user phrases "debug this", "why is this failing", "trace this error", or pastes a stack trace or error message | the user says "debug this", "why is this failing", "trace this error", or pastes a stack trace or error message. | pending |
| 11 | `designing` | Trigger | `/designing` (Claude Code), `$designing` (Codex) | /designing or $designing | pending |
| 12 | `designing` | Trigger | "when starting new feature work" | when starting new feature work | pending |
| 13 | `designing` | Trigger | "when release-loop's Design phase fires" | when release-loop's Design phase fires | pending |
| 14 | `designing` | Trigger | "whenever implementation is about to begin without an approved design" | whenever implementation is about to begin without an approved design | pending |
| 15 | `designing` | Routing/negative | "-- including work that looks 'too simple to need one'" (explicitly includes work that would otherwise be skipped). | -- including work that looks "too simple to need one" | pending |
| 16 | `implementing` | Trigger (implied) | (implied by name and cross-references) executes an approved plan; no explicit negative clause. | Execute an approved plan to completion with review checkpoints, surviving context loss, on any harness | pending |
| 17 | `planning` | Trigger | `/planning` (Claude Code), `$planning` (Codex) | /planning or $planning | pending |
| 18 | `planning` | Trigger | user phrases "plan this", "write an implementation plan", "break this into tasks" | the user says "plan this", "write an implementation plan", "break this into tasks" | pending |
| 19 | `planning` | Trigger | "a designing-phase spec is ready to plan" | a designing-phase spec is ready to plan | pending |
| 20 | `release-loop` | Trigger | `/release-loop <feature>` (Claude Code), `$release-loop <feature>` (Codex). | /release-loop <feature> or $release-loop <feature> | pending |
| 21 | `release-loop` | Routing | "Each phase invokes a standalone compound-loop skill; this skill only sequences, gates, and persists state" (explicitly a router/orchestrator, not an executor). | Each phase invokes a standalone compound-loop skill; this skill only sequences, gates, and persists state. | pending |
| 22 | `release-loop` | Negative/scope | "Bare resume continues a live record; use <feature> resume when no live record exists" (resume routing clause). | Bare resume continues a live record; use <feature> resume when no live record exists. | pending |
| 23 | `release` | Trigger | `/release` (Claude Code), `$release` (Codex) | /release or $release | pending |
| 24 | `release` | Trigger | "mode:headless for a prepare-only handoff" | mode:headless for a prepare-only handoff | pending |
| 25 | `release` | Trigger | "a SemVer argument to propose that exact version" | a SemVer argument to propose that exact version | pending |
| 26 | `retrospective` | Trigger | `/retrospective` (Claude Code), `$retrospective` (Codex) | /retrospective or $retrospective | pending |
| 27 | `retrospective` | Trigger | "after a PR merges" | after a PR merges | pending |
| 28 | `retrospective` | Trigger | "at the end of a session or debugging arc" | at the end of a session or debugging arc | pending |
| 29 | `retrospective` | Trigger | direct request phrases ("run a retro", "retrospective on this") | on direct request ("run a retro", "retrospective on this") | pending |
| 30 | `retrospective` | Trigger | "when release-loop's Retro phase fires" | when release-loop's Retro phase fires | pending |
| 31 | `reviewing` | Trigger | `/reviewing` (Claude Code), `$reviewing` (Codex). | /reviewing or $reviewing | pending |
| 32 | `reviewing` | Mandatory routing | "mandatorily after each subagent task, after completing a major feature, or before merge". | mandatorily after each subagent task, after completing a major feature, or before merge | pending |
| 33 | `reviewing` | Optional routing | "optionally when stuck, before refactoring, or after a complex bugfix; whenever release-loop's Review phase fires; or whenever external feedback (a human reviewer, a bot, another agent) needs disciplined evaluation before you implement it". | optionally when stuck, before refactoring, or after a complex bugfix | pending |
| 34 | `reviewing` | Optional routing | "optionally when stuck, before refactoring, or after a complex bugfix; whenever release-loop's Review phase fires; or whenever external feedback (a human reviewer, a bot, another agent) needs disciplined evaluation before you implement it". | whenever release-loop's Review phase fires | pending |
| 35 | `reviewing` | Optional routing | "optionally when stuck, before refactoring, or after a complex bugfix; whenever release-loop's Review phase fires; or whenever external feedback (a human reviewer, a bot, another agent) needs disciplined evaluation before you implement it". | whenever external feedback (a human reviewer, a bot, another agent) needs disciplined evaluation before you implement it | pending |
| 36 | `shipping` | Trigger | `/shipping` (Claude Code), `$shipping` (Codex) | /shipping or $shipping | pending |
| 37 | `shipping` | Trigger | "when review is clean and work is ready to ship" | when review is clean and work is ready to ship | pending |
| 38 | `shipping` | Trigger | "when release-loop's Ship phase fires" | when release-loop's Ship phase fires | pending |
| 39 | `shipping` | Trigger | direct request phrases like "commit and open a PR", "ship this", "finish this branch" | on direct requests like "commit and open a PR", "ship this", "finish this branch" | pending |
| 40 | `tdd` | Trigger | "when implementing any feature or bugfix, before writing implementation code". | when implementing any feature or bugfix, before writing implementation code | pending |
| 41 | `worktree-isolation` | Trigger | "when starting feature work that needs isolation from the current workspace or before executing an implementation plan". | when starting feature work that needs isolation from the current workspace or before executing an implementation plan | pending |

## Mechanical-check section

These checks are described exactly as the U5 brief (step 3) specifies them. **None of these commands were executed as part of producing this document** — this section is a description of the check procedure, run separately during the reviewing/adjudication phase (U8), not a report of results.

1. **Completeness check (per-row substring/coverage check).** A `python3 -I` script reads this file's table and `baseline.md` section (c), and fails, naming the row, if:
   - any baseline trigger/negative/routing entry from section (c) has no corresponding row in the table above, or
   - any row's "Current survival text" cell is not a literal substring of the current `description:` field of the *same* skill named in that row.
   Invariance side: run against the real table above — expected to pass (every row was substring-verified against current `skills/*/SKILL.md` descriptions while drafting this document, per the verification note below). Changed-axis side: delete one row from a scratch copy of this file, rerun the script, observe it name the deleted row's baseline entry as missing, then discard the scratch copy.
2. **SC2 byte-budget command.** `for f in skills/*/SKILL.md; do awk '/^description:/{f=1} f{print} /^---$/&&NR>1{exit}' "$f"; done | wc -c` — must report `≤ 3200`. Baseline.md section (b) records the baseline total as **4561** bytes; this command has not been re-run against current HEAD as part of producing this map.
3. **Discovery suite.** `bash scripts/test-plugin-skill-discovery.sh` — must report `Plugin skill discovery: 13 skills checked, 0 failures` followed by `ALL CHECKS PASSED` (baseline floor per baseline.md section (a), row 8: **13**).
4. **Signal-drift suite.** `bash scripts/test-signal-drift.sh` — must report `ALL CASES PASSED` (baseline floor per baseline.md section (a), row 13: **11**, i.e. `grep -c '^run_case'` = 11).
5. **Full 13-suite sweep** against the floors recorded in baseline.md section (a), to confirm no suite regressed below its floor.

## Verification performed while drafting this document

The following *was* executed (in a Python eval cell, not as the brief's `python3 -I` completeness script) as a drafting-time sanity check, not a substitute for the mechanical checks in the section above: every "Current survival text" cell in the table was checked with Python's `in` (substring) operator against the current `description:` field of the same skill, read directly from `skills/<name>/SKILL.md` at HEAD (`dc26c46`). All 41 rows passed. This does not constitute running the brief's `python3 -I` completeness script, the SC2 byte command, or either test suite — those remain to be run at the reviewing/adjudication step described above.
