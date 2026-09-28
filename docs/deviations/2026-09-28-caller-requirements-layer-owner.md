# Caller Requirement Rows Carry Layer and Owner

## Original contract

The approved plan is `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`.
Plan line 107: "Each claim has `id`, `source_anchor`, `statement`, `layer`, `obligation`, `owner`, `gate`, and `required_reviewer_class`."
Plan line 446: "That record lists `{id, source_ref, source_sha256, required_reviewer_class}` rows; sort by ID and reject duplicates or conflicting classes."

## Discovered conflict

The two lines cannot both hold for an event without a plan.
A no-plan claim takes its fields from one `caller-requirements/v1` row.
A row with only the four fields of line 446 gives no `layer` or `owner`, so the claim cannot meet line 107.
Before this change the collector filled both fields with null, and manifest validation accepted a null layer.
The final branch review (round 2, docs lane) reported that null claim as a P1.
The review in round 3 (contract lane) reported that the fix departed from line 446 without a record.

## USER decision

On 2026-09-28 the USER chose to add the fields and follow plan line 107.
The rejected alternatives were:

- Block no-plan certification until a later design supplies the fields.
- Document null layer and owner as a no-plan exception; this removes the layer-mismatch check on that path.

## Observable behavior

- Each `caller-requirements/v1` row is `{id, source_ref, source_sha256, layer, owner, required_reviewer_class}`.
- `layer` is `unit`, `integration`, or `end-to-end`. `owner` is a non-empty single-line string.
- `review-event-integrity.py bind-requirements` takes each row as `ID=<JSON object>` with `source_ref`, `layer`, `owner`, and `required_reviewer_class`.
- The collector copies `layer` and `owner` into the claim. It derives `obligation: implementation-time` and `gate` from the event kind.
- `bind-requirements` writes nothing when it rejects a row. It returns state `argument-error`, diagnostic `invalid-arguments`, when a row is not `ID=<JSON object>`, has an invalid ID, has missing or unknown fields, or has a `source_ref` without the `reviewed-head:` prefix, or a bad `layer`, `owner`, or `required_reviewer_class`.
  It returns state `blocked` with one of these diagnostics for the remaining cases:
  - `material-path-invalid`: the `source_ref` path is empty, absolute, or contains `..`.
  - `source-contract-missing`: the file is absent at the reviewed head.
  - `caller-requirements-invalid`: the file is not strict UTF-8, is empty, or two rows share an ID.
- The collector blocks a stored row with `caller-requirements-invalid` when fields are missing or unknown, or when `layer` or `owner` is null or invalid.
  A stored `source_ref` that is not `reviewed-head:<path>` blocks with `invalid-selector`. A `source_sha256` that does not match the source blocks with `material-changed`.
- A manifest claim with a null or unknown `layer`, or an empty `owner`, blocks with `manifest-shape` for every requirement source.
- The schema name stays `caller-requirements/v1`. No durable four-field record exists: `caller-requirements` is absent from the base branch and `origin/main`.

## Consequences

The no-plan path now meets plan line 107, and the layer-mismatch check applies to it.
`skills/reviewing/schemas/replay-evidence.md` and `skills/implementing/SKILL.md` state the six-field row.
