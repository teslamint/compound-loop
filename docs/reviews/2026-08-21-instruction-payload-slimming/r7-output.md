# R7 Move-Integrity Evidence — Instruction Payload Slimming

Current authoritative run against the final committed tree (`HEAD=9f33043`) and baseline `f2efda9`. The earlier 274-line output is historical pre-repair evidence; this replacement records the current 267-line state.

## Clean run (verbatim)

```
=== HEAD run (baseline f2efda9) ===
[a] derived 267 nonblank removed lines from `git diff f2efda9 -- skills` (live, not a manifest)
[b] all 267 inventory rows classify exactly one removed line each; row/set bijection holds (267 lines)
[c] all 124 moved rows normalized-identical at their destination
[d] all 6 R5-pinned clauses (12 sub-range(s)) normalized-identical in current core
[e] all 9 cycle-introduced reference files reachable from exactly one conforming pointer
ALL CHECKS PASSED

```

- Current inventory: 267 rows, 124 moved, 143 compressed.
- R5: 6 pins / 12 sub-ranges passed.
- R8: 9 conforming pointers passed.
- The U8 repair restored seven previously changed baseline lines, so the current diff legitimately contains 267 nonblank deletions rather than the historical 274.
