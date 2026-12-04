"""Ledger grammar and sealed-result checks for the verifying re-review operation.

The module is packaged as two byte-identical copies: ``skills/release-loop/
scripts`` and ``skills/implementing/scripts``.  Each copy imports
``phase_artifact_core`` from its own directory, exactly as the packaged CLIs do.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from phase_artifact_core import (
    ArtifactBlocked,
    guard,
    read_journal,
    validate_progress,
)

JOINER = "\u241f"
FINGERPRINT_CHARSET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
ORDINAL_PATTERN = re.compile(r"^[0-9]+$")
OBJECT_FIELDS = frozenset(("path", "line", "rule_id"))

SOURCE_KINDS = frozenset(("unit", "final", "standalone"))
EVENT_STATES = frozenset(("started", "complete"))
EVENT_OUTCOMES = frozenset(("clean", "actionable", "blocked"))
STATUSES = frozenset(("fixed", "deferred"))
SEVERITIES = frozenset(("P0", "P1", "P2", "P3"))
SOURCES = frozenset(("structured", "review-body", "outside-diff"))

COUNTS_TOTAL_KEYS = (
    "unit_passes",
    "fix_rounds",
    "final_passes",
    "standalone_passes",
    "findings_fixed",
    "findings_deferred",
)
COUNTS_ALL_KEYS = frozenset(("completeness", "counting_started_at", *COUNTS_TOTAL_KEYS))

EVENT_KEYS = (
    "id",
    "kind",
    "subject",
    "ordinal",
    "state",
    "reviewed_head",
    "result_path",
    "result_sha256",
    "outcome",
    "finding_inventory",
    "source_review_event",
    "re_review_of",
    "source_adoption_path",
    "source_adoption_sha256",
)

NULLABLE_STRING_KEYS = (
    "result_path",
    "result_sha256",
    "outcome",
    "source_review_event",
    "re_review_of",
    "source_adoption_path",
    "source_adoption_sha256",
)

COUNT_ROW_INDENT = len("  ")
REGION_HEADERS = {
    "review_counts": "review_counts",
    "review_events": "review_events",
    "finding_dispositions": "finding_dispositions",
}

FORMAT_A_HEADER_KEYS = frozenset((
    "body_length",
    "body_sha256",
    "event_id",
    "finding_inventory",
    "outcome",
    "re_review_of",
    "reviewed_head",
    "schema",
))
FORMAT_A_MANIFEST_KEYS = frozenset(("schema", "outcome", "finding_inventory"))

FORMAT_B_HEADER_KEYS = frozenset((
    "body_bytes",
    "body_sha256",
    "event_id",
    "finding_inventory",
    "kind",
    "ordinal",
    "outcome",
    "re_review_of",
    "reviewed_head",
    "schema",
    "subject",
))
FORMAT_B_MANIFEST_KEYS = frozenset(("schema", "outcome", "findings"))

TEST_FAILURE_ENV = "REVIEW_EVENT_TEST_FAIL"
TEST_FAILURE_VALUE = "after-parse"
TEST_PLANT_SYMLINK_VALUE = "plant-tmp-symlink"
TEST_DIR_FSYNC_VALUE = "fail-dir-fsync"
TEST_SYMLINK_ENV = "REVIEW_EVENT_TEST_LINK"
TEST_FAILURE_VALUES = frozenset((TEST_FAILURE_VALUE, TEST_PLANT_SYMLINK_VALUE, TEST_DIR_FSYNC_VALUE))
CHARSET_DETAIL = "sealed fingerprint is outside the ledger charset"


class ReviewBlocked(ArtifactBlocked):
    """Fail-closed result carrying the closed diagnostic vocabulary."""

    def __init__(self, diagnostic: str, detail: str) -> None:
        self.diagnostic = diagnostic
        self.detail = detail
        super().__init__(f"{diagnostic}: {detail}")


class Row:
    """One parsed finding_dispositions row and its exact source bytes."""

    __slots__ = ("values", "text", "start", "end", "property_spans", "fingerprint_key")

    def __init__(
        self,
        values: Dict[str, object],
        text: str,
        start: int,
        end: int,
        property_spans: Dict[str, Tuple[int, int]],
        fingerprint: str,
    ) -> None:
        self.values = values
        self.text = text
        self.start = start
        self.end = end
        self.property_spans = property_spans
        self.fingerprint_key = fingerprint


class Ledger:
    """Parsed review registries plus the byte spans a writer may replace."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.events: List[Dict[str, object]] = []
        self.event_meta: Dict[str, Dict[str, object]] = {}
        self.dispositions: Dict[str, Row] = {}
        self.row_order: List[Row] = []
        self.counts: Dict[str, int] = {}
        self.count_spans: Dict[str, Tuple[int, int]] = {}
        self.updated_span: Tuple[int, int] | None = None
        self.frontmatter_end = 0
        self.dispositions_header_span: Tuple[int, int] | None = None
        self.dispositions_block_end = 0
        self.log_offset = 0
        self.line_numbers: Dict[str, int] = {}

    def event(self, event_id: str) -> Dict[str, object] | None:
        for event in self.events:
            if event["id"] == event_id:
                return event
        return None


def _reject_detail(index: int, message: str) -> ReviewBlocked:
    return ReviewBlocked("progress-invalid", f"line {index + 1}: {message}")


def _coerce_nullable(token: str, index: int, key: str) -> str | None:
    if token == "null":
        return None
    if token == "":
        raise _reject_detail(index, f"empty value for {key}")
    return token


def _fingerprint_value(token: str, index: int, *, allow_object: bool) -> object:
    if token.startswith("{"):
        if not allow_object:
            raise _reject_detail(index, "flow inventory rows accept only charset fingerprints")
        try:
            payload = json.loads(token)
        except json.JSONDecodeError as exc:
            raise _reject_detail(index, f"malformed object fingerprint: {exc}") from exc
        if not isinstance(payload, dict) or set(payload) != OBJECT_FIELDS:
            raise _reject_detail(index, "object fingerprint must hold exactly path, line, rule_id")
        return payload
    if not FINGERPRINT_CHARSET.fullmatch(token):
        raise _reject_detail(index, f"invalid fingerprint {token!r}")
    return token


def fingerprint_key(value):
    if isinstance(value, dict):
        return JOINER.join((
            "<none>" if value.get("path") is None else str(value.get("path")),
            "<none>" if value.get("line") is None else str(value.get("line")),
            "<none>" if value.get("rule_id") is None else str(value.get("rule_id")),
        ))
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _item_key(value: object) -> str:
    return fingerprint_key(value)


def _counter(rows: List[Tuple[object, ...]]) -> Dict[object, int]:
    tally: Dict[object, int] = {}
    for row in rows:
        tally[row] = tally.get(row, 0) + 1
    return tally


def _equivalent(left: List[Tuple[object, ...]], right: List[Tuple[object, ...]]) -> bool:
    return _counter(left) == _counter(right)


class _Reader:
    def __init__(self, text: str) -> None:
        if not text.startswith("---\n"):
            raise ReviewBlocked("progress-invalid", "frontmatter opener is missing")
        if "\r" in text:
            raise ReviewBlocked("progress-invalid", "carriage returns are not accepted")
        self.text = text
        self.lines = text.split("\n")
        starts = [0]
        for line in self.lines[:-1]:
            starts.append(starts[-1] + len(line) + 1)
        self.starts = starts
        end = None
        for index in range(1, len(self.lines)):
            if self.lines[index] == "---":
                end = index
                break
        if end is None:
            raise ReviewBlocked("progress-invalid", "frontmatter closer is missing")
        self.end = end
        self.ledger = Ledger(text)
        self.seen: Dict[str, int] = {}

    def offset(self, index: int, column: int = 0) -> int:
        return self.starts[index] + column

    def is_top(self, index: int) -> bool:
        line = self.lines[index]
        return bool(line) and not line[0].isspace()

    def invalid(self, index: int, message: str) -> ReviewBlocked:
        return _reject_detail(index, message)

    def parse(self) -> Ledger:
        index = 1
        while index < self.end:
            line = self.lines[index]
            if line.startswith("updated:"):
                self._parse_updated(index)
                index += 1
                continue
            matched = None
            for key in REGION_HEADERS:
                if line.startswith(key + ":"):
                    matched = key
                    break
            if matched is None:
                index += 1
                continue
            if matched in self.seen:
                raise self.invalid(index, f"duplicate {matched} block")
            self.seen[matched] = index
            if matched == "review_counts":
                index = self._parse_counts(index)
            elif matched == "review_events":
                index = self._parse_events(index)
            else:
                index = self._parse_dispositions(index)
        missing = [key for key in REGION_HEADERS if key not in self.seen]
        if missing:
            raise ReviewBlocked("progress-invalid", "missing " + ", ".join(missing))
        if self.ledger.updated_span is None:
            raise ReviewBlocked("progress-invalid", "updated line is missing or duplicated")
        self.ledger.frontmatter_end = self.offset(self.end)
        self.ledger.log_offset = self.offset(self.end)
        self._attach_block_end()
        return self.ledger

    def _parse_updated(self, index: int) -> None:
        line = self.lines[index]
        if not line.startswith("updated: "):
            raise self.invalid(index, "updated must be one `updated: <value>` line")
        if self.ledger.updated_span is not None:
            raise self.invalid(index, "duplicate updated line")
        value_column = len("updated: ")
        if not line[value_column:].strip():
            raise self.invalid(index, "updated value is empty")
        self.ledger.updated_span = (
            self.offset(index, value_column),
            self.offset(index, len(line)),
        )
        self.ledger.line_numbers["updated"] = index

    def _continuation(self, index: int, minimum: int, maximum: int | None = None) -> bool:
        if index >= self.end:
            return False
        line = self.lines[index]
        if not line:
            raise self.invalid(index, "blank line inside a review registry block")
        if line.lstrip().startswith("#"):
            raise self.invalid(index, "comment line inside a review registry block")
        if not line.startswith(" "):
            return False
        indent = len(line) - len(line.lstrip(" "))
        upper = maximum if maximum is not None else indent
        if indent < minimum or indent > upper:
            raise self.invalid(index, f"unexpected indentation {indent}")
        return True

    def _parse_counts(self, index: int) -> int:
        tail = self.lines[index][len("review_counts:"):].strip()
        if tail:
            raise self.invalid(index, "review_counts takes no inline value")
        cursor = index + 1
        values: Dict[str, str] = {}
        while self._continuation(cursor, COUNT_ROW_INDENT):
            line = self.lines[cursor]
            match = re.fullmatch(r"^  ([a-z0-9_]+): (.+)$", line)
            if match is None:
                raise self.invalid(cursor, "review_counts entries are `  key: value`")
            key, value = match.groups()
            if key in values:
                raise self.invalid(cursor, f"duplicate review_counts key {key}")
            if key not in COUNTS_ALL_KEYS:
                raise self.invalid(cursor, f"unknown review_counts key {key}")
            values[key] = value
            cursor += 1
        if set(values) != COUNTS_ALL_KEYS:
            missing = sorted(COUNTS_ALL_KEYS - set(values))
            extra = sorted(set(values) - COUNTS_ALL_KEYS)
            raise self.invalid(index, f"review_counts keys mismatch missing={missing} extra={extra}")
        if values["completeness"] not in ("exact", "partial"):
            raise self.invalid(index, "review_counts completeness must be exact or partial")
        if not values["counting_started_at"].strip():
            raise self.invalid(index, "counting_started_at is empty")
        for key in COUNTS_TOTAL_KEYS:
            token = values[key]
            if not ORDINAL_PATTERN.fullmatch(token):
                raise self.invalid(index, f"{key} must be a non-negative integer")
            self.ledger.counts[key] = int(token)
            line_index = index
            for candidate in range(index + 1, cursor):
                if self.lines[candidate].startswith(f"  {key}: "):
                    line_index = candidate
                    column = len(f"  {key}: ")
                    self.ledger.count_spans[key] = (
                        self.offset(line_index, column),
                        self.offset(line_index, len(self.lines[line_index])),
                    )
                    break
            else:  # pragma: no cover - unreachable after set check
                raise self.invalid(index, f"{key} span not found")
        self.ledger.line_numbers["review_counts"] = index
        return cursor

    def _parse_events(self, index: int) -> int:
        tail = self.lines[index][len("review_events:"):].strip()
        cursor = index + 1
        if tail == "[]":
            if index + 1 < self.end and self.lines[index + 1].startswith(" "):
                raise self.invalid(index + 1, "review_events accepts no indented rows after []")
            self.ledger.line_numbers["review_events"] = index
            return cursor
        if tail:
            raise self.invalid(index, "review_events accepts only an inline empty list")
        identifiers = set()
        while cursor < self.end:
            line = self.lines[cursor]
            if not line:
                raise self.invalid(cursor, "blank line inside review_events")
            if line.lstrip().startswith("#"):
                raise self.invalid(cursor, "comment line inside review_events")
            if not line.startswith(" "):
                break
            if not line.startswith("  - id: "):
                raise self.invalid(cursor, f"event rows begin with `  - id: `: {line!r}")
            event, cursor = self._parse_event(cursor)
            identifier = str(event["id"])
            if identifier in identifiers:
                raise self.invalid(cursor - 1, f"duplicate event id {identifier}")
            identifiers.add(identifier)
            self.ledger.events.append(event)
        self.ledger.line_numbers["review_events"] = index
        return cursor

    def _parse_event(self, index: int) -> Tuple[Dict[str, object], int]:
        line = self.lines[index]
        event_start = index
        event_id = line[len("  - id: "):].strip()
        if not event_id:
            raise self.invalid(index, "event id is empty")
        values: Dict[str, object] = {"id": event_id}
        spans: Dict[str, Tuple[int, int, str]] = {}
        inventory: List[Dict[str, object]] | None = None
        cursor = index + 1
        while cursor < self.end:
            candidate = self.lines[cursor]
            if not candidate.startswith("    ") or candidate.startswith("      "):
                break
            match = re.fullmatch(r"^    ([a-z0-9_]+):(?: (.*))?$", candidate)
            if match is None:
                raise self.invalid(cursor, f"event entries are `    key: value`: {candidate!r}")
            key = match.group(1)
            token = match.group(2) if match.group(2) is not None else ""
            if key not in EVENT_KEYS or key == "id":
                raise self.invalid(cursor, f"unknown event key {key}")
            if key in spans or key in values:
                raise self.invalid(cursor, f"duplicate event key {key}")
            column = len(f"    {key}: ") if match.group(2) is not None else len(f"    {key}:")
            spans[key] = (self.offset(cursor, column), self.offset(cursor, len(candidate)), token)
            if key == "finding_inventory":
                if token.strip() == "[]":
                    inventory = []
                    cursor += 1
                elif token.strip() == "":
                    inventory, cursor = self._parse_inventory(cursor + 1)
                else:
                    raise self.invalid(cursor, "finding_inventory accepts only `[]` or a row block")
            else:
                values[key] = token
                cursor += 1
        missing = [key for key in EVENT_KEYS if key != "finding_inventory" and key not in values]
        if inventory is None:
            missing.append("finding_inventory")
        if missing:
            raise self.invalid(index, f"event {event_id} is missing {', '.join(missing)}")
        values["finding_inventory"] = inventory
        values = self._shape_event(values, index, spans)
        meta = {
            "props": spans,
            "start": self.offset(event_start),
            "end": self.offset(cursor) if cursor <= self.end else self.offset(self.end),
        }
        self.ledger.event_meta[event_id] = meta
        return values, cursor

    def _parse_inventory(self, cursor: int) -> Tuple[List[Dict[str, object]], int]:
        items: List[Dict[str, object]] = []
        while cursor < self.end:
            line = self.lines[cursor]
            if not line.startswith("      "):
                break
            if line.startswith("        "):
                raise self.invalid(cursor, "inventory row overflow")
            if not line.startswith("      - "):
                raise self.invalid(cursor, "inventory rows begin with `      - `")
            body = line[len("      - "):]
            if body.startswith("{"):
                if not body.endswith("}"):
                    raise self.invalid(cursor, "flow inventory row is unterminated")
                segments = body[1:-1].split(", ")
                if len(segments) != 3:
                    raise self.invalid(cursor, "flow inventory row needs exactly three keys")
                row: Dict[str, object] = {}
                for segment in segments:
                    if ": " not in segment:
                        raise self.invalid(cursor, "flow inventory entry is `key: value`")
                    key, value = segment.split(": ", 1)
                    if key not in ("fingerprint", "severity", "source"):
                        raise self.invalid(cursor, f"unknown flow inventory key {key}")
                    if key in row:
                        raise self.invalid(cursor, f"duplicate flow inventory key {key}")
                    row[key] = value
                if set(row) != {"fingerprint", "severity", "source"}:
                    raise self.invalid(cursor, "flow inventory row needs exactly three keys")
                fingerprint = _fingerprint_value(str(row["fingerprint"]), cursor, allow_object=False)
                items.append({
                    "fingerprint": fingerprint,
                    "fingerprint_key": _item_key(fingerprint),
                    "severity": str(row["severity"]),
                    "source": str(row["source"]),
                })
                cursor += 1
                continue
            if not body.startswith("fingerprint: "):
                raise self.invalid(cursor, "block inventory row begins with `fingerprint: `")
            fingerprint = _fingerprint_value(body[len("fingerprint: "):].strip(), cursor, allow_object=True)
            severity = None
            source = None
            cursor += 1
            while cursor < self.end and self.lines[cursor].startswith("        "):
                if self.lines[cursor].startswith("          "):
                    raise self.invalid(cursor, "inventory row overflow")
                match = re.fullmatch(r"^        ([a-z0-9_]+): (.+)$", self.lines[cursor])
                if match is None:
                    raise self.invalid(cursor, "inventory attributes are `        key: value`")
                key, value = match.groups()
                if key == "severity" and severity is None:
                    severity = value
                elif key == "source" and source is None:
                    source = value
                else:
                    raise self.invalid(cursor, f"duplicate or unknown inventory key {key}")
                cursor += 1
            if severity is None or source is None:
                raise self.invalid(cursor - 1, "block inventory row is missing severity or source")
            items.append({
                "fingerprint": fingerprint,
                "fingerprint_key": _item_key(fingerprint),
                "severity": severity,
                "source": source,
            })
        if not items:
            raise self.invalid(cursor, "finding_inventory row block is empty")
        return items, cursor

    def _shape_event(
        self,
        values: Dict[str, object],
        index: int,
        spans: Dict[str, Tuple[int, int, str]],
    ) -> Dict[str, object]:
        event_id = str(values["id"])
        kind = str(values["kind"])
        subject = str(values["subject"])
        ordinal_token = str(values["ordinal"])
        if kind not in {"unit", "fix", "final", "standalone"}:
            raise self.invalid(index, f"unknown event kind {kind}")
        if not subject:
            raise self.invalid(index, "event subject is empty")
        if not ORDINAL_PATTERN.fullmatch(ordinal_token) or int(ordinal_token) < 1:
            raise self.invalid(index, "event ordinal must be a positive integer")
        ordinal = int(ordinal_token)
        if event_id != f"{kind}:{subject}:{ordinal}":
            raise self.invalid(index, f"event id {event_id} does not match its parts")
        if str(values["state"]) not in EVENT_STATES:
            raise self.invalid(index, "event state must be started or complete")
        if not str(values["reviewed_head"]).strip():
            raise self.invalid(index, "reviewed_head is empty")
        inventory = values["finding_inventory"]
        assert isinstance(inventory, list)
        shaped: Dict[str, object] = {
            "id": event_id,
            "kind": kind,
            "subject": subject,
            "ordinal": ordinal,
            "state": str(values["state"]),
            "reviewed_head": str(values["reviewed_head"]),
            "finding_inventory": inventory,
        }
        for key in NULLABLE_STRING_KEYS:
            token = str(values[key])
            if key == "outcome" and token != "null" and token not in EVENT_OUTCOMES:
                raise self.invalid(index, f"event outcome {token!r} is not recognised")
            shaped[key] = _coerce_nullable(token, index, key)
        if shaped["state"] == "complete" and shaped["outcome"] is None:
            raise self.invalid(index, "complete event outcome must not be null")
        if shaped["result_sha256"] is not None and not re.fullmatch(r"[0-9a-f]{64}", str(shaped["result_sha256"])):
            raise self.invalid(index, "result_sha256 must be 64 lowercase hex characters")
        return shaped

    def _parse_dispositions(self, index: int) -> int:
        tail = self.lines[index][len("finding_dispositions:"):].strip()
        self.ledger.line_numbers["finding_dispositions"] = index
        self.ledger.dispositions_header_span = (
            self.offset(index),
            self.offset(index, len(self.lines[index])),
        )
        if tail == "[]":
            if index + 1 < self.end and self.lines[index + 1].startswith(" "):
                raise self.invalid(index + 1, "finding_dispositions accepts no indented rows after []")
            self.ledger.dispositions_block_end = self.offset(index, len(self.lines[index]))
            return index + 1
        if tail:
            raise self.invalid(index, "finding_dispositions accepts only an inline empty list")
        cursor = index + 1
        while cursor < self.end:
            line = self.lines[cursor]
            if not line:
                raise self.invalid(cursor, "blank line inside finding_dispositions")
            if line.lstrip().startswith("#"):
                raise self.invalid(cursor, "comment line inside finding_dispositions")
            if not line.startswith(" "):
                break
            if not line.startswith("  - fingerprint: "):
                raise self.invalid(cursor, f"disposition rows begin with `  - fingerprint: `: {line!r}")
            row, cursor = self._parse_disposition(cursor)
            if row.fingerprint_key in self.ledger.dispositions:
                raise self.invalid(index, f"duplicate disposition {row.fingerprint_key}")
            self.ledger.dispositions[row.fingerprint_key] = row
            self.ledger.row_order.append(row)
        if not self.ledger.row_order:
            raise self.invalid(index, "finding_dispositions row block is empty")
        self.ledger.dispositions_block_end = self.offset(cursor) if cursor <= self.end else self.offset(self.end)
        return cursor

    def _parse_disposition(self, index: int) -> Tuple[Row, int]:
        line = self.lines[index]
        start = self.offset(index)
        fingerprint = _fingerprint_value(
            line[len("  - fingerprint: "):].strip(), index, allow_object=True
        )
        values: Dict[str, object] = {"fingerprint": fingerprint}
        spans: Dict[str, Tuple[int, int]] = {}
        cursor = index + 1
        while cursor < self.end and self.lines[cursor].startswith("    "):
            candidate = self.lines[cursor]
            if candidate.startswith("      "):
                raise self.invalid(cursor, "disposition row overflow")
            match = re.fullmatch(r"^    ([a-z0-9_]+):(?: (.*))?$", candidate)
            if match is None:
                raise self.invalid(cursor, f"disposition entries are `    key: value`: {candidate!r}")
            key = match.group(1)
            token = match.group(2) if match.group(2) is not None else ""
            if key not in {"severity", "status", "introduced_by", "resolved_by", "rationale"}:
                raise self.invalid(cursor, f"unknown disposition key {key}")
            if key in values:
                raise self.invalid(cursor, f"duplicate disposition key {key}")
            column = len(f"    {key}: ") if match.group(2) is not None else len(f"    {key}:")
            spans[key] = (self.offset(cursor, column), self.offset(cursor, len(candidate)))
            values[key] = token
            cursor += 1
        missing = [key for key in ("severity", "status", "introduced_by", "resolved_by", "rationale") if key not in values]
        if missing:
            raise self.invalid(index, f"disposition is missing {', '.join(missing)}")
        if str(values["status"]) not in STATUSES:
            raise self.invalid(index, "disposition status must be fixed or deferred")
        if str(values["severity"]) not in SEVERITIES:
            raise self.invalid(index, "disposition severity must be P0-P3")
        values["rationale"] = None if values["rationale"] == "null" else str(values["rationale"])
        end = self.offset(cursor) if cursor <= self.end else self.offset(self.end)
        text = self.text[start:end]
        return Row(values, text, start, end, spans, _item_key(fingerprint)), cursor

    def _attach_block_end(self) -> None:
        block = self.ledger.dispositions_block_end
        if not block:
            header = self.ledger.dispositions_header_span
            if header is None:
                block = self.offset(self.end)
            else:
                block = header[1]
        self.ledger.dispositions_block_end = block


def parse_ledger(text: str) -> Ledger:
    """Parse the ledger grammars in the approved spec plus addendum item 1."""
    return _Reader(text).parse()


def _normalize_rows(rows: object, *, require_source: bool) -> List[Tuple[object, ...]]:
    if not isinstance(rows, list):
        raise ReviewBlocked("review-event-integrity", "finding_inventory is not a list")
    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            raise ReviewBlocked("review-event-integrity", "finding_inventory row is not an object")
        if set(row) != {"fingerprint", "severity", "source"}:
            raise ReviewBlocked("review-event-integrity", "finding_inventory row key set mismatch")
        severity = row["severity"]
        source = row["source"]
        if not isinstance(severity, str) or severity not in SEVERITIES:
            raise ReviewBlocked("review-event-integrity", f"invalid severity {severity!r}")
        if not isinstance(source, str) or (require_source and source not in SOURCES):
            raise ReviewBlocked("review-event-integrity", f"invalid source {source!r}")
        fingerprint = row["fingerprint"]
        if not isinstance(fingerprint, str) or not FINGERPRINT_CHARSET.fullmatch(fingerprint):
            raise ReviewBlocked("review-event-integrity", CHARSET_DETAIL)
        normalized.append((fingerprint, severity, source))
    return normalized


def _dedupe_fingerprints(rows: List[Tuple[object, ...]]) -> None:
    seen = set()
    for row in rows:
        if row[0] in seen:
            raise ReviewBlocked("review-event-integrity", "sealed inventory repeats a fingerprint")
        seen.add(row[0])


def _stable_identity(info: os.stat_result) -> Tuple[int, int]:
    return (info.st_dev, info.st_ino)


def _events_anchor(artifact_root: Path):
    try:
        info = os.lstat(artifact_root.joinpath("reviews", "events"))
    except OSError:
        return None
    return _stable_identity(info)


def _inherits_events_anchor(artifact_root: Path, target: Path, anchor) -> bool:
    """Say whether ``target`` physically lives in the anchored events directory.

    Spelling is not consulted: the ancestors of the entry are walked twice —
    first along the path the filesystem resolves for the entry, then along the
    spelled path — and their device/inode pairs are compared with the one
    recorded for ``<root>/reviews/events``.  Following the resolved path keeps
    an alias implemented as a symbolic link in scope, alongside aliases created
    by a case-insensitive or normalising filesystem.  An ancestor that cannot
    be examined for any reason other than absence is treated as inside, so an
    unreadable path fails closed instead of slipping past the scan.
    """
    if anchor is None:
        return False
    resolved = Path(os.path.realpath(target.parent))
    resolved_root = Path(os.path.realpath(artifact_root))
    for ancestor in (resolved, *resolved.parents):
        try:
            if _stable_identity(os.lstat(ancestor)) == anchor:
                return True
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                return True
        if ancestor == resolved_root:
            break
    current = target.parent
    while True:
        try:
            info = os.lstat(current)
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                return True
        else:
            if _stable_identity(info) == anchor:
                return True
        if current == artifact_root or artifact_root not in current.parents:
            return False
        current = current.parent


class _Checker:
    def __init__(self, repo, root: str, ledger: Ledger, journal: Dict[str, object]) -> None:
        self.repo = repo
        self.root = root
        self.ledger = ledger
        self.journal = journal
        self._sealed_cache: Dict[str, Tuple[str, List[Dict[str, object]]]] = {}
        self._artifact_root = Path(repo).joinpath(*PurePosixPath(root).parts)
        # Observing the directory identity once per run keeps the decision
        # independent of how any particular owned key spells its segments.
        self._events_identity = _events_anchor(self._artifact_root)

    def encloses(self, relative: str) -> bool:
        target = self._artifact_root.joinpath(*PurePosixPath(relative).parts)
        return _inherits_events_anchor(self._artifact_root, target, self._events_identity)

    def result_relative(self, value: str, *, event_id: Optional[str] = None) -> str:
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts:
            raise ReviewBlocked("review-event-integrity", f"result_path escapes: {value}")
        root_path = PurePosixPath(self.root)
        if root_path in path.parents:
            path = path.relative_to(root_path)
        if len(path.parts) < 3:
            raise ReviewBlocked("review-event-integrity", f"result_path outside reviews/events: {value}")
        target = self._artifact_root.joinpath(*path.parts)
        if not _inherits_events_anchor(self._artifact_root, target, self._events_identity):
            # With no anchor the directory is missing or unreadable, so an
            # unusable result path denotes a vanished result rather than one
            # filed outside; the run still blocks, with the Check 4 detail.
            if self._events_identity is None and event_id is not None:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"completed review result missing: {event_id}",
                )
            raise ReviewBlocked("review-event-integrity", f"result_path outside reviews/events: {value}")
        return path.as_posix()

    def sealed(self, event: Dict[str, object]) -> Tuple[str, List[Dict[str, object]]]:
        event_id = str(event["id"])
        if event_id in self._sealed_cache:
            return self._sealed_cache[event_id]
        result_path = event["result_path"]
        declared = event["result_sha256"]
        if not isinstance(result_path, str) or not isinstance(declared, str):
            raise ReviewBlocked(
                "review-event-integrity",
                f"completed review result missing: {event_id}",
            )
        relative = self.result_relative(result_path, event_id=event_id)
        try:
            path = guard(self.repo, f"{self.root}/{relative}", self.root)
        except ReviewBlocked:
            raise
        except ArtifactBlocked as exc:
            raise ReviewBlocked("review-event-integrity", str(exc)) from exc
        except (OSError, UnicodeError) as exc:
            raise ReviewBlocked("review-event-integrity", str(exc)) from exc
        if path.is_symlink() or not path.is_file():
            raise ReviewBlocked(
                "review-event-integrity",
                f"completed review result missing: {event_id}",
            )
        try:
            payload = path.read_bytes()
        except (OSError, UnicodeError) as exc:
            raise ReviewBlocked("review-event-integrity", str(exc)) from exc
        digest = hashlib.sha256(payload).hexdigest()
        if digest != declared:
            raise ReviewBlocked(
                "review-event-integrity",
                f"completed review digest mismatch: {event_id}",
            )
        owned = self.journal.get("owned", {})
        assert isinstance(owned, dict)
        if owned.get(relative) != declared:
            raise ReviewBlocked(
                "review-event-integrity",
                f"completed review result is not publisher-owned: {event_id}",
            )
        outcome, inventory = self._unwrap(event, payload)
        result = (outcome, inventory)
        self._sealed_cache[event_id] = result
        return result

    def _unwrap(
        self,
        event: Dict[str, object],
        payload: bytes,
    ) -> Tuple[str, List[Dict[str, object]]]:
        event_id = str(event["id"])
        header_bytes, separator, body = payload.partition(b"\n")
        if not separator:
            raise ReviewBlocked(
                "legacy-source-unsupported",
                f"pre-wrapper source result: {event_id}",
            )
        try:
            header = json.loads(header_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReviewBlocked(
                "legacy-source-unsupported",
                f"pre-wrapper source result: {event_id}",
            ) from exc
        if not isinstance(header, dict) or header.get("schema") != "review-result/v1":
            raise ReviewBlocked(
                "legacy-source-unsupported",
                f"pre-wrapper source result: {event_id}",
            )
        self._identity(event, header)
        keys = frozenset(header)
        if keys == FORMAT_A_HEADER_KEYS:
            return self._format_a(event, header, body)
        if keys == FORMAT_B_HEADER_KEYS:
            return self._format_b(event, header, body)
        raise ReviewBlocked("review-event-integrity", f"unknown wrapper key set: {event_id}")

    def _identity(self, event: Dict[str, object], header: Dict[str, object]) -> None:
        event_id = str(event["id"])
        if (
            header.get("event_id") != event["id"]
            or header.get("reviewed_head") != event["reviewed_head"]
            or header.get("re_review_of") != event["re_review_of"]
        ):
            raise ReviewBlocked(
                "review-event-integrity",
                f"wrapper identity disagrees with ledger row: {event_id}",
            )

    @staticmethod
    def _manifest(body: bytes, event_id: str, *, kind: str) -> Dict[str, object]:
        first = body.split(b"\n", 1)[0]
        try:
            manifest = json.loads(first)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReviewBlocked(
                "review-event-integrity",
                f"review body manifest is invalid: {event_id}",
            ) from exc
        if not isinstance(manifest, dict) or manifest.get("schema") != "review-body/v1":
            raise ReviewBlocked(
                "review-event-integrity",
                f"review body manifest is invalid: {event_id}",
            )
        if kind == "a":
            if set(manifest) != FORMAT_A_MANIFEST_KEYS:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"review body manifest key set mismatch: {event_id}",
                )
        else:
            if set(manifest) != FORMAT_B_MANIFEST_KEYS:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"review body manifest key set mismatch: {event_id}",
                )
        return manifest

    def _format_a(
        self,
        event: Dict[str, object],
        header: Dict[str, object],
        body: bytes,
    ) -> Tuple[str, List[Dict[str, object]]]:
        event_id = str(event["id"])
        length = header.get("body_length")
        digest = header.get("body_sha256")
        if not isinstance(length, int) or isinstance(length, bool) or length != len(body):
            raise ReviewBlocked("review-event-integrity", f"wrapper body length mismatch: {event_id}")
        if digest != hashlib.sha256(body).hexdigest():
            raise ReviewBlocked("review-event-integrity", f"wrapper body digest mismatch: {event_id}")
        manifest = self._manifest(body, event_id, kind="a")
        inventory = header.get("finding_inventory")
        manifest_inventory = manifest.get("finding_inventory")
        header_rows = _normalize_rows(inventory, require_source=True)
        manifest_rows = _normalize_rows(manifest_inventory, require_source=True)
        _dedupe_fingerprints(header_rows)
        if not _equivalent(header_rows, manifest_rows):
            raise ReviewBlocked("review-event-integrity", f"wrapper manifest inventory mismatch: {event_id}")
        if header.get("outcome") != manifest.get("outcome"):
            raise ReviewBlocked("review-event-integrity", f"wrapper outcome mismatch: {event_id}")
        self._ledger_match(event, header.get("outcome"), header_rows)
        return str(header.get("outcome")), self._records(header_rows)

    def _format_b(
        self,
        event: Dict[str, object],
        header: Dict[str, object],
        body: bytes,
    ) -> Tuple[str, List[Dict[str, object]]]:
        event_id = str(event["id"])
        length = header.get("body_bytes")
        if not isinstance(length, int) or isinstance(length, bool) or length != len(body):
            raise ReviewBlocked("review-event-integrity", f"wrapper body length mismatch: {event_id}")
        if header.get("body_sha256") != hashlib.sha256(body).hexdigest():
            raise ReviewBlocked("review-event-integrity", f"wrapper body digest mismatch: {event_id}")
        if header.get("kind") != event["kind"] or header.get("subject") != event["subject"]:
            raise ReviewBlocked("review-event-integrity", f"wrapper identity disagrees with ledger row: {event_id}")
        ordinal = header.get("ordinal")
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal != event["ordinal"]:
            raise ReviewBlocked("review-event-integrity", f"wrapper identity disagrees with ledger row: {event_id}")
        manifest = self._manifest(body, event_id, kind="b")
        if header.get("outcome") != manifest.get("outcome"):
            raise ReviewBlocked("review-event-integrity", f"wrapper outcome mismatch: {event_id}")
        inventory = header.get("finding_inventory")
        if not isinstance(inventory, list):
            raise ReviewBlocked("review-event-integrity", "finding_inventory is not a list")
        header_rows: List[Tuple[object, ...]] = []
        for row in inventory:
            if not isinstance(row, dict) or set(row) != {"fingerprint", "severity", "source"}:
                raise ReviewBlocked("review-event-integrity", "finding_inventory row key set mismatch")
            severity = row["severity"]
            if not isinstance(severity, str) or severity not in SEVERITIES:
                raise ReviewBlocked("review-event-integrity", f"invalid severity {severity!r}")
            if row["source"] != event_id:
                raise ReviewBlocked("review-event-integrity", f"Format B row source is not the event id: {event_id}")
            fingerprint = row["fingerprint"]
            if not isinstance(fingerprint, str) or not FINGERPRINT_CHARSET.fullmatch(fingerprint):
                raise ReviewBlocked("review-event-integrity", CHARSET_DETAIL)
            header_rows.append((fingerprint, severity, row["source"]))
        _dedupe_fingerprints(header_rows)
        findings = manifest.get("findings")
        if not isinstance(findings, list):
            raise ReviewBlocked("review-event-integrity", "review body findings is not a list")
        manifest_rows: List[Tuple[object, ...]] = []
        for row in findings:
            if not isinstance(row, dict) or not {"fingerprint", "severity"} <= set(row):
                raise ReviewBlocked("review-event-integrity", "review body finding row is invalid")
            if not isinstance(row["severity"], str) or row["severity"] not in SEVERITIES:
                raise ReviewBlocked("review-event-integrity", f"invalid severity {row['severity']!r}")
            fingerprint = row["fingerprint"]
            if not isinstance(fingerprint, str) or not FINGERPRINT_CHARSET.fullmatch(fingerprint):
                raise ReviewBlocked("review-event-integrity", CHARSET_DETAIL)
            manifest_rows.append((fingerprint, row["severity"]))
        projected = [(fingerprint, severity) for fingerprint, severity, _ in header_rows]
        if not _equivalent(projected, manifest_rows):
            raise ReviewBlocked("review-event-integrity", f"wrapper manifest inventory mismatch: {event_id}")
        self._ledger_match(event, header.get("outcome"), header_rows)
        return str(header.get("outcome")), self._records(header_rows)

    @staticmethod
    def _records(rows: List[Tuple[object, ...]]) -> List[Dict[str, object]]:
        return [
            {"fingerprint": fingerprint, "fingerprint_key": fingerprint_key(fingerprint), "severity": severity, "source": source}
            for fingerprint, severity, source in rows
        ]

    def _ledger_match(self, event: Dict[str, object], outcome: object, rows: List[Tuple[object, ...]]) -> None:
        event_id = str(event["id"])
        inventory = event["finding_inventory"]
        assert isinstance(inventory, list)
        recorded = []
        for row in inventory:
            recorded.append((str(row["fingerprint_key"]), str(row["severity"]), str(row["source"])))
        if event["outcome"] != outcome:
            raise ReviewBlocked("review-event-integrity", f"ledger outcome disagrees with the sealed result: {event_id}")
        if not _equivalent(recorded, [(str(fp), str(sev), str(src)) for fp, sev, src in rows]):
            raise ReviewBlocked("review-event-integrity", f"ledger inventory disagrees with the sealed result: {event_id}")


def sealed_result(
    repo,
    root: str,
    journal: Dict[str, object],
    event: Dict[str, object],
) -> Tuple[str, List[Dict[str, object]]]:
    """Validate one completed event's sealed result and return (outcome, inventory)."""
    checker = _Checker(repo, root, Ledger(""), journal)
    return checker.sealed(event)


def _failure_env() -> None:
    value = os.environ.get(TEST_FAILURE_ENV)
    if value is None:
        return
    if value not in TEST_FAILURE_VALUES:
        raise ReviewBlocked("progress-invalid", f"unknown {TEST_FAILURE_ENV}={value}")


TEMPORARY_SUFFIX = ".tmp/verify-re-review.progress.tmp"
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime(_TIMESTAMP_FORMAT)


def _sync_directory(directory: Path) -> None:
    if os.environ.get(TEST_FAILURE_ENV) == TEST_DIR_FSYNC_VALUE:
        raise OSError("injected directory sync failure")
    descriptor = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _cleared_temporary(repo: Path, root: str) -> Path:
    relative = f"{root}/{TEMPORARY_SUFFIX}"
    try:
        temporary = guard(repo, relative, root)
    except ReviewBlocked:
        raise
    except ArtifactBlocked as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    try:
        if temporary.is_symlink() or (temporary.exists() and not temporary.is_file()):
            raise ReviewBlocked(
                "progress-invalid",
                f"verify-re-review temporary path is occupied: {relative}",
            )
        if temporary.is_file():
            temporary.unlink()
    except ReviewBlocked:
        raise
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    return temporary


def _planted_temporary(temporary: Path) -> None:
    if os.environ.get(TEST_FAILURE_ENV) != TEST_PLANT_SYMLINK_VALUE:
        return
    victim = os.environ.get(TEST_SYMLINK_ENV)
    if not victim:
        raise ReviewBlocked("progress-invalid", f"{TEST_SYMLINK_ENV} is missing")
    try:
        os.symlink(victim, temporary)
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc


def _after_parse_hook(path: Path, raw: bytes) -> None:
    if os.environ.get(TEST_FAILURE_ENV) != TEST_FAILURE_VALUE:
        return
    mutated = bytearray(raw)
    if mutated:
        mutated[len(mutated) // 2] ^= 1
    try:
        path.write_bytes(bytes(mutated))
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc


def _render_row(
    fingerprint: str,
    severity: str,
    introduced_by: str,
    resolved_by: str,
) -> str:
    return (
        f"  - fingerprint: {fingerprint}\n"
        f"    severity: {severity}\n"
        "    status: fixed\n"
        f"    introduced_by: {introduced_by}\n"
        f"    resolved_by: {resolved_by}\n"
        "    rationale: null\n"
    )


def _severities(inventory: List[Dict[str, object]]) -> Dict[str, str]:
    severities: Dict[str, str] = {}
    for row in inventory:
        severities[str(row["fingerprint"])] = str(row["severity"])
    return severities


def _fixed_candidates(
    source_inventory: List[Dict[str, object]],
    rereview_inventory: List[Dict[str, object]],
) -> List[str]:
    source_severity = _severities(source_inventory)
    rereview_keys = set(_severities(rereview_inventory))
    return sorted(fingerprint for fingerprint in source_severity if fingerprint not in rereview_keys)


def _newest_complete_event(
    ledger: Ledger,
    checker: "_Checker",
    event: Dict[str, object],
) -> Optional[Dict[str, object]]:
    """Return the highest-ordinal complete event of the same kind and subject.

    Only a blocked review with an empty sealed inventory is skipped, because it
    certifies nothing. A blocked review that reports findings governs like any
    other. The sealed result supplies the outcome and inventory, so the ledger /
    sealed agreement check binds the skip decision.
    """
    contenders = [
        candidate for candidate in ledger.events
        if candidate["state"] == "complete"
        and candidate["kind"] == event["kind"]
        and candidate["subject"] == event["subject"]
    ]
    for candidate in sorted(contenders, key=lambda row: int(row["ordinal"]), reverse=True):
        outcome, inventory = checker.sealed(candidate)
        if outcome == "blocked" and not inventory:
            continue
        return candidate
    return None


def _superseded_findings(
    ledger: Ledger,
    checker: "_Checker",
    event: Dict[str, object],
    candidates: List[str],
    newest: Optional[Dict[str, object]],
) -> List[str]:
    """Withhold fingerprints the newest complete re-review still reports."""
    if not candidates or newest is None or str(newest["id"]) == str(event["id"]):
        return []
    reported = set(_severities(checker.sealed(newest)[1]))
    return sorted(reported.intersection(candidates))


def _plan_fixed_rows(
    ledger: Ledger,
    chain: List[Dict[str, object]],
    sealed: Dict[str, Tuple[str, List[Dict[str, object]]]],
    event_id: str,
    source_id: str,
    source_inventory: List[Dict[str, object]],
    rereview_inventory: List[Dict[str, object]],
    superseded: List[str],
    newest_id: Optional[str],
) -> Dict[str, object]:
    source_severity = _severities(source_inventory)
    rereview_keys = set(_severities(rereview_inventory))
    withheld = set(superseded)
    fixed: List[str] = []
    superseded_now: List[str] = []
    still_present = sorted(fingerprint for fingerprint in source_severity if fingerprint in rereview_keys)

    ordinal_by_id = {str(participant["id"]): int(participant["ordinal"]) for participant in chain}
    listings = {
        str(participant["id"]): set(_severities(sealed[str(participant["id"])][1]))
        for participant in chain
    }
    reported_through: Dict[str, int] = {}
    for participant in chain:
        participant_id = str(participant["id"])
        rank = int(participant["ordinal"])
        for fingerprint in listings[participant_id]:
            reported_through[fingerprint] = max(reported_through.get(fingerprint, 0), rank)

    rows: Dict[str, str] = {}
    replacements: List[Tuple[Row, str]] = []
    insertions: List[str] = []
    for fingerprint in _fixed_candidates(source_inventory, rereview_inventory):
        candidates = sorted(
            (ordinal_by_id[member], member)
            for member, memberships in listings.items()
            if fingerprint in memberships
        )
        introduced_by = candidates[0][1]
        rendered = _render_row(fingerprint, source_severity[fingerprint], introduced_by, event_id)
        existing = ledger.dispositions.get(fingerprint)
        replay_row = (
            existing is not None
            and str(existing.values["status"]) == "fixed"
            and existing.values["resolved_by"] == event_id
            and existing.text == rendered
        )
        if fingerprint in withheld and not replay_row:
            superseded_now.append(fingerprint)
            continue
        fixed.append(fingerprint)
        rows[fingerprint] = rendered
        if existing is None:
            insertions.append(rendered)
            continue
        status = str(existing.values["status"])
        if status == "deferred":
            replacements.append((existing, rendered))
            continue
        resolved_by = existing.values["resolved_by"]
        if resolved_by == event_id:
            if existing.text == rendered:
                continue
            raise ReviewBlocked(
                "disposition-conflict",
                f"disposition row for {fingerprint} differs from the verified row",
            )
        if newest_id is not None and str(resolved_by) == newest_id:
            # The newest complete re-review settles this fingerprint; when it
            # reports the finding the row above is withheld instead.
            continue
        resolved_rank = ordinal_by_id.get(str(resolved_by))
        if resolved_rank is None:
            if resolved_by in (None, "null", "") or not re.fullmatch(
                r"[^:]+:[^:]+:[0-9]+", str(resolved_by)
            ):
                raise ReviewBlocked(
                    "disposition-conflict",
                    f"disposition row for {fingerprint} names no resolving event",
                )
        elif reported_through.get(fingerprint, 0) > resolved_rank:
            replacements.append((existing, rendered))
            continue
        raise ReviewBlocked(
            "finding-fixed-terminal",
            f"disposition row for {fingerprint} is fixed by {resolved_by}",
        )

    return {
        "fixed": fixed,
        "still_present": still_present,
        "rows": rows,
        "replacements": replacements,
        "insertions": insertions,
        "superseded": superseded_now,
    }


def _anticipated_totals(ledger: Ledger, plan: Dict[str, object], derived: Dict[str, int]) -> Dict[str, int]:
    statuses = {key: str(row.values["status"]) for key, row in ledger.dispositions.items()}
    for fingerprint in plan["fixed"]:
        statuses[fingerprint] = "fixed"
    return {
        "unit_passes": derived["unit_passes"],
        "fix_rounds": derived["fix_rounds"],
        "final_passes": derived["final_passes"],
        "standalone_passes": derived["standalone_passes"],
        "findings_fixed": sum(1 for status in statuses.values() if status == "fixed"),
        "findings_deferred": sum(1 for status in statuses.values() if status == "deferred"),
    }


def _log_line(
    timestamp: str,
    event_id: str,
    source_id: str,
    fixed: List[str],
    still_present: List[str],
) -> str:
    return (
        f"- {timestamp} review: verify-re-review {event_id} (re_review_of {source_id}) "
        f"fixed {len(fixed)} [{', '.join(fixed)}] still_present {len(still_present)}"
    )


def _edited_text(
    ledger: Ledger,
    text: str,
    totals: Dict[str, int],
    timestamp: str,
    plan: Dict[str, object],
    log_line: str,
) -> str:
    operations: List[Tuple[int, int, str]] = []
    for key in COUNTS_TOTAL_KEYS:
        start, end = ledger.count_spans[key]
        operations.append((start, end, str(totals[key])))
    if ledger.updated_span is None:
        raise ReviewBlocked("progress-invalid", "top-level updated span is missing")
    start, end = ledger.updated_span
    operations.append((start, end, timestamp))
    for row, rendered in plan["replacements"]:
        operations.append((row.start, row.end, rendered))
    insertions = plan["insertions"]
    if insertions:
        appended = "".join(insertions)
        header = ledger.dispositions_header_span
        if header is not None and ledger.dispositions_block_end == header[1]:
            operations.append(
                (header[0], header[1], "finding_dispositions:\n" + appended[:-1])
            )
        else:
            position = ledger.dispositions_block_end
            operations.append((position, position, appended))
    for start, end, piece in sorted(operations, key=lambda operation: operation[0], reverse=True):
        text = text[:start] + piece + text[end:]
    if not text.endswith("\n"):
        text += "\n"
    return text + log_line + "\n"


def _discard(temporary: Path) -> None:
    try:
        if temporary.is_file() or temporary.is_symlink():
            temporary.unlink()
    except OSError:
        pass


def _atomic_write(
    path: Path,
    temporary: Path,
    raw: bytes,
    text: str,
) -> None:
    try:
        payload = text.encode("utf-8")
        mode = stat.S_IMODE(path.stat().st_mode)
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        if not stat.S_ISREG(os.lstat(temporary).st_mode):
            raise ReviewBlocked(
                "progress-invalid",
                f"verify-re-review temporary is not a regular file: {temporary.name}",
            )
        if path.read_bytes() != raw:
            raise ReviewBlocked("progress-changed", "ledger changed after parsing")
        os.replace(temporary, path)
        try:
            _sync_directory(path.parent)
        except (OSError, UnicodeError) as exc:
            raise ReviewBlocked(
                "progress-invalid",
                f"ledger replaced; directory sync failed: {exc}",
            ) from exc
    except ReviewBlocked:
        _discard(temporary)
        raise
    except (OSError, UnicodeError) as exc:
        _discard(temporary)
        raise ReviewBlocked("progress-invalid", str(exc)) from exc


def verify_re_review(repo, progress_relative: str, event_id: str) -> Dict[str, object]:
    """Verify one sealed re-review event and write its fixed dispositions."""
    _failure_env()
    try:
        repo = Path(repo).resolve(strict=True)
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    try:
        path, values = validate_progress(repo, progress_relative)
    except ReviewBlocked:
        raise
    except ArtifactBlocked as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    root = values["artifact_root"]
    temporary = _cleared_temporary(repo, root)
    _planted_temporary(temporary)
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    try:
        ledger = parse_ledger(text)
    except ReviewBlocked:
        raise
    except ArtifactBlocked as exc:
        raise ReviewBlocked("progress-invalid", str(exc)) from exc
    _after_parse_hook(path, raw)

    event = ledger.event(event_id)
    if event is None:
        raise ReviewBlocked("event-unknown", event_id)

    if event["subject"] == "external-cli":
        raise ReviewBlocked(
            "external-cli-unsupported",
            f"standalone:external-cli chains need a packaged verifier: {event_id}",
        )
    if event["kind"] not in SOURCE_KINDS:
        raise ReviewBlocked(
            "re-review-source-mismatch",
            f"event {event_id} is not a verifying re-review kind",
        )
    if event["re_review_of"] is None:
        raise ReviewBlocked(
            "re-review-source-mismatch",
            f"event {event_id} does not name a re-review source",
        )
    if event["state"] != "complete":
        raise ReviewBlocked("event-not-complete", event_id)

    chain: List[Dict[str, object]] = [event]
    source_id = str(event["re_review_of"])
    current = event
    seen = {str(event["id"])}
    while True:
        parent = ledger.event(source_id)
        if parent is None:
            raise ReviewBlocked("re-review-source-mismatch", f"source event is absent: {source_id}")
        if str(parent["id"]) in seen:
            raise ReviewBlocked("re-review-source-mismatch", "re-review chain repeats an event")
        seen.add(str(parent["id"]))
        chain.append(parent)
        if parent["state"] != "complete":
            raise ReviewBlocked("event-not-complete", str(parent["id"]))
        if parent["kind"] != event["kind"] or parent["subject"] != event["subject"]:
            raise ReviewBlocked(
                "re-review-source-mismatch",
                f"source {parent['id']} differs in kind or subject",
            )
        if int(parent["ordinal"]) != int(current["ordinal"]) - 1:
            raise ReviewBlocked(
                "re-review-source-mismatch",
                f"source {parent['id']} ordinal does not precede {current['id']}",
            )
        current = parent
        if parent["re_review_of"] is None:
            break
        source_id = str(parent["re_review_of"])

    siblings = [
        int(candidate["ordinal"])
        for candidate in ledger.events
        if candidate["kind"] == event["kind"] and candidate["subject"] == event["subject"]
    ]
    if sorted(siblings) != list(range(1, len(siblings) + 1)):
        raise ReviewBlocked(
            "re-review-source-mismatch",
            f"ordinals for {event['kind']}:{event['subject']} are not contiguous",
        )

    for participant in reversed(chain):
        if participant["source_adoption_path"] is not None or participant["source_adoption_sha256"] is not None:
            raise ReviewBlocked(
                "legacy-source-unsupported",
                f"legacy-adopted source result: {participant['id']}",
            )

    try:
        journal = read_journal(repo, root)[2]
    except ReviewBlocked:
        raise
    except ArtifactBlocked as exc:
        raise ReviewBlocked("review-event-integrity", str(exc)) from exc
    except (OSError, UnicodeError) as exc:
        raise ReviewBlocked("review-event-integrity", str(exc)) from exc
    checker = _Checker(repo, root, ledger, journal)
    sealed: Dict[str, Tuple[str, List[Dict[str, object]]]] = {}
    for participant in reversed(chain):
        sealed[str(participant["id"])] = checker.sealed(participant)

    outcome = sealed[str(event["id"])][0]
    if outcome not in {"clean", "actionable"}:
        raise ReviewBlocked("re-review-blocked", f"{event_id} sealed outcome is {outcome}")

    watched = {str(participant["id"]): str(participant["id"]) for participant in chain}
    owned = journal.get("owned", {})
    assert isinstance(owned, dict)
    repository = Path(repo)
    events_root = repository.joinpath(*PurePosixPath(root).parts)
    for relative, digest in owned.items():
        candidate = PurePosixPath(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            continue
        under_events = checker.encloses(relative)
        # Inspect the leaf before guarding the path: guard() rejects any
        # symlink component, so classifying the entry first lets the reason
        # name the leaf type that hid a competing wrapper.
        try:
            inspected = os.lstat(events_root.joinpath(*candidate.parts))
        except OSError as exc:
            if under_events:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"owned result is unreadable: {relative}",
                ) from exc
            continue
        if stat.S_ISLNK(inspected.st_mode):
            raise ReviewBlocked(
                "review-event-integrity",
                f"owned result is a symbolic link: {relative}",
            )
        if not stat.S_ISREG(inspected.st_mode):
            if under_events:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"owned result is not a regular file: {relative}",
                )
            continue
        try:
            owned_path = guard(repository, f"{root}/{relative}", root)
        except ArtifactBlocked as exc:
            if under_events:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"owned result crosses the artifact boundary: {relative}",
                ) from exc
            continue
        try:
            with owned_path.open("rb") as handle:
                first = handle.readline()
        except OSError as exc:
            if under_events:
                raise ReviewBlocked(
                    "review-event-integrity",
                    f"owned result is unreadable: {relative}",
                ) from exc
            continue
        try:
            header = json.loads(first)
        except (UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(header, dict) or header.get("schema") != "review-result/v1":
            continue
        witness = header.get("event_id")
        if not isinstance(witness, str) or witness not in watched:
            continue
        designated = checker.result_relative(str(checker.ledger.event(witness)["result_path"]))
        if relative != designated:
            raise ReviewBlocked(
                "review-event-conflict",
                f"more than one owned result for {witness}",
            )

    derived = {
        "unit_passes": sum(1 for candidate in ledger.events if candidate["state"] == "complete" and candidate["kind"] == "unit"),
        "fix_rounds": sum(1 for candidate in ledger.events if candidate["state"] == "complete" and candidate["kind"] == "fix"),
        "final_passes": sum(1 for candidate in ledger.events if candidate["state"] == "complete" and candidate["kind"] == "final"),
        "standalone_passes": sum(1 for candidate in ledger.events if candidate["state"] == "complete" and candidate["kind"] == "standalone"),
        "findings_fixed": sum(1 for row in ledger.dispositions.values() if row.values["status"] == "fixed"),
        "findings_deferred": sum(1 for row in ledger.dispositions.values() if row.values["status"] == "deferred"),
    }
    if any(ledger.counts.get(key) != value for key, value in derived.items()):
        raise ReviewBlocked(
            "counts-not-derived",
            "stored review_counts disagree with derived totals "
            + json.dumps(derived, sort_keys=True, separators=(",", ":")),
        )

    source_id = str(event["re_review_of"])
    source_inventory = sealed[source_id][1]
    rereview_inventory = sealed[str(event["id"])][1]
    newest = _newest_complete_event(ledger, checker, event)
    superseded = _superseded_findings(
        ledger,
        checker,
        event,
        _fixed_candidates(source_inventory, rereview_inventory),
        newest,
    )
    plan = _plan_fixed_rows(
        ledger,
        chain,
        sealed,
        event_id,
        source_id,
        source_inventory,
        rereview_inventory,
        superseded,
        str(newest["id"]) if newest is not None else None,
    )
    fixed = plan["fixed"]
    superseded = plan["superseded"]
    still_present = plan["still_present"]

    if not fixed:
        return {
            "event": event_id,
            "fixed": fixed,
            "progress_path": progress_relative,
            "source_event": source_id,
            "state": "none-fixed",
            "still_present": still_present,
            "superseded": superseded,
        }
    if not plan["replacements"] and not plan["insertions"]:
        try:
            _sync_directory(path.parent)
        except (OSError, UnicodeError) as exc:
            raise ReviewBlocked(
                "progress-invalid",
                f"ledger unchanged; directory sync failed: {exc}",
            ) from exc
        return {
            "event": event_id,
            "fixed": fixed,
            "progress_path": progress_relative,
            "source_event": source_id,
            "state": "unchanged",
            "still_present": still_present,
            "superseded": superseded,
        }

    timestamp = _timestamp()
    totals = _anticipated_totals(ledger, plan, derived)
    log_line = _log_line(timestamp, event_id, source_id, fixed, still_present)
    updated = _edited_text(ledger, text, totals, timestamp, plan, log_line)
    _atomic_write(path, temporary, raw, updated)
    return {
        "event": event_id,
        "fixed": fixed,
        "progress_path": progress_relative,
        "source_event": source_id,
        "state": "verified",
        "still_present": still_present,
        "superseded": superseded,
    }
