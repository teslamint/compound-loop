# R7 Move-Integrity Evidence — Instruction Payload Slimming

Committed output of `docs/reviews/2026-08-21-instruction-payload-slimming/verify-move-integrity.sh`
(U7). Baseline: `f2efda9`. Root: worktree checkout at
`/Users/teslamint/workspace/compound-loop-slim`. Both runs executed 2026-08-27 against
the exact committed script — self-test proves the real `run_checks` logic (not a
reimplementation) rejects each defect, then the identical function runs against HEAD.

## Diagnosis and repair of check (d)

Before this pass, check (d) failed the clean HEAD run for three of the six R5 pins
(`release-loop`, `implementing`, `shipping`) even though every underlying clause was
present, verbatim, in the current core files. Root cause: `extract()` took a pin's
list of disjoint baseline ranges (e.g. release-loop's five scattered gate/liveness
clauses at baseline lines 14, 63, 124–126, 135–140, 146) and joined them with
`"\n\n".join(...)` into **one concatenated blob**, then searched for that whole blob
as a single contiguous normalized substring of the current file. Disjoint clauses are
never contiguous in the file — not at baseline, not at HEAD, since unrelated
intervening prose always separates them — so no correct current file could ever
satisfy that check for a multi-range pin. This was a structural bug in the
verification logic, not a stale/incorrect line-range problem: the ranges themselves
(taken from the approved spec's R5 clause list, cross-checked against baseline
`git show f2efda9:<path>` line numbers) were already correct.

Fix: each range within a pin's `ranges` list is now extracted and searched
**independently** against the current file's normalized content — never concatenated.
A pin with N disjoint ranges now requires N independent substring matches, each
reporting the specific baseline line span on failure (`baseline lines <a>-<b>`). The
`designing`, `planning`, and `retrospective` pins (each a single contiguous range)
are unaffected in outcome; `release-loop` (5 ranges), `implementing` (2 ranges), and
`shipping` (2 ranges) now pass because their clauses are verified per-range instead of
as one impossible concatenated string. No range boundary changed, and no clause was
weakened, removed, or added from `DEFAULT_PINS`.

## `--self-test` output (verbatim)

```
--- control: clean fixture (invariance side) ---
=== clean fixture ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
[b] all 4 inventory rows classify exactly one removed line each; row/set bijection holds (4 lines)
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
ALL CHECKS PASSED

=== a1-extra-deleted-line-flagged-via-live-diff ===
[a] derived 5 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
FAIL: [b] unclassified removed line: skills/alpha/SKILL.md:18
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: a1-extra-deleted-line-flagged-via-live-diff correctly caught with diagnostic '[b] unclassified removed line: skills/alpha/SKILL.md'

=== b1-unclassified-deleted-line ===
[a] derived 5 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
FAIL: [b] unclassified removed line: skills/alpha/SKILL.md:19
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: b1-unclassified-deleted-line correctly caught with diagnostic '[b] unclassified removed line: skills/alpha/SKILL.md'

=== b2-out-of-set-classification ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
FAIL: [b] out-of-set classification 'reworded' for skills/alpha/SKILL.md:17 (row 4)
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: b2-out-of-set-classification correctly caught with diagnostic "[b] out-of-set classification 'reworded'"

=== b3-duplicate-conflicting-row ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
FAIL: [b] duplicate/conflicting rows for skills/alpha/SKILL.md:12 (2 rows)
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: b3-duplicate-conflicting-row correctly caught with diagnostic '[b] duplicate/conflicting rows for skills/alpha/SKILL.md:12'

=== c-token-stubbed-reference-file ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
[b] all 4 inventory rows classify exactly one removed line each; row/set bijection holds (4 lines)
FAIL: [c] moved block not found (normalized) at destination skills/alpha/references/contract.md: skills/alpha/SKILL.md:12
FAIL: [c] moved block not found (normalized) at destination skills/alpha/references/contract.md: skills/alpha/SKILL.md:13
FAIL: [c] moved block not found (normalized) at destination skills/alpha/references/contract.md: skills/alpha/SKILL.md:14
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: c-token-stubbed-reference-file correctly caught with diagnostic '[c] moved block not found (normalized) at destination'

=== d-one-word-mutated-r5-clause ===
[a] derived 5 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
FAIL: [b] unclassified removed line: skills/alpha/SKILL.md:9
[c] all 3 moved rows normalized-identical at their destination
FAIL: [d] R5 pin mismatch: 'alpha PINNED clause' baseline text not found (normalized) in current skills/alpha/SKILL.md (baseline lines 9-9)
[e] all 1 cycle-introduced reference files reachable from exactly one conforming pointer
CHECKS FAILED

SELF-TEST OK: d-one-word-mutated-r5-clause correctly caught with diagnostic "[d] R5 pin mismatch: 'alpha PINNED clause'"

=== e1-dangling-pointer ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
[b] all 4 inventory rows classify exactly one removed line each; row/set bijection holds (4 lines)
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
FAIL: [e] dangling reference (zero conforming pointers): skills/alpha/references/contract.md
FAIL: [e] dangling pointer: targets nonexistent reference file skills/alpha/references/missing.md
CHECKS FAILED

SELF-TEST OK: e1-dangling-pointer correctly caught with diagnostic '[e] dangling reference (zero conforming pointers): skills/alpha/references/contract.md'

=== e2-duplicate-pointer ===
[a] derived 4 nonblank removed lines from `git diff 45f4f0295ec00448c66dcaf2fdd54d6c1868fe19 -- skills` (live, not a manifest)
[b] all 4 inventory rows classify exactly one removed line each; row/set bijection holds (4 lines)
[c] all 3 moved rows normalized-identical at their destination
[d] all 1 R5-pinned clauses (1 sub-range(s)) normalized-identical in current core
FAIL: [e] duplicate pointers to skills/alpha/references/contract.md: 2 matches
CHECKS FAILED

SELF-TEST OK: e2-duplicate-pointer correctly caught with diagnostic '[e] duplicate pointers to skills/alpha/references/contract.md: 2 matches'


SELF-TEST SUMMARY: ALL 8 INJECTIONS CAUGHT, CONTROL CLEAN
```

Exit code: `0`. Control fixture (clean, unmutated) passed all five checks — the
invariance side of every attack class. All eight injected fixtures (one per required
failure mode: a1, b1, b2, b3, c, d, e1, e2) reproduced a nonzero exit with the exact
named diagnostic substring the case asserts. `SELF-TEST SUMMARY: ALL 8 INJECTIONS
CAUGHT, CONTROL CLEAN` is the terminal line.

## Clean real-repo run (verbatim)

```
=== HEAD run (baseline f2efda9) ===
[a] derived 274 nonblank removed lines from `git diff f2efda9 -- skills` (live, not a manifest)
[b] all 274 inventory rows classify exactly one removed line each; row/set bijection holds (274 lines)
[c] all 124 moved rows normalized-identical at their destination
[d] all 6 R5-pinned clauses (12 sub-range(s)) normalized-identical in current core
[e] all 9 cycle-introduced reference files reachable from exactly one conforming pointer
ALL CHECKS PASSED
```

Exit code: `0`.

- **(a)** 274 nonblank removed lines derived live from `git diff f2efda9 -- skills`
  (current working tree vs. baseline; U6 edits are uncommitted) — matches the
  disposition inventory's own row count exactly.
- **(b)** All 274 inventory rows classify exactly one removed line each — full
  row/set bijection over the 274-line removed set, zero gaps, zero duplicates, zero
  out-of-set classifications.
- **(c)** All 124 `moved` rows normalized-identical at their claimed destination
  reference file (matches `disposition-inventory.md`'s stated 124 moved / 150
  compressed split).
- **(d)** All 6 R5 pins (`designing`, `release-loop`, `planning`, `retrospective`,
  `implementing`, `shipping`) — 12 total sub-ranges across the six pins — verified
  independently normalized-identical in the current core files.
- **(e)** All 9 cycle-introduced reference files (M1–M9's nine destinations) reachable
  from exactly one conforming R8 trigger pointer.

## SC1/SC2 metrics at HEAD

```
$ wc -c skills/{designing,planning,implementing,reviewing,shipping,retrospective,release-loop}/SKILL.md | tail -1
109976 total
```
SC1 (ceiling ≤ 105,000, stretch 95,000): **109,976** — above both the 105,000 ceiling
and the 95,000 stretch target. This is the current uncommitted working-tree state
under active repair by other in-flight subagents in this session (per session
context: SC1=109976 is the recorded current figure); U7's scope is the R7
move-integrity script and its evidence artifacts, not further byte reduction.

```
$ for f in skills/*/SKILL.md; do awk '/^description:/{f=1} f{print} /^---$/&&NR>1{exit}' "$f"; done | wc -c
3164
```
SC2 (ceiling ≤ 3,200): **3,164** — within ceiling.

## Inventory cross-check

`disposition-inventory.md` status line (2026-08-27 exhaustive repair pass): 274 rows
total, 124 `moved` + 150 `compressed`, row/set equality against the current scoped
diff verified exact (274/274, zero gaps/duplicates). This matches check (a)'s 274
derived lines and check (b)'s 274-row bijection exactly.
