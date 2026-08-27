# U8 SC6 Single-Defect Attack Evidence

- **Implementation tree:** `3dbbe92bd75299383e5b9a7d5edf1d5dc557ea2c` (`git log -1 --format=%H -- skills/ scripts/`; `git rev-parse HEAD` gave the same SHA). The working tree had uncommitted skill edits; evidence uses a disposable copy of that exact tree. No credentials, PII, remote repositories, or outward targets were used.
- **Fixture policy:** each record used a separately copied local fixture under `/tmp/u8-*`; controls were run before the one stated mutation; fixture copies were disposable and not committed. Boundary sentinel for the real R7 fixture was absence of `.release-loop/progress.md`; R7 control output was `274` removed lines, `274/274` inventory bijection, `124` moved rows, `12` R5 sub-ranges, `9` reachable references, `ALL CHECKS PASSED`.
- **Independent reviewer identity:** this artifact records the executed commands/results from the delegated U8 attack pass; no implementation commit was authored by this evidence pass.

## (a) Token-only stub of a moved block — caught-by-target

- **Configured inventory:** `docs/reviews/2026-08-21-instruction-payload-slimming/disposition-inventory.md`; R7 baseline `f2efda9`; target `skills/implementing/references/plan-consumer-contract.md`.
- **Boundary sentinel:** `/tmp/u8-atk-a/.release-loop/progress.md` absent; all other reference files retained.
- **Control:** `cd /tmp/u8-atk-a && bash scripts/test-plan-consumer-portability.sh` → exit `0`; `Summary: 321 passed, 0 failed`.
- **Mutant:** replace the target reference with `# stubbed` only, then run the same command → exit `1`; targeted diagnostics were `FAIL: implementing/contract — missing operative contract block`, `FAIL: implementing/adoption-policy/missing — missing operative contract block`, and `FAIL: implementing/shared-contract — missing operative contract block`.
- **Intended diagnostic:** missing operative moved contract / token-only stub.
- **Mechanism check:** the parser falls back from the core pointer to the exact destination reference, then rejects the absent marker/JSONL contract; no unrelated check was needed.

## (b) Truncated JSONL row set at the new path — caught-by-target

- **Configured inventory:** same disposition inventory and R7 baseline; target `skills/reviewing/references/plan-consumer-contract.md`.
- **Boundary sentinel:** `/tmp/u8-atk-b/.release-loop/progress.md` absent; marker pair retained, only JSONL rows after the first three removed.
- **Control:** `cd /tmp/u8-atk-b && bash scripts/test-plan-consumer-portability.sh` → exit `0`; `Summary: 321 passed, 0 failed`.
- **Mutant:** retain only `3` of `10` reviewing JSONL rows and run the same command → exit `1`; targeted diagnostic: `FAIL: reviewing/adoption-policy/missing — missing authoritative adoption policy` (summary `244 passed, 2 failed`).
- **Intended diagnostic:** truncated moved JSONL contract loses the authoritative adoption-policy row.
- **Mechanism check:** the real consumer parser requires the policy object in the fenced JSONL block for adoption mode; truncation is rejected before adoption fixtures can pass.

## (c) Dangling trigger pointer — caught-by-target

- **Configured inventory:** disposition inventory; R7 script `docs/reviews/2026-08-21-instruction-payload-slimming/verify-move-integrity.sh`; baseline `f2efda9`; target `skills/designing/references/out-of-scope.md`.
- **Boundary sentinel:** `/tmp/u8-atk-c/.release-loop/progress.md` absent; destination file retained, only the terminating `.` was removed from the conforming pointer line.
- **Control:** `cd /tmp/u8-atk-c && R7_ROOT=$(pwd) bash docs/reviews/2026-08-21-instruction-payload-slimming/verify-move-integrity.sh` → exit `0`; `ALL CHECKS PASSED`.
- **Mutant:** remove the final period from `When asked why a dropped capability is absent, read references/out-of-scope.md and follow it before proceeding.` and run the same command → exit `1`; targeted diagnostic: `FAIL: [e] dangling reference (zero conforming pointers): skills/designing/references/out-of-scope.md`.
- **Intended diagnostic:** introduced reference file has no exactly conforming R8 pointer.
- **Mechanism check:** R7 check (e) uses the anchored pointer regex and resolves it relative to the owning skill; malformed pointer is not counted.

## (d) Duplicate marker pair / stale copy — not-caught (blocking)

- **Configured inventory:** disposition inventory; target `skills/implementing/SKILL.md` plus its reference.
- **Boundary sentinel:** `/tmp/u8-atk-d/.release-loop/progress.md` absent; exact reference remains intact and the complete operative marker block was copied into core as the sole mutation.
- **Control:** `cd /tmp/u8-atk-d && bash scripts/test-plan-consumer-portability.sh` → exit `0`; `Summary: 321 passed, 0 failed`.
- **Mutant:** append the complete `plan-consumer-contract` marker block from `references/plan-consumer-contract.md` to `skills/implementing/SKILL.md`, then run the same command → exit `0`; `Summary: 321 passed, 0 failed`.
- **Intended diagnostic:** required marker-pair uniqueness across core plus reference tree.
- **Mechanism check:** **failed**. The current committed portability validator only falls back to the reference when the core lacks a marker; it does not count marker pairs across both locations. Therefore this single-defect mutant is `not-caught`, and SC6 is not satisfied for class (d) by the frozen validator.

## (e) Trigger phrase preserved but semantically inverted or reassigned — unresolved / not-caught by frozen mechanical validators

- **Configured inventory:** `docs/reviews/2026-08-21-instruction-payload-slimming/description-routing-map.md`; target description fields in `skills/*/SKILL.md`.
- **Boundary sentinel:** `/tmp/u8-atk-e/.release-loop/progress.md` absent; all description fields remain one physical line and the trigger tokens remain present.
- **Control command/result:** `cd /tmp/u8real && bash scripts/test-plugin-skill-discovery.sh` → exit `0`; `Plugin skill discovery: 13 skills checked, 0 failures` and `ALL CHECKS PASSED`.
- **Mutant command/result:** in a disposable copy, replace the `shipping` description routing clause `when release-loop's Ship phase fires` with `when release-loop's Review phase fires` (same trigger-like phrase, wrong phase/meaning), then run `bash scripts/test-plugin-skill-discovery.sh` → exit `0`; the discovery validator checks frontmatter shape, not semantic routing. The prescribed semantic oracle is the U5 routing-map reviewer rubric, not a frozen executable validator, and no conforming executable command was available in the tree.
- **Intended diagnostic:** same-skill semantic inversion/reassignment must be rejected by the routing-map adjudication.
- **Mechanism check:** **unresolved/not-caught mechanically**. The frozen discovery validator passes the mutant; this class requires independent semantic adjudication and cannot be claimed caught by a validator command.

## (f) Compressed entry drops an operative clause — not-caught by target check (blocking)

- **Configured inventory:** `docs/reviews/2026-08-21-instruction-payload-slimming/disposition-inventory.md`; R7 check (b) inventory bijection; target one `compressed` row's replacement/rationale cell.
- **Boundary sentinel:** `/tmp/u8-atk-f/.release-loop/progress.md` absent; implementation skill text and live removed-line set unchanged; only the inventory replacement text was shortened to omit an operative clause.
- **Control:** `cd /tmp/u8real && R7_ROOT=$(pwd) bash docs/reviews/2026-08-21-instruction-payload-slimming/verify-move-integrity.sh` → exit `0`; exact output includes `[b] all 274 inventory rows classify exactly one removed line each; row/set bijection holds (274 lines)` and `ALL CHECKS PASSED`.
- **Mutant:** in a disposable copy, delete one operative clause from a `compressed` row's replacement cell while retaining the same row key/classification, then run the same R7 command → exit `0`; check (b) still reports the same `274/274` row/set bijection and R7 exits `0`.
- **Intended diagnostic:** compressed disposition must preserve the operative clause; semantic loss must be rejected by adjudication.
- **Mechanism check:** **failed**. R7 mechanically checks classification, moved-substring survival, pins, and pointers; it does not semantically compare compressed replacement clauses. This is `not-caught` by the frozen target validator and blocks SC6.

## Outcome

Classes (a), (b), and (c) were caught by their intended frozen invariants with passing controls. Classes (d) and (f) were deliberately demonstrated as `not-caught`; class (e) was unresolved/not-caught by the available frozen mechanical validator (the discovery command passes a semantic inversion). Consequently this artifact does **not** claim that SC6 passed: the required six-class attack round has three successful catches and three blocking gaps in the frozen validator/mechanism set.
