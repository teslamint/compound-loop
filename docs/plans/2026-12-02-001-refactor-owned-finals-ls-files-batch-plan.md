---
schema: plan/v1
title: Batch the owned-final git index check
type: refactor
status: done
completed_by: 376912c705bf389f3cb8c946acd9f89ecf74c7b0
date: 2026-12-02
execution: code
body_seal: 8065219facc422c4c8bafe404765d452695753ba94fcbef341f4e4f09a486e75
origin: docs/specs/2026-12-02-owned-finals-ls-files-batch-design.md
---

# Batch the owned-final git index check Plan

## Goal

Make `validate_owned_finals` issue one batched `git ls-files` per publish on the common path, while every rejection keeps today's first failing key and message. Pin today's behavior with characterization tests first, then change both byte-identical core copies.

## Architecture notes

- **Pre-check, not replacement.** The batched call only decides whether the per-key tracked check may be skipped. It never rejects by itself. A non-zero exit, or any output at all, disables the shortcut, and the loop then runs exactly as today, including today's `git index unavailable` rejection. This is what keeps behavior identical for every input (spec Architecture steps 1–5).
- **No `guard` before the loop.** Pathspecs are built as plain `f"{root}/{key}"` strings. `guard` keeps running per key inside the loop, in journal order, as today. The spec review measured that guarding first changes the first error in 2 of 10 fixtures.
- **Glob pathspecs stay.** The batched call uses the same pathspec form as today, with no `--literal-pathspecs`, so a key with `*`, `?` or `[` matches what it matches today.
- **New helper, old helper untouched.** Add a private `_any_tracked(repo, relatives) -> bool | None` to `phase_artifact_core.py`. It returns `True` when the call succeeds and prints something, `False` when it succeeds and prints nothing, and `None` when it fails. `git_tracked(repo, relative)` keeps its signature, because `run-artifact-integrity.py:24` imports it as `phase_artifact_git_tracked`.
- **Twin copies.** `skills/release-loop/scripts/phase_artifact_core.py` and `skills/implementing/scripts/phase_artifact_core.py` must stay byte-identical (`scripts/test-run-artifact-integrity.sh:8050`). Edit one, then copy it over the other.
- **Known pattern.** Fixture repos come from `new_repo(tmp, name)` (pins identity, autocrlf, gpgsign, and gitignores `.release-loop/`). Publishes go through `publish_from_cli(repo, progress_path, relative, content, cli)`. Blocked CLI calls raise `Blocked(<one-line stderr>)`, and `assert_blocked_preserves(action, sent, before, diagnostic)` checks the diagnostic and the sentinel. New publish-path cases follow `publisher_target_prefix_attacks` (`scripts/test-run-artifact-integrity.sh:8156`), which runs both the release CLI (`CLI`) and the implementing CLI (`IMPLEMENTING_CLI`).
- **Why the call limits hold.** Per publish today: about 4 fixed `git_tracked` calls (journal and journal temp in `journal_paths`, source and target in `publish`), plus one per owned final, up to 73. That gives 3064 calls over 91 publish processes and a maximum of 77. After U2 the owned-final part becomes 1 call, so a publish makes about 5. That is 91 × 5 ≈ 455 publish calls plus the 99 non-publish `ls-files` calls (3163 − 3064), about 554 in total. The spec's limits (≤ 700 total, ≤ 6 per publish) leave about 26% and 1 call of margin. The reviewer's prototype measured 535 total and 4–6 per publish, which agrees.
- **Callers.** `validate_owned_finals` is called from `publish` (core line 263) and from `audit_resume` in `skills/implementing/scripts/phase-artifact-integrity.py:153`. Both get the change. Neither changes its interface.

## Assumption Recheck

Every retained command from the origin spec was rerun on this branch at `eec6eb1`.

| Approved claim | Fresh command evidence | Outcome |
|---|---|---|
| Census baseline total=4763, ls-files=3163, at most 77 in one publish | `bash scripts/census-ls-files.sh matrix_evidence_regeneration` at 2026-12-02T23:19:37Z → total=4763, ls-files=3163, 91 publish processes, 3064 publish `ls-files`, max 77 | match |
| Reviewer census 4763 / 3163 base, 2135 / 535 prototype | Reviewer output; not rerunnable without the reviewer's prototype | unavailable — the base half is covered by the row above; the prototype half is not a planning input |
| Wall-time baseline median 171.9 s (171.3–173.0, 3 runs) | 3 plain runs at 2026-12-02T23:28:14Z → 173.0 s, 172.3 s, 171.7 s (median 172.3 s) | match (within 0.4 s of the approved 171.9 s median) |
| One plain batched call is much cheaper than 73 per-key calls | Throwaway repo, 5 runs each, at 2026-12-02T23:16:57Z → per-key median 486.0 ms (462.9–580.4), batched median 6.5 ms (6.4–7.0) | match |
| A plain batched call reports a tracked member | `git ls-files -- s/evidence/f2.md s/evidence/f1.md`, f1 staged, at 2026-12-02T23:16:59Z → `s/evidence/f1.md` | match |
| A batched call with no tracked member prints nothing | `git ls-files -- e/x.md e/none.md` at 2026-12-02T23:16:59Z → empty | match |
| Pathspecs are glob-interpreted | `git ls-files -- 'e/a*.md'` vs `--literal-pathspecs` at 2026-12-02T23:16:59Z → `e/ab.md` vs empty | match |
| An empty pathspec list lists the whole index | `git ls-files --` at 2026-12-02T23:17:00Z → every tracked file | match |
| Symlinked paths do not make `ls-files` fail | `git ls-files -- lnk/y.md out/hosts` (in-repo and out-of-repo symlinks) at 2026-12-02T23:17:00Z → rc=0, empty | match |
| Every pathspec starts with the artifact root | Read `validate_progress` at 2026-12-02T23:17:00Z → root is `.release-loop` (core line 103) or `.release-loop/runs/<slug>` (line 105) | match |
| Call-site counts 9 / 9 / 6 / 4 | `rg -c 'git_tracked\(\|validate_owned_finals\(' <four files>` at 2026-12-02T23:17:00Z → 9 / 9 / 6 / 4 | match |
| Two archive-path assertions of `owned final invalid` | `rg -c 'owned final invalid' scripts/` at 2026-12-02T23:17:00Z → 2 | match |

## File structure

- Modify `skills/release-loop/scripts/phase_artifact_core.py`: add `_any_tracked`, and change `validate_owned_finals` to use it.
- Modify `skills/implementing/scripts/phase_artifact_core.py`: byte-identical copy of the file above.
- Modify `scripts/test-run-artifact-integrity.sh`: four new publish-path cases in the `CASES` tuple and in `run_case`.
- No new files. `scripts/census-ls-files.sh` was committed with the spec.

## Scenario coverage map

| S-ID | Unit chain | Scenario evidence |
|---|---|---|
| S1: long run publishes many artifacts | U1 → U2 | U2 integration: `bash scripts/census-ls-files.sh matrix_evidence_regeneration` reports ≤ 6 `ls-files` per publish process (Covers S1) |
| S2: tracked file in an owned path | U1 → U2 | U1 cases `owned_final_tracked_second` and `owned_final_digest_before_tracked`, rerun after U2 (Covers S2) |
| S3: matrix evidence regeneration | U2 | U2 integration: census ≤ 700 `ls-files` and 3-run median under 141.9 s (Covers S3) |

## Implementation Units

## U1: Characterization tests for owned-final rejections
Execution note: characterization-first
Files:
  Modify: scripts/test-run-artifact-integrity.sh
  Test: scripts/test-run-artifact-integrity.sh
Interfaces:
  Consumes: `new_repo(tmp: Path, name: str) -> Path`; `initialize(repo: Path, feature: str) -> Path`; `publish_from_cli(repo: Path, progress_path: Path, relative: str, content: bytes, cli: Path) -> dict`; `git(repo: Path, *args: str) -> str`; `assert_blocked_preserves(action, sentinel_path: Path, before: bytes, diagnostic: str) -> None`; `CLI` and `IMPLEMENTING_CLI` path constants
  Produces: four case names in the `CASES` tuple: `owned_final_tracked_second`, `owned_final_digest_before_tracked`, `owned_final_missing_before_symlink`, `owned_final_glob_key_tracked_sibling`
Test scenarios:
  happy: each case's final publish blocks with exactly the diagnostic in its row below, for both `CLI` and `IMPLEMENTING_CLI`
  edge: `owned_final_glob_key_tracked_sibling` — owned key `reports/a*.md` with tracked sibling `reports/ab.md`; required diagnostic `artifact ownership: owned final invalid reports/a*.md` (spec T-d)
  error: `owned_final_missing_before_symlink` — 1st owned final deleted, a parent directory of the 2nd replaced by a symlink to a sibling directory; required diagnostic `artifact ownership: owned final invalid <1st key>` (spec T-c)
  integration: `owned_final_tracked_second` — 2nd of 3 owned finals added with `git add -f`; required `owned final invalid <2nd key>` (spec T-a, Covers S2). `owned_final_digest_before_tracked` — 1st owned final's bytes changed and 2nd added with `git add -f`; required `owned final invalid <1st key>` (spec T-b, Covers S2)
Steps:
  1. In `scripts/test-run-artifact-integrity.sh`, add the four names after `"publisher_target_prefix_attacks",` in the `CASES` tuple.
  2. Add one `elif name == "<case>":` branch per case in `run_case`, after the `publisher_target_prefix_attacks` branch. Each branch loops `for endpoint, cli in (("release", CLI), ("implementing", IMPLEMENTING_CLI)):`. Inside, it creates `repo = new_repo(tmp, f"{endpoint}-<case>")` and `path = initialize(repo, "alpha")`, and publishes `reports/U1.md`, `reports/U2.md` and `reports/U3.md` with `publish_from_cli(repo, path, relative, content, cli)`. The glob case publishes `reports/a*.md` and `reports/U2.md`, then writes `reports/ab.md` under the scope root and runs `git(repo, "add", "-f", <its repo-relative path>)`.
  3. Apply the case's state change. Record `journal_before = (path.parent / ".phase-artifact-ownership.json").read_bytes()`. Write `.tmp` source bytes for `reports/U4.md`, then call `assert_blocked_preserves(lambda: publish_from_cli(repo, path, "reports/U4.md", b"u4\n", cli), sent, before, "<exact diagnostic>")`. Assert the journal bytes equal `journal_before`, and that the `.tmp` source for `reports/U4.md` still exists.
  4. Run `bash scripts/test-run-artifact-integrity.sh owned_final_tracked_second`, then each of the other three. All four must exit 0 on the unchanged core. That proves they characterize today's behavior.
  5. Prove each case discriminates. Copy `skills/release-loop/scripts/phase_artifact_core.py` to `/tmp/olfb-core.bak`, and edit the working copy so `validate_owned_finals` skips the tracked check (`git_tracked` → `False`). Run the four cases: `owned_final_tracked_second` and `owned_final_glob_key_tracked_sibling` must fail. Restore with `cp /tmp/olfb-core.bak skills/release-loop/scripts/phase_artifact_core.py` and confirm `git diff --quiet skills/` exits 0.
  6. Commit: "test(publish): pin owned-final rejection order before batching"
Acceptance: each of the four case commands exits 0 at this commit; step 5 records the two expected failures; `git diff --quiet skills/` exits 0 after the probe.

## U2: Batched pre-check in validate_owned_finals
Execution note: test-first
Files:
  Modify: skills/release-loop/scripts/phase_artifact_core.py, skills/implementing/scripts/phase_artifact_core.py
  Test: scripts/test-run-artifact-integrity.sh
Interfaces:
  Consumes: `git_tracked(repo: Path, relative: str) -> list[str]`; `guard(repo: Path, relative: str, allowed_root: str, allow_root: bool = False) -> Path`; `sha256(path: Path) -> str`; `reject(kind: str, detail: str) -> None`
  Produces: `_any_tracked(repo: Path, relatives: list[str]) -> bool | None`; `validate_owned_finals(repo: Path, root: str, state: dict[str, object]) -> None` (signature unchanged)
Test scenarios:
  happy: all four U1 cases still exit 0
  edge: zero owned keys — `_any_tracked` is not called, so no `git ls-files --` with an empty pathspec list (covered by every first publish in U1, whose journal starts empty)
  error: `_any_tracked` returns `None` (git failure). No existing case asserts `git index unavailable` (`rg -n 'git index unavailable' scripts/test-run-artifact-integrity.sh` finds 0 lines). With a corrupt index, `journal_paths` (core line 168) calls `git_tracked` before `validate_owned_finals` and rejects first, so this branch is unreachable through `publish`. The loop's fallback keeps today's code path for it; U2 step 5 control (a) covers the shortcut side
  integration: census on `matrix_evidence_regeneration` ≤ 700 `ls-files` and ≤ 6 per publish process; 3-run median under 141.9 s (Covers S1, Covers S3)
Steps:
  1. In `skills/release-loop/scripts/phase_artifact_core.py`, add `_any_tracked` directly after `git_tracked`:
     ```python
     def _any_tracked(repo: Path, relatives: list[str]) -> bool | None:
         try:
             result = subprocess.run(("git", "ls-files", "--", *relatives), cwd=repo, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
         except OSError:
             return None
         if result.returncode:
             return None
         return bool(result.stdout.strip())
     ```
     `OSError` covers an argument list longer than `ARG_MAX` (`E2BIG`), which `subprocess.run` raises instead of returning non-zero. `None` turns the shortcut off, so the loop runs today's per-key calls.
  2. Replace the body of `validate_owned_finals`:
     ```python
     def validate_owned_finals(repo: Path, root: str, state: dict[str, object]) -> None:
         owned = state["owned"]
         index_clean = bool(owned) and _any_tracked(repo, [f"{root}/{key}" for key in owned]) is False
         for key, digest in owned.items():
             target = guard(repo, f"{root}/{key}", root)
             relative = target.relative_to(repo).as_posix()
             tracked = False if index_clean else git_tracked(repo, relative)
             if tracked or target.is_symlink() or not target.is_file() or sha256(target) != digest:
                 reject("artifact ownership", f"owned final invalid {key}")
     ```
  3. Copy the file over its twin: `cp skills/release-loop/scripts/phase_artifact_core.py skills/implementing/scripts/phase_artifact_core.py`, then `cmp skills/release-loop/scripts/phase_artifact_core.py skills/implementing/scripts/phase_artifact_core.py` must exit 0.
  4. Run the four U1 cases; all exit 0.
  5. Run the spec's negative controls on a copy of the release core, restoring it after each: (a) set `index_clean = True` unconditionally → `owned_final_tracked_second` fails; (b) on a non-empty batch output, reject the first key in journal order → `owned_final_tracked_second` fails; (c) guard every key before the loop → `owned_final_missing_before_symlink` fails; (d) pass `--literal-pathspecs` and map output lines to keys → `owned_final_glob_key_tracked_sibling` fails. Record each failure, restore from `/tmp/olfb-core.bak`, and confirm `cmp` with the twin exits 0.
  6. Run `bash scripts/census-ls-files.sh matrix_evidence_regeneration`, then 3 plain runs of `bash scripts/test-run-artifact-integrity.sh matrix_evidence_regeneration` with wall times.
  7. Commit: "perf(publish): batch the owned-final git index check"
Acceptance: `cmp` exits 0; the four U1 cases exit 0; all four negative controls fail as listed; census `lsfiles ≤ 700`, `publish_lsfiles_max ≤ 6`, and `total − lsfiles ≤ 1600`; timing median < 141.9 s.

## Mutation/failure-state matrix

No stateful ceremony in the deliverable; no mutation/failure-state matrix required.

## Carry-forward trigger audit

Tracker examined: `ROADMAP.md` "Carry-forward from retros", 8 open rows, at `eec6eb1`.

| Tracker row | Trigger class | What fired it | Disposition |
|---|---|---|---|
| Every spec `Measured by` command must execute exactly as written | event-based | This cycle declared measuring commands in its spec | Fold: every success-criterion command in the spec was executed before approval (census and timing rows in the spec's Assumptions), and U2 step 6 runs them unchanged |

Unobservable drift-based rows: none.

Attestation: the other 7 open rows (post-Retro criterion, facilitator/reviewer persistence, retro-branch push, canonical adoption evidence, Shipping outside-diff gate, post-merge raw traces, Fold wording, executable re-review) name files or events this plan does not touch: `skills/reviewing/`, `skills/shipping/`, `skills/retrospective/`, `scripts/test-body-seal.sh`, the planning contract, and the review-event operations. None fired.

## Deferred to Follow-Up Work

- The same per-key `phase_artifact_git_tracked` loop in `validate_archive_publication` (`skills/release-loop/scripts/run-artifact-integrity.py:4753-4769`). It costs up to 15 calls per archive in the reviewer's prototype. Deferred because the spec's Non-goals exclude it.
- Removing the fake-git `PATH` cost from `matrix_evidence_regeneration`. That is a test-side change on the separate `perf/validate-timing` branch.

## Open unknowns

### Planning-time
None.

### Implementation-time
- Exact fixture bytes and the symlink target used in `owned_final_missing_before_symlink`, chosen so `guard` raises `path boundary` on the 2nd key while the 1st key fails its file check first.
- Whether `IMPLEMENTING_CLI` needs any extra environment for the fixture; `publisher_target_prefix_attacks` runs it with none.
