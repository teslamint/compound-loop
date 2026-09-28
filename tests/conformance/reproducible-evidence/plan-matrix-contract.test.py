#!/usr/bin/env python3
"""Deterministic tests for the reusable plan stateful-matrix contract.

Stdlib unittest only. The validator runs as a subprocess against disposable
plan fixtures under a temporary repo root. Future-plan fixtures model a
different feature (local metric-snapshot publication) with their own
transition IDs and fault names, so a validator that merely encodes this
feature's own T0-T20 table cannot pass.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
VALIDATOR = ROOT / "skills" / "planning" / "scripts" / "validate-plan-frontmatter.py"
BOOTSTRAP_PLAN = (
    ROOT / "docs" / "plans" / "2026-09-22-001-feat-reproducible-evidence-plan.md"
)

CUTOVER_DATE = "2026-09-23"
LEGACY_DATE = "2026-09-22"

TRANSITION_COLUMNS = [
    "ID / owner",
    "Pre-state → action → success",
    "Forced failure: exact partial state / injection",
    "Rerun",
    "Compensation owner",
    "Headless",
    "Cancellation or abort",
]
OUTCOME_SUFFIXES = [
    ".success",
    ".failure",
    ".rerun",
    ".compensation",
    ".headless",
    ".abort",
]
FAULT_COLUMNS = ["Transition", "Fault control", "Mechanism check"]
ESCAPE_SENTENCE = (
    "No stateful ceremony in the deliverable; no mutation/failure-state matrix required."
)

PROSE = """## Architecture notes

The snapshot publisher stages one bundle, publishes it once, and accepts one record.

## Open unknowns

- Implementation-time: the exact temporary directory suffix.
"""

INTRO_TEMPLATE = (
    "Each transition exposes {outcomes}.\n"
    "Run probes with `bash scripts/test-metrics-snapshot.sh matrix --transition Tn --outcome all`.\n"
    "The driver uses disposable directories only and never touches live metric stores."
)

FAULT_PROSE = (
    "The fixture driver accepts literal fault names with `--outcome forced-failure`.\n"
    "A failure without its mechanism marker fails as wrong-cause evidence."
)

TRANSITION_ROWS = [
    [
        "T0 / U1",
        "Empty output directory → stage bundle → staged bundle plus manifest",
        "`after-staging-directory`: staging directory exists, final bundle absent, source tree unchanged",
        "Resume the same staged bundle only; a foreign staging hash blocks",
        "U1 removes only its own staged directory",
        "Capture runs headless; publication waits for approval",
        "Before rename: staged bytes remain; after rename: the bundle stays published",
    ],
    [
        "T1 / U1",
        "Staged bundle → publish → immutable bundle plus custody record",
        "`before-bundle-rename`: final bundle absent, owned temporary present, custody record unwritten",
        "Revalidate the staged digest, then publish exactly once",
        "U1 removes only its own temporary bundle",
        "Publish runs headless inside the sandbox",
        "Before rename: temporary bundle remains; after rename: the final bundle stays",
    ],
    [
        "T2 / U2",
        "Published bundle → verify → accepted snapshot record",
        "`after-manifest-verify`: manifest verified, record not yet accepted, source unchanged",
        "Re-run verification against the same bundle only",
        "U2 retains the verified manifest and blocks the gate",
        "Verification runs headless; acceptance needs human approval",
        "Absent or complete record only; never a partial acceptance",
    ],
]

FAULT_ROWS = [
    [
        "T0",
        "`after-staging-directory`",
        "Directory creation returns before the intercepted bundle rename.",
    ],
    [
        "T1",
        "`before-bundle-rename`",
        "Owned temporary verified; the rename is intercepted before publication.",
    ],
    [
        "T2",
        "`after-manifest-verify`",
        "Verification returns before the intercepted record acceptance.",
    ],
]

LEGACY_COLUMNS = [
    "Transition identity",
    "Pre-state",
    "Action",
    "Expected post-state",
    "Owning unit",
    "Evidence owner",
]
LEGACY_ROWS = [
    [
        "Stage metrics",
        "Empty directory",
        "Stage the bundle",
        "Staged bundle present",
        "U1",
        "U1",
    ],
    [
        "Publish metrics",
        "Staged bundle",
        "Rename the bundle",
        "Bundle published",
        "U1",
        "U2",
    ],
]

BOOTSTRAP_FAULT_NAMES = [
    "before-material-publish",
    "after-event-reservation",
    "publish-after-final",
    "before-native-task-submit",
]

CLAIM_COLUMNS = [
    "ID",
    "Statement",
    "Layer",
    "Obligation",
    "Owner",
    "Gate",
    "Reviewer class",
]
CLAIM_ROWS = [
    [
        "C1",
        "The staging directory exists after an injected staging failure.",
        "unit",
        "implementation-time",
        "U1",
        "probe",
        "independent-agent",
    ],
    [
        "C2",
        "The published bundle stays byte-identical after signature verification.",
        "integration",
        "planning-time",
        "U2",
        "review",
        "human",
    ],
]
EMPTY_INVENTORY_REASON = "the deliverable adds no acceptance criterion or live assumption"
EMPTY_INVENTORY_LINE = "Empty claim inventory: " + EMPTY_INVENTORY_REASON


def render_table(columns, rows):
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def drop_column(columns, rows, name):
    index = columns.index(name)
    kept = [c for i, c in enumerate(columns) if i != index]
    dropped = [[c for i, c in enumerate(row) if i != index] for row in rows]
    return kept, dropped


def replace_column(columns, name, replacement):
    return [replacement if c == name else c for c in columns]


def build_body(
    transition_columns=None,
    transition_rows=None,
    fault_columns=None,
    fault_rows=None,
    outcomes=None,
    include_intro=True,
    include_fault_table=True,
    include_fault_prose=True,
    extra=None,
    claim_columns=None,
    claim_rows=None,
    claim_mode="table",
):
    transition_columns = TRANSITION_COLUMNS if transition_columns is None else transition_columns
    transition_rows = TRANSITION_ROWS if transition_rows is None else transition_rows
    fault_columns = FAULT_COLUMNS if fault_columns is None else fault_columns
    fault_rows = FAULT_ROWS if fault_rows is None else fault_rows
    claim_columns = CLAIM_COLUMNS if claim_columns is None else claim_columns
    claim_rows = CLAIM_ROWS if claim_rows is None else claim_rows
    if outcomes is None:
        outcomes = list(OUTCOME_SUFFIXES)

    parts = [PROSE, "## Claim inventory", ""]
    if claim_mode == "table":
        parts.append(render_table(claim_columns, claim_rows))
    elif claim_mode == "empty":
        parts.append(EMPTY_INVENTORY_LINE)
    parts.append("")
    parts.append("## Mutation/failure-state matrix")
    parts.append("")
    if include_intro:
        if outcomes:
            listed = ", ".join(outcomes[:-1]) + ", and " + outcomes[-1]
            parts.append(INTRO_TEMPLATE.format(outcomes=listed))
        else:
            parts.append("Each transition exposes its declared outcome identities.")
        parts.append("")
    parts.append(render_table(transition_columns, transition_rows))
    parts.append("")
    if include_fault_table:
        parts.append("### Executable fault controls")
        parts.append("")
        if include_fault_prose:
            parts.append(FAULT_PROSE)
            parts.append("")
        parts.append(render_table(fault_columns, fault_rows))
        parts.append("")
    if extra:
        parts.append(extra)
        parts.append("")
    return "\n".join(parts)


def inventory_section(columns=None, rows=None, mode="table"):
    columns = CLAIM_COLUMNS if columns is None else columns
    rows = CLAIM_ROWS if rows is None else rows
    parts = ["## Claim inventory", ""]
    if mode == "table":
        parts.append(render_table(columns, rows))
    elif mode == "empty":
        parts.append(EMPTY_INVENTORY_LINE)
    return "\n".join(parts) + "\n"


def plan_text(body, date=CUTOVER_DATE, status="draft"):
    return (
        "---\n"
        "schema: plan/v1\n"
        "title: Metrics snapshot publication plan\n"
        "type: feat\n"
        "status: %s\n"
        "date: %s\n"
        "execution: code\n"
        "---\n\n%s" % (status, date, body)
    )


class MatrixContractCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        (self.tmp / "docs" / "plans").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write_plan(self, body, name="future-plan.md", date=CUTOVER_DATE, status="draft"):
        path = self.tmp / "docs" / "plans" / name
        path.write_text(plan_text(body, date=date, status=status), encoding="utf-8")
        return path

    def run_validator(self, path):
        return subprocess.run(
            [sys.executable, str(VALIDATOR), str(path)],
            capture_output=True,
            text=True,
        )

    def assert_accepted(self, path):
        completed = self.run_validator(path)
        self.assertEqual(
            completed.returncode,
            0,
            "expected acceptance, got:\n%s%s" % (completed.stdout, completed.stderr),
        )
        self.assertIn("OK:", completed.stdout)

    def assert_rejected(self, path, needle):
        completed = self.run_validator(path)
        self.assertEqual(
            completed.returncode,
            1,
            "expected rejection, got:\n%s%s" % (completed.stdout, completed.stderr),
        )
        self.assertIn("FAIL:", completed.stderr)
        self.assertIn(needle, completed.stderr)


class AcceptedShapeTests(MatrixContractCase):
    """A different feature's contract-conformant table must be accepted."""

    def test_future_plan_with_own_feature_is_accepted(self):
        self.assert_accepted(self.write_plan(build_body()))

    def test_accepted_fixture_does_not_reuse_this_feature_table(self):
        body = build_body()
        for literal in BOOTSTRAP_FAULT_NAMES:
            self.assertNotIn(literal, body)
        self.assertNotIn("T20", body)
        self.assert_accepted(self.write_plan(body))

    def test_non_contiguous_ids_from_a_different_feature_still_validate(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[0][0] = "T4 / U1"
        rows[1][0] = "T7 / U1"
        rows[2][0] = "T9 / U2"
        faults = [list(row) for row in FAULT_ROWS]
        for index, tid in enumerate(["T4", "T7", "T9"]):
            faults[index][0] = tid
        self.assert_accepted(
            self.write_plan(build_body(transition_rows=rows, fault_rows=faults))
        )

    def test_validator_merely_does_not_encode_this_feature(self):
        source = VALIDATOR.read_text(encoding="utf-8")
        for literal in BOOTSTRAP_FAULT_NAMES + ["reproducible-evidence", "tsumugi"]:
            self.assertNotIn(literal, source)

    def test_legacy_pre_cutover_matrix_stays_readable(self):
        body = PROSE + "\n## Mutation/failure-state matrix\n\n" + (
            render_table(LEGACY_COLUMNS, LEGACY_ROWS)
        ) + "\n"
        self.assert_accepted(self.write_plan(body, date=LEGACY_DATE))

    def test_escape_sentence_stays_readable(self):
        body = PROSE + "\n" + inventory_section(mode="empty") + "\n" + ESCAPE_SENTENCE + "\n"
        self.assert_accepted(self.write_plan(body))

    def test_pre_cutover_plan_without_matrix_is_untouched(self):
        self.assert_accepted(self.write_plan(PROSE, date=LEGACY_DATE))

    def test_section_without_transition_table_is_rejected(self):
        body = (
            PROSE
            + "\n"
            + inventory_section()
            + "\n## Mutation/failure-state matrix\n\n"
            + FAULT_PROSE
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(path, "mutation/failure-state matrix: section has no transition table")

    def test_renamed_heading_without_sentence_is_rejected(self):
        body = (
            PROSE
            + "\n"
            + inventory_section()
            + "\n## Mutation and failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, TRANSITION_ROWS)
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: post-cutover plan needs the matrix section "
            "or the no-ceremony sentence",
        )

    def test_missing_heading_and_sentence_leaves_no_escape(self):
        words = ESCAPE_SENTENCE.replace("mutation/failure-state matrix", "stateful matrix")
        path = self.write_plan(PROSE + "\n" + inventory_section() + "\n" + words + "\n")
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: post-cutover plan needs the matrix section "
            "or the no-ceremony sentence",
        )

    def test_real_bootstrap_plan_still_validates(self):
        self.assertTrue(BOOTSTRAP_PLAN.is_file(), "bootstrap plan missing")
        self.assert_accepted(BOOTSTRAP_PLAN)


class TransitionIdentityTests(MatrixContractCase):
    def test_blank_transition_id_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[1][0] = "U1"
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(path, "mutation/failure-state matrix: row 2 has a blank transition ID")

    def test_malformed_transition_id_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[2][0] = "S1 / U2"
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: row 3 transition ID 'S1' is not of the form T<n>",
        )

    def test_duplicate_transition_id_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[2][0] = "T0 / U2"
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(path, "mutation/failure-state matrix: duplicate transition ID 'T0'")

    def test_transition_row_without_fault_control_row_is_rejected(self):
        faults = [list(row) for row in FAULT_ROWS][:2]
        path = self.write_plan(build_body(fault_rows=faults))
        self.assert_rejected(
            path, "mutation/failure-state matrix: transition T2 has no fault-control row"
        )

    def test_fault_control_row_without_transition_row_is_rejected(self):
        extra = list(FAULT_ROWS)
        extra.append(["T9", "`before-accept-rename`", "Acceptance rename intercepted."])
        path = self.write_plan(build_body(fault_rows=extra))
        self.assert_rejected(
            path, "mutation/failure-state matrix: fault-control row T9 matches no transition row"
        )


class ColumnTests(MatrixContractCase):
    def test_missing_headless_column_is_rejected(self):
        columns, rows = drop_column(TRANSITION_COLUMNS, TRANSITION_ROWS, "Headless")
        path = self.write_plan(build_body(transition_columns=columns, transition_rows=rows))
        self.assert_rejected(
            path, "mutation/failure-state matrix: missing required column 'Headless'"
        )

    def test_missing_rerun_column_is_rejected(self):
        columns, rows = drop_column(TRANSITION_COLUMNS, TRANSITION_ROWS, "Rerun")
        path = self.write_plan(build_body(transition_columns=columns, transition_rows=rows))
        self.assert_rejected(path, "mutation/failure-state matrix: missing required column 'Rerun'")

    def test_missing_compensation_owner_column_is_rejected(self):
        columns, rows = drop_column(
            TRANSITION_COLUMNS, TRANSITION_ROWS, "Compensation owner"
        )
        path = self.write_plan(build_body(transition_columns=columns, transition_rows=rows))
        self.assert_rejected(
            path, "mutation/failure-state matrix: missing required column 'Compensation owner'"
        )

    def test_missing_cancellation_column_is_rejected(self):
        columns, rows = drop_column(
            TRANSITION_COLUMNS, TRANSITION_ROWS, "Cancellation or abort"
        )
        path = self.write_plan(build_body(transition_columns=columns, transition_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: missing required column 'Cancellation or abort'",
        )

    def test_missing_fault_mechanism_column_is_rejected(self):
        columns, rows = drop_column(FAULT_COLUMNS, FAULT_ROWS, "Mechanism check")
        path = self.write_plan(build_body(fault_columns=columns, fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: missing required fault-control column 'Mechanism check'",
        )

    def test_blank_required_cell_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[1][3] = ""
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(
            path, "mutation/failure-state matrix: row T1 has a blank 'Rerun' cell"
        )


class OutcomeTests(MatrixContractCase):
    def test_missing_each_outcome_suffix_is_rejected(self):
        for suffix in OUTCOME_SUFFIXES:
            with self.subTest(suffix=suffix):
                outcomes = [s for s in OUTCOME_SUFFIXES if s != suffix]
                path = self.write_plan(build_body(outcomes=outcomes))
                self.assert_rejected(
                    path,
                    "mutation/failure-state matrix: missing required outcome '%s'" % suffix,
                )

    def test_all_six_outcomes_present_is_accepted(self):
        self.assert_accepted(self.write_plan(build_body(outcomes=list(OUTCOME_SUFFIXES))))


class FaultControlTests(MatrixContractCase):
    def test_absent_fault_control_table_is_rejected(self):
        path = self.write_plan(build_body(include_fault_table=False))
        self.assert_rejected(
            path, "mutation/failure-state matrix: fault-control table not found"
        )

    def test_non_literal_fault_name_is_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows[1][1] = "`before_bundle_rename`"
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: fault name 'before_bundle_rename' is not literal kebab-case",
        )

    def test_blank_fault_name_is_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows[0][1] = ""
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: fault-control row T0 has no literal fault name",
        )

    def test_duplicate_fault_name_is_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows[2][1] = rows[0][1]
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path, "mutation/failure-state matrix: duplicate fault name 'after-staging-directory'"
        )

    def test_blank_mechanism_check_is_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows[2][2] = ""
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: fault-control row T2 has no mechanism check",
        )

    def test_blank_fault_transition_cell_is_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows[1][0] = ""
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: fault-control row 2 has a blank transition cell",
        )


class ForcedFailureStateTests(MatrixContractCase):
    def test_forced_failure_cell_without_injection_boundary_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[1][2] = "The publisher stops without its own temporary bundle"
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: row T1 forced-failure cell names no literal injection boundary",
        )

    def test_forced_failure_cell_without_exact_partial_state_is_rejected(self):
        rows = [list(row) for row in TRANSITION_ROWS]
        rows[1][2] = "`before-bundle-rename` the publisher stops early"
        path = self.write_plan(build_body(transition_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: row T1 forced-failure cell states no exact partial state",
        )


class EmptyTableTests(MatrixContractCase):
    """A header-only table declares no transition and no fault control."""

    def test_header_only_transition_table_is_rejected(self):
        path = self.write_plan(build_body(transition_rows=[]))
        self.assert_rejected(
            path, "mutation/failure-state matrix: transition table has no rows"
        )

    def test_header_only_fault_table_is_rejected(self):
        path = self.write_plan(build_body(fault_rows=[]))
        self.assert_rejected(path, "mutation/failure-state matrix: fault-control table has no rows")

    def test_two_header_only_tables_are_rejected(self):
        body = (
            PROSE
            + "\n"
            + inventory_section()
            + "\n## Mutation/failure-state matrix\n\n"
            + ", ".join(OUTCOME_SUFFIXES)
            + "\n\n"
            + render_table(TRANSITION_COLUMNS, [])
            + "\n\n"
            + render_table(FAULT_COLUMNS, [])
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(
            path, "mutation/failure-state matrix: transition table has no rows"
        )
        self.assert_rejected(
            path, "mutation/failure-state matrix: fault-control table has no rows"
        )


class SplitTableTests(MatrixContractCase):
    """A second table of the same shape can hide defective rows."""

    def test_second_transition_table_is_rejected(self):
        defective = [["T5 / U3", "", "no injection boundary here", "", "", "", ""]]
        path = self.write_plan(
            self._inventory_body(
                build_body(extra=render_table(TRANSITION_COLUMNS, defective))
            )
        )
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: section has more than one transition table",
        )

    def test_second_fault_table_is_rejected(self):
        path = self.write_plan(
            self._inventory_body(
                build_body(extra=render_table(FAULT_COLUMNS, [["T5", "", ""]]))
            )
        )
        self.assert_rejected(
            path, "mutation/failure-state matrix: section has more than one fault-control table"
        )

    def _inventory_body(self, body):
        return inventory_section() + "\n" + body


class DuplicateFaultRowTests(MatrixContractCase):
    def test_two_fault_rows_for_one_transition_are_rejected(self):
        rows = [list(row) for row in FAULT_ROWS]
        rows.append(["T0", "`second-fault-name`", "Another mechanism."])
        path = self.write_plan(build_body(fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: duplicate fault-control row for transition 'T0'",
        )


class SectionEscapeTests(MatrixContractCase):
    """The no-ceremony sentence only excuses a plan that carries no heading."""

    def test_sentence_inside_section_with_tables_is_rejected(self):
        defective = [["T5 / U3", "", "no injection boundary here", "", "", "", ""]]
        body = (
            PROSE
            + "\n"
            + inventory_section()
            + "\n## Mutation/failure-state matrix\n\n"
            + ESCAPE_SENTENCE
            + "\n\n"
            + render_table(TRANSITION_COLUMNS, defective)
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: section carries the no-ceremony sentence "
            "beside matrix tables",
        )

    def test_sentence_inside_section_without_tables_is_rejected(self):
        body = (
            PROSE
            + "\n"
            + inventory_section()
            + "\n## Mutation/failure-state matrix\n\n"
            + ESCAPE_SENTENCE
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: section carries the no-ceremony sentence "
            "beside matrix tables",
        )


class FencedBlockTests(MatrixContractCase):
    """Fenced code blocks are templates, not contract content."""

    def test_fenced_example_does_not_shadow_the_real_section(self):
        defective = [["T5 / U3", "", "no injection boundary here", "", "", "", ""]]
        fenced = "```markdown\n" + build_body().replace(PROSE, "") + "```\n"
        real = (
            "## Mutation/failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, defective)
            + "\n"
        )
        body = PROSE + "\n" + fenced + "\n" + real
        path = self.write_plan(body)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: row T5 forced-failure cell "
            "names no literal injection boundary",
        )

    def test_fenced_sentence_does_not_satisfy_the_escape(self):
        body = (
            PROSE
            + "\n```\n"
            + ESCAPE_SENTENCE
            + "\n```\n\n## Mutation and failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, TRANSITION_ROWS)
            + "\n"
        )
        path = self.write_plan(body)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: post-cutover plan needs the matrix section "
            "or the no-ceremony sentence",
        )

    def test_fenced_tilde_example_does_not_shadow_the_real_section(self):
        defective = [["T5 / U3", "", "no injection boundary here", "", "", "", ""]]
        fenced = "~~~markdown\n" + build_body().replace(PROSE, "") + "~~~\n"
        real = (
            "## Mutation/failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, defective)
            + "\n"
        )
        path = self.write_plan(PROSE + "\n" + fenced + "\n" + real)
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: row T5 forced-failure cell "
            "names no literal injection boundary",
        )


class HeaderClassificationTests(MatrixContractCase):
    """A table that lost its fault columns still reads as the fault table."""

    def test_dropped_fault_control_column_reports_the_missing_column(self):
        columns, rows = drop_column(FAULT_COLUMNS, FAULT_ROWS, "Fault control")
        path = self.write_plan(build_body(fault_columns=columns, fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: missing required fault-control column 'Fault control'",
        )

    def test_dropped_transition_column_reports_the_missing_column(self):
        for index, column in enumerate(TRANSITION_COLUMNS):
            with self.subTest(column=column):
                columns, rows = drop_column(TRANSITION_COLUMNS, TRANSITION_ROWS, column)
                path = self.write_plan(
                    build_body(transition_columns=columns, transition_rows=rows)
                )
                self.assert_rejected(
                    path,
                    "mutation/failure-state matrix: missing required column '%s'" % column,
                )

    def test_dropped_fault_transition_column_reports_the_missing_column(self):
        columns, rows = drop_column(FAULT_COLUMNS, FAULT_ROWS, "Transition")
        path = self.write_plan(build_body(fault_columns=columns, fault_rows=rows))
        self.assert_rejected(
            path,
            "mutation/failure-state matrix: missing required fault-control column 'Transition'",
        )


class ClaimInventoryTests(MatrixContractCase):
    """Post-cutover plans carry a machine-readable claim inventory."""

    def test_absent_inventory_is_rejected(self):
        body = build_body().replace(inventory_section(), "", 1)
        self.assertNotIn("## Claim inventory", body)
        self.assert_rejected(
            self.write_plan(body), "claim inventory: plan declares no claim inventory"
        )

    def test_two_inventories_are_rejected(self):
        body = build_body() + "\n" + inventory_section()
        self.assert_rejected(
            self.write_plan(body), "claim inventory: plan declares more than one claim inventory"
        )

    def test_empty_inventory_without_reason_is_rejected(self):
        body = (
            PROSE
            + "\n"
            + "## Claim inventory\n\nEmpty claim inventory:\n\n"
            + "## Mutation/failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, TRANSITION_ROWS)
            + "\n"
        )
        self.assert_rejected(
            self.write_plan(body), "claim inventory: empty inventory states no reason"
        )

    def test_empty_inventory_with_reason_is_accepted(self):
        self.assert_accepted(self.write_plan(build_body(claim_mode="empty")))

    def test_empty_inventory_beside_claim_rows_is_rejected(self):
        body = build_body().replace(
            "## Mutation/failure-state matrix",
            EMPTY_INVENTORY_LINE + "\n\n## Mutation/failure-state matrix",
            1,
        )
        self.assert_rejected(
            self.write_plan(body),
            "claim inventory: plan declares an empty inventory and claim rows",
        )

    def test_bad_header_is_rejected(self):
        columns = replace_column(CLAIM_COLUMNS, "Reviewer class", "Reviewer")
        path = self.write_plan(build_body(claim_columns=columns))
        self.assert_rejected(
            path, "claim inventory: claim table header is not the canonical header"
        )

    def test_missing_inventory_row_is_rejected(self):
        path = self.write_plan(build_body(claim_rows=[]))
        self.assert_rejected(
            path, "claim inventory: claim table has no rows"
        )

    def test_duplicate_claim_id_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[1][0] = "C1"
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(path, "claim inventory: duplicate claim ID 'C1'")

    def test_malformed_claim_id_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[1][0] = "2C"
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(path, "claim inventory: claim ID '2C' is not a valid identifier")

    def test_unknown_layer_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[0][2] = "component"
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C1 has an unknown layer, obligation, or reviewer class"
        )

    def test_unknown_obligation_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[0][3] = "whenever"
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C1 has an unknown layer, obligation, or reviewer class"
        )

    def test_unknown_reviewer_class_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[1][6] = "robot"
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C2 has an unknown layer, obligation, or reviewer class"
        )

    def test_blank_statement_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[0][1] = ""
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C1 has an empty or malformed field"
        )

    def test_blank_owner_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[1][4] = ""
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C2 has an empty or malformed field"
        )

    def test_blank_gate_is_rejected(self):
        rows = [list(row) for row in CLAIM_ROWS]
        rows[0][5] = ""
        path = self.write_plan(build_body(claim_rows=rows))
        self.assert_rejected(
            path, "claim inventory: row C1 has an empty or malformed field"
        )

    def test_fenced_inventory_does_not_count(self):
        fenced = "```markdown\n" + inventory_section() + "```\n"
        body = (
            PROSE
            + "\n"
            + fenced
            + "\n## Mutation/failure-state matrix\n\n"
            + render_table(TRANSITION_COLUMNS, TRANSITION_ROWS)
            + "\n"
        )
        self.assert_rejected(
            self.write_plan(body), "claim inventory: plan declares no claim inventory"
        )

    def test_pre_cutover_plan_needs_no_inventory(self):
        self.assert_accepted(self.write_plan(build_body(), date=LEGACY_DATE))

    def test_invalid_calendar_cutover_date_is_rejected(self):
        path = self.write_plan(build_body(), date="2026-08-32")
        self.assert_rejected(
            path, "'date' value '2026-08-32' is not a valid calendar date"
        )

    def test_crlf_post_cutover_inventory_marker_outside_section_is_rejected(self):
        body = (
            ESCAPE_SENTENCE
            + "\n\n## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        path = self.write_plan(body, date=CUTOVER_DATE)
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assert_rejected(
            path, "claim inventory: plan declares no claim inventory section"
        )

    def test_duplicate_old_then_new_dates_are_rejected(self):
        body = (
            ESCAPE_SENTENCE
            + "\n\n## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        path = self.write_plan(body)
        text = path.read_text(encoding="utf-8").replace(
            "date: %s\n" % CUTOVER_DATE,
            "date: 2026-08-31\ndate: 2026-09-24\n",
        )
        path.write_text(text, encoding="utf-8")
        self.assert_rejected(path, "duplicate top-level frontmatter key 'date'")

    def test_duplicate_new_then_old_dates_are_rejected(self):
        body = (
            ESCAPE_SENTENCE
            + "\n\n## Scope\nEmpty claim inventory: no acceptance criterion was added.\n"
        )
        path = self.write_plan(body)
        text = path.read_text(encoding="utf-8").replace(
            "date: %s\n" % CUTOVER_DATE,
            "date: 2026-09-24\ndate: 2026-08-31\n",
        )
        path.write_text(text, encoding="utf-8")
        self.assert_rejected(path, "duplicate top-level frontmatter key 'date'")

    def test_quoted_valid_cutover_dates_are_accepted(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                path = self.write_plan(build_body())
                text = path.read_text(encoding="utf-8").replace(
                    "date: %s\n" % CUTOVER_DATE,
                    "date: %s%s%s\n" % (quote, CUTOVER_DATE, quote),
                )
                path.write_text(text, encoding="utf-8")
                self.assert_accepted(path)

    def test_quoted_invalid_calendar_dates_are_rejected(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                path = self.write_plan(build_body())
                text = path.read_text(encoding="utf-8").replace(
                    "date: %s\n" % CUTOVER_DATE,
                    "date: %s2026-08-32%s\n" % (quote, quote),
                )
                path.write_text(text, encoding="utf-8")
                self.assert_rejected(
                    path, "'date' value '2026-08-32' is not a valid calendar date"
                )

    def test_schema_names_the_historical_uncertified_scope(self):
        schema = (
            ROOT / "skills" / "planning" / "schemas" / "plan-schema.md"
        ).read_text(encoding="utf-8")
        self.assertIn("historical-uncertified", schema)

    def test_schema_states_the_lexical_scope(self):
        schema = (
            ROOT / "skills" / "planning" / "schemas" / "plan-schema.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Probe executability is a reviewer check", schema)


if __name__ == "__main__":
    unittest.main(verbosity=2)
