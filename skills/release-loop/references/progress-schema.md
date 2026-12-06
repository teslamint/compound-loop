# progress.md Schema

The selected progress path is the loop's single durable state record (`enforces: P8`). New loops use `.release-loop/runs/<feature_slug>/progress.md`. A valid legacy run can retain `.release-loop/progress.md`. The file contains YAML frontmatter and a human-readable Log section. Consumers reject unknown `schema:` versions.

Top-level scalar fields start at column zero. Indented fields belong only to their parent blocks. They never override top-level fields. Consumers reject a duplicate top-level key. Only an exact column-zero `---` line closes frontmatter. A scalar containing `---` never changes that boundary.

```markdown
---
schema: release-loop/v1
feature: <feature_slug matching ^[a-z0-9]+(?:-[a-z0-9]+)*$ and not equal to resume>
artifact_root: .release-loop/runs/<feature_slug>
phase: design | plan | implement | review | ship | retro | done | blocked
phase_status: in-progress | waiting-user | blocked | complete
started: <ISO-8601 timestamp>
updated: <ISO-8601 timestamp>          # touched on every write
branch: <current checkout branch; feature branch before handoff, value of base_branch after verified base handoff>
base_branch: <detected base>
flags: [--auto, --skip-design]          # as given, empty list if none

# Artifact pointers (set as each phase produces them)
spec: docs/specs/YYYY-MM-DD-<topic>-design.md
plan: docs/plans/YYYY-MM-DD-NNN-<type>-<name>-plan.md
retro: docs/retros/YYYY-MM-DD-<context>-retro.md

# Approval evidence (USER gates; --skip-design relies on the spec's own
# status: approved plus this record)
design_approved: {by: user, at: <timestamp>}
ship_approved: {by: user | auto, at: <timestamp>, conditions: "CI green, no open P0"}

# Optional sealed verification evidence.
pre_merge_verification:
  id: V1
  status: started | accepted
  generation_sha256: <sha256>
  updated: <timestamp>
# Required ownership metadata when accepted legacy V1 files exist.
v1:
  status: accepted
  pilot_approval_path: .release-loop/v1/pilot-approval.md
  pilot_receipt_path: .release-loop/v1/pilot-receipt.md
  pilot_receipt_sha256: <sha256>
  full_approval_path: .release-loop/v1/full-approval.md
  full_receipt_path: .release-loop/v1/full-receipt.md
  full_receipt_sha256: <sha256>
  generation_receipt_path: .release-loop/v1/generation-receipt.md
  generation_manifest_path: .release-loop/v1/generation-manifest.sha256
  generation_manifest_sha256: <same sha256 as pre_merge_verification>
  accepted_at: <timestamp>
archive_verification:
  id: V2
  status: started | accepted
  generation_sha256: <sha256>
  archive_root: <path>
  updated: <timestamp>

# Optional pending USER gate. It exists only while one release-loop question waits.
pending_gate:
  id: design-approval | ship-approval
  issued_at: <ISO-8601 timestamp>
  expected_answer_class: approve-spec-or-request-revision | merge-or-nonmerge-disposition

# Optional at-most-once answer reservation. It exists only during gate delivery.
gate_answer_receipt:
  gate_id: design-approval | ship-approval
  gate_issued_at: <same timestamp as pending_gate.issued_at>
  answer: approve | revise | merge | nonmerge
  reserved_at: <ISO-8601 timestamp at or after issued_at>

# Optional legacy archived-incomplete recovery gate.
recovery_gate:
  id: legacy-archive-recovery-approval
  issued_at: <ISO-8601 timestamp>
  expected_answer_class: approve-exact-recovery-or-cancel
recovery_gate_receipt:
  gate_id: legacy-archive-recovery-approval
  gate_issued_at: <same timestamp as recovery_gate>
  answer: approved | cancelled
  session: <current session identity>
  nonce: <non-empty reservation nonce>
  request_sha256: <request record SHA-256>
  reserved_at: <ISO-8601 timestamp>

# Final-action record (preparation evidence, never approval — see Rules)
final_action:
  kind: merge-to-base                   # closed vocabulary; sole value
  status: predicted                     # predicted | determined | executed
  command: null                         # exact command string once determined; no secrets — ambient auth only
  marker: null                          # optional; preparation-not-approval text when present
  updated: <ISO-8601 timestamp>

# Phase counters
current_unit: U3                        # implement phase
ci_attempts: 0                          # cap 3
review_rounds: 0                        # reviewing re-review cap 3
feedback_rounds: 0                      # shipping comment-round cap 4
comments_fixed: 0
comments_deferred: 0
pr: <number | null>
merged: false
blocked_reason: null                    # set when phase_status: blocked

# Durable review registries. New ledgers include them. Legacy ledgers may omit them.
review_counts:
  completeness: exact                   # exact | partial
  counting_started_at: <ISO-8601 timestamp>
  unit_passes: 0
  fix_rounds: 0
  final_passes: 0
  standalone_passes: 0
  findings_fixed: 0
  findings_deferred: 0
review_events:
  - id: <kind>:<subject>:<ordinal>
    kind: unit | fix | final | standalone
    subject: <stable unit or branch subject>
    ordinal: <positive integer allocated once per kind and subject>
    state: started | complete
    reviewed_head: <full Git object ID>
    result_path: <artifact_root>/reviews/events/<round-specific-name>
    result_sha256: <64-char lowercase SHA-256 or null while started>
    outcome: clean | actionable | blocked | null  # null only while started
    finding_inventory: []               # [{fingerprint: <stable ID>, severity: P0 | P1 | P2 | P3, source: structured | review-body | outside-diff}]
                                        # an object fingerprint (an adopted external-cli finding) is spelled as one inline JSON object,
                                        # e.g. `- fingerprint: {"path":"calc.py","line":4,"rule_id":"adoption-<h>"}`; a nested or flow YAML mapping blocks `decide`
    source_review_event: <event ID for fix, otherwise null>
    re_review_of: <prior unit, final, or standalone event ID; otherwise null>
    source_adoption_path: <immutable adoption path or null>   # required on standalone:external-cli events: the `adoption` path shipping's `adopt` printed; otherwise the legacy-source adoption path or null
    source_adoption_sha256: <64-char lowercase SHA-256 or null>   # required on standalone:external-cli events: that path's digest in the publisher journal; otherwise the legacy-source adoption digest or null
    requirements_source: plan | caller-requirements  # fixed at allocation
    manifest_path: <scope-relative path or null>
    manifest_sha256: <64-char lowercase SHA-256 or null>
    source_inventory_sha256: <64-char lowercase SHA-256 or null>
    dispatch_attempts: <integer; 0 at allocation>
    dispatch_receipt_path: <scope-relative latest bound receipt path or null>
    dispatch_receipt_sha256: <64-char lowercase SHA-256 or null>
    approval_state: null | issued | reserved | consumed | cancelled
    approval_requests: <integer; 0 at allocation>
    approval_request_path: <scope-relative path or null>
    approval_request_sha256: <64-char lowercase SHA-256 or null>
    approval_receipt_path: <scope-relative path or null>
    approval_receipt_sha256: <64-char lowercase SHA-256 or null>
    approval_path: <scope-relative path or null>
    approval_sha256: <64-char lowercase SHA-256 or null>
    authority_path: <scope-relative observer-authority/v1 path or null while started>
    authority_sha256: <64-char lowercase SHA-256 or null>
finding_dispositions:
  - fingerprint: <stable reviewing fingerprint>
    severity: P0 | P1 | P2 | P3
    status: fixed | deferred
    introduced_by: <review event ID>
    resolved_by: <verifying re-review event ID or terminal-triage authority>
    rationale: <required for deferred, optional for fixed>

# Current Git authority and exact-head review gate. New ledgers include both.
current_commit_range:
  base: <full Git object ID or null>
  head: <full Git object ID or null>
review_gate:
  event_id: <final or standalone event ID or null>
  head: <full reviewed Git object ID or null>

# History rewrite evidence. Entries are append-only.
rewrite_approvals:
  - id: <stable rewrite attempt ID>
    state: active | consumed | cancelled | failed
    approver: USER
    session: <current orchestrating session identity>
    timestamp: <ISO-8601 timestamp>
    old_range: {base: <full Git object ID>, head: <full Git object ID>}
    command: <exact rewrite command, no secrets>
    target_base: <exact target base ref>
rewrite_results:
  - approval_id: <rewrite approval ID>
    state: success | failed | cancelled
    exit_status: <integer or null before command>
    verification_command: <exact command or null before command>
    old_range: {base: <full Git object ID>, head: <full Git object ID>}
    new_range: {base: <full Git object ID>, head: <full Git object ID>}
---

## Log

- <timestamp> design: spec committed (<sha>), user approved
- <timestamp> implement: U1 DONE (<sha>), task review clean
- <timestamp> implement: U2 DONE_WITH_CONCERNS — <one line>, resolved by <sha>
- <timestamp> ship: verification gate — `pytest -q` → 124 passed, 0 failed (fresh)
- <timestamp> retro: archive-destination: .release-loop/archive/YYYY-MM-DD-<feature_slug>
```

## Executable integrity guard

The packaged standard-library CLI owns discovery, validation, scope preparation, handoff, and archive movement.
Scope preparation creates no ledger. The orchestrator publishes one complete new ledger.
Archive movement requires canonical destination and phase evidence already present in that ledger.
The CLI never authors archive evidence.
It returns one canonical JSON object after success.
It returns one named diagnostic on stderr after a blocked or invalid transition.
The CLI path is `skills/release-loop/scripts/run-artifact-integrity.py`.

## Rules

- `artifact_root` equals the exact repo-relative directory that contains the selected progress record. New scoped records require this field. Legacy records require `artifact_root: .release-loop`. A legacy record without that field cannot resume.
- The four ordinary lifecycle artifact-root families are the four closed physical-root families: scoped active state, legacy active state, terminal archives, and transition handoff.
- `recovery-authority/` and `recovery-backups/` are fixed internal persistent recovery families under `.release-loop/`. Legacy handoff preserves them at the base and rejects them at the source. They are never active transfer roots.
- Scoped active state permits only the selected `.release-loop/runs/<run_id>` root. Legacy active state includes the root progress file, known working directories, publisher state, corrupt backups, and accepted V1 evidence.
- Terminal archive state permits only the collision-resolved `.release-loop/archive/<destination>` root. Handoff state permits only `.release-loop/.handoff`.
- Reject every symlink in each existing source or destination component. Also reject absolute paths, parent escapes, and physical parents outside the applicable closed root.
- Before the first scope write, inspect filesystem entries and `git ls-files -- <artifact_root>`. A nonempty scope requires one matching valid progress record. Any other ignored or tracked entry is an artifact-scope collision.
- Discovery considers the valid legacy record and all valid scoped records. One record selects `resume`. Zero records select `new`. Multiple records select `blocked` until the caller supplies one exact repo-relative progress path.
- Write at the moment of the event, not batched (`enforces: P3` — the record is the evidence).
- **Gate transitions record their evidence inline**: the proving command, its observed result, and the timestamp (see the `ship: verification gate` log line above). A transition line without command + result is a claim, not a record — resumed and headless runs inherit evidence only through these lines. `enforces: P3, P8`
- `pending_gate` is optional and has exactly three fields. `design-approval` belongs only to `phase: design` and `approve-spec-or-request-revision`. `ship-approval` belongs only to `phase: ship` and `merge-or-nonmerge-disposition`.
- A pending gate requires `phase_status: waiting-user`, no matching approval, and no `gate_answer_receipt`. Issuing it atomically writes the gate, status, and Log evidence.
- Before sending one answer, atomically write `gate_answer_receipt` and a reservation Log line. A receipt is at-most-once delivery evidence, not proof that the answer reached the session. Resume never sends another answer while a receipt exists; it blocks for first-hand reconciliation.
- After the owning phase observes the answer, it validates a timezone-bearing outcome timestamp at or after `issued_at`. It then atomically removes the gate and receipt, changes the status, writes approval when applicable, and appends the outcome Log line.
- Resume sends one answer only when the gate ID, phase, answer class, issue timestamp, absent approval, and absent receipt match. Missing, duplicate, stale, mismatched, unknown, already-approved, or previously reserved state blocks without sending an answer.
- Legacy archive recovery is a separate local gate. The orchestrator records the first-hand current-session answer in its pinned gate ledger, and the artifact CLI snapshots that receipt before publishing approval. Python validates custody and digests; it does not authenticate a human.
- The recovery gate stays pending until both `gate-receipt.json` and `approval.json` exist. Clear the gate and its live receipt atomically after both create-once records validate. A cancelled answer records cancellation and starts no backup.
- An ordinary lifecycle still requires its declared supported pre-archive contract. Recovery cannot replace V2 or a later registered contract.
- Recovery uses the fixed sequence G0, receipt R, G1, G2, and G3. G1 and G2 keep the phase nonterminal. Only recovery generation G3 may use the terminal archive exception.
- A recovery receipt pins the request, approval snapshot, accepted audit, backup record, source archive, restored G0 digest, and pre-receipt generation. Each later generation pins its predecessor and the same recovery ID.
- Each G1, G2, and G3 write fetches a fresh timestamp and atomically updates `updated`. Its evidence records `prior-updated` for predecessor reconstruction. G1 cannot precede G0 `updated` or `request.issued_at`. A retry reuses an exact durable progress temporary only when its timestamp satisfies that bound.
- Legacy archive recovery audit requires `ship_approved.at <= final_action.updated == ship: merged <= retro: committed == updated <= request.issued_at <= audit.timestamp`. It rejects every missing, malformed, future, nonmonotonic, or unequal atomic-write timestamp before restore.
- Missing, stale, malformed, duplicate, replayed, swapped, or caller-overridden recovery evidence blocks before the terminal exception.
- V1 acceptance is required before `shipping` starts. `pre_merge_verification` is the sole acceptance authority. The `v1` block binds the six canonical files and their required digests. Its optional `history/` tree is also owned. Handoff and archive preserve these bytes. V2 acceptance is required before `phase: done`. Each verification record uses the exact generation digest and transitions only from `started` to `accepted` with Log evidence.
- Timestamps are ISO-8601 with timezone, **fetched fresh via command (`date -u +%Y-%m-%dT%H:%M:%SZ`) at each write — never estimated or interpolated** (pilot-proven: estimated timestamps produced a non-monotonic log).
- **Status flips are atomic with their evidence**: changing `phase`/`phase_status` and writing the explaining Log line (plus `blocked_reason` when the status is blocked) happen in the same edit — a bare `blocked` with `blocked_reason: null` is a schema violation, not a placeholder.
- Corrupt/unparsable file on resume → rebuild frontmatter from git evidence (branch, committed artifacts, PR state via `gh pr view`), keep the old file as `progress.md.corrupt-<timestamp>`, and note the rebuild in the Log. A stored `feature:` that fails the `feature_slug` invariant is the same class of corruption.
- `.release-loop/` contains local working state. Gitignore it by default. Durable spec, plan, and Retro documents remain committed. Corrupt backups stay with their selected artifact root and move into its terminal archive.
- `final_action` is additive and optional on `release-loop/v1`: absence stays valid — consumers reject unknown `schema:` versions, never unknown fields.
- `review_events`, `finding_dispositions`, and `review_counts` are additive. New ledgers include all three. A legacy ledger may add them only with `completeness: partial` and a fresh `counting_started_at`.
- `review_events` is append-only. Derive the next ordinal from the ledger: the first is 1, then each kind and subject advances without gaps. Only a matching started row replays. Duplicate, conflicting, or gapped rows block.
- Reserve one round-specific `result_path` in the started row. Persist `outcome: null` before dispatch. A `fix` row names `source_review_event`; a source re-review names `re_review_of`. A completed row never dispatches again.
- Persist a started `fix` row before each fixer dispatch. A fixer invocation without that durable row blocks before dispatch.
- `requirements_source` is fixed at allocation: `plan` when the ledger `plan:` is non-null, else `caller-requirements`. Reject every later change.
- Bind the manifest before dispatch. An identical rebind is idempotent. A different rebind blocks.
- Dispatch requires a live native observer. Missing observer authority blocks before any write.
- A dispatch receipt is one immutable owned file. Never rewrite a published receipt.
- A redispatch revokes the prior worker first. Retain every prior receipt.
- Dispatch arms the scoped replay capability only. It never submits the task.
- Approval applies only to a bound manifest whose `required_reviewer_class` is `human`.
- Issuing one approval request binds the manifest, source inventory, reviewed head, nonce, and expiry.
- Present, reserve, and consume require the live native observer. No caller supplies an answer or a session identity.
- Reservation is at-most-once. A second reservation blocks as replay, and the observer must still observe the answer.
- Consumption validates the owning digests, bindings, expiry, and session. It publishes the manifest `approval_reference` once.
- Cancellation invalidates only an unaccepted request. It retains every file and never claims an answer.
- Standalone initialization supports `phase: plan` and `phase: review`. Plan accepts a draft plan/v1; review takes a subject and writes `plan: null`.
- `release-reservation` removes one scope only when it is a real empty directory without a ledger. Otherwise it blocks and changes nothing.
- A historical fix-event migration uses one publisher-owned `review-fix-event-migration/v1` adoption. Validate it with `validate-fix-event-migration.py` before editing the ledger.
- Each migrated row binds one source review, one signed full fix commit, and one publisher-owned fixer report. The adoption binds all rows by path and SHA-256.
- Reject a missing adoption, a wrong source, an unsigned commit, a report mismatch, a duplicate row, an ordinal gap, and a conflicting replay.
- An exact migration replay changes no row or count. New migrated rows increase the `partial` lower-bound `fix_rounds`; they never make legacy totals exact.
- The reviewer body starts with one canonical `review-body/v1` JSON manifest line. It declares outcome and the full P0-P3 inventory. Arbitrary verbatim reviewer bytes follow that first line.
- The manifest outcome is closed: `clean`, `actionable`, or `blocked`. Reject every other value before publication or recovery.
- Derive wrapper outcome and inventory only from that body manifest. Callers cannot supply metadata separately.
- Frame each `review-result/v1` wrapper as one JSON header line followed by the exact body bytes. The header records body byte length and SHA-256 plus event ID, head, `re_review_of`, outcome, and inventory. Validate length, digest, and equality with the body manifest. Delimiter-like bytes inside the body remain valid.
- `verify-re-review` accepts two wrapper formats. Format A uses the header keys `body_length`, `body_sha256`, `event_id`, `finding_inventory`, `outcome`, `re_review_of`, `reviewed_head`, and `schema`, with the manifest keys `schema`, `outcome`, and `finding_inventory`. Format B uses the header keys `body_bytes`, `body_sha256`, `event_id`, `finding_inventory`, `kind`, `ordinal`, `outcome`, `re_review_of`, `reviewed_head`, `schema`, and `subject`, with the manifest keys `schema`, `outcome`, and `findings`. Any other `review-result/v1` key set blocks with `review-event-integrity`.
- Publish the validated wrapper through the packaged phase publisher. Use one temporary path under `<artifact_root>/.tmp/` and the reserved create-once final path. Persist the publisher's final SHA-256 in the event.
- A started event without a final result re-dispatches under the same ID. A journal-owned final result completes that event only after wrapper validation. Persist its outcome and full inventory in the completion edit.
- A foreign or different final result blocks with `review-event-conflict`. Never allocate another event to bypass the conflict.
- A complete event must have its immutable result. A missing file blocks with `review-event-integrity: completed review result missing`. A digest mismatch blocks with `review-event-integrity: completed review digest mismatch`.
- A pre-wrapper source may be adopted once through `review-legacy-source-adoption/v1`. The immutable adoption binds source event, exact result path and SHA-256, reviewed head, outcome, and full severity inventory. Preserve the legacy result bytes. Persist the adoption path and SHA-256 on the source event.
- Re-review resolves an adopted source only after validating both immutable digests and every adoption field. A mismatched path, result digest, head, outcome, inventory, or source event blocks. On a bound ledger, `review-event-integrity.py verify-re-review --legacy-adoption <path>` binds and verifies such a source. The unbound-ledger commands refuse such sources with `legacy-source-unsupported`.
- Phase-gate reuse requires sealed outcome `clean` and a successful exact inventory/disposition clean gate. `actionable` and `blocked` events never reuse.
- `current_commit_range.base` is `git merge-base <base_branch> HEAD`. Its `head` is the full `git rev-parse HEAD` object ID. Validate both on resume, Retro entry, and each shipping rebase.
- A descendant head refreshes `current_commit_range`. Any head change clears `review_gate`, even when the new head descends from the old head.
- `review_gate` names only a clean complete `final` or `standalone` event. Its event `reviewed_head`, gate `head`, and the current full `HEAD` must be identical before phase-gate reuse.
- A non-descendant head without one matching active pre-mutation approval blocks with `stale-commit-range`. Never infer authorization from a post-mutation result.
- Persist a current-session USER rewrite approval before mutation. Bind it to one old range, exact rewrite command, and exact target base. An approval from another session or with any mismatched field blocks before command execution.
- After mutation, append one post-mutation result with the approval ID, exit status, exact verification command, old range, and observed new range. A successful result consumes its approval, refreshes `current_commit_range`, and clears `review_gate` without changing historical events or counts.
- A failed rewrite runs its documented abort command, verifies the old range, retains that authoritative range, records the nonzero result, clears any gate invalidated while HEAD changed, and marks the approval failed.
- Pre-command cancellation appends a cancelled result and marks that approval cancelled. Failed and cancelled approvals never authorize retry; a later attempt requires fresh current-session USER approval.
- Persist reviewer output verbatim. Parsing may validate its shape, but no caller may rewrite the authoritative result bytes.
- Each finding uses the reviewing contract's stable fingerprint. `finding_dispositions` contains at most one current row per fingerprint.
- The generic disposition operation records only reasoned `deferred`. It rejects `fixed` from every caller, including the source review itself and fix events.
- Only a verifying re-review operation writes `fixed`. A ledger with any event row carrying `requirements_source` is bound and uses implementing's `review-event-integrity.py verify-re-review --repo . --progress-path <progress_path> --event <id> [--legacy-adoption <path>]`; an unbound ledger uses `run-artifact-integrity.py` or `phase-artifact-integrity.py verify-re-review --repo . --progress-path <progress_path> --event <id>`. Each refuses the other's ledger and never falls back. A ledger that holds both bound and unbound rows has no verifier; never mix formats in one ledger. Each first validates explicit `re_review_of`, matching kind and subject, sequential source, and sealed source and current inventories. The bound command is all-or-nothing: any source finding still present refuses the call with `finding-still-present`; otherwise every source finding becomes `fixed` in one atomic edit. The unbound commands judge each finding on its own. A source finding absent from the re-review inventory becomes `fixed`. A finding that is still present stays `still_present` and gains no row. The governing event is the newest complete re-review of the same kind and subject, skipping a blocked one with no findings; a byte-equal replay is never withheld. Any candidate the governing event still reports gets no row; the command returns it in `superseded`. Every owned symlink in the result scan blocks. It writes the rows, the derived counters, and the Log line in one atomic edit. The unbound-ledger commands refuse legacy-adopted sources by name. Every command refuses `external-cli` sources with `external-cli-unsupported`; none verifies them yet.
- Terminal triage may set `deferred` only with a rationale. Record its original severity. Deferred findings remain in accounting, but only deferred P3 may satisfy a clean gate. P0-P2 require `fixed`.
- Derive `review_counts` after every registry transition. Count complete events by kind. Derive finding totals from current disposition rows. Never increment these counters directly.
- Write the event or disposition transition, derived counters, result pointer, and evidence Log line in one ledger edit. Replaying one event ID changes none of them.
- `finding_inventory` in an event row is one line of canonical JSON. Each `finding_dispositions` value is canonical JSON, so rationale text needs no escaping.
- Completion needs the live observer. The sealed body must equal the bytes the bound worker returned, and the replay run must be observed.
- Completion publishes one `observer-authority/v1` record sealed by that observer through the privileged publisher. Ordinary publication cannot write `reviews/authority/`. An owned record is adopted only when the live observer re-seals the same record, apart from its seal time.
- `set-gate` and `verify-gate` check the clean exact-head event, terminal dispositions, authority, human approval, and the restored generation under `<restored>/members/`.
- Local copies and ordinarily published files are not a trust root. The gate reads the custody anchor from the live `refs/notes/compound-loop-evidence` ref and the durable bundle from the closed custody profile only. Without that anchor, both gate commands block with `custody-unproved` and write nothing.
- With the anchor, `set-gate` persists `review_gate {event_id, head}` in one ledger edit and reuses an identical gate. `verify-gate` never writes and blocks with `gate-absent` unless the stored gate names this event and the current HEAD.
- `final_action.status` has exactly three transitions: `predicted → determined` in the same edit as its Log line, when the exact command becomes knowable; `determined → predicted` on invalidation (PR closed, new commits on the branch) with the reason logged in the same edit; `determined → executed` in the same edit as the evidence Log line and `merged: true` — the two fields never disagree across a write.
- The `feature:` field stores one validated `feature_slug`. Consumers reject empty, uppercase, separator, dot-segment, or reserved `resume` values. They never silently normalize a stored value.
- The canonical destination evidence is one Log line with the exact marker `archive-destination: <path>`. For interrupted reruns, that logged path is authoritative and must be reused without recalculating a collision suffix.
- Completed archive evidence is `<timestamp> retro: archive-destination: <path>` with `phase: done` and `phase_status: complete`.
- Incomplete archive evidence is `<timestamp> archived-incomplete: archive-destination: <path>`. Both phase fields are mandatory and must use the schema's closed vocabularies. Require `phase != done` and `phase_status != complete`. The transition never flips either field.
- Exactly one archive-evidence mode may exist. Duplicate, mixed-mode, phase-mismatched, or destination-mismatched evidence blocks.
- A completed record's terminal home is `.release-loop/archive/<YYYY-MM-DD>-<feature_slug>/`. The canonical archive Log line must name that containing directory. One qualifying record reports completion. Zero records trigger reconstruction. Multiple records block as ambiguous.
- Move all remaining children from the selected artifact root before the selected progress record. A legacy archive includes accepted V1 evidence but excludes persistent `archive`, `.handoff`, and `runs` siblings. Move `progress.md` last as the commit point. An interrupted archive reuses its logged destination and moves only remaining children.
- Before an archive move, validate the phase-artifact journal and every owned final. A pending publication blocks until recovery or compensation.
- Archive the ownership journal and applicable `.tmp` state with the selected run. Leave no live publisher authority outside the terminal archive.
- **The `final_action` record is preparation evidence, never approval**: possession of the command is not authorization to run it. Approval evidence lives only in `ship_approved`. `enforces: P7`
