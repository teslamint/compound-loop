#!/usr/bin/env python3
"""Planned-probe gate for the implementing skill.

Subcommands:
  validate  structural checks on a plan's Probes/Prerequisites blocks
  check     prerequisite gate status for one unit
  audit     one row per unit, including its owned probes
  record    execute a probe, publish an evidence record, append the ledger
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import phase_artifact_core as core  # noqa: E402

PRECEDENCE = (
    "invalid",
    "late",
    "contradiction",
    "failed",
    "unavailable",
    "missing",
    "unbriefed",
    "pass",
)

POSIX_CLASSES = {
    "[:alpha:]": "a-zA-Z",
    "[:digit:]": "0-9",
    "[:alnum:]": "a-zA-Z0-9",
    "[:space:]": " \\t\\n\\r\\f\\v",
    "[:blank:]": " \\t",
    "[:upper:]": "A-Z",
    "[:lower:]": "a-z",
    "[:xdigit:]": "0-9A-Fa-f",
    "[:word:]": "0-9A-Za-z_",
    "[:punct:]": "!-/:-@\\[-`{-~",
    "[:cntrl:]": "\\x00-\\x1f\\x7f",
    "[:print:]": "\\x20-\\x7e",
    "[:graph:]": "\\x21-\\x7e",
}

UNIT_RE = re.compile(r"^##\s+U(\d+[a-z]?)\s*:")
PROBE_RE = re.compile(r"^  P(\d+):\s*$")
FIELD_RE = re.compile(r"^    ([a-z_]+):\s?(.*)$")
STEP_RE = re.compile(r"^      \d+\.\s+\S")
PREREQ_RE = re.compile(r"^Prerequisites:\s*(.*)$")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
UNIT_COMPLETE = re.compile(r"Unit\s+(?:U)?(\d+[a-z]?):\s*complete\b(.*)", re.IGNORECASE)
COMMITS_CLAUSE = re.compile(r"\bcommits?\s+([^)\n]+)", re.IGNORECASE)
COMMIT_TOKEN = re.compile(r"[0-9a-fA-F]{4,40}\Z")
COMMIT_WORD = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{4,40}(?![0-9A-Za-z])")
UNIT_NUMBER = re.compile(r"(\d+)([a-z]?)\Z")


def unit_order(text):
    """Order and compare unit numbers: ``7`` < ``7a`` < ``7b`` < ``8``.

    Accepts ``U7a`` or ``7a``; leading zeros do not distinguish units.
    """
    text = text.lower()
    number = UNIT_NUMBER.match(text[1:] if text[:1] == "u" else text)
    return (int(number.group(1)), number.group(2))


RANGE_ITEM = re.compile(r"(\S+?)\s*(\.{2,})\s*(\S+)\Z")
SINGLE_ITEM = re.compile(r"\S+\Z")


def resolve_commit(repo, token):
    result = subprocess.run(
        ("git", "rev-parse", "--verify", "--quiet", token + "^{commit}"),
        cwd=str(repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def oriented_pair(repo, left, right):
    forwards = subprocess.run(
        ("git", "merge-base", "--is-ancestor", left, right),
        cwd=str(repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).returncode == 0
    backwards = subprocess.run(
        ("git", "merge-base", "--is-ancestor", right, left),
        cwd=str(repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).returncode == 0
    if forwards:
        return left, right
    if backwards:
        return right, left
    return None


def expand_commit_expression(repo, expression):
    """Resolve the ``commits`` tail of one ledger completion line.

    Returns ``(commits, problems)``. The list ends at ``;`` or at the first
    comma-separated item that is prose (whitespace other than around ``..``);
    a hexadecimal word in that prose item or later before ``;`` is reported,
    because it would otherwise drop out of the list unseen.
    Accepted items are abbreviated or full hexadecimal revisions and ``A..B``
    ranges in either orientation, with optional whitespace around ``..``.
    Range bases are excluded because they name the predecessor lineage, not
    work the unit landed. A three-dot range, a symbolic ref, or a revision
    that does not resolve is skipped and reported, as is a clause that names
    no commit, so a malformed clause can never silently attribute nothing.
    """
    commits = set()
    problems = []
    items = expression.split(";", 1)[0].split(",")
    for position, item in enumerate(items):
        item = item.strip()
        ranged = RANGE_ITEM.match(item)
        if ranged is None and SINGLE_ITEM.match(item) is None:
            stray = COMMIT_WORD.search(",".join(items[position:]))
            if stray is not None:
                problems.append('the list ends at prose "%s" but the clause still names %s' % (item, stray.group(0)))
            break
        if ranged is not None and ranged.group(2) != "..":
            problems.append("%s is not an A..B range" % item)
            continue
        tokens = (ranged.group(1), ranged.group(3)) if ranged is not None else (item,)
        resolved = []
        for token in tokens:
            if COMMIT_TOKEN.match(token) is None:
                problems.append("%s is not a hexadecimal revision" % token)
                continue
            commit = resolve_commit(repo, token)
            if commit is None:
                problems.append("%s does not resolve to a commit" % token)
                continue
            resolved.append(commit)
        if len(resolved) != len(tokens):
            continue
        if ranged is None:
            commits.add(resolved[0])
            continue
        left, right = resolved
        oriented = oriented_pair(repo, left, right)
        if oriented is None:
            commits.update((left, right))
            continue
        older, newer = oriented
        walked = subprocess.run(
            ("git", "rev-list", "%s..%s" % (older, newer)),
            cwd=str(repo),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        if walked.returncode == 0:
            commits.update(row.strip() for row in walked.stdout.splitlines() if row.strip())
    if not commits and not problems:
        problems.append("no commit is named")
    return commits, problems


def is_ancestor(repo, candidate, head):
    return subprocess.run(
        ("git", "merge-base", "--is-ancestor", candidate, head),
        cwd=str(repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).returncode == 0

REQUIRED_FIELDS = ("command", "expected", "fallback", "evidence")
# A fallback value's trailing comment ("none   # no fallback") is not part of
# the declaration. Only a '#' at the start or after whitespace and followed by
# whitespace or the end opens a comment, so "issue #36" stays intact.
FALLBACK_COMMENT_RE = re.compile(r"(?:^|\s+)#(?:\s.*)?$")


# --------------------------------------------------------------- plan parsing


class Probe(object):
    def __init__(self, ident, owner, line):
        self.id = ident
        self.owner = owner
        self.line = line
        self.fields = {}
        self.steps = []

    @property
    def is_procedure(self):
        return self.fields.get("command", "").strip() == "procedure"


class Unit(object):
    def __init__(self, ident):
        self.id = ident
        self.probes = []
        self.prerequisites = []


def translate_ere(pattern):
    for key, value in POSIX_CLASSES.items():
        pattern = pattern.replace(key, value)
    return pattern


def parse_expected(text):
    """Return (clauses, error). Each clause is (stream, kind, operand)."""
    raw = text.strip()
    if not raw:
        return None, "empty"
    clauses = []
    for part in raw.split("; "):
        part = part.strip()
        match = re.match(r"^exit (\d+)$", part)
        if match:
            clauses.append(("exit", "exit", int(match.group(1))))
            continue
        match = re.match(r"^(stdout|stderr) (contains|matches) (.+)$", part)
        if not match:
            return None, "unparseable"
        stream, kind, operand = match.group(1), match.group(2), match.group(3)
        if kind == "matches":
            try:
                re.compile(translate_ere(operand))
            except re.error:
                return None, "unparseable"
        clauses.append((stream, kind, operand))
    return clauses, None


def parse_plan(path):
    """Return (units, probes, errors)."""
    errors = []
    units = {}
    probes = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return {}, {}, ["plan unreadable: %s" % exc]

    unit = None
    probe = None
    in_probes = False
    in_steps = False
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = FENCE_RE.match(line)
        run = marker.group(1) if marker else ""
        if fence is not None:
            if (
                run
                and run[0] == fence[0]
                and len(run) >= fence[1]
                and not line[marker.end():].strip(" \t")
            ):
                fence = None
            continue
        if run:
            fence = (run[0], len(run), number)
            in_probes = False
            in_steps = False
            probe = None
            continue
        match = UNIT_RE.match(line)
        if match:
            in_probes = False
            in_steps = False
            probe = None
            unit = units.setdefault("U" + match.group(1), Unit("U" + match.group(1)))
            continue
        if line.split("#", 1)[0].strip() == "Probes:" and not line.startswith(" "):
            if unit is None:
                errors.append("line %d: Probes block outside a unit" % number)
            in_probes = True
            in_steps = False
            probe = None
            continue
        match = PREREQ_RE.match(line)
        if match:
            in_probes = False
            in_steps = False
            if unit is None:
                errors.append("line %d: Prerequisites line outside a unit" % number)
            else:
                unit.prerequisites = [
                    item.strip()
                    for item in match.group(1).split("#", 1)[0].split(",")
                    if item.strip()
                ]
            continue
        if not in_probes:
            continue
        if not line.strip():
            in_probes = False
            in_steps = False
            probe = None
            continue
        match = PROBE_RE.match(line)
        if match:
            ident = "P" + match.group(1)
            probe = Probe(ident, unit.id if unit else None, number)
            in_steps = False
            if ident in probes:
                errors.append("%s: owned by more than one unit" % ident)
            else:
                probes[ident] = probe
            if unit is not None:
                unit.probes.append(ident)
            continue
        match = FIELD_RE.match(line)
        if match and probe is not None:
            key, value = match.group(1), match.group(2)
            if key == "steps":
                in_steps = True
                if value.strip():
                    errors.append("%s: steps must be a list" % probe.id)
                continue
            in_steps = False
            probe.fields[key] = value
            continue
        if in_steps and STEP_RE.match(line):
            probe.steps.append(line.strip())
            continue
        errors.append("line %d: malformed probe block line" % number)
        in_probes = False
        in_steps = False
        probe = None

    if fence is not None:
        errors.append("line %d: unclosed fence" % fence[2])

    for ident in sorted(probes, key=lambda value: int(value[1:])):
        probe = probes[ident]
        for field in REQUIRED_FIELDS:
            if field not in probe.fields:
                errors.append("%s: missing %s" % (ident, field))
            elif not (declared_fallback(probe) if field == "fallback" else probe.fields[field].strip()):
                # An empty value is not a declaration: an empty or comment-only
                # fallback would otherwise count as an allowed fallback in record.
                errors.append("%s: empty %s" % (ident, field))
        expected = probe.fields.get("expected", "")
        clauses, problem = parse_expected(expected)
        if problem:
            errors.append("%s: expected unparseable" % ident)
        elif probe.is_procedure and any(item[1] == "exit" for item in clauses):
            errors.append("%s: procedure probe carries exit clause" % ident)
        if probe.is_procedure and not probe.steps:
            errors.append("%s: procedure probe without steps" % ident)
        if not probe.is_procedure and probe.steps:
            errors.append("%s: command probe carries steps" % ident)
        evidence = probe.fields.get("evidence", "")
        shape = r"^\.release-loop/runs/[^/]+/evidence/%s/probe-%s-<attempt>\.md$" % (
            probe.owner,
            ident,
        )
        if probe.owner is None or not re.match(shape, evidence.strip()):
            errors.append("%s: evidence path does not match the required shape" % ident)

    for unit in units.values():
        for prereq in unit.prerequisites:
            if prereq not in probes:
                errors.append("%s: dangling prerequisite %s" % (unit.id, prereq))
            elif probes[prereq].owner == unit.id:
                errors.append("%s: self prerequisite %s" % (unit.id, prereq))

    return units, probes, errors


# ------------------------------------------------------------------- context


class Context(object):
    def __init__(self, args):
        self.repo = Path(args.repo).resolve(strict=True)
        self.progress_relative = args.progress_path
        self.progress, values = core.validate_progress(self.repo, args.progress_path)
        self.root = values["artifact_root"]
        self.ledger_values = values
        self.plan_path = plan_path(self.repo, args.plan)
        self.units, self.probes, self.errors = parse_plan(self.plan_path)
        _, _, self.journal = core.read_journal(self.repo, self.root)
        self.owned = dict(self.journal["owned"])
        self.ledger_text = self.progress.read_text(encoding="utf-8")

    # -- ownership helpers

    def owns(self, pattern):
        return [key for key in self.owned if re.match(pattern, key)]

    def dispatched(self, unit):
        # current_unit is not a signal: implement sets it on entering a unit,
        # before Step 1a, so it would stamp a fresh unit's evidence late.
        number = unit[1:]
        if self.owns(r"^briefs/U%s-brief[^/]*\.md$" % number):
            return True
        if self.owns(r"^reports/U%s-report[^/]*\.md$" % number):
            return True
        if re.search(r"Unit %s: complete" % number, self.ledger_text):
            return True
        if re.search(r"implement: U%s dispatched" % number, self.ledger_text):
            return True
        return False

    def briefed(self, unit):
        return bool(self.owns(r"^briefs/U%s-brief[^/]*\.md$" % unit[1:]))

    def records(self, probe_id):
        found = []
        pattern = re.compile(r"^evidence/(U\d+[a-z]?)/probe-%s-(\d+)\.md$" % probe_id)
        for key in self.owned:
            match = pattern.match(key)
            if match:
                found.append((int(match.group(2)), key))
        found.sort()
        return found

    def next_attempt(self, probe_id):
        used = set()
        pattern = re.compile(
            r"^evidence/U\d+[a-z]?/probe-%s-(\d+)(?:\.md|\.raw\.txt)$" % probe_id
        )
        for key in self.owned:
            match = pattern.match(key)
            if match:
                used.add(int(match.group(1)))
        attempt = 1
        while attempt in used:
            attempt += 1
        return attempt

    def latest_record(self, probe_id):
        found = self.records(probe_id)
        if not found:
            return None
        attempt, key = found[-1]
        path = self.repo / self.root / key
        evidence = "%s/%s" % (self.root, key)

        def damaged(reason, remedy=None):
            return {
                "_invalid": True,
                "_attempt": attempt,
                "_path": evidence,
                "_reason": reason,
                "_remedy": remedy or restore_remedy(evidence, self.owned.get(key)),
            }

        if path.is_symlink() or not path.is_file():
            return damaged("published record is not a regular file")
        try:
            if core.sha256(path) != self.owned.get(key):
                return damaged("published record does not match its journal digest")
            values = read_frontmatter(path)
        except (OSError, UnicodeError):
            return damaged("published record is unreadable")

        # The record cites its raw output; that file must be the journal-owned
        # bytes the record's artifact_digest names.
        raw_output = values.get("raw_output", "")
        raw_key = raw_output[len(self.root) + 1:] if raw_output.startswith(self.root + "/") else None
        raw_owned = self.owned.get(raw_key) if raw_key else None
        if raw_owned is None:
            return damaged(
                "raw output %s is not a journal-owned artifact" % (raw_output or "(none)"),
                "republish the probe with record after restoring the journal-owned raw output, then rerun the gate",
            )
        raw_path = self.repo / self.root / raw_key
        raw_remedy = restore_remedy(raw_output, raw_owned)
        if raw_path.is_symlink() or not raw_path.is_file():
            return damaged("raw output is not a regular file", raw_remedy)
        try:
            raw_digest = core.sha256(raw_path)
        except OSError:
            return damaged("raw output is unreadable", raw_remedy)
        if raw_digest != raw_owned:
            return damaged("raw output does not match its journal digest", raw_remedy)
        if values.get("artifact_digest") != raw_owned:
            return damaged("record artifact_digest does not match its raw output")

        # An attempt counts only once the ledger carries its completion line.
        if not self.ledger_records(probe_id, attempt, values.get("outcome", ""), evidence):
            gap = damaged(
                "ledger has no implement: probe %s attempt=%d outcome=%s evidence=%s line"
                % (probe_id, attempt, values.get("outcome", ""), evidence),
                "rerun record --probe %s to append that line, then rerun the gate" % probe_id,
            )
            gap["_ledger_gap"] = values
            return gap
        # A record taken under an earlier declaration never answers for the
        # current one; record publishes a new attempt under the plan as it is.
        drift = declaration_drift(self.probes.get(probe_id), values)
        if drift:
            return damaged(
                "recorded %s differ%s from the current plan declaration"
                % (", ".join(drift), "" if len(drift) > 1 else "s"),
                "rerun record --probe %s to publish a new attempt under the current declaration, then rerun the gate"
                % probe_id,
            )
        values["_attempt"] = attempt
        values["_path"] = evidence
        return values

    def ledger_records(self, probe_id, attempt, outcome, evidence):
        return ledger_line_pattern(probe_id, attempt, outcome, evidence).search(self.ledger_text) is not None

    def unit_commits(self, unit_id):
        """Attribute one unit's landed commits from its ledger completion lines.

        Returns ``(commits, problems)``; each problem names the clause it came
        from.
        """
        cached = getattr(self, "_unit_commit_cache", None)
        if cached is None:
            cached = self._unit_commit_cache = {}
        if unit_id in cached:
            return cached[unit_id]
        number = unit_order(unit_id)
        label = "%d%s" % number
        harvested = set()
        problems = []
        for row in self.ledger_text.splitlines():
            match = UNIT_COMPLETE.search(row)
            if match is None or unit_order(match.group(1)) != number:
                continue
            clause = COMMITS_CLAUSE.search(match.group(2))
            if clause is None:
                problems.append("Unit %s: complete line carries no commits clause" % label)
                continue
            commits, faults = expand_commit_expression(self.repo, clause.group(1))
            harvested.update(commits)
            quoted = clause.group(0).split(";", 1)[0].strip()
            problems.extend(
                'Unit %s: complete commits clause "%s": %s' % (label, quoted, fault)
                for fault in faults
            )
        cached[unit_id] = (harvested, problems)
        return cached[unit_id]

    def anchor_late(self, unit, subject_head):
        if not subject_head:
            return False
        return any(
            is_ancestor(self.repo, candidate, subject_head)
            for candidate in self.unit_commits(unit)[0]
        )


def plan_path(repo, value):
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    return repo / value


def read_frontmatter(path):
    text = path.read_text(encoding="utf-8")
    values = {}
    if text.startswith("---\n"):
        body = text[4:].split("\n---", 1)[0]
        for line in body.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                values[key.strip()] = value.strip()
    return values


def parse_list(value):
    value = (value or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [item.strip() for item in value.split(",") if item.strip()]


def restore_remedy(path, digest):
    """The only remedy the publisher permits for a damaged owned final.

    The publisher refuses every publication while an owned final fails its
    digest, so ``record`` cannot run first; the bytes must return to the
    journal digest.
    """
    return "restore %s to sha256 %s, then rerun the gate" % (path, digest)


def ledger_line_pattern(probe_id, attempt, outcome, evidence):
    return re.compile(
        r"implement: probe %s attempt=%d outcome=%s evidence=%s(?:\s|$)"
        % (re.escape(probe_id), attempt, re.escape(outcome), re.escape(evidence)),
        re.MULTILINE,
    )


def declaration_drift(probe, values):
    """Fields of a probe record that differ from the probe's current declaration."""
    if probe is None:
        return []
    declared = (
        ("owner", probe.owner or ""),
        ("command", "procedure" if probe.is_procedure else probe.fields.get("command", "").strip()),
        ("expected", probe.fields.get("expected", "").strip()),
    )
    drift = [name for name, value in declared if values.get(name, "") != value]
    # A pass bought with an allowed fallback leans on that declaration, so a
    # narrower or rewritten fallback reopens the record. Any other outcome
    # stands on the observed command alone and ignores fallback edits.
    if values.get("outcome") == "unavailable" and values.get("fallback_used") == "true":
        if values.get("fallback", "") != declared_fallback(probe):
            drift.append("fallback")
    if probe.is_procedure and values.get("steps_sha256") != steps_digest(probe):
        drift.append("steps")
    return drift


def declared_fallback(probe):
    """The probe's fallback declaration without a trailing comment."""
    return FALLBACK_COMMENT_RE.sub("", probe.fields.get("fallback", "none")).strip()


def steps_digest(probe):
    return hashlib.sha256("\n".join(probe.steps).encode("utf-8")).hexdigest()


def damage_reason(probe_id, record):
    """Name a damaged record and its remedy."""
    return "%s: %s; %s" % (probe_id, record.get("_reason"), record.get("_remedy"))


def worst(statuses):
    for name in PRECEDENCE:
        if name in statuses:
            return name
    return "pass"


# ------------------------------------------------------------------ gate core


def unit_report(ctx, unit_id):
    if ctx.errors:
        return {"unit": unit_id, "prerequisites": [], "status": "invalid", "reason": "; ".join(ctx.errors)}
    unit = ctx.units.get(unit_id)
    prerequisites = []
    owned_entries = []
    statuses = []
    reasons = []
    if unit is not None and unit.prerequisites:
        # A completion line whose commits clause does not resolve would
        # attribute nothing and silently disable the anchor.
        anchor_problems = ctx.unit_commits(unit_id)[1]
        if anchor_problems:
            statuses.append("invalid")
            reasons.extend(anchor_problems)
    if unit is not None:
        # The owning unit implicitly lists its own probes. Membership in
        # late_for is consuming evidence everywhere it appears; the git anchor
        # stays dependent-scoped, as the spec says "for each dependent unit".
        entries = [(prereq, False) for prereq in unit.prerequisites]
        entries.extend((probe_id, True) for probe_id in unit.probes)
        for prereq, owned in entries:
            record = ctx.latest_record(prereq)
            if record is None:
                entry = {
                    "id": prereq,
                    "status": "missing",
                    "evidence": None,
                    "recorded_at": None,
                    "late_for": [],
                }
            elif record.get("_invalid"):
                entry = {
                    "id": prereq,
                    "status": "invalid",
                    "evidence": record.get("_path"),
                    "recorded_at": None,
                    "late_for": [],
                }
                reasons.append(damage_reason(prereq, record))
            else:
                outcome = record.get("outcome", "")
                fallback_used = record.get("fallback_used", "false") == "true"
                late_for = parse_list(record.get("late_for", "[]"))
                if outcome == "match":
                    status = "pass"
                elif outcome == "unavailable":
                    status = "pass" if fallback_used else "unavailable"
                elif outcome in ("contradiction", "failed"):
                    status = outcome
                else:
                    status = "failed"
                anchored = not owned and ctx.anchor_late(unit_id, record.get("subject_head"))
                if unit_id in late_for or anchored:
                    status = "late"
                entry = {
                    "id": prereq,
                    "status": status,
                    "evidence": record.get("_path"),
                    "recorded_at": record.get("recorded_at"),
                    "late_for": late_for,
                }
            (owned_entries if owned else prerequisites).append(entry)
            statuses.append(entry["status"])
    report = {"unit": unit_id, "prerequisites": prerequisites, "status": worst(statuses)}
    if owned_entries:
        report["owned"] = owned_entries
    if reasons:
        report["reason"] = "; ".join(reasons)
    return report


def command_validate(args):
    path = Path(args.plan)
    if not path.is_absolute() and args.repo:
        path = Path(args.repo).resolve() / args.plan
    _, _, errors = parse_plan(path)
    if errors:
        for reason in errors:
            sys.stdout.write(reason + "\n")
        return 2
    return 0


def command_check(args):
    ctx = Context(args)
    if not ctx.errors and args.unit not in ctx.units:
        reason = "unknown unit %s" % args.unit
        sys.stdout.write(
            json.dumps(
                {
                    "unit": args.unit,
                    "prerequisites": [],
                    "status": "invalid",
                    "reason": reason,
                }
            )
            + "\n"
        )
        sys.stderr.write(reason + "\n")
        return 2
    sys.stdout.write(json.dumps(unit_report(ctx, args.unit)) + "\n")
    return 0


def command_audit(args):
    ctx = Context(args)
    if ctx.errors:
        for reason in ctx.errors:
            sys.stderr.write(reason + "\n")
        return 2
    unit_ids = sorted(ctx.units, key=unit_order)
    for unit_id in unit_ids:
        row = unit_report(ctx, unit_id)
        if row["status"] == "pass" and ctx.dispatched(unit_id) and not ctx.briefed(unit_id):
            row["status"] = "unbriefed"
        # unit_report already rates the owned probes, late_for included, so
        # the row status carries the owner's late and owner_invalid only needs
        # to name the damaged owned records.
        owner_invalid = [entry["id"] for entry in row.get("owned", []) if entry["status"] == "invalid"]
        if owner_invalid:
            row["owner_invalid"] = owner_invalid
        sys.stdout.write(json.dumps(row) + "\n")
    return 0


# --------------------------------------------------------------------- record


def evaluate(clauses, exit_status, stdout, stderr):
    for stream, kind, operand in clauses:
        if kind == "exit":
            if exit_status != operand:
                return False
            continue
        text = stdout if stream == "stdout" else stderr
        if kind == "contains":
            if operand not in text:
                return False
        else:
            if not re.search(translate_ere(operand), text):
                return False
    return True


def derive_outcome(clauses, exit_status, stdout, stderr, completed):
    if completed and (exit_status == 127 or re.search(r"command not found", stderr)):
        return "unavailable"
    if not completed or (exit_status is not None and exit_status < 0):
        return "failed"
    if evaluate(clauses, exit_status, stdout, stderr):
        return "match"
    return "contradiction"


def host_string():
    return "%s:%s:%s" % (socket.gethostname(), platform.system().lower(), platform.machine())


def timestamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def command_record(args):
    ctx = Context(args)
    if ctx.errors:
        for reason in ctx.errors:
            sys.stderr.write(reason + "\n")
        return 2
    probe = ctx.probes.get(args.probe)
    if probe is None:
        sys.stderr.write("unknown probe %s\n" % args.probe)
        return 2
    clauses, problem = parse_expected(probe.fields["expected"])
    if problem:
        sys.stderr.write("%s: expected unparseable\n" % probe.id)
        return 2

    if not os.access(str(ctx.progress), os.W_OK):
        sys.stderr.write("ledger is not writable: %s\n" % ctx.progress_relative)
        return 2

    # A published attempt whose ledger line never landed (an interrupted
    # record) is completed, not re-run: append the missing line only.
    latest = ctx.latest_record(probe.id)
    if latest is not None and latest.get("_ledger_gap") is not None:
        values = latest["_ledger_gap"]
        append_ledger_line(
            ctx,
            probe.id,
            latest["_attempt"],
            values.get("outcome", ""),
            latest["_path"],
            values.get("subject_head", ""),
        )
        sys.stdout.write(
            json.dumps(
                {
                    "probe": probe.id,
                    "attempt": latest["_attempt"],
                    "outcome": values.get("outcome", ""),
                    "evidence": latest["_path"],
                    "recovered": True,
                }
            )
            + "\n"
        )
        return 0

    procedure = probe.is_procedure
    if procedure and not (args.observer and args.observed_file):
        sys.stderr.write("procedure probe requires --observer and --observed-file\n")
        return 2

    head = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=str(ctx.repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    subject_head = head.stdout.strip() if head.returncode == 0 else ""

    completed = True
    if procedure:
        exit_status = None
        try:
            observed_text = Path(args.observed_file).read_text(encoding="utf-8")
        except OSError as exc:
            sys.stderr.write("observed file unreadable: %s\n" % exc)
            return 2
        stdout, stderr = observed_text, ""
        raw_text = observed_text
        if not observed_text.strip():
            sys.stderr.write("procedure probe produced no observation\n")
            return 2
        outcome = "match" if evaluate(clauses, None, stdout, stderr) else "contradiction"
    else:
        try:
            result = subprocess.run(
                probe.fields["command"],
                shell=True,
                cwd=str(ctx.repo),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=600,
            )
            exit_status = result.returncode
            stdout, stderr = result.stdout, result.stderr
        except subprocess.TimeoutExpired:
            completed = False
            exit_status = None
            stdout, stderr = "", ""
        if completed and exit_status == 0 and not stdout and not stderr:
            sys.stderr.write("probe completed with no observable output\n")
            return 2
        raw_text = "--- stdout ---\n%s--- stderr ---\n%s" % (stdout, stderr)
        outcome = derive_outcome(clauses, exit_status, stdout, stderr, completed)

    fallback = declared_fallback(probe)
    fallback_used = outcome == "unavailable" and fallback.lower() != "none"

    attempt = ctx.next_attempt(probe.id)

    late_for = [
        unit.id
        for unit in sorted(ctx.units.values(), key=lambda item: unit_order(item.id))
        if (probe.id in unit.prerequisites or unit.id == probe.owner)
        and ctx.dispatched(unit.id)
    ]

    stem = "probe-%s-%d" % (probe.id, attempt)
    tmp_dir = ctx.repo / ctx.root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    raw_tmp = tmp_dir / (stem + ".raw.txt")
    raw_tmp.write_text(raw_text, encoding="utf-8")
    digest = core.sha256(raw_tmp)

    raw_target = "%s/evidence/%s/%s.raw.txt" % (ctx.root, probe.owner, stem)
    md_target = "%s/evidence/%s/%s.md" % (ctx.root, probe.owner, stem)

    observed = " ".join(sanitize(raw_text).split())[:400] or "(no observation)"
    record_lines = [
        "---",
        "schema: evidence-record/v1",
        "kind: planned-probe",
        "id: %s" % probe.id,
        "owner: %s" % probe.owner,
        "subject_head: %s" % subject_head,
        "host: %s" % host_string(),
        "command: %s" % ("procedure" if procedure else probe.fields["command"]),
        "expected: %s" % probe.fields["expected"],
        "fallback: %s" % fallback,
    ]
    if procedure:
        record_lines.append("steps_sha256: %s" % steps_digest(probe))
    record_lines += [
        "observed: %s" % observed,
        "exit_status: %s" % ("null" if exit_status is None else exit_status),
        "outcome: %s" % outcome,
        "fallback_used: %s" % ("true" if fallback_used else "false"),
        "late_for: [%s]" % ", ".join(late_for),
        "raw_output: %s" % raw_target,
        "artifact_digest: %s" % digest,
        "observer: %s" % (args.observer or "null"),
        "recorded_at: %s" % timestamp(),
        "---",
        "",
        "# Probe %s attempt %d" % (probe.id, attempt),
        "",
        "Outcome: %s" % outcome,
        "",
    ]
    md_tmp = tmp_dir / (stem + ".md")
    md_tmp.write_text("\n".join(record_lines), encoding="utf-8")

    core.publish(
        ctx.repo,
        ctx.progress_relative,
        "%s/.tmp/%s.raw.txt" % (ctx.root, stem),
        raw_target,
    )
    core.publish(
        ctx.repo,
        ctx.progress_relative,
        "%s/.tmp/%s.md" % (ctx.root, stem),
        md_target,
    )

    for leftover in sorted(tmp_dir.glob("probe-%s-*" % probe.id)):
        if leftover.is_file():
            leftover.unlink()

    append_ledger_line(ctx, probe.id, attempt, outcome, md_target, subject_head)
    sys.stdout.write(json.dumps({"probe": probe.id, "attempt": attempt, "outcome": outcome, "evidence": md_target}) + "\n")
    return 0


def append_ledger_line(ctx, probe_id, attempt, outcome, evidence, subject_head):
    text = ctx.progress.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    text += "- %s implement: probe %s attempt=%d outcome=%s evidence=%s head=%s host=%s\n" % (
        timestamp(),
        probe_id,
        attempt,
        outcome,
        evidence,
        subject_head,
        socket.gethostname(),
    )
    ctx.progress.write_text(text, encoding="utf-8")


def sanitize(text):
    cleaned = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "<redacted-email>", text)
    cleaned = re.sub(r"(?i)(token|secret|password|api[_-]?key)\s*[:=]\s*\S+", r"\1=<redacted>", cleaned)
    return cleaned


# ----------------------------------------------------------------------- main


def add_common(parser, need_progress=True):
    parser.add_argument("--repo", default=".")
    parser.add_argument("--progress-path", required=need_progress)
    parser.add_argument("--plan", required=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="probe-gate.py")
    subparsers = parser.add_subparsers(dest="command")

    validate = subparsers.add_parser("validate")
    validate.add_argument("--repo", default=None)
    validate.add_argument("--progress-path", default=None)
    validate.add_argument("--plan", required=True)
    validate.set_defaults(func=command_validate)

    check = subparsers.add_parser("check")
    check.add_argument("--unit", required=True)
    add_common(check)
    check.set_defaults(func=command_check)

    audit = subparsers.add_parser("audit")
    audit.add_argument("--all", action="store_true")
    add_common(audit)
    audit.set_defaults(func=command_audit)

    record = subparsers.add_parser("record")
    record.add_argument("--probe", required=True)
    record.add_argument("--observer", default=None)
    record.add_argument("--observed-file", default=None)
    add_common(record)
    record.set_defaults(func=command_record)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_usage(sys.stderr)
        return 2
    try:
        return args.func(args)
    except core.ArtifactBlocked as exc:
        sys.stderr.write("%s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
