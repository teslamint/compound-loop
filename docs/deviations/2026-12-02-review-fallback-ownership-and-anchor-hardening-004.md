---
schema: deviation/v1
title: Decide and the probe anchor consult owned bytes instead of caller-editable ledger copies
date: 2026-12-02
status: proposed
---

# Decide and the probe anchor consult owned bytes instead of caller-editable ledger copies

## Original contract

Spec `docs/specs/2026-09-07-review-fallback-and-probe-gates-design.md` and
plan `docs/plans/2026-09-07-001-feat-review-fallback-and-probe-gates-plan.md`
require, in outline:

- R3 (monotonic guard): `decide` verifies the publisher journal owns the
  result path at that digest and "applies the guard to those bytes"; an
  adopted finding dropped or downgraded blocks with `manifest-shrink`.
- Invalidation compares the record's `pr_head`; no caller-supplied value may
  decide the outcome.
- Probe attribution (R3) anchors a unit's commits through "its report or its
  ledger `units:` entry", and any attributed commit ancestral to a
  prerequisite's `subject_head` yields `late`.
- Published probe records inherit the publisher's timeliness guarantee: the
  stamp cannot be relabelled after publication.
- The implementing gate is "Step **1a. Prerequisite gate**, between Brief
  and Dispatch", and its step 3 reads: "`missing` → run `probe-gate.py
  record --probe P<N> ...`, which executes the command itself, publishes the
  record through the packaged publisher, and writes `<ts> implement: probe
  P<N> outcome=<o> evidence=<path> head=<sha> host=<host>`; then re-run
  `check`." A unit counts as dispatched once a `briefs/U<N>-brief*.md`
  target is owned.

Self-review fixture 3 promises that a post-publish severity edit to the
adoption artifact yields `manifest-digest-unowned` before any fingerprint
comparison. The plan enumerates the eight `check` statuses including
`invalid`.

## Discovered contradiction

Counterexamples reproduced by final branch reviews `final:branch:1` (points
1–6), `final:branch:2` (points 7–10), and `final:branch:3` (points 11–14)
against artefacts jointly believed immutable:

1. `decide` read `source_adoption_path` straight from disk. Editing severity,
   dropping a finding, or emptying the list after `adopt` turned a violating
   lane into `local-fallback`, defeating the very guarantee the guard exists
   for. `source_adoption_sha256` stayed `null` and was never consulted.
2. Classification honoured only the caller-built `local.pr_head`. Keeping a
   head-A event and adoption while presenting a head-B `local` and fetched
   head satisfied the gate, because `adoption.pr_head` and
   `event.reviewed_head` were never compared with the fetched head.
3. Although the owned result digest was checked, the guard drew its inventory
   from the ledger's caller-editable `finding_inventory`. A clean owned body
   plus a hand-expanded ledger invented credit.
4. `parse_adapter_output` stamped every `rule_id` as `null`, so two adapter
   findings sharing one `path`/`line` received one fingerprint. Ordinary
   adapter output therefore met the contract's prohibition on duplicate
   fingerprints, and a conformingly deduplicated lane could never satisfy
   `manifest-shrink`'s multiplicity check: a permanent false block. The same
   defect motivated deferred row `adoption-fingerprint-vs-existing-contract-wording`,
   which observed that lane fingerprints obeying `merge-pipeline.md:47` never
   equalled the adoption key.
5. Attribution mined every forty-character-hexadecimal-looking token from report
   prose. Seven-character SHAs escaped (missed `late`), while a report merely
   citing its base-before-unit — often equal to `subject_head` — manufactured
   `late`. Arbitrary prose cannot distinguish "cited base" from "landed
   commit", so widening the regex only worsens the false positives.
6. `latest_record` read frontmatter without verifying `sha256(file)` against
   the journal. Relabelling `late_for` flipped `late` to `pass`.
7. The fix for point 3 checked only the count of the `review-body/v1`
   manifest's rows. A header listing every adopted row at its adopted
   severity over a body that downgraded every row to P3, or named unrelated
   fingerprints, still returned `local-fallback`; the reviewer's verdict was
   never compared.
8. `decide` never compared the owned result header's `event_id` and
   `reviewed_head` with the event and the fetched head. An event for head B
   whose ledger `result_path`/`result_sha256` named event 1's owned head-A
   result returned `local-fallback`.
9. The fix for point 4 used `rule_id = "adoption-<ordinal>"`, a position in
   one adapter run. Head A's Alpha and Beta, neither carrying a line hint,
   were `adoption-1` and `adoption-2`; after Alpha was fixed, head B's Beta
   became `adoption-1`, Alpha's fingerprint, so Alpha's `fixed` disposition
   could answer for an open Beta.
10. The fix for point 5 stopped parsing a commits clause at the first token
    that did not resolve and dropped the left token of a range whose `..`
    carried spaces. `commits deadbee, <pre-probe code>`, `commits b .. c`,
    `commits c...c`, and `commits HEAD~0` all attributed nothing, and the
    gate returned `pass` without a diagnostic. A tampered record that no unit
    lists as a prerequisite also escaped its owner's audit row altogether,
    leaving the owner row still `pass`.
11. `decide` used the event's `source_adoption_path` only when it was
    non-null and otherwise fell back to the caller-built
    `local.adoption_path`, skipping the event digest check when
    `source_adoption_sha256` was `null`. With adoption 1 (findings A and B)
    and a same-head rerun adoption 2 (B only), a lane result that dropped A
    returned `local-fallback` once the event's binding was nulled and
    `local.adoption_path` named adoption 2. `decide` also never checked the
    event's kind, so a `final:branch:N` event with an owned result on the
    fetched head plus a zero-findings adoption returned `local-fallback`
    although no external-cli lane reviewed that adoption.
12. The fix for point 10 ended the commits list silently at the first prose
    item, discarding the commits inside it. `commits <post>, <pre> and
    <pre2>, review clean` and `commits <post>, <pre> (fixup)` attributed only
    the post-probe commit and returned `pass` with no `reason`.
13. The Step 1a remedy for a damaged probe record ("run `record` again")
    cannot run: the publisher refuses every publication while any owned
    final fails its digest (`artifact ownership: owned final invalid …`), so
    `record` exits 2 and the unit stays `invalid`.
14. The result header's `body_bytes`/`body_sha256` were checked only when
    present, and the ledger's spelling of an object fingerprint was
    unspecified: the nested and flow YAML mappings both false-blocked with
    "the ledger inventory disagrees with the journal-owned result bytes".

Counterexamples from PR #49 review round 1 (CodeRabbit review 6145341886 at
`7e33303`):

15. Brief, then gate: the spec's order publishes the brief before Step 1a.
    For a fresh unit with no probe record, `check` returns `missing`,
    `record` sees the owned brief, counts the unit as dispatched, stamps it
    into `late_for`, and the re-run `check` returns `late`. Every normal
    first dispatch with missing evidence needed a deviation addendum
    (reproduced: `brief-after-probe` order brief -> missing -> record ->
    `late`).
16. `--input` checked `Path.is_file()` before recognising inline JSON. On
    CPython 3.9 and 3.10 a token longer than the file-name limit raises
    `OSError` (`ENAMETOOLONG`; errno 63 on this macOS host) and `decide`
    exits with a traceback instead of a decision.
17. `UNIT_RE` accepted only `U<digits>`. A split unit `## U7a:` was not a
    unit: its `Probes:` attached to the previous unit, `check --unit U7a`
    was unknown, the evidence shape `evidence/U7a/...` failed `validate`,
    and `Unit 7b: complete` lines never matched.
18. A closing fence was any run of the opening character at least as long;
    `~~~text` inside an open `~~~markdown` block closed it, and the real
    closing `~~~` then opened a fence that `validate` reported unclosed.
19. `latest_record` hashed the probe record but never its `raw_output`.
    Editing `probe-P1-1.raw.txt` after publication left `check` at `pass`.
20. `record` publishes the record, then appends the ledger line. A run
    interrupted between the two left an owned `match` record that `check`
    counted as `pass` with no ledger line.
21. `adopt` discarded the adapter's stdout and stderr on timeout; the raw
    evidence held only the timeout note.
22. `decide` compared the event row's `source_adoption_path` and
    `source_adoption_sha256` with the journal only as they stand now. With
    two owned adoptions on one head, A (two findings) and B (one finding),
    rebinding the row from A to B while the lane result still listed both
    returned `local-fallback`, and A's finding left the gate. The adoption
    and its evidence record carry no event identity, so no field in them
    can show which adoption the event was allocated against.
23. The final branch review ran `audit --all` unconditionally, which a
    bare-prompt run cannot do (no plan), and named no rule for an `audit`
    that exits nonzero or prints no parseable rows.
24. The plan-review mandate required a `Probes:` entry but not that a
    dependent unit list it in `Prerequisites:`; a dependent unit without
    that line passes the gate with no evidence.

Counterexamples from final branch review `final:branch:6` (`6335789`):

25. `bind` never read the event row or the journal's result ownership. An
    event completed against adoption A without a binding, its row rebound
    to same-head adoption B, then `bind --adoption B` exited 0, and
    `decide` returned `local-fallback` with A's extra finding out of the
    gate. `decide`'s missing-binding `next` told the caller to run that
    `bind`. Checking the row's `state: started` cannot help: the attacker
    edits the same row, so flipping `state` to `started` for the `bind`
    and back to `complete` afterwards still launders.
26. The dispatched definition counted `current_unit == U<N>`.
    `progress-schema.md` defines it as the implement-phase counter, and
    ledgers set it on entering a unit, before Step 1a. With `current_unit:
    U3` and no brief, `check` returned `missing`, `record` stamped
    `late_for: [U3]`, and the re-run `check` returned `late`, the defect
    Resolution item 7 meant to remove.

Ruling from final branch review `final:branch:7` (`b2154cf`):

27. Neither `bind` nor `decide` compared the bound adoption with the other
    journal-owned adoptions on its `pr_head`. Adoption A reported a P1 and
    a P0; a same-head rerun B reported only the P0. A started row bound to
    B, `bind`, a lane result covering B, and the completed row yielded
    `local-fallback`, and the P1 never reached the gate. Shipping Step 7
    step 5 binds the adoption `adopt` printed, which after a rerun is the
    newest one, so the honest path reaches this with no ledger edit. Rule
    IDs are content-derived and stable across adoptions, so the dropped
    finding is identifiably the same finding. Binding the newest owned
    adoption, or the one the run's evidence record names, both select B and
    do not close it. Ruled a real hole against SC 7a ("Findings survive
    adoption"), not outside the threat model; forging an adoption through
    the publisher stays out of model.

Counterexamples from PR #49 review round 2 (CodeRabbit review 6151982649
at `185bfe9`):

28. `parse_plan` compared the whole line with `Probes:`, so the header
    exactly as the plan-schema templates print it (`Probes:` followed by
    `# optional; this unit owns each listed probe`) was not a header. The
    block was skipped and a dependent `Prerequisites: P1` failed
    `validate` as dangling. A `Prerequisites:` line before the first unit
    was dropped silently, so `audit --all` on a plan with no unit headers
    exited 0 with no rows.
29. `latest_record` never compared a record with the probe's current
    declaration. After the plan's `expected:` changed, the `match` record
    taken under the old value still made `check` return `pass`.
30. `check` rated only `Prerequisites:` entries, and `audit` skipped an
    owned probe with no record and never read the outcome of one it had.
    A unit that owned a probe and listed no prerequisites passed with the
    probe unrecorded, failed, or contradicted, although the spec states
    that the owning unit implicitly lists its own probes.
31. With two wait lines on the current head, `decide` fell through to the
    stuck branch before it read their age. A second `decide` one second
    after the second wait line returned the adapter cue instead of `wait`.
32. `adoption_rule_id` hashed the finding line including `severity`. The
    same finding regraded from `major` to `critical` on a same-head rerun
    got a new `rule_id`, so `covers` found no match and the upgrade
    blocked with `manifest-shrink`.

Together these defeated every stated assurance while all headline tests were
green: the guarantees rested on artefact properties the readers never read.

## Resolution

Normative for this loop:

1. **Adoption ownership precedes parsing.** The event alone selects the
   adoption. Require the event's `kind` to be `standalone` and its `subject`
   to be `external-cli`, and require non-null `source_adoption_path` and
   `source_adoption_sha256`; a caller-built `local.adoption_path`, when
   supplied, must equal the bound path and is never used in its place. After
   confining the bound path to the run scope, require its journal key to
   exist, its SHA-256 to equal the journal digest, and that digest to equal
   the event's `source_adoption_sha256`. Violations return `blocked` /
   `manifest-digest-unowned` before any finding comparison, fulfilling
   self-review fixture 3; the wrong kind's `next` is "the event is not a
   standalone external-cli review; dispatch one bound to the adoption
   artifact" and a missing binding's is "the event must bind
   source_adoption_path and source_adoption_sha256 to the adoption
   artifact". The producer is shipping Step 7 step 5: in the same ledger
   edit that allocates the started `standalone:external-cli:<ordinal>` row,
   it sets `source_adoption_path` to the `adoption` path `adopt` printed and
   `source_adoption_sha256` to that path's digest under `owned` in the
   publisher journal `<artifact_root>/.phase-artifact-ownership.json` (key:
   the path without the `<artifact_root>/` prefix), which equals
   `shasum -a 256` of the published file. `progress-schema.md` marks both
   fields required on `standalone:external-cli` events, and reviewing's
   `external-cli` mode validates the path and digest the event row binds.
2. **Heads are welded.** The owned result header must name this event:
   `header.event_id` other than the event's `id` returns `blocked` /
   `manifest-digest-unowned` with `result_event_id` disclosed, and
   `header.reviewed_head` other than the fetched `pr_head` returns `stale`
   with `result_pr_head` disclosed. Having loaded the owned adoption, require
   `adoption.pr_head == fetched pr_head == event.reviewed_head`. Drift returns
   `stale` with all three values disclosed (`reviewed_pr_head`,
   `event_pr_head`, `pr_head`), directing re-entry on the fetched head. A
   review of another head can never certify this one.
3. **Bytes govern.** Parse the owned result as a `review-result/v1` header line
   plus a `review-body/v1` manifest line that starts the body. The header must
   carry both `body_bytes` and `body_sha256`; a header missing either is
   malformed. Each must equal the length or SHA-256 of the bytes after the
   header line. Reduce the header inventory and the manifest's `findings` to
   fingerprint/severity multiplicities and require them equal. Then reduce
   the ledger inventory the same way and require it equal to the header's:
   the comparison is by fingerprint/severity multiplicity only, so row order
   and each row's `source` are not compared. The ledger spells an object
   fingerprint as one inline JSON object
   (`- fingerprint: {"path":…,"line":…,"rule_id":…}`), the form recorded in
   `skills/release-loop/references/progress-schema.md`; a nested YAML block
   mapping or a YAML flow mapping is refused with `next` "spell each object
   fingerprint in the ledger finding_inventory as one inline JSON object".
   Any mismatch returns `blocked` / `manifest-digest-unowned` with a `next`
   naming the failed comparison; the guard's severity pool comes from the
   owned rows only.
4. **Identity derives from content.** Each adopted finding receives
   `rule_id = "adoption-<h>"`, where `<h>` is the first 16 hexadecimal
   characters of the SHA-256 of the finding line's JSON object, without
   its `severity` key, re-serialised with sorted keys and no whitespace.
   Lines within one adapter run that are identical apart from `severity`
   take `adoption-<h>-2`, `adoption-<h>-3`, and so on in output order. The same finding line keeps its fingerprint across adoptions, and
   different finding lines receive different fingerprints, so a later
   adoption never reuses an earlier finding's fingerprint. The merge
   pipeline honours that component verbatim (§§2, 7), so coincidence in path
   and line no longer erases distinct findings, while honest omission or
   downgrade still trips `manifest-shrink`. A finding whose adapter text
   other than `severity` changes between runs receives a new fingerprint. A
   regraded finding keeps its fingerprint, so `covers` compares the grades:
   an upgrade (P1 to P0) passes and a downgrade (P0 to P1) blocks with
   `manifest-shrink`.
5. **Ledger attribution, base excluded, fail closed.** Anchoring harvests the
   commits clause of `Unit <N>: complete` lines from the progress ledger only.
   The clause runs to `)`, `;`, or the first comma-separated item that is
   prose. Items may be single revisions, comma lists, or `A..B` ranges in
   either orientation with optional whitespace around `..`; abbreviated
   revisions resolve through `git rev-parse`, ranges expand through
   `git rev-list` from the older to the newer tip, and the older base never
   contributes. An item that is not hexadecimal (a symbolic ref such as
   `HEAD~0`), an `A...B` range, or a revision that does not resolve is skipped
   while the remaining items still attribute. A prose item that ends the list
   is checked too: when it, or any later text before `;` or `)`, contains a
   hexadecimal word of 4–40 characters, the commits it names would drop out
   unseen, so a problem is recorded. An all-hexadecimal English word such as
   `added` or `faced` in that position also records one; that prose belongs
   after `;`. When any item is skipped, the prose
   terminator still names a revision, the clause names no commit, or the
   completion line carries no commits clause,
   `check` and `audit` report the unit `invalid` with a `reason` quoting the
   clause. Only a unit that lists `Prerequisites:` consults its anchor. Report
   prose confers no attribution — reports may still inform humans but cannot
   testify to unit ownership.
6. **Records attest themselves.** `latest_record` returns a damaged marker
   unless the record file is a regular non-symlink whose SHA-256 equals the
   journal digest; `check` and `audit` then report prerequisite status
   `invalid` (highest precedence) with a `reason` naming the probe and the
   failed check, so a doctored `late_for` or `outcome` cannot buy a pass. In
   `audit`, a damaged record of a probe the unit owns is listed in the row's
   `owner_invalid` field and sets the row `invalid` rather than letting the
   damage slip past the row. Because the publisher refuses every publication while
   an owned final is damaged, `record` cannot publish a new attempt; the
   `reason` therefore ends "restore <record path> to sha256 <journal
   digest>, then rerun the gate", and the implementing Step 1a remedy is to
   put the original bytes back at that path (checked with `shasum -a 256`),
   or to block with `probe-record-damaged` when they cannot be recovered. The
   journal is never edited, and the publisher's global check is unchanged.
7. **Gate before brief.** Implementing Step 1 writes the brief to
   `<artifact_root>/.tmp/U<N>-brief.tmp` only; Step 1a runs next, and the
   brief is published to `briefs/U<N>-brief.md` only when `check` returns
   `pass` (or when the plan has no `Probes:`). A fresh unit therefore runs
   `missing` -> `record` -> `check` = `pass`, and the brief published
   afterwards does not change that. The shared dispatched definition
   drops `current_unit` (point 26): a unit counts as dispatched when the
   journal owns a `briefs/U<N>-brief*.md` or `reports/U<N>-report*.md`
   target, or the Log carries `Unit <N>: complete` or `implement: U<N>
   dispatched`. A resumed unit with any of those still gets `late` for
   evidence recorded now; `current_unit` alone never does. Ledgers that
   already set `current_unit` need no migration: their dispatched units
   carry a brief, report, completion line, or dispatch line, and the live
   loop's `audit --all` is unchanged (U1–U4 `pass`, U5/U6 `unbriefed`
   through their dispatch lines, addendum 002). This also departs from the
   plan's U1 `dispatched(unit)` definition and its `unbriefed` edge fixture
   (`current_unit: U3`); the harness's `unbriefed` case now uses a dispatch
   line. This
   narrows the spec's "between Brief and Dispatch" order (Original
   contract): the brief is written before the gate and published after it.
8. **Inline JSON first.** `load_payload` treats a token whose `lstrip()`
   starts with `{` as inline JSON before any filesystem call; any other
   token must name a readable file.
9. **Split unit IDs.** Units are `U<digits>` with an optional lowercase
   letter (`U7a`, `U7b`) in headings, evidence paths, `Unit <N>: complete`
   lines, and audit order (`U7` < `U7a` < `U7b` < `U8`).
10. **Closing fences.** A closing fence run may be followed only by spaces
    or tabs; a run with an info string inside an open block is content.
11. **Raw output attests too.** After the record digest check,
    `latest_record` requires the record's `raw_output` to be a
    journal-owned key in the run scope, a regular non-symlink file whose
    SHA-256 equals the journal digest and the record's `artifact_digest`.
    Otherwise the prerequisite is `invalid` with a `reason` naming the
    failed check and, for a damaged raw file, the path and digest to
    restore.
12. **Ledger line required.** An attempt counts only when the ledger
    carries `implement: probe P<N> attempt=<n> outcome=<o> evidence=<path>`
    matching the record. Otherwise the prerequisite is `invalid` with
    `reason` "ledger has no implement: probe … line; rerun record --probe
    P<N> to append that line, then rerun the gate". Rerunning `record` for
    that probe appends only the missing line from the record's own
    `outcome` and `subject_head`, publishes nothing, and prints the same
    JSON with `"recovered": true`.
13. **Timeout keeps evidence.** On an adapter timeout `adopt` keeps the
    captured stdout and stderr (bytes decoded as UTF-8 with replacement) in
    the published raw output, followed by the timeout note; the outcome
    stays `failed` and no adoption is published. A test-only
    `EXTERNAL_REVIEW_STATE_TEST_ADAPTER_TIMEOUT`, honoured only with the
    existing clock allowance, shortens the timeout for the harness.
14. **Allocation binding.** Of the two designs offered (match the adoption
    to its evidence record, or publish a binding at allocation) only the
    second is sound: the adoption and its evidence record never name an
    event, so both A and B agree with their own records and a rebound row
    still passes. A new `external-review-state.py bind --event-id
    standalone:external-cli:<n> --adoption <path>` publishes, through the
    packaged publisher, the immutable
    `evidence/ship/bindings/standalone-external-cli-<n>.json` holding the
    event ID, the adoption path, and its journal digest; shipping Step 7
    step 5 runs it in the allocation step. `decide` requires that binding to
    be journal-owned, byte-intact, and equal to the row's
    `(id, source_adoption_path, source_adoption_sha256)`. Missing:
    `manifest-digest-unowned`, `next` "the event lacks its allocation
    binding; discard it and run the review as a new event, running
    external-review-state.py bind before dispatch" (point 25: a completed
    event cannot be bound after the fact). Edited:
    "the allocation binding no longer matches its journal digest".
    Different: "the event's adoption binding differs from the binding
    published at allocation". The publisher refuses to overwrite an owned
    target with different bytes, so a second `bind` for the same event to
    another adoption fails.
15. **Conditional, fail-closed audit.** The final branch review runs `audit
    --all` only when the approved plan carries `Probes:` or
    `Prerequisites:`. An `audit` that exits nonzero, prints no row, prints
    a row that does not parse as the documented JSON, or reports a status
    outside the eight-value set blocks with `probe-gate-unusable` and never
    records `clean`. `validate` and `audit` also reject a `Prerequisites:`
    line outside any unit ("line <n>: Prerequisites line outside a unit",
    exit 2), as they already rejected a `Probes:` block there.
16. **Probe ownership in plan review.** The plan-review mandate also
    requires that a probe whose evidence a later unit depends on is owned
    by an earlier unit and listed in the dependent unit's
    `Prerequisites:`. The plan schema now states that `record` refuses
    exit 0 with empty stdout and stderr (exit 2, nothing published), which
    `record` already did.
17. **Bind proves allocation from the journal.** The row is
    caller-editable, so `bind` never trusts its `state`. It exits 2 and
    publishes nothing unless the row exists ("allocate the started <id>
    row before bind"), has kind `standalone` and subject `external-cli`,
    and binds exactly the supplied adoption's canonical path and journal
    digest. It also refuses ("the event already has a published result;
    bind runs only at allocation, so run the review as a new event") when
    the row's `result_path`, scoped to the run, is journal-owned, or when
    any journal-owned file's first line is a `review-result/v1` header
    whose `event_id` names the event, so nulling `result_path` does not
    help. A binding already owned for the event with other bytes is
    refused by name; before a result for the event is owned, and while no
    later same-head adoption exists that the bound one fails to cover, the
    same bytes again succeed (once a result is owned, the result check runs
    first and exits 2; once such an adoption exists, item 18 refuses). Fixtures now allocate
    the started row, run `bind`, and only then publish the lane result and
    complete the row, as shipping Step 7 step 5 orders.
18. **Same-head adoption dominance (point 27).** Shared by `decide` and
    `bind`: every journal-owned `evidence/ship/*-adoption.json` other than
    the bound one is verified against its journal digest; those whose
    `pr_head` equals the bound adoption's `pr_head` must each be covered by
    the bound adoption's findings, by fingerprint at an equal-or-higher
    severity rank with multiplicity (the same check `decide` applies to
    the lane inventory, now one helper). An uncovered sibling: `blocked` /
    `manifest-shrink`, `next` "the bound adoption omits or downgrades a
    finding of same-head adoption <path>; run the review as a new event
    bound to an adoption that covers it". A damaged sibling: `blocked` /
    `manifest-digest-unowned`, `next` "same-head adoption candidate <path>
    no longer matches its journal digest". `bind` exits 2 with the cause
    and the same text and publishes nothing. `decide` runs it after the
    head checks, so a stale event stays `stale`. Shipping Step 7 step 5
    routes a `bind` refusal with either cause: it logs `decision=blocked`
    with the cause, never dispatches the row, and either allocates a new
    event bound to an owned same-head adoption that covers the others, or,
    when no adoption covers the others, offers the waive/stop menu (under
    `--auto`, blocks with the cause). `local.adoption_path` must equal the
    adoption the bound event names. Step 6 routes the same causes from
    `decide` the same way.
19. **Template header.** A `Probes:` line is a header when the text before
    any `#` is exactly `Probes:` at column 0, as `Prerequisites:` already
    was; bare `Probes:` is unchanged.
20. **Records match the declaration.** A probe record counts only when its
    `owner`, `command`, and `expected` equal the current plan declaration
    (`command` is `procedure` for a procedure probe), and, only when the
    record's `outcome` is `unavailable` and its `fallback_used` is `true`,
    its `fallback` equals the current declaration too. `record` writes the
    declared `fallback` (stripped) into every record, and writes
    `steps_sha256` (SHA-256 of the declared steps joined by newlines) for
    a procedure probe, and a procedure record without that field, or with
    one that differs from the current steps, is drift: the record cannot
    testify to steps it never digested. A command probe's steps are not
    involved. Symmetrically, a qualifying fallback record without a
    `fallback` field, or with different text, is drift named `fallback`;
    a record with any other outcome is never compared on fallback.
    Otherwise the probe is `invalid` with
    `reason` "<P>: recorded <fields> differ(s) from the current plan
    declaration; rerun record --probe <P> to publish a new attempt under
    the current declaration, then rerun the gate". Rerunning `record`
    publishes the next attempt, which `check` then reads. Implementing Step
    1a's `invalid` paragraph names this as a fifth cause.
21. **Owners rate their own probes.** `check` and `audit` rate every probe
    a unit owns as an implicit prerequisite and list each in a new `owned`
    array on the row (same entry shape as `prerequisites`): no record is
    `missing`, and `failed`, `contradiction`, and fallback-less
    `unavailable` give the owner that status. A dispatched owner with an
    unrecorded probe is therefore `missing` in `audit` and blocks `clean`.
    An owned probe obeys `late_for` exactly as a listed prerequisite does:
    a record whose `late_for` names the owner makes the owner `late`,
    because the owner recorded its implicit prerequisite after its own
    brief, report, completion line, or dispatch line existed. A fresh unit
    records its owned probes before its brief, so it reaches `pass`. The
    git anchor stays dependent-scoped, so the anchor alone never makes an
    owner `late`. `owner_stamped` is withdrawn as redundant — the `owned`
    entries now carry the `late` status themselves — and `owner_invalid`
    still lists owned entries whose status is `invalid` (damage or
    declaration drift).
22. **Second wait lasts its interval.** `decide` checks the age of the
    latest wait line on the current head before the attempt count. Younger
    than 60 s: `wait`, no new line, even at `attempts == 2`. Only after 60
    s does it fall through to the stuck branch, still appending nothing.
23. **Severity-free identity.** See item 4.
24. **Owners honor `late_for` (USER ruling).** The sealed plan's
    `late_for` consumption note in its Architecture notes chose reading B:
    only a unit that lists the probe in `Prerequisites:` reacts to
    `late_for`, so an owner is never `late` for its own probe. Its stated
    reason was that the gate ran after the Brief, so every fresh owner
    looked late. The gate-before-brief resolution moved the gate before the Brief, and
    that premise no longer holds. CodeRabbit raised the consequence on PR
    #49 round 2 (thread r4770483761, owner enforcement). The USER ruled `block`,
    directing adherence to the design's "Late detection" rule: `late`
    for every unit named in a prerequisite record's `late_for`, with the
    owning unit implicitly listing its probes. Accordingly an owned record
    whose `late_for` names the owner makes the owner `late`. Only the git
    anchor stays dependent-scoped ("for each dependent unit"); it is
    never applied to owned entries. `owner_stamped` is removed, and
    `owner_invalid` remains. This knowingly departs from the sealed plan's
    reading-B ruling, under the USER ruling recorded here. The superseded
    sealed-plan text is its S7 row (plan line 129), the U1 `Produces:`
    ownership sentence (line 152), the `owner-stamped-not-late` edge case
    (line 163), the Acceptance case list (line 188), the U2 `Produces:`
    Step 1a sentence (line 224) and the T4 matrix row (line 430); this item
    replaces them with the cases `owner-stamped-late`,
    `owner-recorded-before-brief-passes`, and
    `owner-anchor-not-marked-late`.
25. **A procedure record must digest its steps.** See the amended records-match-the-declaration item.
    A missing `steps_sha256`, not only a mismatching one, is declaration
    drift; `record-steps-legacy-without-digest` publishes a legacy-shaped
    record without the field and proves `invalid`, then `record` publishes
    a current attempt and the owned entry returns `pass`.
26. **Fallback-funded passes expire with their fallback (scoped).**
    CodeRabbit raised this as a Major finding on PR #49 at
    `f109f94`: a record granted a pass by an allowed fallback
    kept passing after the plan changed that probe's `fallback:` to `none`
    or to different text. The repair is deliberately scoped: `record`
    stores the declared fallback (whitespace-stripped) as `fallback:` next
    to `expected:`, and `declaration_drift` compares it only when the
    record's pass depended on it, namely `outcome: unavailable` with
    `fallback_used: true`. Such a record with a missing `fallback` field is
    drift too. Every other outcome stays exempt because its pass rests on
    the observed command alone; notably the live U3 records P1-P3 are
    `outcome: match` with no `fallback` field, so they remain `pass`
    without re-recording and every previously published V1 evidence record stays
    untouched. The drift reason follows the common form: `P<N>: recorded
    fallback differs from the current plan declaration; rerun record
    --probe P<N> to publish a new attempt under the current declaration,
    then rerun the gate`. `validate` also rejects an empty value for any
    required probe field (`P<N>: empty <field>`). CodeRabbit found on
    `baf97a2` that an empty `fallback:` passed `validate`, after which
    `record` treated the empty string as an allowed fallback and an
    `unavailable` probe passed on `fallback_used: true`. Because `record`
    and `check` refuse a plan that fails `validate`, the empty declaration
    now stops the gate. Case `empty-fallback-rejected`. A trailing comment
    is not part of the declaration either: `validate`, `record`, and the
    drift comparison read the fallback after removing a `#` comment that
    starts the value or follows whitespace. `none   # no fallback` is
    therefore `none` (no `fallback_used`), a comment-only value is empty,
    and a `#` inside text, as in `issue #36`, is kept. The verifying review
    `final:branch:12` found this. Case `fallback-comment-is-not-a-declaration`.

27. **Refused `bind` row has no schema-sanctioned close (no edit).**
    Reviewed for the `refused-bind-row-left-started` finding from
    `final:branch:9`. The local-review-fallback `bind` refusal paragraph in `skills/shipping/SKILL.md` orders the refused row
    "never dispatch", but `progress-schema.md` gives `review_events.state`
    only `started | complete`, and `reviewing` re-dispatches every
    `started` row without a final result. A `complete` row requires an
    immutable `review-result/v1` wrapper, and no actor can produce one
    for an undispatched event; abandoning, retiring, or voiding a row is
    not a defined transition, and `review_events` is append-only. No
    single sentence can close the row without a schema or script change,
    so per the coordinating instruction the edit was withheld. Suggested
    follow-up: define a terminal withdrawal state, or allocate the row
    only after `bind` succeeds (both need schema and script changes).

Items 2, 4, 5 and 6 are behavioural refinements absent from the sealed plan;
item 5 narrowly narrows the spec's "report or its ledger" attribution source,
explained in Discovered contradiction point 5. Item 6's `owner_invalid` field
and the `reason` field on `check` rows are additions to the plan's output
shapes, as are item 21's `owned` array on `check` and `audit` rows, item
20's `steps_sha256` record field, which a procedure record must now carry,
and item 26's `fallback` record field. The owner-enforcement item withdraws `owner_stamped` and lets an owned probe's `late_for` stamp make the owner `late`, a deliberate departure from the sealed plan explained in that item.

## Observable behavior

- Edited-after-publish adoption (severity, dropped row, emptied list):
  `blocked` / `manifest-digest-unowned`, never `local-fallback`, and never
  fingerprinted.
- Event or adoption belonging to another head: `stuck` / `stale`, even when a
  freshly built `local` presents the current head. Either half alone (an
  adoption head or an event `reviewed_head` other than the fetched head)
  suffices.
- Owned result header naming another event: `blocked` /
  `manifest-digest-unowned`, `next` "the bound result belongs to another
  event; publish and bind this event's own result", with
  `result_event_id` disclosed. Owned result header naming another reviewed
  head: `stuck` / `stale` with `result_pr_head` disclosed.
- Owned result inventory disagreeing with the ledger by
  fingerprint/severity multiplicity, a body manifest disagreeing with the
  header, `body_bytes`/`body_sha256` disagreeing with the body, or a header
  missing either field: `blocked` / `manifest-digest-unowned`; malformed or
  body-less result documents likewise. Reordered ledger rows or a rewritten
  `source` do not change the decision.
- A ledger object fingerprint spelled as a nested or flow YAML mapping:
  `blocked` / `manifest-digest-unowned` naming the inline JSON spelling; the
  inline JSON spelling yields `local-fallback`.
- An event other than `standalone:external-cli`, or one whose
  `source_adoption_path` or `source_adoption_sha256` is `null`: `blocked` /
  `manifest-digest-unowned`, whatever `local.adoption_path` names.
- An event allocated as shipping Step 7 step 5 instructs (both fields bound
  from `adopt`'s printed `adoption` path and its journal digest) with a
  conforming lane result: `local-fallback`.
- Two same-line adopted findings possess distinct non-empty `rule_id`s; a
  conforming lane inventory containing both yields `local-fallback`, and
  removing either yields `blocked` / `manifest-shrink`. The same finding line
  adopted again on a later head keeps its `rule_id`.
- Completed unit with abbreviated or spelled-out commit lists/ranges:
  ancestors among the expressed commits yield `late`; a range base equal to
  the probe's `subject_head` yields `pass`; report-only citations yield no
  `late`. A commits clause with a stale SHA, a symbolic ref, an `A...B` range,
  no commit, or a terminating prose item that still names a revision
  (`… <a> and <b>, review clean`, `… <a> (fixup)`) yields `invalid` with a
  `reason` quoting the clause. Prose without a revision still ends the list
  silently (`commits <a>, <b>, review clean` attributes both).
- Journal/disk mismatch or symlink on a published probe record: prerequisite
  status `invalid` dominating lesser statuses; on an owned probe, `audit`
  lists it in `owner_invalid` and the row is `invalid`. The `reason` names
  the record path and journal digest to restore; restoring the bytes returns
  `check` to its prior status.
- Fresh unit, gate before brief: `missing` -> `record` -> `check` = `pass`
  and no `late_for` stamp; the brief published after the gate keeps
  `pass`. A brief or report owned before `record` still yields `late`.
- A `decide --input` inline JSON longer than 255 bytes: a decision under
  CPython 3.9 and 3.10, not a traceback.
- `## U7a:` owning a probe and `## U7b:` listing it: `validate` exits 0,
  evidence lives under `evidence/U7a/`, `check --unit U7b` passes after
  `record`, `Unit 7b: complete` lines attribute to U7b only, and audit
  rows run `U7`, `U7a`, `U7b`.
- `~~~text` inside an open `~~~markdown` block: content; `validate` exits 0.
- Raw output edited after publication: prerequisite `invalid`, `reason`
  "raw output does not match its journal digest; restore <raw path> to
  sha256 <digest>, then rerun the gate"; the owner's audit row `invalid`.
- Record published, ledger line absent: prerequisite `invalid`; rerunning
  `record` appends one line, publishes nothing, and `check` returns `pass`.
- Adapter timeout: outcome `failed`, no adoption, raw output holds the
  captured stdout, stderr, and the timeout note.
- Event row rebound from adoption A to adoption B: `blocked` /
  `manifest-digest-unowned`; an event with no allocation binding:
  `blocked` / `manifest-digest-unowned` with the re-run-as-new-event
  `next`.
- `bind` for an event whose result is journal-owned, even after the row is
  flipped to `started` and rebound (or its `result_path` nulled): exit 2,
  nothing published; restoring `complete` leaves `decide` `blocked`. A
  missing row, a wrong kind, a row bound to another adoption, or an owned
  binding to another adoption: exit 2.
- `current_unit: U3` with no brief: `missing` -> `record` -> `check` =
  `pass`, no `late_for` stamp. A Log `implement: U3 dispatched` line still
  yields `late`.
- Plan-schema `Probes:` header with its trailing comment: parsed;
  `validate` exits 0 and `record` then `check` reach `pass`. A
  `Prerequisites:` line before the first unit: `validate` and `audit` exit
  2.
- Plan `expected:` changed after `record`: `check` `invalid` naming
  `expected` and the rerun-record remedy; the owner's audit row `invalid`;
  `record` publishes attempt 2 and `check` returns `pass`. A changed
  `command` or procedure `steps` likewise.
- Plan `fallback:` rewritten after a record whose `outcome` is
  `unavailable` and whose `fallback_used` is `true`: `check` `invalid`
  naming `fallback` with the rerun-record remedy, and a fresh `record`
  reproduces `unavailable` under the stricter declaration. A legacy
  unavailable-plus-fallback record carrying no `fallback` field is
  `invalid` the same way. A `match` record is unaffected by any fallback
  edit.
- Owner unit with an unrecorded owned probe: `check` `missing`; once its
  brief is owned, `audit` `missing`. Owned probe `failed`, `contradiction`,
  or `unavailable` without fallback: owner `check` and `audit` report that
  status; with a fallback, `pass`. An owned probe recorded after the
  owner's brief is `late` for the owner, the same as a dependent that
  lists it; one recorded before the brief leaves the owner `pass`, and
  the git anchor never converts an owned entry to `late`.
- Two wait lines on the head, the latest 10 s old: `wait`, `attempts` 2, no
  line appended; 60 s after it: `blocked` /
  `external-review-stuck-no-local-reviewer`, no line appended.
- Same-head rerun regrading one finding from `major` to `critical`: one
  `rule_id`; `bind` to the upgraded adoption succeeds and `decide` returns
  `local-fallback`. The reverse regrade: `bind` exits 2 with
  `manifest-shrink` naming the earlier adoption.
- Two owned adoptions on one head, A (P1 and P0) and a rerun B (P0 only):
  `bind` to B exits 2 naming A, nothing published; an event bound to B
  before A existed: `decide` `blocked` / `manifest-shrink` naming A. Bound
  to A: `local-fallback`. A on an earlier head does not affect B on the
  fetched head: `local-fallback`.

## Necessity

These readers sit closest to the assurances the feature sells; repairing the
guards is cheaper and truer than relaxing the spec. Alternatives rejected:
keeping ledger inventory as authority reintroduces caller-controlled evidence;
continuing prose mining cannot discriminate bases from landed commits;
serialising rule identity as nullable forfeits the pipeline's cardinality
semantics; and treating an unexplained digest mismatch as `failed` hides a
possible tamper behind a retry cue.

## Safety and consent

Everything tightened here fails closed: the weakest outcome is `stale`,
`invalid`, or a block; no path waives review, promotes severity downward, or
widens credit. Digest comparisons are exact, read once from the same bytes,
and confined to the run scope. A probe record that is a symlink is refused;
an adoption path that is a symlink resolves to its target, which must be the
journal-owned path, and the digest is taken of the owned bytes, so aliasing
cannot substitute content. Public outward effects are nil, so no consent
surface grows. As with its siblings this record is `status: proposed`; the
plan delegates deviation approval to the USER at the Ship gate of the
review-fallback-and-probe-gates loop.

## Verification changes

Added to `scripts/test-external-review-fallback.sh` (named cases; the
`final:branch:1` cases were demonstrated red on `4bc1af2`, the
`final:branch:2` cases marked † red on `4fa238b`, and the `final:branch:3`
cases marked ‡ red on `d21af63`, each green after this change; unmarked
`final:branch:2` cases pass on `4fa238b`, and the `final:branch:3` cases
marked § pass on `d21af63`; each of those is pinned by mutation or is a
control that fixes the accepted spelling: disabling the named guard alone
fails it; the case marked ¶ was added for `final:branch:4` as a control
that builds the binding only from `adopt`'s printed path and the journal):

| Concern | Cases |
|---|---|
| adoption ownership | `adoption-post-publish-severity-edit`, `adoption-post-publish-dropped-finding`, `adoption-post-publish-emptied-findings`, `unowned-adoption-copy-rejected`, `event-adoption-digest-mismatch-rejected`†, `null-adoption-binding-swap-rejected`‡, `null-adoption-digest-rejected`‡, `null-adoption-path-rejected`‡, `supplied-adoption-path-differs-rejected`§, `wrong-event-kind-rejected`‡, `wrong-event-kind-same-subject-rejected`‡, `wrong-event-subject-rejected`‡, `documented-allocation-binding-local-fallback`¶ |
| head welding | `adoption-head-rebinding-rejected`, `adoption-head-only-mismatch-stale`, `event-head-only-mismatch-stale`, `result-header-head-mismatch-stale`† |
| result-byte governance | `result-bytes-dominate-ledger-inventory`, `body-manifest-downgrade-rejected`†, `body-manifest-foreign-rows-rejected`†, `body-digest-mismatch-rejected`†, `body-length-mismatch-rejected`†, `result-of-another-event-rejected`†, `body-binding-absent-rejected`‡, `body-digest-absent-rejected`‡, `body-length-absent-rejected`‡ |
| ledger fingerprint spelling | `ledger-fingerprint-json-object-accepted`§, `ledger-fingerprint-yaml-block-rejected`‡, `ledger-fingerprint-yaml-flow-rejected`‡ |
| rule identity | `same-line-findings-need-distinct-rule-ids`, `same-line-dropped-finding-{-0,-1}-still-blocks`, `adoption-rule-id-stable-across-adoptions`† |
| PR #49 round 1 (red on `7e33303`) | `inline-json-over-name-limit` (run with `python3.9`), `adapter-timeout-keeps-raw-output`, `event-adoption-rebound-rejected`, `event-allocation-binding-missing-rejected` |
| `final:branch:7` (red on `b2154cf`) | `allocation-subset-adoption-rejected`, `allocation-subset-adoption-rejected-at-decide`; controls `allocation-dominating-adoption-accepted`, `other-head-adoption-ignored` (pass on `b2154cf`) |
| PR #49 round 2 (red on `185bfe9`) | `second-wait-holds-full-interval`, `severity-upgrade-same-finding-accepted`, `severity-upgrade-same-finding-local-fallback`, `auto-head-mismatch-before-visibility`, `auto-visibility-after-head-pin` (addendum 005); control `severity-downgrade-same-finding-refused` (passes on `185bfe9`); `auto-*-needs-consent` and `auto-public-repo-runs-adapter` gain adapter-invocation assertions through the shim call log. Every fixture that seeds two wait lines before reaching the stuck branch now ages the latest line 60 s instead of 2 s, because the stuck branch now waits out the second interval; `adoption-rule-id-stable-across-adoptions` is unchanged and passes |
| `final:branch:6` (red on `6335789`) | `bind-after-completion-refused`, `bind-after-result-path-cleared-refused`, `bind-without-row-refused`, `bind-wrong-kind-refused`, `bind-row-adoption-differs-refused`, `bind-second-adoption-refused`, and the new `next` asserted in `event-allocation-binding-missing-rejected` |

Added to `scripts/test-probe-gate.sh`:

| Concern | Cases |
|---|---|
| ledger attribution breadth | `abbreviated-anchor`, `anchor-excludes-base`, upgraded `code-ancestor-of-probe`, `code-ancestor-of-probe-single-commit`, `code-ancestor-of-probe-commit-list`, `anchor-spaced-range`† |
| fail-closed clause parsing | `anchor-stale-sha-first-invalid`†, `anchor-three-dot-range-invalid`†, `anchor-symbolic-ref-invalid`†, `anchor-clause-without-commit-invalid`†, `anchor-prose-item-with-commits-invalid`‡, `anchor-inner-parenthesis-invalid`‡, `anchor-commit-after-prose-item-invalid`‡, `anchor-prose-item-without-commits-late`§ |
| record self-attestation | `record-digest-enforced`, `record-symlink-rejected`, `audit-owner-row-shows-invalid-record`†, `record-restore-remedy`‡ (and an added `reason` assertion in `audit-owner-row-shows-invalid-record`‡) |
| PR #49 round 1 (red on `7e33303`) | `brief-after-gate`, `split-unit-ids`, `validate-fence-info-string-stays-open`, `raw-output-tampered-invalid`, `record-ledger-line-missing` |
| PR #49 round 2 (red on `185bfe9`) | `probes-header-with-comment`, `prerequisites-outside-unit`, `record-declaration-drift`, `record-steps-drift`, `owner-missing-probe`, `owner-failed-probe`, `owner-contradiction-probe`, `owner-unavailable-probe`, `owner-unavailable-with-fallback` (a control whose status is `pass` on both heads; red on `185bfe9` only through its `owned` entry assertion); `owner-stamped-not-late` now records both of U1's owned probes, because U1 implicitly lists P2 as well, and asserts the owned P1 entry is `pass` (red on `185bfe9` only through that assertion) |
| `final:branch:6` (red on `6335789`) | `current-unit-before-gate-pass`; control `dispatch-line-with-current-unit-late`; `unbriefed` now marks dispatch with a Log line instead of `current_unit` |
| PR #49 round 3 (red on `f109f94`) | `owner-stamped-late` (replaces `owner-stamped-not-late`), `owner-anchor-not-marked-late`, `record-steps-legacy-without-digest`; control `owner-recorded-before-brief-passes` (green on `f109f94`); `owner-missing-probe`, the `owner-*` outcome cases, and `audit-owner-row-shows-invalid-record` reorder recording before the brief and drop `owner_stamped` assertions |
| PR #49 round 4 (red on `d801f47`) | `record-fallback-drift`, `record-fallback-legacy-without-field`; control `record-match-ignores-fallback-change` (green on `d801f47`) |
| CodeRabbit on `baf97a2` and `final:branch:12` (red on `baf97a2` and `37c1918`) | `empty-fallback-rejected`, `fallback-comment-is-not-a-declaration` |

Cross-cutting gates: `bash scripts/test-external-review-fallback.sh`,
`bash scripts/test-probe-gate.sh`,
`bash scripts/test-plan-consumer-portability.sh`,
`bash scripts/test-release-loop-conformance.sh static`,
`bash scripts/test-release-loop-conformance.sh gate`, and
`bash scripts/test-run-artifact-integrity.sh history` all pass.
The two direct Python checks in `same-line-findings-need-distinct-rule-ids`
and `adoption-rule-id-stable-across-adoptions` now fail their case when the
Python process exits nonzero; an empty normal result still passes. Every
fixture that allocates a `standalone:external-cli` event now runs `bind` in
its allocation step, as shipping Step 7 step 5 does.

## Traceability

- Review events: `final:branch:1` (`4bc1af2`), fingerprints
  `adoption-artifact-digest-unverified`,
  `adoption-pr-head-not-bound-to-fetched-head`,
  `guard-reads-ledger-inventory-not-result-bytes`,
  `adoption-fingerprint-collides-same-line`,
  `anchor-ignores-abbreviated-and-ledger-commits`,
  `probe-record-digest-unverified`; absorbed deferred row
  `adoption-fingerprint-vs-existing-contract-wording`. `final:branch:2`
  (`4fa238b`), fingerprints `result-body-manifest-unverified`,
  `result-header-not-bound-to-event`,
  `adoption-rule-id-ordinal-reused-across-adoptions`,
  `anchor-unparseable-commit-list-fails-open`,
  `audit-owner-row-hides-invalid-record`, plus test-only fingerprints
  `head-binding-halves-untested`, `anchor-single-commit-form-untested`,
  `ownership-guard-mutants-survive`. `final:branch:3` (`d21af63`),
  fingerprints `decide-adoption-binding-optional`,
  `anchor-prose-item-truncates-list`, `invalid-status-remedy-stale`,
  `result-body-binding-optional`, `addendum-004-ledger-equality-overclaims`,
  `ledger-dict-fingerprint-serialization-unspecified`. `final:branch:4`
  (`2cb5a49`), fingerprint `s1-event-adoption-binding-never-written`
- PR #49 review round 1 (CodeRabbit review 6145341886 at `7e33303`):
  threads r4765230122 and r4765230135 (gate before brief), r4765230158
  (inline JSON), r4765230128 (split unit IDs), r4765230144 (conditional and
  fail-closed audit), r4765230147 (probe ownership in plan review),
  r4765230104 (event adoption rebinding), and the review-body minor items
  (adapter timeout output, harness Python exit status, fence info string,
  raw output digest, record ledger line, plan-schema empty output)
- Review event `final:branch:6` (`6335789`), fingerprints
  `bind-accepts-completed-event-launders-rebind` (point 25, item 17) and
  `current-unit-before-gate-stamps-fresh-unit-late` (point 26, item 7)
- Review event `final:branch:7` (`b2154cf`), fingerprints
  `allocation-adoption-selection-drops-same-head-findings` (point 27,
  item 18) and `addendum-004-crossrefs-and-bind-rerun-claim-inexact`
- PR #49 review round 2 (CodeRabbit review 6151982649 at `185bfe9`):
  threads r4770483730 (template header, item 19), r4770483742 (record
  declaration, item 20), r4770483761 (owner enforcement, item 21),
  r4770483778 (second wait, item 22); body items "empty audit output"
  (item 15), "severity in rule_id" (items 4 and 23), and the re-raised
  `dominance-refusal-unrouted-in-shipping-step5` (items 17 and 18)
- Seal precedent: plan self-review fixture 3 (`manifest-digest-unowned` before
  fingerprint comparison)
- Implementation: `skills/shipping/scripts/external-review-state.py`,
  `skills/shipping/SKILL.md` Step 7 local review fallback step 5 (allocation
  binding), `skills/reviewing/SKILL.md` `external-cli` input paragraph,
  `skills/implementing/scripts/probe-gate.py`, `skills/implementing/SKILL.md`
  Step 1a `invalid` and the Final branch review audit paragraph,
  (round 3 adds `late_for` consumption for owned probes, the retired
  `owner_stamped` field, and mandatory `steps_sha256`; traced to the PR #49
  round 2 owner-enforcement thread and the USER's `block` ruling)
  `skills/release-loop/references/progress-schema.md` `finding_inventory`
  comment (ledger fingerprint spelling) and `source_adoption_path`/
  `source_adoption_sha256` comments
- Doctrine: `skills/reviewing/references/merge-pipeline.md` §§2, 7 (adoption
  exemption); `skills/shipping/SKILL.md` Step 6
- Companions: `docs/deviations/2026-12-01-external-review-head-mismatch-outcome-001.md`,
  `docs/deviations/2026-12-02-review-fallback-auto-consent-visibility-005.md`,
  `docs/deviations/2026-12-01-review-fallback-u5-u6-unbriefed-002.md`,
  `docs/deviations/2026-12-01-review-fallback-marker-pins-003.md`
