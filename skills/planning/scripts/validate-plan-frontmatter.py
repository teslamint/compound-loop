"""Validate a docs/plans/ plan's frontmatter against schemas/plan-schema.md.

Usage:
    python3 validate-plan-frontmatter.py <plan-path>
    python3 validate-plan-frontmatter.py --print-seal <plan-path>

Exit codes:
    0 — frontmatter passes all checks
    1 — validation failure (diagnostics on stderr)
    2 — usage error (bad arguments, missing file)

Scope: this script checks three things, all required by schemas/plan-schema.md
(the `## Status lifecycle` section) and skills/planning/SKILL.md:

  1. Parser-safety — frontmatter that a strict YAML parser would silently
     misread (malformed `---` delimiters, unquoted ` #` or `: ` inside a
     scalar value). Ported from compound-engineering's validator via
     skills/compound/scripts/validate-frontmatter.py.
  2. Schema conformance — the required-keys / enum / terminal-state-evidence
     rules in schemas/plan-schema.md: `schema` pins `plan/v1`; `type`,
     `status`, `execution` map to known enums; `date` is a valid YYYY-MM-DD calendar date;
     `status: done` requires non-empty `completed_by`; `status: superseded`
     requires `superseded_by` resolving to an existing file; `origin`, when
     present, resolves to an existing file. Unknown fields are always valid.
  3. Body seal verification — when a plan has a `body_seal` field, verify it
     matches the canonical extraction and SHA-256 hash of the body.

Path resolution for `superseded_by:` / `origin:` is repo-root-relative, where
the root is derived by ascending from the plan file's directory to the
nearest ancestor containing a `docs/` directory, falling back to the current
working directory when no ancestor qualifies — independent of the caller's
CWD (schemas/plan-schema.md).

This is a hand-rolled frontmatter reader, not a YAML parser — it only
understands the subset of YAML this schema uses (top-level scalars and
simple `- item` lists under a key). Pure stdlib, no PyYAML or other deps.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from datetime import date as calendar_date

TYPES = {"feat", "fix", "refactor", "chore", "docs"}
STATUSES = {"draft", "approved", "done", "superseded"}
TERMINAL_STATUSES = {"done", "superseded"}
EXECUTIONS = {"code", "non-code", "ops"}
REQUIRED = ["schema", "title", "type", "status", "date", "execution"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Stateful-matrix contract (schemas/plan-schema.md, hard-floor item 7). The
# contract applies only to plans dated on or after the cutover so that every
# historical approved plan body stays readable and unedited.
MATRIX_CONTRACT_CUTOVER = "2026-09-23"
MATRIX_CONTRACT_CUTOVER_DATE = calendar_date.fromisoformat(MATRIX_CONTRACT_CUTOVER)


def parsed_plan_date(value: object) -> "calendar_date | None":
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        return None
    try:
        return calendar_date.fromisoformat(value)
    except ValueError:
        return None

MATRIX_SECTION_HEADING = "## Mutation/failure-state matrix"
NO_CEREMONY_SENTENCE = (
    "No stateful ceremony in the deliverable; no mutation/failure-state matrix required."
)
MATRIX_LABEL = "mutation/failure-state matrix"
MATRIX_COLUMNS = [
    "ID / owner",
    "Pre-state → action → success",
    "Forced failure: exact partial state / injection",
    "Rerun",
    "Compensation owner",
    "Headless",
    "Cancellation or abort",
]
MATRIX_ID_COLUMN = "ID / owner"
MATRIX_FAILURE_COLUMN = "Forced failure: exact partial state / injection"
MATRIX_OUTCOMES = [".success", ".failure", ".rerun", ".compensation", ".headless", ".abort"]
FAULT_TABLE_COLUMNS = ["Transition", "Fault control", "Mechanism check"]
FAULT_NAME_COLUMN = "Fault control"
FAULT_MECHANISM_COLUMN = "Mechanism check"
TRANSITION_ID_RE = re.compile(r"^T\d+$")
FAULT_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")
INJECTION_TOKEN_RE = re.compile(r"`[a-z0-9]+(?:-[a-z0-9]+)+`")
SEPARATOR_RE = re.compile(r"[:–—]\s*\S")
STATE_SEPARATOR_RE = re.compile(r"[:–—]")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
FAULT_UNIQUE_TOKENS = ("Fault control", "Mechanism check")

# Claim inventory (schemas/plan-schema.md, hard-floor item 7). The claim
# inventory contract applies to the same cutover as the matrix contract.
CLAIM_INVENTORY_HEADING = "## Claim inventory"
CLAIM_INVENTORY_LABEL = "claim inventory"
CLAIM_INVENTORY_COLUMNS = [
    "ID",
    "Statement",
    "Layer",
    "Obligation",
    "Owner",
    "Gate",
    "Reviewer class",
]
CLAIM_INVENTORY_LINE_RE = re.compile(r"\bclaim inventory\b", re.IGNORECASE)
EMPTY_INVENTORY_RE = re.compile(r"^\s*Empty claim inventory:(?P<reason>.*)$")
CLAIM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]*$")
CLAIM_LAYERS = frozenset(("unit", "integration", "end-to-end"))
CLAIM_OBLIGATIONS = frozenset(("planning-time", "implementation-time"))
CLAIM_REVIEWER_CLASSES = frozenset(("independent-agent", "human"))

def usage_fail(msg: str) -> "NoReturn":
    sys.stderr.write(f"validate-plan-frontmatter: {msg}\n")
    sys.exit(2)

def extract_frontmatter(text: str) -> list[str]:
    """Return the frontmatter lines (between the two '---' delimiters), or
    raise ValueError with a diagnostic message if the delimiters are malformed."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        raise ValueError("file does not start with '---' frontmatter delimiter line")

    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            end_idx = i
            break
    if end_idx is None:
        raise ValueError("frontmatter not closed (no '---' line after the opening delimiter)")

    return lines[1:end_idx]

def parse_frontmatter(fm_lines: list[str], issues: "list[str] | None" = None) -> dict:
    """Parse top-level values and lists, while rejecting duplicate keys."""
    data: dict = {}
    current_key = None
    seen = set()
    reported_duplicates = set()
    for line in fm_lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        if line.startswith((" ", "\t")):
            if stripped.startswith("- ") and current_key is not None:
                item = stripped[2:].strip()
                item = _unquote(item)
                existing = data.get(current_key)
                if isinstance(existing, list):
                    existing.append(item)
                else:
                    data[current_key] = [item]
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip()
        val = val.strip()
        if key in seen and key not in reported_duplicates:
            message = "duplicate top-level frontmatter key '%s'" % key
            if issues is None:
                raise ValueError(message)
            issues.append(message)
            reported_duplicates.add(key)
        seen.add(key)
        current_key = key
        if val:
            data[key] = _unquote(val)
        else:
            data[key] = []  # placeholder; filled by subsequent "- item" lines if any
    return data

def _unquote(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
        return val[1:-1]
    return val

def compute_body_seal(text: str) -> str:
    """Compute the canonical body_seal using the literal schema extraction."""
    return hashlib.sha256(text.split('---', 2)[2].encode("utf-8")).hexdigest()

def check_parser_safety(fm_lines: list[str]) -> list[str]:
    """Port of compound-engineering's silent-corruption checks: unquoted
    ' #' (comment truncation) and ': ' (mapping confusion) in a top-level
    scalar value."""
    issues = []
    for lineno, line in enumerate(fm_lines, start=2):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in line or line.startswith((" ", "\t")):
            continue
        if stripped.startswith("- "):
            continue
        key, _, val = line.partition(":")
        val_stripped = val.strip()
        if not val_stripped:
            continue
        if val_stripped[0] in "\"'[{|>":
            continue
        if re.search(r"\s#", val_stripped):
            issues.append(
                f"line {lineno}: '{key.strip()}' value contains ' #' — quote it. "
                "YAML treats space-then-# as a comment delimiter and silently "
                "drops the rest of the value."
            )
        if re.search(r":\s", val_stripped):
            issues.append(
                f"line {lineno}: '{key.strip()}' value contains ': ' — quote it. "
                "Strict YAML parsers may treat this as a nested mapping."
            )
    return issues

def find_repo_root(start_dir: str) -> "str | None":
    """Ascend from start_dir to the nearest ancestor containing a docs/
    directory. Returns None if no ancestor qualifies."""
    current = os.path.abspath(start_dir)
    while True:
        if os.path.isdir(os.path.join(current, "docs")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def check_schema(data: dict, repo_root: str, text: str) -> list[str]:
    issues = []
    for field in REQUIRED:
        if not data.get(field):
            issues.append(f"missing required field: '{field}'")

    def scalar(key: str) -> "str | None":
        """Return data[key] if it's a plain string; otherwise record a
        'must be scalar' issue (e.g. a YAML list value) and return None so
        callers skip enum/regex/path checks on it."""
        val = data.get(key)
        if val is not None and not isinstance(val, str):
            issues.append(f"'{key}' must be a scalar value, not a list")
            return None
        return val

    schema_val = scalar("schema")
    if schema_val and schema_val != "plan/v1":
        issues.append(f"'schema' value '{schema_val}' is not 'plan/v1'")

    type_val = scalar("type")
    if type_val and type_val not in TYPES:
        issues.append(f"'type' value '{type_val}' is not one of: {sorted(TYPES)}")

    status_val = scalar("status")
    if status_val and status_val not in STATUSES:
        issues.append(f"'status' value '{status_val}' is not one of: {sorted(STATUSES)}")

    execution_val = scalar("execution")
    if execution_val and execution_val not in EXECUTIONS:
        issues.append(f"'execution' value '{execution_val}' is not one of: {sorted(EXECUTIONS)}")

    date_val = scalar("date")
    if date_val and not DATE_RE.fullmatch(date_val):
        issues.append(f"'date' value '{date_val}' does not match YYYY-MM-DD")
    elif date_val and parsed_plan_date(date_val) is None:
        issues.append(f"'date' value '{date_val}' is not a valid calendar date")

    if status_val == "done":
        completed_by = scalar("completed_by")
        if not completed_by:
            issues.append("status 'done' requires a non-empty 'completed_by'")

    if status_val == "superseded":
        superseded_by = scalar("superseded_by")
        if not superseded_by:
            issues.append("status 'superseded' requires a non-empty 'superseded_by'")
        elif not os.path.isfile(os.path.join(repo_root, superseded_by)):
            issues.append(
                f"'superseded_by' value '{superseded_by}' does not resolve to an existing file"
            )

    origin_val = scalar("origin")
    if origin_val and not os.path.isfile(os.path.join(repo_root, origin_val)):
        issues.append(f"'origin' value '{origin_val}' does not resolve to an existing file")

    body_seal_val = scalar("body_seal")
    if body_seal_val:
        if not re.fullmatch(r"[0-9a-f]{64}", body_seal_val):
            issues.append(
                f"'body_seal' value '{body_seal_val}' is not a valid 64-char lowercase hex SHA-256"
            )
        else:
            try:
                computed = compute_body_seal(text)
            except IndexError:
                issues.append(
                    "'body_seal' extraction failed: canonical body requires two '---' delimiters"
                )
            else:
                if computed != body_seal_val:
                    issues.append(
                        f"'body_seal' mismatch: expected={body_seal_val} actual={computed}. "
                        "Body was modified post-approval without re-sealing, or the seal was manually edited."
                    )
    return issues

def _unfenced_lines(text: str) -> list:
    """Return the text lines with fenced code blocks removed.

    A fenced block is a template example, never contract content. Stripping
    the fences keeps a fenced example from shadowing the real section and
    keeps a fenced sentence from satisfying the no-ceremony escape.
    """
    lines = []
    fence = None
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if fence is None and match:
            token = match.group(1)
            fence = (token[0], len(token))
            continue
        if fence is not None:
            if (
                match
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= fence[1]
                and not match.group(2).strip()
            ):
                fence = None
            continue
        lines.append(line)
    return lines


def _unfenced_text(text: str) -> str:
    return "\n".join(_unfenced_lines(text))


def _body_lines(text: str) -> "list | None":
    """Return the plan body lines with fenced code blocks removed."""
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None
    return _unfenced_lines(parts[2])


def _section_lines(text: str, heading: str) -> "list | None":
    """Return the lines of the section that starts at an exact heading."""
    lines = _body_lines(text)
    if lines is None:
        return None
    start = None
    for index, line in enumerate(lines):
        if line.rstrip() == heading:
            start = index
            break
    if start is None:
        return None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    return lines[start:end]


def _matrix_section(text: str) -> "str | None":
    """Return the body text of the '## Mutation/failure-state matrix' section,
    or None when the plan has no such heading."""
    lines = _section_lines(text, MATRIX_SECTION_HEADING)
    if lines is None:
        return None
    return "\n".join(lines)


def _claim_section(text: str) -> "str | None":
    lines = _section_lines(text, CLAIM_INVENTORY_HEADING)
    if lines is None:
        return None
    return "\n".join(lines)


def _markdown_tables(section: str) -> list:
    """Return every markdown table in a section as (header, rows): a header
    list of cell strings plus a list of row cell lists."""
    tables = []
    lines = section.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line.startswith("|") or index + 1 >= len(lines):
            index += 1
            continue
        separator = lines[index + 1].strip()
        if not re.fullmatch(r"\|[\s:\-|]+\|", separator):
            index += 1
            continue
        header = _split_row(line)
        rows = []
        cursor = index + 2
        while cursor < len(lines) and lines[cursor].strip().startswith("|"):
            rows.append(_split_row(lines[cursor].strip()))
            cursor += 1
        tables.append((header, rows))
        index = cursor
    return tables


def _split_row(line: str) -> list:
    cells = line.strip()
    if cells.startswith("|"):
        cells = cells[1:]
    if cells.endswith("|"):
        cells = cells[:-1]
    return [cell.strip() for cell in cells.split("|")]


def _transition_id(cell: str) -> str:
    """Transition IDs live in the 'ID / owner' cell. A cell with no separator
    states no ID at all, so it reads as blank."""
    if "/" not in cell:
        return ""
    return cell.split("/", 1)[0].strip()


def _fault_transition_id(cell: str) -> str:
    """Fault-control rows carry the bare transition ID."""
    return cell.replace("`", "").strip().split("/", 1)[0].strip()


def _cell_states_partial_state(cell: str, injection: str) -> bool:
    """True when the cell states an exact partial state after the injection
    boundary: a separator followed by a non-empty state description."""
    remainder = cell.replace(injection, " ", 1)
    match = SEPARATOR_RE.search(remainder)
    return bool(match and remainder[match.end():].strip())


def _claim_shaped(line: str) -> bool:
    """True when a line is a claim-table body row: seven cells whose first
    cell is a claim ID and not the header's own 'ID' cell."""
    cells = _split_row(line) if line.strip().startswith("|") else None
    if not cells or len(cells) != len(CLAIM_INVENTORY_COLUMNS):
        return False
    return bool(CLAIM_ID_RE.fullmatch(cells[0])) and cells[0] != CLAIM_INVENTORY_COLUMNS[0]


def _claim_header_shaped(header: list) -> bool:
    return bool(
        header
        and header[0] == CLAIM_INVENTORY_COLUMNS[0]
        and any(column in header[1:] for column in ("Statement", "Layer", "Obligation", "Gate", "Reviewer class"))
    )


def check_claim_inventory(data: dict, text: str) -> list[str]:
    """Enforce the claim-inventory hard floor (plan-schema.md item 7).

    Applies only to plans dated on or after MATRIX_CONTRACT_CUTOVER. Older
    plans stay readable and are historical-uncertified for replay. A plan
    carries either one canonical claim table or one empty-inventory marker.
    """
    issues = []
    parsed_date = parsed_plan_date(data.get("date"))
    if parsed_date is None:
        return issues
    if parsed_date < MATRIX_CONTRACT_CUTOVER_DATE:
        return issues

    lines = _unfenced_lines(text)
    sections = [index for index, line in enumerate(lines) if line.rstrip() == CLAIM_INVENTORY_HEADING]
    if not sections:
        issues.append(f"{CLAIM_INVENTORY_LABEL}: plan declares no claim inventory section")
        return issues
    if len(sections) != 1:
        issues.append(f"{CLAIM_INVENTORY_LABEL}: plan declares more than one claim inventory section")
        return issues

    section_start = sections[0]
    section_end = next(
        (index for index in range(section_start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    outside_lines = lines[:section_start] + lines[section_end:]
    if any(
        _split_row(line) == CLAIM_INVENTORY_COLUMNS
        or EMPTY_INVENTORY_RE.match(line.strip())
        or _claim_shaped(line)
        for line in outside_lines
    ) or any(
        _claim_header_shaped(header)
        for header, _rows in _markdown_tables("\n".join(outside_lines))
    ):
        issues.append(f"{CLAIM_INVENTORY_LABEL}: declarations appear outside the claim inventory section")
        return issues

    section_lines = lines[section_start + 1:section_end]
    headers = [
        index for index in range(section_start + 1, section_end)
        if _split_row(lines[index]) == list(CLAIM_INVENTORY_COLUMNS)
    ]
    markers = [
        index for index in range(section_start + 1, section_end)
        if EMPTY_INVENTORY_RE.match(lines[index].strip())
    ]
    claim_rows_present = any(_claim_shaped(line) for line in section_lines)

    if not headers and not markers:
        section = "\n".join(lines[section_start:section_end])
        for header, _rows in _markdown_tables(section):
            if header and header[0] == CLAIM_INVENTORY_COLUMNS[0]:
                issues.append(
                    f"{CLAIM_INVENTORY_LABEL}: claim table header is not the canonical header"
                )
                break
        else:
            issues.append(f"{CLAIM_INVENTORY_LABEL}: plan declares no claim inventory")
        return issues

    if len(headers) + len(markers) > 1:
        if headers and markers:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: plan declares an empty inventory and claim rows"
            )
        else:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: plan declares more than one claim inventory"
            )
        return issues

    if markers:
        reason = EMPTY_INVENTORY_RE.match(lines[markers[0]].strip()).group("reason").strip()
        if not reason:
            issues.append(f"{CLAIM_INVENTORY_LABEL}: empty inventory states no reason")
        if claim_rows_present:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: plan declares an empty inventory and claim rows"
            )
        return issues

    start = headers[0]
    separator = lines[start + 1] if start + 1 < len(lines) else ""
    separator_cells = _split_row(separator) if separator.strip().startswith("|") else None
    if not separator_cells or not all(
        cell and set(cell) <= set("-: ") for cell in separator_cells
    ):
        issues.append(f"{CLAIM_INVENTORY_LABEL}: claim table has no separator row")
        return issues

    claimed = []
    end = len(lines)
    for index in range(start + 2, len(lines)):
        line = lines[index]
        if not line.strip().startswith("|"):
            end = index
            break
        cells = _split_row(line)
        if len(cells) != len(CLAIM_INVENTORY_COLUMNS):
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: row {index + 1} has {len(cells)} cells, "
                f"expected {len(CLAIM_INVENTORY_COLUMNS)}"
            )
            continue
        identifier, statement, layer, obligation, owner, gate, reviewer = cells
        if not CLAIM_ID_RE.fullmatch(identifier):
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: claim ID '{identifier}' is not a valid identifier"
            )
            continue
        if not statement or not owner or not gate:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: row {identifier} has an empty or malformed field"
            )
            continue
        if layer not in CLAIM_LAYERS or obligation not in CLAIM_OBLIGATIONS:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: row {identifier} has an unknown layer, "
                "obligation, or reviewer class"
            )
            continue
        if reviewer not in CLAIM_REVIEWER_CLASSES:
            issues.append(
                f"{CLAIM_INVENTORY_LABEL}: row {identifier} has an unknown layer, "
                "obligation, or reviewer class"
            )
            continue
        claimed.append(identifier)

    if not claimed:
        if not issues:
            issues.append(f"{CLAIM_INVENTORY_LABEL}: claim table has no rows")
        return issues

    if any(_claim_shaped(line) for line in lines[:start] + lines[end:]):
        issues.append(f"{CLAIM_INVENTORY_LABEL}: plan declares claim rows outside the claim table")

    for identifier in claimed:
        if claimed.count(identifier) > 1:
            issue = f"{CLAIM_INVENTORY_LABEL}: duplicate claim ID '{identifier}'"
            if issue not in issues:
                issues.append(issue)

    return issues


def check_matrix_contract(data: dict, text: str) -> list[str]:
    """Enforce the reusable stateful-matrix contract (plan-schema.md item 7).

    Applies only to plans dated on or after MATRIX_CONTRACT_CUTOVER, so every
    historical plan body stays readable and unedited. A plan that declares no
    stateful ceremony, or that carries no matrix heading, is skipped.
    """
    issues = []
    parsed_date = parsed_plan_date(data.get("date"))
    if parsed_date is None:
        return issues
    if parsed_date < MATRIX_CONTRACT_CUTOVER_DATE:
        return issues

    plain_text = _unfenced_text(text)
    section = _matrix_section(text)
    if section is None:
        if NO_CEREMONY_SENTENCE not in plain_text:
            issues.append(
                f"{MATRIX_LABEL}: post-cutover plan needs the matrix section "
                "or the no-ceremony sentence"
            )
        return issues
    if NO_CEREMONY_SENTENCE in section:
        issues.append(
            f"{MATRIX_LABEL}: section carries the no-ceremony sentence beside matrix tables"
        )
        return issues

    tables = _markdown_tables(section)
    transition_tables = []
    fault_tables = []
    for header, rows in tables:
        header_set = set(header)
        if any(token in header_set for token in FAULT_UNIQUE_TOKENS):
            fault_tables.append((header, rows))
        elif "Transition" in header_set:
            fault_tables.append((header, rows))
        else:
            transition_tables.append((header, rows))

    if len(transition_tables) > 1:
        issues.append(f"{MATRIX_LABEL}: section has more than one transition table")
    if len(fault_tables) > 1:
        issues.append(f"{MATRIX_LABEL}: section has more than one fault-control table")

    if not transition_tables:
        issues.append(f"{MATRIX_LABEL}: section has no transition table")
        return issues

    header, rows = transition_tables[0]
    if not rows:
        issues.append(f"{MATRIX_LABEL}: transition table has no rows")

    fault_table = fault_tables[0] if fault_tables else None
    if fault_table is not None and not fault_table[1]:
        issues.append(f"{MATRIX_LABEL}: fault-control table has no rows")

    for column in MATRIX_COLUMNS:
        if column not in header:
            issues.append(f"{MATRIX_LABEL}: missing required column '{column}'")

    for suffix in MATRIX_OUTCOMES:
        if suffix not in section:
            issues.append(f"{MATRIX_LABEL}: missing required outcome '{suffix}'")

    if fault_table is None:
        issues.append(f"{MATRIX_LABEL}: fault-control table not found")

    transition_ids = []
    for offset, row in enumerate(rows):
        row_number = offset + 1
        identifier = _transition_id(row[0]) if row else ""
        if not identifier:
            issues.append(f"{MATRIX_LABEL}: row {row_number} has a blank transition ID")
            continue
        if not TRANSITION_ID_RE.fullmatch(identifier):
            issues.append(
                f"{MATRIX_LABEL}: row {row_number} transition ID '{identifier}' "
                "is not of the form T<n>"
            )
            continue
        if identifier in transition_ids:
            issues.append(f"{MATRIX_LABEL}: duplicate transition ID '{identifier}'")
            continue
        transition_ids.append(identifier)
        for column_index, column in enumerate(header):
            if column not in MATRIX_COLUMNS:
                continue
            value = row[column_index] if column_index < len(row) else ""
            if not value.strip():
                issues.append(f"{MATRIX_LABEL}: row {identifier} has a blank '{column}' cell")
        failure_index = header.index(MATRIX_FAILURE_COLUMN) if MATRIX_FAILURE_COLUMN in header else -1
        if failure_index >= 0:
            cell = row[failure_index] if failure_index < len(row) else ""
            injection = INJECTION_TOKEN_RE.search(cell)
            if not injection:
                issues.append(
                    f"{MATRIX_LABEL}: row {identifier} forced-failure cell "
                    "names no literal injection boundary"
                )
            elif not _cell_states_partial_state(cell, injection.group(0)):
                issues.append(
                    f"{MATRIX_LABEL}: row {identifier} forced-failure cell "
                    "states no exact partial state"
                )

    fault_ids = []
    if fault_table is not None:
        fault_header, fault_rows = fault_table
        for column in FAULT_TABLE_COLUMNS:
            if column not in fault_header:
                issues.append(
                    f"{MATRIX_LABEL}: missing required fault-control column '{column}'"
                )
        name_index = (
            fault_header.index(FAULT_NAME_COLUMN) if FAULT_NAME_COLUMN in fault_header else -1
        )
        mechanism_index = (
            fault_header.index(FAULT_MECHANISM_COLUMN)
            if FAULT_MECHANISM_COLUMN in fault_header
            else -1
        )
        fault_names = []
        for offset, row in enumerate(fault_rows):
            identifier = _fault_transition_id(row[0]) if row else ""
            if not identifier:
                issues.append(
                    f"{MATRIX_LABEL}: fault-control row {offset + 1} has a blank transition cell"
                )
                continue
            if identifier in fault_ids:
                issues.append(
                    f"{MATRIX_LABEL}: duplicate fault-control row for transition '{identifier}'"
                )
                continue
            fault_ids.append(identifier)
            name = ""
            if name_index >= 0 and name_index < len(row):
                raw = row[name_index]
                name = raw.replace("`", "").strip()
                if not name:
                    issues.append(
                        f"{MATRIX_LABEL}: fault-control row {identifier} has no literal fault name"
                    )
                elif not FAULT_NAME_RE.fullmatch(name):
                    issues.append(
                        f"{MATRIX_LABEL}: fault name '{name}' is not literal kebab-case"
                    )
                elif name in fault_names:
                    issues.append(f"{MATRIX_LABEL}: duplicate fault name '{name}'")
                else:
                    fault_names.append(name)
            mechanism = row[mechanism_index] if 0 <= mechanism_index < len(row) else ""
            if mechanism_index >= 0 and not mechanism.strip():
                issues.append(
                    f"{MATRIX_LABEL}: fault-control row {identifier} has no mechanism check"
                )

        for identifier in transition_ids:
            if identifier not in fault_ids:
                issues.append(f"{MATRIX_LABEL}: transition {identifier} has no fault-control row")
        for identifier in fault_ids:
            if identifier not in transition_ids:
                issues.append(
                    f"{MATRIX_LABEL}: fault-control row {identifier} matches no transition row"
                )

    return issues


def main(argv: list[str]) -> int:
    if len(argv) == 1:
        usage_fail(f"usage: {os.path.basename(argv[0])} <plan-path>")

    print_seal_mode = False
    if len(argv) == 2 and argv[1] != "--print-seal":
        plan_path = argv[1]
    elif len(argv) == 3 and argv[1] == "--print-seal":
        print_seal_mode = True
        plan_path = argv[2]
    else:
        usage_fail(f"usage: {os.path.basename(argv[0])} <plan-path>")

    if not os.path.isfile(plan_path):
        usage_fail(f"file not found: {plan_path}")

    with open(plan_path, encoding="utf-8", newline=None) as f:
        text = f.read()

    if print_seal_mode:
        try:
            seal = compute_body_seal(text)
        except IndexError:
            sys.stderr.write(
                f"FAIL: {plan_path}\n"
                "  body_seal extraction failed: canonical body requires two '---' delimiters\n"
            )
            return 1
        print(seal)
        return 0

    try:
        fm_lines = extract_frontmatter(text)
    except ValueError as e:
        sys.stderr.write(f"FAIL: {plan_path}\n  {e}\n")
        return 1

    repo_root = find_repo_root(os.path.dirname(os.path.abspath(plan_path))) or os.getcwd()

    issues = check_parser_safety(fm_lines)
    data = parse_frontmatter(fm_lines, issues)
    issues.extend(check_schema(data, repo_root, text))
    # Terminal plans (done, superseded) are closed records: the hard-floor item 7
    # contracts gate new and approved plans only. Replay collection still refuses a
    # plan without a claim inventory (evidence_contract.py), so this grants no replay.
    status = data.get("status")
    if not (isinstance(status, str) and status in TERMINAL_STATUSES):
        issues.extend(check_matrix_contract(data, text))
        issues.extend(check_claim_inventory(data, text))

    if issues:
        sys.stderr.write(f"FAIL: {plan_path}\n")
        for issue in issues:
            sys.stderr.write(f"  {issue}\n")
        return 1

    print(f"OK: {plan_path}")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
