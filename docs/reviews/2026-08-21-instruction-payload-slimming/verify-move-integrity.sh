#!/usr/bin/env bash
# R7 move-integrity script — cycle-scoped evidence for instruction-payload-slimming.
# Archived cycle evidence per the approved plan (U7); not wired into scripts/validate.sh
# because it is keyed to the fixed baseline revision f2efda9, which recedes over time.
#
# Contract (spec R7 / plan U7):
#   (a) the removed-line set is derived from `git diff <baseline> -- skills` by this
#       script itself, never from a hand-maintained manifest.
#   (b) every removed line is classified in the disposition inventory by exactly one
#       row, with classification in {moved, compressed}; no gaps, no out-of-set
#       classifications, no duplicate/conflicting rows for one line.
#   (c) every `moved` row's baseline text is present, whitespace-normalized, in its
#       named destination reference file.
#   (d) every R5-protected clause's baseline text is present, whitespace-normalized,
#       in the current core file (baseline vs. current working tree — this cycle's
#       U6 edits are uncommitted, so the comparison is against the live tree, not a
#       second commit; see disposition-inventory.md's own "current working-tree"
#       derivation note for the same convention).
#   (e) every reference file this cycle introduced (added since baseline under
#       skills/*/references/*.md) is reachable from exactly one conforming R8
#       trigger pointer: `^When <condition>, read references/<file>.md and follow it
#       before proceeding.$`, resolved relative to the pointer's own skill directory.
#
# Usage:
#   bash verify-move-integrity.sh              # run the five checks against the real
#                                               # repo (BASELINE vs. current working tree)
#   bash verify-move-integrity.sh --self-test   # run the eight known-bad fixture
#                                               # injections (one per required failure
#                                               # mode) against a throwaway isolated
#                                               # git repo, asserting each is caught
#                                               # with its named diagnostic
#
# Both modes call the identical `run_checks` Python function below — self-test proves
# the real check logic (not a reimplementation) rejects each defect.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${R7_ROOT:-$(cd "$SCRIPT_DIR/../../.." && pwd)}"
BASELINE="${R7_BASELINE:-f2efda9}"
INVENTORY="${R7_INVENTORY:-$SCRIPT_DIR/disposition-inventory.md}"

PY="$(command -v python3 || true)"
if [[ -z "$PY" ]]; then
  echo "FAIL: python3 not found on PATH" >&2
  exit 1
fi

MODE="real"
if [[ "${1:-}" == "--self-test" ]]; then
  MODE="self-test"
fi

"$PY" -I - "$MODE" "$ROOT" "$BASELINE" "$INVENTORY" <<'PYEOF'
import sys, os, re, subprocess, tempfile, shutil, json

MODE, ROOT, BASELINE, INVENTORY = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

DEFAULT_PINS = [
    ("designing HARD-GATE", "skills/designing/SKILL.md", [(18, 20)]),
    ("release-loop protected gate/liveness clauses", "skills/release-loop/SKILL.md",
     [(14, 14), (63, 63), (124, 126), (135, 140), (146, 146)]),
    ("planning step 14 self-review checks", "skills/planning/SKILL.md", [(137, 169)]),
    ("retrospective Interview Protocol and Warrant", "skills/retrospective/SKILL.md", [(104, 140)]),
    ("implementing fixture/deviation gates", "skills/implementing/SKILL.md", [(138, 146), (149, 149)]),
    ("shipping Step 7 and base-topology gate", "skills/shipping/SKILL.md", [(139, 213), (101, 101)]),
]


def normalize(text):
    return re.sub(r"\s+", " ", text).strip()


def git(args, cwd):
    r = subprocess.run(["git", "-C", cwd] + args, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def parse_removed_lines(diff_text):
    """Check (a): derive the removed-line set purely from a live `git diff` walk.
    No manifest, cache, or hardcoded list is consulted anywhere in this function."""
    removed = {}
    cur_file = None
    old_ptr = None
    hunk_re = re.compile(r'^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@')
    for line in diff_text.splitlines():
        if line.startswith('--- '):
            continue
        if line.startswith('+++ '):
            p = line[4:]
            cur_file = None if p == '/dev/null' else (p[2:] if p.startswith('b/') else p)
            continue
        m = hunk_re.match(line)
        if m:
            old_ptr = int(m.group(1))
            continue
        if line.startswith('-') and not line.startswith('---'):
            text = line[1:]
            if text.strip() != '':
                removed[(cur_file, old_ptr)] = text
            old_ptr += 1
    return removed


ROW_RE = re.compile(r'^\|\s*(\d+)\s*\|\s*`([^`]+):(\d+)`\s*\|\s*`([a-zA-Z-]+)`\s*\|')


def split_row(line):
    body = line.strip()[1:-1]
    return [p.strip() for p in re.split(r'(?<!\\)\|', body)]


def unescape(cell):
    cell = cell.strip()
    if cell.startswith('`') and cell.endswith('`') and len(cell) >= 2:
        cell = cell[1:-1]
    out, i, n = [], 0, len(cell)
    while i < n:
        c = cell[i]
        if c == '\\' and i + 1 < n and cell[i + 1] in ('\\', '`', '|'):
            out.append(cell[i + 1])
            i += 2
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def parse_inventory(path):
    text = open(path, encoding='utf-8').read()
    rows = []
    for line in text.splitlines():
        m = ROW_RE.match(line)
        if not m:
            continue
        idx, f, ln, cls = m.groups()
        parts = split_row(line)
        orig = unescape(parts[3]) if len(parts) > 3 else ''
        repl = parts[4] if len(parts) > 4 else ''
        rows.append({'idx': int(idx), 'file': f, 'line': int(ln), 'cls': cls, 'orig': orig, 'repl': repl})
    return rows


DEST_RE = re.compile(r'moved verbatim to (\S+\.md)')
POINTER_RE = re.compile(r'^When .*read (references/[\w./-]+\.md) and follow it before proceeding\.$')
VALID_CLASSES = {'moved', 'compressed'}


def run_checks(root, baseline, inventory_path, pins):
    out = []
    ok = True

    def fail(msg):
        nonlocal ok
        out.append("FAIL: " + msg)
        ok = False

    def info(msg):
        out.append(msg)

    # --- (a) ---
    code, diff_text, err = git(["diff", "--unified=0", baseline, "--", "skills"], root)
    if code not in (0, 1):
        fail(f"[a] git diff failed: {err.strip()}")
        return ok, out
    removed = parse_removed_lines(diff_text)
    info(f"[a] derived {len(removed)} nonblank removed lines from `git diff {baseline} -- skills` (live, not a manifest)")

    # --- inventory ---
    if not os.path.isfile(inventory_path):
        fail(f"[b] inventory file not found: {inventory_path}")
        return ok, out
    rows = parse_inventory(inventory_path)

    # --- (b) ---
    seen_counts = {}
    for r in rows:
        key = (r['file'], r['line'])
        seen_counts[key] = seen_counts.get(key, 0) + 1

    b_fail = False
    for r in rows:
        if r['cls'] not in VALID_CLASSES:
            fail(f"[b] out-of-set classification '{r['cls']}' for {r['file']}:{r['line']} (row {r['idx']})")
            b_fail = True

    for key, count in sorted(seen_counts.items()):
        if count > 1:
            fail(f"[b] duplicate/conflicting rows for {key[0]}:{key[1]} ({count} rows)")
            b_fail = True

    inv_keys = set((r['file'], r['line']) for r in rows)
    diff_keys = set(removed.keys())

    for key in sorted(diff_keys - inv_keys):
        fail(f"[b] unclassified removed line: {key[0]}:{key[1]}")
        b_fail = True

    for key in sorted(inv_keys - diff_keys):
        fail(f"[b] inventory row references a line absent from the live removed-line set: {key[0]}:{key[1]}")
        b_fail = True

    if not b_fail:
        info(f"[b] all {len(rows)} inventory rows classify exactly one removed line each; row/set bijection holds ({len(diff_keys)} lines)")

    # --- (c) ---
    dest_cache = {}
    c_fail = False
    c_checked = 0
    for r in rows:
        if r['cls'] != 'moved':
            continue
        m = DEST_RE.search(r['repl'])
        if not m:
            fail(f"[c] moved row {r['file']}:{r['line']} has no parseable destination in its replacement cell")
            c_fail = True
            continue
        dest = m.group(1)
        if dest not in dest_cache:
            dest_path = os.path.join(root, dest)
            dest_cache[dest] = open(dest_path, encoding='utf-8').read() if os.path.isfile(dest_path) else None
        content = dest_cache[dest]
        if content is None:
            fail(f"[c] destination file missing: {dest} (row {r['file']}:{r['line']})")
            c_fail = True
            continue
        if normalize(r['orig']) not in normalize(content):
            fail(f"[c] moved block not found (normalized) at destination {dest}: {r['file']}:{r['line']}")
            c_fail = True
            continue
        c_checked += 1

    if not c_fail:
        info(f"[c] all {c_checked} moved rows normalized-identical at their destination")

    # --- (d) ---
    # Each pin's `ranges` list may name several disjoint clauses (e.g. release-loop's
    # gate/liveness bullets scattered across the file). Every range is verified as an
    # INDEPENDENT normalized substring of the current file — never concatenated into
    # one blob and searched as a single contiguous run, which would require the
    # disjoint clauses to also be contiguous in the file (they never are, even at
    # baseline, since unrelated text always sits between them).
    def extract_range(rev, path, a, b):
        code, txt, _ = git(["show", f"{rev}:{path}"], root)
        if code != 0:
            return None
        lines = txt.splitlines()
        return "\n".join(lines[a - 1:b])

    d_fail = False
    ranges_checked = 0
    for name, path, ranges in pins:
        current_path = os.path.join(root, path)
        if not os.path.isfile(current_path):
            fail(f"[d] current file missing for pin '{name}': {path}")
            d_fail = True
            continue
        current_norm = normalize(open(current_path, encoding='utf-8').read())
        for (a, b) in ranges:
            clause_text = extract_range(baseline, path, a, b)
            if clause_text is None:
                fail(f"[d] could not extract baseline pin '{name}' from {baseline}:{path}:{a}-{b}")
                d_fail = True
                continue
            if normalize(clause_text) not in current_norm:
                fail(f"[d] R5 pin mismatch: '{name}' baseline text not found (normalized) in current {path} (baseline lines {a}-{b})")
                d_fail = True
                continue
            ranges_checked += 1

    if not d_fail:
        info(f"[d] all {len(pins)} R5-pinned clauses ({ranges_checked} sub-range(s)) normalized-identical in current core")

    # --- (e) ---
    code, added_out, _ = git(["diff", "--diff-filter=A", "--name-only", baseline, "--", "skills/*/references/*.md"], root)
    new_refs = sorted(l for l in added_out.splitlines() if l.strip())

    pointer_targets = {}
    skill_dirs = sorted(set(f.split('/')[1] for f in new_refs))
    for skill in skill_dirs:
        skill_file = os.path.join(root, "skills", skill, "SKILL.md")
        if not os.path.isfile(skill_file):
            continue
        for line in open(skill_file, encoding='utf-8').read().splitlines():
            m = POINTER_RE.match(line.strip())
            if m:
                resolved = f"skills/{skill}/{m.group(1)}"
                pointer_targets[resolved] = pointer_targets.get(resolved, 0) + 1

    e_fail = False
    for ref in new_refs:
        count = pointer_targets.get(ref, 0)
        if count == 0:
            fail(f"[e] dangling reference (zero conforming pointers): {ref}")
            e_fail = True
        elif count > 1:
            fail(f"[e] duplicate pointers to {ref}: {count} matches")
            e_fail = True

    for dest, count in sorted(pointer_targets.items()):
        if dest not in new_refs and not os.path.isfile(os.path.join(root, dest)):
            fail(f"[e] dangling pointer: targets nonexistent reference file {dest}")
            e_fail = True

    if not e_fail:
        info(f"[e] all {len(new_refs)} cycle-introduced reference files reachable from exactly one conforming pointer")

    return ok, out


def print_block(title, ok, out):
    print(f"=== {title} ===")
    for line in out:
        print(line)
    print("ALL CHECKS PASSED" if ok else "CHECKS FAILED")
    print()


# ---------------------------------------------------------------------------
# self-test fixture construction
# ---------------------------------------------------------------------------

def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def git_init_commit(repo, message):
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "fixture@example.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "fixture"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True)
    return r.stdout.strip()


BASELINE_SKILL = """---
name: alpha
description: fixture skill for R7 self-test
---

# Alpha (fixture)

## Core
PINNED: this exact clause must never be weakened. enforces: TEST1

## Contract
<!-- moved-block: alpha/v1 -->
{"fixture": "row1"}
<!-- end-moved-block -->

## Compressible
This is a long sentence that will be compressed later for the fixture test.
Extra line for a1 injection test.
Extra line for b1 injection test.
"""


def build_clean_fixture(tmp_root):
    """One committed baseline + uncommitted R10-compliant edits, mirroring the
    real cycle's own state (U6 edits are uncommitted against the f2efda9 baseline)."""
    repo = os.path.join(tmp_root, "repo")
    os.makedirs(os.path.join(repo, "skills", "alpha"), exist_ok=True)
    write(os.path.join(repo, "skills", "alpha", "SKILL.md"), BASELINE_SKILL)
    baseline_sha = git_init_commit(repo, "baseline")

    # Uncommitted current state: move the Contract block, compress one sentence,
    # leave the PINNED clause and the two "extra line" markers untouched (for now).
    current_skill = """---
name: alpha
description: fixture skill for R7 self-test
---

# Alpha (fixture)

## Core
PINNED: this exact clause must never be weakened. enforces: TEST1

## Contract
When testing the alpha contract, read references/contract.md and follow it before proceeding.

## Compressible
This is a shorter sentence for the fixture test.
Extra line for a1 injection test.
Extra line for b1 injection test.
"""
    write(os.path.join(repo, "skills", "alpha", "SKILL.md"), current_skill)
    write(os.path.join(repo, "skills", "alpha", "references", "contract.md"),
          '<!-- moved-block: alpha/v1 -->\n{"fixture": "row1"}\n<!-- end-moved-block -->\n')

    inventory = """# Fixture disposition inventory

| # | Source baseline line | Classification | Original baseline text | Replacement / destination | Rationale | reviewer-verdict |
|---:|---|---|---|---|---|---|
| 1 | `skills/alpha/SKILL.md:12` | `moved` | `<!-- moved-block: alpha/v1 -->` | `moved verbatim to skills/alpha/references/contract.md` | fixture | pending |
| 2 | `skills/alpha/SKILL.md:13` | `moved` | `{"fixture": "row1"}` | `moved verbatim to skills/alpha/references/contract.md` | fixture | pending |
| 3 | `skills/alpha/SKILL.md:14` | `moved` | `<!-- end-moved-block -->` | `moved verbatim to skills/alpha/references/contract.md` | fixture | pending |
| 4 | `skills/alpha/SKILL.md:17` | `compressed` | `This is a long sentence that will be compressed later for the fixture test.` | `This is a shorter sentence for the fixture test.` | fixture | pending |
"""
    write(os.path.join(repo, "inventory.md"), inventory)
    write(os.path.join(repo, "pins.json"),
          json.dumps([{"name": "alpha PINNED clause", "path": "skills/alpha/SKILL.md", "ranges": [[9, 9]]}]))
    # Track (stage) every uncommitted fixture file so `git diff <baseline>` — which
    # compares baseline to the working tree — can see the new reference file. An
    # untracked file is invisible to `git diff` regardless of its content; the real
    # cycle's own new reference files are tracked (already committed by U6), so the
    # fixture must mirror tracked status, not commit status.
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    return repo, baseline_sha


def copy_fixture(clean_repo, tmp_root, name):
    dest = os.path.join(tmp_root, name)
    shutil.copytree(clean_repo, dest)
    return dest


def read_file(repo, rel):
    return open(os.path.join(repo, rel), encoding="utf-8").read()


def write_file(repo, rel, content):
    write(os.path.join(repo, rel), content)


SELF_TEST_CASES = []


def case(name, expect_ok, diagnostic_substring, mutate):
    SELF_TEST_CASES.append((name, expect_ok, diagnostic_substring, mutate))


def mutate_a1(repo):
    skill = read_file(repo, "skills/alpha/SKILL.md")
    skill = skill.replace("Extra line for a1 injection test.\n", "")
    write_file(repo, "skills/alpha/SKILL.md", skill)


def mutate_b1(repo):
    skill = read_file(repo, "skills/alpha/SKILL.md")
    skill = skill.replace("Extra line for b1 injection test.\n", "")
    write_file(repo, "skills/alpha/SKILL.md", skill)


def mutate_b2(repo):
    inv = read_file(repo, "inventory.md")
    inv = inv.replace(
        "| 4 | `skills/alpha/SKILL.md:17` | `compressed` |",
        "| 4 | `skills/alpha/SKILL.md:17` | `reworded` |",
    )
    write_file(repo, "inventory.md", inv)


def mutate_b3(repo):
    inv = read_file(repo, "inventory.md")
    inv += "| 5 | `skills/alpha/SKILL.md:12` | `compressed` | `<!-- moved-block: alpha/v1 -->` | `duplicate row` | fixture | pending |\n"
    write_file(repo, "inventory.md", inv)


def mutate_c(repo):
    write_file(repo, "skills/alpha/references/contract.md", "STUB\n")


def mutate_d(repo):
    skill = read_file(repo, "skills/alpha/SKILL.md")
    skill = skill.replace(
        "PINNED: this exact clause must never be weakened. enforces: TEST1",
        "PINNED: this exact clause must nvr be weakened. enforces: TEST1",
    )
    write_file(repo, "skills/alpha/SKILL.md", skill)


def mutate_e1(repo):
    skill = read_file(repo, "skills/alpha/SKILL.md")
    skill = skill.replace(
        "read references/contract.md and follow it before proceeding.",
        "read references/missing.md and follow it before proceeding.",
    )
    write_file(repo, "skills/alpha/SKILL.md", skill)


def mutate_e2(repo):
    skill = read_file(repo, "skills/alpha/SKILL.md")
    skill += "\nWhen testing the alpha contract a second time, read references/contract.md and follow it before proceeding.\n"
    write_file(repo, "skills/alpha/SKILL.md", skill)


case("a1-extra-deleted-line-flagged-via-live-diff", False, "[b] unclassified removed line: skills/alpha/SKILL.md", mutate_a1)
case("b1-unclassified-deleted-line", False, "[b] unclassified removed line: skills/alpha/SKILL.md", mutate_b1)
case("b2-out-of-set-classification", False, "[b] out-of-set classification 'reworded'", mutate_b2)
case("b3-duplicate-conflicting-row", False, "[b] duplicate/conflicting rows for skills/alpha/SKILL.md:12", mutate_b3)
case("c-token-stubbed-reference-file", False, "[c] moved block not found (normalized) at destination", mutate_c)
case("d-one-word-mutated-r5-clause", False, "[d] R5 pin mismatch: 'alpha PINNED clause'", mutate_d)
case("e1-dangling-pointer", False, "[e] dangling reference (zero conforming pointers): skills/alpha/references/contract.md", mutate_e1)
case("e2-duplicate-pointer", False, "[e] duplicate pointers to skills/alpha/references/contract.md: 2 matches", mutate_e2)


def self_test():
    overall_ok = True
    with tempfile.TemporaryDirectory(prefix="r7-self-test-") as tmp_root:
        clean_repo, baseline_sha = build_clean_fixture(tmp_root)

        pins = json.load(open(os.path.join(clean_repo, "pins.json")))
        pins = [(p["name"], p["path"], [tuple(rg) for rg in p["ranges"]]) for p in pins]

        print("--- control: clean fixture (invariance side) ---")
        ok, out = run_checks(clean_repo, baseline_sha, os.path.join(clean_repo, "inventory.md"), pins)
        print_block("clean fixture", ok, out)
        if not ok:
            print("FAIL: self-test harness error — the clean (unmutated) fixture must pass all five checks")
            overall_ok = False

        for name, expect_ok, diagnostic, mutate in SELF_TEST_CASES:
            case_repo = copy_fixture(clean_repo, tmp_root, name)
            mutate(case_repo)
            ok, out = run_checks(case_repo, baseline_sha, os.path.join(case_repo, "inventory.md"), pins)
            print_block(name, ok, out)
            joined = "\n".join(out)
            passed_expectation = (ok == expect_ok) and (diagnostic in joined)
            if not passed_expectation:
                print(f"SELF-TEST FAIL: {name} did not produce the expected outcome "
                      f"(expected ok={expect_ok}, diagnostic containing {diagnostic!r}; "
                      f"got ok={ok})")
                overall_ok = False
            else:
                print(f"SELF-TEST OK: {name} correctly caught with diagnostic {diagnostic!r}")
            print()

    return overall_ok


if MODE == "self-test":
    result = self_test()
    print()
    print("SELF-TEST SUMMARY: " + ("ALL 8 INJECTIONS CAUGHT, CONTROL CLEAN" if result else "FAILED"))
    sys.exit(0 if result else 1)
else:
    ok, out = run_checks(ROOT, BASELINE, INVENTORY, DEFAULT_PINS)
    print_block(f"HEAD run (baseline {BASELINE})", ok, out)
    sys.exit(0 if ok else 1)
PYEOF
