#!/usr/bin/env python3
"""External review decision and local-review adoption CLI.

`decide` classifies external review evidence using ledger-derived accounting
only. `adopt` executes the pinned local review adapter and publishes the raw
output, an evidence record, and an immutable adoption artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SIBLING = Path(__file__).resolve().parents[2] / "implementing" / "scripts"
if not SIBLING.is_dir():
    sys.stderr.write("external-review-state: missing publisher sibling %s\n" % SIBLING)
    raise SystemExit(2)
sys.path.insert(0, str(SIBLING))

try:
    import phase_artifact_core as core
except ImportError as exc:  # pragma: no cover - installation damage
    sys.stderr.write("external-review-state: cannot import phase_artifact_core (%s)\n" % exc)
    raise SystemExit(2)

# Thresholds and limits.

MAX_WAIT_LINES = 2
RETRY_SECONDS = 60
MAX_ROUNDS = 3
SMALL_TIMEOUT = 30
ADAPTER_TIMEOUT = 1200
DISPLAY_LIMIT = 500
SUMMARY_TRUNCATION = 300
NEWLINE = "\n"
FORMAT_INDENT = 2
HYPHEN_LEAF = "- "

CLOCK_ENV = "EXTERNAL_REVIEW_STATE_TEST_NOW"
STAGE_ENV = "EXTERNAL_REVIEW_STATE_TEST_STAGE"
CLOCK_ALLOWANCE = "allow-deterministic-clock"
ADAPTER_TIMEOUT_ENV = "EXTERNAL_REVIEW_STATE_TEST_ADAPTER_TIMEOUT"

BAD_ARGUMENT_EXIT = 2
MODULE_FAIL = 2
OPERATIONAL_EXIT = 2

PINNED_COMPLETION = '{"type":"complete","status":"review_completed"'
PINNED_FINDINGS = '{"type":"finding"'
PINNED_ZERO = '"findings":0'
LOG_MARK = "ship: external-review \u2014 "
JOINER = "\u241f"
RULE_DIGEST_LENGTH = 16

LABEL_COMPLETED = "completed"
LABEL_ARTIFACT_FREE = "artifact-free-success"
LABEL_SKIPPED = "skipped"
LABEL_FAILED = "failed"
LABEL_PROGRESS = "in-progress"
LABEL_STUCK = "stuck"
LABEL_ABSENT = "not-applicable"
LABEL_FETCH = "fetch-failed"

SATISFIED = "satisfied"
FIRED = "fired"
WAITING = "wait"
BLOCKED = "blocked"
STALE = "stale"
LOCAL_FALLBACK = "local-fallback"

CAUSE_NO_LOCAL = "external-review-stuck-no-local-reviewer"
CAUSE_STANDALONE = "external-review-stuck-standalone"
CAUSE_INCOMPLETE = "local-review-incomplete"
CAUSE_ROUNDS = "local-review-round-cap"
CAUSE_HEAD = "local-review-head-mismatch"
CAUSE_UNOWNED = "manifest-digest-unowned"
CAUSE_SHRINK = "manifest-shrink"
CAUSE_FETCH = "fetch-failed"
CAUSE_UNKNOWN = "unknown-bucket"
CAUSE_ATTEMPTS = "attempts-supplied"
CAUSE_ROUNDS_SUPPLIED = "rounds-supplied"
CAUSE_MANIFEST_PATH = "manifest-path-refused"
CAUSE_CONSENT = "external-review-adapter-consent-required"
PUBLIC_VISIBILITY = "PUBLIC"
BINDING_EVENT = re.compile(r"standalone:external-cli:(\d+)\Z")

ADAPTER = "coderabbit"
ADAPTER_MINIMUM = (0, 9, 8)
ADAPTER_CEILING = (0, 10)
ADAPTER_RANGE = ">=0.9.8,<0.10"
# 0.9.8 keeps a stale session past `auth status`; the review call then prints this
# line prefix and exits 1 (docs/research/coderabbit-cli-0.9.8-probes/auth-error.raw.txt).
PINNED_AUTH_ERROR = '{"type":"error","errorType":"auth"'
ADAPTER_HELP = "--agent"
RECIPE = "coderabbit review --committed --base <base_ref> --agent"


class CliError(Exception):
    def __init__(self, message, status=OPERATIONAL_EXIT):
        super().__init__(message)
        self.status = status


def emit_json(document):
    sys.stdout.write(json.dumps(document, separators=(",", ":")) + NEWLINE)


def decision_payload(label, verdict, reason, advice):
    return {"class": label, "decision": verdict, "reason": reason, "next": advice}


def as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", str(1))
    return bool(value)


def parse_clock(text):
    if not text:
        return None
    token = text.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(token)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def serialize_clock(moment):
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def effective_now(options):
    supplied = getattr(options, "now", None)
    if supplied is None:
        return datetime.now(timezone.utc)
    if os.environ.get(CLOCK_ENV) != CLOCK_ALLOWANCE:
        raise CliError("--now is accepted only under %s" % CLOCK_ENV)
    parsed = parse_clock(supplied)
    if parsed is None:
        raise CliError("--now is not an ISO-8601 UTC instant: %s" % supplied)
    return parsed


def load_payload(token):
    # Inline JSON is recognised before any filesystem probe: on CPython 3.9 and
    # 3.10, Path.is_file() raises ENAMETOOLONG for a token over the name limit.
    if token.lstrip().startswith("{"):
        body = token
    else:
        location = Path(token)
        try:
            body = location.read_text(encoding="utf-8") if location.is_file() else None
        except OSError as exc:
            raise CliError("input unreadable: %s" % exc)
        if body is None:
            raise CliError("input must name a JSON file or contain a JSON object")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CliError("input is not JSON: %s" % exc)
    if not isinstance(payload, dict):
        raise CliError("input must be one JSON object")
    return payload


def int_field(payload, key, fallback=None):
    if key not in payload:
        return fallback
    value = payload[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise CliError("input field %s must be an integer" % key)
    return value


def str_field(payload, key, fallback=None):
    if key not in payload:
        return fallback
    value = payload[key]
    if value is None:
        return None
    if not isinstance(value, str):
        raise CliError("input field %s must be a string" % key)
    return value


ASSIGN = re.compile(r"^([A-Za-z_\d]+):\s?(.*)$")
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)")
CARRIED_HEAD = re.compile("(?:^|;\\s*)pr_head=([^;\\s]+)")
HEXADECIMAL = re.compile(r"[0-9a-f]{40}\Z")
BRANCH = re.compile(r"[A-Za-z0-9._/-]+\Z")


class Ledger(object):
    def __init__(self, options):
        try:
            self.repository = Path(getattr(options, "repo", None) or ".").resolve(strict=True)
        except OSError as exc:
            raise CliError("repository is not resolvable: %s" % exc)
        self.token = options.progress_path
        try:
            self.ledger_path, values = core.validate_progress(self.repository, self.token)
        except core.ArtifactBlocked as exc:
            raise CliError("invalid progress ledger: %s" % exc)
        self.artifact_root = values["artifact_root"]
        try:
            self.text = self.ledger_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("ledger unreadable: %s" % exc)
        _, _, journal = core.read_journal(self.repository, self.artifact_root)
        self.owned_digests = dict(journal["owned"])

    def lines(self):
        return self.text.splitlines()

    def scoped_path(self, trail):
        if not isinstance(trail, str):
            return None
        if trail.startswith("/"):
            try:
                trail = Path(trail).resolve().relative_to(self.repository.resolve()).as_posix()
            except ValueError:
                return None
        while trail.startswith("./"):
            trail = trail[2:]
        prefix = self.artifact_root + "/"
        if trail.startswith(prefix):
            trail = trail[len(prefix):]
        return trail


def indented_section(node, heading):
    collecting = False
    for row in node.splitlines():
        if not collecting:
            if row == heading + ":" or row.startswith(heading + ": "):
                collecting = True
            continue
        if row and not row.startswith((" ", "\t")):
            break
        yield row


def decode_scalar(token_text):
    token_text = token_text.strip()
    if token_text.startswith(("{", "[")):
        try:
            return json.loads(token_text)
        except json.JSONDecodeError:
            return token_text
    if token_text in ("", "null", "~"):
        return None
    if token_text.lower() in ("true", "false"):
        return token_text.lower() == "true"
    return token_text


BASIC_EVENT_FIELDS = frozenset((
    "id", "kind", "subject", "ordinal", "state", "reviewed_head", "result_path",
    "result_sha256", "outcome", "source_review_event", "re_review_of",
    "source_adoption_path", "source_adoption_sha256",
))


def parse_events(page):
    collected = []
    current = None
    within_inventory = False
    for raw in indented_section(page, "review_events"):
        pad = len(raw) - len(raw.lstrip())
        leaf = raw.strip()
        if pad == 2 and leaf.startswith("-"):
            assignment = ASSIGN.match(leaf[len(HYPHEN_LEAF):])
            if assignment and assignment.group(1) == "id":
                if current is not None:
                    collected.append(current)
                current = {"id": decode_scalar(assignment.group(2))}
                within_inventory = False
            continue
        if current is None:
            continue
        if pad == 4:
            assignment = ASSIGN.match(leaf)
            if not assignment:
                continue
            label = assignment.group(1)
            content = assignment.group(2).strip()
            # Only a block-form inventory owns the deeper rows that follow;
            # any later event field closes it.
            within_inventory = label == "finding_inventory" and not content
            if label == "finding_inventory":
                current[label] = decode_scalar(content) if content else []
            elif label in BASIC_EVENT_FIELDS:
                current[label] = decode_scalar(content)
            continue
        if not within_inventory:
            continue
        container = current.get("finding_inventory")
        if not isinstance(container, list):
            continue
        if pad == 6 and leaf.startswith("-"):
            assignment = ASSIGN.match(leaf[len(HYPHEN_LEAF):])
            if assignment:
                container.append({assignment.group(1): decode_scalar(assignment.group(2))})
            continue
        if pad == 8 and container:
            assignment = ASSIGN.match(leaf)
            if assignment:
                container[-1][assignment.group(1)] = decode_scalar(assignment.group(2))
    if current is not None:
        collected.append(current)
    return collected


def filter_wait_history(series, head):
    wait_entries = []
    for row in series:
        if not row.startswith("- "):
            continue
        atoms = row.split(" ", 2)
        if len(atoms) != 3:
            continue
        moment = parse_clock(atoms[1])
        remainder = atoms[2].partition(LOG_MARK)
        if remainder[1] != LOG_MARK:
            continue
        log_tail = remainder[2]
        if "; decision=wait" not in log_tail:
            continue
        chosen_relation = CARRIED_HEAD.search(log_tail)
        if chosen_relation and head and chosen_relation.group(1) != head:
            continue
        wait_entries.append((moment, log_tail))
    return wait_entries


FALLBACK_EVENT = re.compile(r"(?:^|;\s*)event=([^;\s]+)")


def count_fallback_rounds(series, current_event):
    """Count earlier local-fallback rounds: distinct events, excluding the current one.

    Re-evaluating one completed event can log more than one local-fallback line;
    those lines are one round, so the cap counts events, not lines.
    """
    rounds = set()
    for row in series:
        if not (row.startswith("- ") and LOG_MARK in row and "decision=local-fallback;" in row):
            continue
        named = FALLBACK_EVENT.search(row.partition(LOG_MARK)[2])
        key = named.group(1) if named else row
        if key != current_event:
            rounds.add(key)
    return len(rounds)


def append_wait_entry(ledger, moment, head, appended_count, posture):
    log_line = "- %s %sreviewer=external-review; reviews=0; threads=0; status=%s; bucket=pending; attempts=%d; pr_head=%s; decision=wait\n" % (
        serialize_clock(moment), LOG_MARK, posture or "unknown", appended_count, head,
    )
    try:
        with open(ledger.ledger_path, "a", encoding="utf-8") as ledger:
            ledger.write(log_line)
            ledger.flush()
    except PermissionError:
        raise CliError("ledger is not writable for the wait line", OPERATIONAL_EXIT)
    except OSError as exc:
        raise CliError("ledger wait-line append failed: %s" % exc, OPERATIONAL_EXIT)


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


def normalize_inventory(entries):
    """Reduce an inventory to comparable (fingerprint, severity) multiplicity."""
    if not isinstance(entries, list):
        return None
    tally = {}
    for item in entries:
        if not isinstance(item, dict):
            return None
        severity = str(item.get("severity"))
        if severity not in LEVELS:
            return None
        key = (fingerprint_key(item.get("fingerprint")), severity)
        tally[key] = tally.get(key, 0) + 1
    return sorted((fingerprint, severity, count) for (fingerprint, severity), count in tally.items())


RESULT_MALFORMED = "the owned result is not a review-result/v1 header plus a review-body/v1 line"
RESULT_BODY_LENGTH = "the result header body_bytes does not match the bytes after the header"
RESULT_BODY_DIGEST = "the result header body_sha256 does not match the bytes after the header"
RESULT_BODY_MANIFEST = "the result header inventory disagrees with its review-body/v1 manifest"
LEDGER_FINGERPRINT_SPELLING = "spell each object fingerprint in the ledger finding_inventory as one inline JSON object"


def owned_result_inventory(path):
    """Parse the journal-owned result bytes.

    Returns ((header, normalized rows, header rows), None) or (None, problem).
    The reviewer's verdict is the review-body/v1 manifest that starts the body:
    the header must carry body_bytes and body_sha256 binding the bytes after
    the header line, and the header inventory must equal the manifest's
    findings by fingerprint/severity multiplicity.
    """
    try:
        blob = path.read_bytes()
    except OSError:
        return None, RESULT_MALFORMED
    header_line, separator, body_blob = blob.partition(b"\n")
    if not separator:
        return None, RESULT_MALFORMED
    try:
        header = json.loads(header_line.decode("utf-8"))
        body = json.loads(body_blob.decode("utf-8").split("\n", 1)[0])
    except (UnicodeError, json.JSONDecodeError):
        return None, RESULT_MALFORMED
    if not isinstance(header, dict) or header.get("schema") != "review-result/v1":
        return None, RESULT_MALFORMED
    if not isinstance(body, dict) or body.get("schema") != "review-body/v1":
        return None, RESULT_MALFORMED
    if "body_bytes" not in header or "body_sha256" not in header:
        return None, RESULT_MALFORMED
    if header["body_bytes"] != len(body_blob):
        return None, RESULT_BODY_LENGTH
    if header["body_sha256"] != hashlib.sha256(body_blob).hexdigest():
        return None, RESULT_BODY_DIGEST
    rows = header.get("finding_inventory")
    normalized = normalize_inventory(rows)
    stated = normalize_inventory(body.get("findings"))
    if normalized is None or stated is None:
        return None, RESULT_MALFORMED
    if stated != normalized:
        return None, RESULT_BODY_MANIFEST
    return (header, normalized, rows), None


LEVELS = tuple("P%d" % position for position in range(4))
RANKS = {level: position for position, level in enumerate(LEVELS)}
FROM_ADAPTER = {"critical": LEVELS[0], "major": LEVELS[1]}


def misspelled_fingerprint(entries):
    """True when a ledger row spells its fingerprint as a YAML mapping.

    The ledger contract spells an object fingerprint as one inline JSON object;
    a block mapping parses to no value and a flow mapping stays a string.
    """
    if not isinstance(entries, list):
        return False
    for row in entries:
        if not isinstance(row, dict):
            continue
        spelled = row.get("fingerprint")
        if spelled is None or (isinstance(spelled, str) and spelled.startswith("{")):
            return True
    return False


def severity_counts(items, keyed=None):
    keyed = keyed or fingerprint_key
    severity_map = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        grade = RANKS.get(str(item.get("severity")))
        if grade is None:
            continue
        severity_map.setdefault(keyed(item.get("fingerprint")), []).append(grade)
    return severity_map


def location_key(value):
    """A finding's location (path and line) without its rule_id.

    Two runs of the adapter on one head reword every finding, so their rule_ids
    never match (docs/research/coderabbit-cli-0.9.8-probes/P1.raw.txt and
    P1-rerun.raw.txt shared none); the location is what stays put. A finding
    with no path or no line has no location: it keeps its full fingerprint, so
    it is covered only by itself and never by another line-less finding.
    """
    if isinstance(value, dict) and value.get("path") is not None and value.get("line") is not None:
        return fingerprint_key({"path": value.get("path"), "line": value.get("line"), "rule_id": None})
    return fingerprint_key(value)


def covers(available_items, required_items, keyed=None):
    """True when available_items hold every required finding by key at an
    equal-or-higher severity rank, counting multiplicity. The key is the full
    fingerprint unless keyed (such as location_key) narrows it."""
    keyed = keyed or fingerprint_key
    known_severity_ranks = severity_counts(available_items, keyed)
    for required in required_items:
        if not isinstance(required, dict):
            return False
        requested_rank = RANKS.get(str(required.get("severity")))
        available_ranks = known_severity_ranks.get(keyed(required.get("fingerprint")), [])
        sufficient_ranks = [grade for grade in available_ranks if requested_rank is not None and grade <= requested_rank]
        if not sufficient_ranks:
            return False
        # Spend the weakest sufficient grade (highest rank number). The sets a requirement
        # accepts are nested, so this matching succeeds whenever any matching does, in any
        # order; spending the strongest one could starve a later, stricter requirement
        # under one location key.
        available_ranks.remove(max(sufficient_ranks))
    return True


ADOPTION_PREFIX = "evidence/ship/"
ADOPTION_SUFFIX = "-adoption.json"


def same_head_siblings(ledger, bound_key, bound_head):
    """((path, document) list, None) for every other journal-owned adoption on
    bound_head, or (None, (cause, next)) when a candidate is damaged."""
    siblings = []
    for key in sorted(ledger.owned_digests):
        name = key[len(ADOPTION_PREFIX):]
        if key == bound_key or not key.startswith(ADOPTION_PREFIX) or "/" in name or not name.endswith(ADOPTION_SUFFIX):
            continue
        sibling_path = "%s/%s" % (ledger.artifact_root, key)
        location = ledger.repository / ledger.artifact_root / key
        try:
            intact = not location.is_symlink() and location.is_file() and core.sha256(location) == ledger.owned_digests[key]
            sibling = json.loads(location.read_text(encoding="utf-8")) if intact else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            sibling = None
        if not isinstance(sibling, dict) or not isinstance(sibling.get("findings"), list):
            return None, (CAUSE_UNOWNED, "same-head adoption candidate %s no longer matches its journal digest" % sibling_path)
        if sibling.get("pr_head") == bound_head:
            siblings.append((sibling_path, sibling))
    return siblings, None


def same_head_shortfall(ledger, bound_key, bound_document):
    """(cause, next) when a journal-owned adoption on the bound adoption's
    pr_head is damaged or holds a finding the bound adoption does not cover.

    A same-head rerun may report fewer findings; binding it must not drop the
    earlier adoption's findings from the gate.
    """
    bound_findings = bound_document.get("findings")
    siblings, problem = same_head_siblings(ledger, bound_key, bound_document.get("pr_head"))
    if problem is not None:
        return problem
    for sibling_path, sibling in siblings:
        # Two adoptions on one head come from separate adapter runs that reword every
        # finding, so compare them by location: each earlier finding needs one at the
        # same path and line at an equal or higher grade, counting multiplicity.
        if not isinstance(bound_findings, list) or not covers(bound_findings, sibling["findings"], location_key):
            return CAUSE_SHRINK, "the bound adoption omits or downgrades a finding of same-head adoption %s; run the review as a new event bound to an adoption that covers it" % sibling_path
    return None


def same_head_lane_shortfall(ledger, bound_key, bound_head, lane_rows):
    """next text when the lane result misses an exact fingerprint of another
    adoption on the same head. Location coverage between adoptions lets a
    different defect at the same line stand in for an earlier one; the lane must
    still disposition every adopted finding on the head by its own fingerprint."""
    siblings, problem = same_head_siblings(ledger, bound_key, bound_head)
    if problem is not None:
        return problem[1]
    for sibling_path, sibling in siblings:
        if not covers(lane_rows, sibling["findings"]):
            return "the lane inventory omits or downgrades a finding of same-head adoption %s" % sibling_path
    return None


def run_decide(options):
    payload = load_payload(options.input)
    barred = (("attempts", CAUSE_ATTEMPTS), ("rounds", CAUSE_ROUNDS_SUPPLIED), ("manifest_path", CAUSE_MANIFEST_PATH))
    for name, excuse in barred:
        if name in payload:
            emit_json(decision_payload(BLOCKED, BLOCKED, excuse, "remove %s; decide derives it from the ledger" % name))
            sys.stderr.write("%s: caller-supplied %s is rejected\n" % (excuse, name))
            return BAD_ARGUMENT_EXIT

    moment = effective_now(options)
    fetch_state = int_field(payload, "fetch_exit_status", 0)
    conversations = int_field(payload, "reviews", 0)
    remarks = int_field(payload, "threads", 0)
    colour = str_field(payload, "bot_bucket")
    posture = str_field(payload, "bot_state")
    fetched_pr_head = str_field(payload, "pr_head")
    run_mode = str_field(payload, "mode", "release-loop")
    submitted_local = payload.get("local")
    if submitted_local is not None and not isinstance(submitted_local, dict):
        raise CliError("input field local must be an object or null")
    if not fetched_pr_head:
        raise CliError("input field pr_head is required")

    ledger = Ledger(options)
    ledger_lines = ledger.lines()

    # A local record built for another head is invalid before anything is
    # classified, so a completed external review on the new head cannot hide it.
    if isinstance(submitted_local, dict) and submitted_local.get("pr_head") and submitted_local.get("pr_head") != fetched_pr_head:
        conclusion = decision_payload(LABEL_STUCK, STALE, None, "clear the gate, set local to null, and re-enter classification on the new head")
        conclusion["reviewed_pr_head"] = submitted_local.get("pr_head")
        conclusion["pr_head"] = fetched_pr_head
        emit_json(conclusion)
        return 0

    if fetch_state != 0:
        conclusion = decision_payload(LABEL_FETCH, FIRED, CAUSE_FETCH, "retry gh pr checks; a failed fetch never passes")
    elif conversations > 0 or remarks > 0:
        conclusion = decision_payload(LABEL_COMPLETED, SATISFIED, None, "continue with the existing review")
    elif colour is None:
        conclusion = decision_payload(LABEL_ABSENT, SATISFIED, None, "continue; no review-bot context exists")
    else:
        hue = colour.strip().lower()
        if hue == "pass":
            conclusion = decision_payload(LABEL_ARTIFACT_FREE, FIRED, "external-review-artifact-free", "fire the external review gate")
        elif hue == "skipping":
            conclusion = decision_payload(LABEL_SKIPPED, FIRED, "external-review-skipped", "fire the external review gate")
        elif hue in ("fail", "cancel"):
            conclusion = decision_payload(LABEL_FAILED, FIRED, "external-review-" + hue, "fire the external review gate")
        elif hue == "pending":
            if run_mode == "standalone":
                conclusion = decision_payload(LABEL_STUCK, BLOCKED, CAUSE_STANDALONE, RECIPE)
            else:
                pauses = filter_wait_history(ledger_lines, fetched_pr_head)
                attempts = len(pauses)
                beats = [beat for beat, _ in pauses if beat is not None]
                latest = max(beats) if beats else None
                age = (RETRY_SECONDS + 1) if latest is None else (moment - latest).total_seconds()
                # The second wait also lasts its full interval: the stuck
                # class starts only once the latest wait line is 60 s old.
                if 0 <= age < RETRY_SECONDS:
                    conclusion = decision_payload(LABEL_PROGRESS, WAITING, None, "re-fetch after %d s" % RETRY_SECONDS)
                    conclusion["attempts"] = attempts
                    conclusion["note"] = "wait line already written inside the interval"
                elif attempts >= MAX_WAIT_LINES:
                    conclusion = closed_decision(ledger, payload, submitted_local, ledger_lines, fetched_pr_head)
                else:
                    append_wait_entry(ledger, moment, fetched_pr_head, attempts + 1, posture)
                    tallies = filter_wait_history(ledger.ledger_path.read_text(encoding="utf-8").splitlines(), fetched_pr_head)
                    conclusion = decision_payload(LABEL_PROGRESS, WAITING, None, "re-fetch after %d s" % RETRY_SECONDS)
                    conclusion["attempts"] = len(tallies)
        else:
            conclusion = decision_payload(LABEL_FAILED, FIRED, CAUSE_UNKNOWN, "recognized buckets are pass, skipping, fail, cancel, pending")

    emit_json(conclusion)
    return 0


def closed_decision(ledger, payload, local_review, ledger_lines, fetched_pr_head):
    current_event = local_review.get("event_id") if isinstance(local_review, dict) else None
    if count_fallback_rounds(ledger_lines, current_event) >= MAX_ROUNDS:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_ROUNDS, "another local-review round exceeds the per-PR cap")
    if local_review is None:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_NO_LOCAL, RECIPE)
    if not as_bool(local_review.get("available", True)):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_NO_LOCAL, RECIPE)

    local_outcomes = ("match", "unavailable", "incomplete", "failed", "head-mismatch")
    bearings = ("ahead", "behind", "diverged")
    declared_outcome = local_review.get("outcome")
    if declared_outcome is not None and declared_outcome not in local_outcomes:
        raise CliError("input field local.outcome must be one of %s" % ", ".join(local_outcomes))
    stated_relation = local_review.get("head_relation")
    if stated_relation is not None and stated_relation not in bearings:
        raise CliError("input field local.head_relation must be one of %s" % ", ".join(bearings))
    if declared_outcome == "head-mismatch":
        chosen_relation = stated_relation if stated_relation in bearings else "diverged"
        remedy = {
            "ahead": "push the local commits to the PR head",
            "behind": "fetch and checkout the PR head",
            "diverged": "stop and ask the user to reconcile the diverged heads",
        }[chosen_relation]
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_HEAD, remedy)
    if declared_outcome == "unavailable":
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_NO_LOCAL, RECIPE)
    if declared_outcome in ("incomplete", "failed"):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_INCOMPLETE, "an incomplete local review is never a pass; retain the raw output path")

    local_exit_status = local_review.get("exit_status")
    if local_exit_status is not None and not isinstance(local_exit_status, int):
        raise CliError("input field local.exit_status must be an integer or null")
    local_finding_count = local_review.get("findings_count", 0)
    if local_finding_count is None:
        local_finding_count = 0
    if isinstance(local_finding_count, bool) or not isinstance(local_finding_count, int):
        raise CliError("input field local.findings_count must be an integer")
    completion_marker = as_bool(local_review.get("completion_marker"))
    zero_findings_marker = as_bool(local_review.get("zero_findings_marker"))
    diff_nonempty = as_bool(local_review.get("diff_nonempty"))

    acceptable = (
        local_exit_status == 0
        and completion_marker
        and (local_finding_count > 0 or (diff_nonempty and zero_findings_marker))
    )
    if not acceptable:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_INCOMPLETE, "an incomplete local review is never a pass; retain the raw output path")

    event_selector = local_review.get("event_id")
    adoption_selector = local_review.get("adoption_path")
    if not isinstance(event_selector, str) or not event_selector:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "dispatch a standalone external-cli event bound to the adoption artifact")
    event_record = next((page for page in parse_events(ledger.text) if page.get("id") == event_selector), None)
    if event_record is None:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "persist the started standalone event before deciding")
    if event_record.get("kind") != "standalone" or event_record.get("subject") != "external-cli":
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the event is not a standalone external-cli review; dispatch one bound to the adoption artifact")
    if event_record.get("state") != "complete":
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "complete the event result publication before deciding")
    bound_result_path = event_record.get("result_path")
    bound_result_sha256 = event_record.get("result_sha256")
    if not isinstance(bound_result_path, str) or not isinstance(bound_result_sha256, str):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "bind a journal-owned completed result before deciding")
    scoped_result = ledger.scoped_path(bound_result_path)
    if scoped_result is None or scoped_result not in ledger.owned_digests:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "publish the event result through the packaged publisher")
    if ledger.owned_digests[scoped_result] != bound_result_sha256:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "rebind the ledger digest to the journal-owned result")
    result_file = ledger.repository / ledger.artifact_root / scoped_result
    if not result_file.is_file() or result_file.is_symlink() or core.sha256(result_file) != bound_result_sha256:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the result file and ledger digest disagree")
    parsed_result, result_problem = owned_result_inventory(result_file)
    if parsed_result is None:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, result_problem)
    result_header, result_rows, raw_result_rows = parsed_result
    if result_header.get("event_id") != event_selector:
        conclusion = decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the bound result belongs to another event; publish and bind this event's own result")
        conclusion["result_event_id"] = result_header.get("event_id")
        return conclusion
    if result_header.get("reviewed_head") != fetched_pr_head:
        conclusion = decision_payload(LABEL_STUCK, STALE, None, "the bound result reviewed another head; discard the event and adoption, then re-enter classification on the fetched head")
        conclusion["result_pr_head"] = result_header.get("reviewed_head")
        conclusion["pr_head"] = fetched_pr_head
        return conclusion
    ledger_inventory = event_record.get("finding_inventory")
    if misspelled_fingerprint(ledger_inventory):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, LEDGER_FINGERPRINT_SPELLING)
    ledger_rows = normalize_inventory(ledger_inventory)
    if ledger_rows is None or ledger_rows != result_rows:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the ledger inventory disagrees with the journal-owned result bytes")

    # The event alone selects the adoption; a caller-built path may only agree.
    bound_adoption = event_record.get("source_adoption_path")
    announced_adoption = event_record.get("source_adoption_sha256")
    if not isinstance(bound_adoption, str) or not isinstance(announced_adoption, str):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the event must bind source_adoption_path and source_adoption_sha256 to the adoption artifact")
    if isinstance(adoption_selector, str) and bound_adoption != adoption_selector:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the adoption path differs from the event's bound source")
    adoption_file = Path(bound_adoption)
    if not adoption_file.is_absolute():
        adoption_file = ledger.repository / bound_adoption
    repository_root = ledger.repository.resolve()
    artifact_scope = (ledger.repository / ledger.artifact_root).resolve()
    try:
        resolved_adoption = adoption_file.resolve()
        resolved_adoption.relative_to(repository_root)
        resolved_adoption.relative_to(artifact_scope)
    except (OSError, ValueError):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the adoption artifact must live inside the run scope")
    try:
        adoption_blob = resolved_adoption.read_bytes()
        adoption_digest = hashlib.sha256(adoption_blob).hexdigest()
    except OSError:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "adoption artifact is not readable")
    scoped_adoption = ledger.scoped_path(str(resolved_adoption))
    if scoped_adoption is None or scoped_adoption not in ledger.owned_digests:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "publish the adoption artifact through the packaged publisher")
    if ledger.owned_digests[scoped_adoption] != adoption_digest:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the adoption artifact no longer matches its journal digest")
    if announced_adoption != adoption_digest:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, "the event binds a different adoption digest")
    try:
        adoption_document = json.loads(adoption_blob.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_SHRINK, "adoption artifact is missing or malformed")
    binding_problem = allocation_binding_problem(ledger, event_selector, bound_adoption, announced_adoption)
    if binding_problem is not None:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_UNOWNED, binding_problem)
    adoption_head = adoption_document.get("pr_head")
    reviewed_head = event_record.get("reviewed_head")
    if adoption_head != fetched_pr_head or reviewed_head != fetched_pr_head:
        conclusion = decision_payload(LABEL_STUCK, STALE, None, "discard the event and adoption, then re-enter classification on the fetched head")
        conclusion["reviewed_pr_head"] = adoption_head
        conclusion["event_pr_head"] = reviewed_head
        conclusion["pr_head"] = fetched_pr_head
        return conclusion
    sibling_problem = same_head_shortfall(ledger, scoped_adoption, adoption_document)
    if sibling_problem is not None:
        return decision_payload(LABEL_STUCK, BLOCKED, sibling_problem[0], sibling_problem[1])
    adoption_findings = adoption_document.get("findings")
    credited_zero = (
        local_exit_status == 0
        and completion_marker
        and local_finding_count == 0
        and diff_nonempty
        and zero_findings_marker
    )
    if not isinstance(adoption_findings, list):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_SHRINK, "adoption artifact carries no findings")
    if not adoption_findings and not credited_zero:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_SHRINK, "adoption artifact carries no findings")

    if not covers(raw_result_rows, adoption_findings):
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_SHRINK, "the lane inventory omits or downgrades an adopted finding")
    lane_gap = same_head_lane_shortfall(ledger, scoped_adoption, adoption_head, raw_result_rows)
    if lane_gap is not None:
        return decision_payload(LABEL_STUCK, BLOCKED, CAUSE_SHRINK, lane_gap)
    return decision_payload(LABEL_STUCK, LOCAL_FALLBACK, None, "apply finding dispositions before merge")


def binding_target(ledger, event_id):
    """Journal key and repo-relative path of an event's allocation binding."""
    ordinal = BINDING_EVENT.match(event_id).group(1)
    key = "evidence/ship/bindings/standalone-external-cli-%s.json" % ordinal
    return key, "%s/%s" % (ledger.artifact_root, key)


def binding_bytes(event_id, adoption_path, adoption_sha256):
    document = {
        "schema": "external-review-binding/v1",
        "event_id": event_id,
        "source_adoption_path": adoption_path,
        "source_adoption_sha256": adoption_sha256,
    }
    return json.dumps(document, indent=FORMAT_INDENT, sort_keys=True) + "\n"


BINDING_MISSING = "the event lacks its allocation binding; discard it and run the review as a new event, running external-review-state.py bind before dispatch"
BINDING_DAMAGED = "the allocation binding no longer matches its journal digest"
BINDING_REBOUND = "the event's adoption binding differs from the binding published at allocation"


def allocation_binding_problem(ledger, event_id, adoption_path, adoption_sha256):
    """Compare the event's adoption fields with its immutable allocation binding.

    The ledger row is caller-editable; the binding was published once, when
    the event was allocated, so a later rebinding of the row cannot match it.
    """
    if BINDING_EVENT.match(event_id) is None:
        return BINDING_MISSING
    key, _ = binding_target(ledger, event_id)
    owned = ledger.owned_digests.get(key)
    if owned is None:
        return BINDING_MISSING
    location = ledger.repository / ledger.artifact_root / key
    if location.is_symlink() or not location.is_file() or core.sha256(location) != owned:
        return BINDING_DAMAGED
    try:
        recorded = json.loads(location.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return BINDING_DAMAGED
    if not isinstance(recorded, dict) or (
        recorded.get("event_id"),
        recorded.get("source_adoption_path"),
        recorded.get("source_adoption_sha256"),
    ) != (event_id, adoption_path, adoption_sha256):
        return BINDING_REBOUND
    return None


def owned_result_naming(ledger, event_id):
    """Journal key of an owned review-result/v1 whose header names event_id, or None."""
    for key in sorted(ledger.owned_digests):
        try:
            with (ledger.repository / ledger.artifact_root / key).open("rb") as stream:
                header = json.loads(stream.readline().decode("utf-8"))
        except (OSError, UnicodeError, ValueError):
            continue
        if isinstance(header, dict) and header.get("schema") == "review-result/v1" and header.get("event_id") == event_id:
            return key
    return None


BIND_PAST_ALLOCATION = "the event already has a published result; bind runs only at allocation, so run the review as a new event"


def run_bind(options):
    """Publish an event's allocation binding.

    The ledger row is caller-editable, so allocation is proven from the
    journal: no result for the event may be owned yet, and an owned binding
    is never replaced.
    """
    ledger = Ledger(options)
    event_id = options.event_id
    if BINDING_EVENT.match(event_id) is None:
        raise CliError("--event-id must be standalone:external-cli:<ordinal>")
    adoption_path = options.adoption
    scoped = ledger.scoped_path(adoption_path)
    if scoped is None or not scoped.endswith("-adoption.json") or scoped not in ledger.owned_digests:
        raise CliError("--adoption must name a journal-owned adoption artifact: %s" % adoption_path)
    adoption_sha256 = ledger.owned_digests[scoped]
    adoption_file = ledger.repository / ledger.artifact_root / scoped
    if adoption_file.is_symlink() or not adoption_file.is_file() or core.sha256(adoption_file) != adoption_sha256:
        raise CliError("the adoption artifact no longer matches its journal digest")
    canonical_path = "%s/%s" % (ledger.artifact_root, scoped)
    event_record = next((page for page in parse_events(ledger.text) if page.get("id") == event_id), None)
    if event_record is None:
        raise CliError("allocate the started %s row before bind" % event_id)
    if event_record.get("kind") != "standalone" or event_record.get("subject") != "external-cli":
        raise CliError("the %s row is not a standalone external-cli event" % event_id)
    if (event_record.get("source_adoption_path"), event_record.get("source_adoption_sha256")) != (canonical_path, adoption_sha256):
        raise CliError("the %s row must bind source_adoption_path %s and source_adoption_sha256 %s" % (event_id, canonical_path, adoption_sha256))
    if ledger.scoped_path(event_record.get("result_path")) in ledger.owned_digests:
        raise CliError("%s: result_path is journal-owned" % BIND_PAST_ALLOCATION)
    named_result = owned_result_naming(ledger, event_id)
    if named_result is not None:
        raise CliError("%s: %s names it" % (BIND_PAST_ALLOCATION, named_result))
    key, target = binding_target(ledger, event_id)
    document = binding_bytes(event_id, canonical_path, adoption_sha256)
    if key in ledger.owned_digests and ledger.owned_digests[key] != hashlib.sha256(document.encode("utf-8")).hexdigest():
        raise CliError("%s already owns an allocation binding to another adoption; run the review as a new event" % event_id)
    try:
        adoption_document = json.loads(adoption_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        adoption_document = None
    if not isinstance(adoption_document, dict):
        raise CliError("the adoption artifact is malformed: %s" % canonical_path)
    sibling_problem = same_head_shortfall(ledger, scoped, adoption_document)
    if sibling_problem is not None:
        raise CliError("%s: %s" % sibling_problem)
    siblings, _ = same_head_siblings(ledger, scoped, adoption_document.get("pr_head"))
    staging_directory = ledger.repository / ledger.artifact_root / ".tmp"
    staging_directory.mkdir(parents=True, exist_ok=True)
    staged = staging_directory / Path(key).name
    staged.write_text(document, encoding="utf-8")
    core.publish(ledger.repository, ledger.token, "%s/.tmp/%s" % (ledger.artifact_root, staged.name), target)
    if staged.exists():
        staged.unlink()
    emit_json({
        "event_id": event_id,
        "binding": target,
        "source_adoption_path": canonical_path,
        "source_adoption_sha256": adoption_sha256,
        # Every other journal-owned adoption on this head: the lane takes these as inputs
        # too, because decide requires the result to list their fingerprints as well.
        "same_head_adoptions": [
            {"path": sibling_path, "sha256": ledger.owned_digests[sibling_path[len(ledger.artifact_root) + 1:]]}
            for sibling_path, _ in siblings
        ],
    })
    return 0


def decode_capture(captured):
    if captured is None:
        return ""
    if isinstance(captured, bytes):
        return captured.decode("utf-8", errors="replace")
    return captured


def adapter_patience():
    override = os.environ.get(ADAPTER_TIMEOUT_ENV)
    if override is None:
        return ADAPTER_TIMEOUT
    if os.environ.get(CLOCK_ENV) != CLOCK_ALLOWANCE:
        raise CliError("%s is accepted only under %s" % (ADAPTER_TIMEOUT_ENV, CLOCK_ENV))
    try:
        return int(override)
    except ValueError:
        raise CliError("%s is not an integer: %s" % (ADAPTER_TIMEOUT_ENV, override))


def execute_command(terms, workplace=None, patience=SMALL_TIMEOUT, keep_partial=False):
    """Run one command; returns (completed, error).

    On a timeout with keep_partial, completed carries the output captured
    before the kill (returncode None) and error is "timeout".
    """
    try:
        return subprocess.run(
            list(terms),
            cwd=workplace,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=patience,
        ), None
    except FileNotFoundError as exc:
        return None, str(exc)
    except subprocess.TimeoutExpired as expired:
        if not keep_partial:
            return None, "timeout"
        return subprocess.CompletedProcess(
            list(terms), None, decode_capture(expired.output), decode_capture(expired.stderr),
        ), "timeout"
    except OSError as exc:
        return None, str(exc)


def machine_tag():
    return "%s:%s:%s" % (socket.gethostname(), platform.system().lower(), platform.machine())


def sanitize_text(text):
    text = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "<redacted-email>", text)
    text = re.sub(r"(?i)(token|secret|password|api[_-]?key)\s*[:=]\s*\S+", r"\1=<redacted>", text)
    return text


def trim_message(text, ceiling=DISPLAY_LIMIT):
    squeezed = " ".join(sanitize_text(text).split())
    return squeezed[:ceiling] if squeezed else "(no observation)"


def git_output(ledger, *verbs):
    completed_run = subprocess.run(("git",) + verbs, cwd=str(ledger.repository), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return completed_run.returncode, completed_run.stdout.strip(), completed_run.stderr.strip()


def derive_relation(ledger, left_head, right_head):
    if left_head == right_head:
        return "equal"
    if git_output(ledger, "merge-base", "--is-ancestor", left_head, right_head)[0] == 0:
        return "behind"
    if git_output(ledger, "merge-base", "--is-ancestor", right_head, left_head)[0] == 0:
        return "ahead"
    return "diverged"


def free_ordinal(ledger):
    engaged = set()
    fashion = re.compile(r"^evidence/ship/[A-Za-z\d._-]+?-(\d+)(?:\.raw\.txt|\.md|-adoption\.json)$")
    for passport in ledger.owned_digests:
        chased = fashion.match(passport)
        if chased:
            engaged.add(int(chased.group(1)))
    prospect = 1
    while prospect in engaged:
        prospect += 1
    return prospect


def adoption_rule_id(finding_item, seen):
    """Derive a finding's rule_id from its canonical content, severity excluded.

    The same finding line keeps one identity across adoptions, so a later
    adoption never hands an earlier finding's fingerprint to a different one.
    An ordinal suffix only separates lines within one run that are identical
    apart from severity.
    """
    # Severity stays out of the identity: a regraded finding is the same
    # finding, and covers() compares the grades.
    identity = {key: value for key, value in finding_item.items() if key != "severity"}
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:RULE_DIGEST_LENGTH]
    seen[digest] = seen.get(digest, 0) + 1
    if seen[digest] == 1:
        return "adoption-%s" % digest
    return "adoption-%s-%d" % (digest, seen[digest])


def parse_adapter_output(text):
    parsed_findings = []
    identities = {}
    malformed = False
    declared_total = None
    completion_line = False
    zero_on_completion_line = False
    for line_text in text.splitlines():
        if line_text.startswith(PINNED_COMPLETION):
            completion_line = True
            if PINNED_ZERO in line_text:
                zero_on_completion_line = True
            try:
                completion_object = json.loads(line_text)
            except json.JSONDecodeError:
                malformed = True
                continue
            declared_count = completion_object.get("findings")
            if isinstance(declared_count, int) and not isinstance(declared_count, bool):
                declared_total = declared_count
        elif line_text.startswith(PINNED_FINDINGS):
            try:
                finding_item = json.loads(line_text)
            except json.JSONDecodeError:
                malformed = True
                continue
            if not isinstance(finding_item, dict):
                malformed = True
                continue
            file_path = finding_item.get("fileName")
            line_hint = None
            start_line = finding_item.get("startLine")
            instructions = finding_item.get("codegenInstructions")
            if isinstance(start_line, int) and not isinstance(start_line, bool):
                line_hint = start_line
            elif isinstance(instructions, str):
                hint_match = re.search(r"line (\d+)", instructions)
                if hint_match:
                    line_hint = int(hint_match.group(1))
            parsed_findings.append({
                "fingerprint": {
                    "path": file_path if isinstance(file_path, str) else None,
                    "line": line_hint,
                    "rule_id": adoption_rule_id(finding_item, identities),
                },
                "severity": FROM_ADAPTER.get(str(finding_item.get("severity")), LEVELS[1]),
            })
    if malformed:
        return None, parsed_findings, completion_line, zero_on_completion_line
    if declared_total is not None and declared_total != len(parsed_findings):
        return None, parsed_findings, completion_line, zero_on_completion_line
    return declared_total, parsed_findings, completion_line, zero_on_completion_line


def publish_stage(ledger, source, target, stage):
    failure_variable = core.FAILURE_ENV
    saved_failure_flag = os.environ.get(failure_variable)
    active_stage = os.environ.get(STAGE_ENV)
    try:
        if active_stage and active_stage != stage:
            os.environ.pop(failure_variable, None)
        return core.publish(ledger.repository, ledger.token, source, target)
    finally:
        if saved_failure_flag is None:
            os.environ.pop(failure_variable, None)
        else:
            os.environ[failure_variable] = saved_failure_flag


def consent_refusal(ledger):
    """The consent-required payload unless the repository is verifiably public."""
    visibility_run, visibility_error = execute_command(("gh", "repo", "view", "--json", "visibility", "--jq", ".visibility"), workplace=str(ledger.repository))
    if visibility_run is None or visibility_run.returncode != 0:
        visibility = None
        observed = trim_message((visibility_run.stderr if visibility_run else visibility_error) or "")
    else:
        visibility = (visibility_run.stdout or "").strip()
        observed = visibility or "(empty)"
    if visibility == PUBLIC_VISIBILITY:
        return None
    return {
        "outcome": "consent-required",
        "reason": CAUSE_CONSENT,
        "visibility": visibility,
        "observed": observed,
        "next": "ask the user to consent to sending the diff to the adapter service, then rerun adopt without --auto",
    }


def run_adopt(options):
    ledger = Ledger(options)
    if options.pr_number <= 0:
        raise CliError("--pr-number must be positive")
    if options.adapter != ADAPTER:
        raise CliError("unsupported adapter %s" % options.adapter)
    view_run, view_error = execute_command(("gh", "pr", "view", str(options.pr_number), "--json", "headRefOid,baseRefName"), workplace=str(ledger.repository))
    if view_run is None or view_run.returncode != 0:
        raise CliError("gh pr view failed: %s" % trim_message((view_run.stderr if view_run else view_error) or ""), OPERATIONAL_EXIT)
    try:
        pr_details = json.loads(view_run.stdout)
    except json.JSONDecodeError as exc:
        raise CliError("gh pr view emitted unparseable JSON: %s" % exc)
    remote_pr_head = pr_details.get("headRefOid")
    base_branch = pr_details.get("baseRefName")
    if not isinstance(remote_pr_head, str) or not HEXADECIMAL.match(remote_pr_head):
        raise CliError("gh pr view did not return a full headRefOid")
    if not isinstance(base_branch, str) or not BRANCH.match(base_branch):
        raise CliError("gh pr view did not return a usable baseRefName")
    base_status, base_sha, base_error = git_output(ledger, "rev-parse", "--verify", "origin/" + base_branch)
    if base_status != 0 or not base_sha or not HEXADECIMAL.match(base_sha):
        raise CliError("base binding failed: origin/%s is not resolvable (%s)" % (base_branch, trim_message(base_error)), OPERATIONAL_EXIT)
    head_status, local_head, _ = git_output(ledger, "rev-parse", "HEAD")
    if head_status != 0:
        raise CliError("HEAD is not resolvable")

    relation = derive_relation(ledger, local_head, remote_pr_head)
    if relation != "equal":
        remedies = {
            "ahead": "push",
            "behind": "fetch and checkout",
            "diverged": "stop and ask",
        }
        emit_json({
            "outcome": "head-mismatch",
            "relation": relation,
            "pr_head": remote_pr_head,
            "head": local_head,
            "next": remedies[relation],
        })
        return BAD_ARGUMENT_EXIT

    _, changed_paths, _ = git_output(ledger, "diff", "--name-only", base_sha + ".." + remote_pr_head)
    diff_is_nonempty = bool(changed_paths)
    merge_status, merge_output, _ = git_output(ledger, "merge-base", base_sha, remote_pr_head)
    merge_base = merge_output if merge_status == 0 else None

    ordinal = free_ordinal(ledger)
    shipment_name = "%s-%d" % (ADAPTER, ordinal)
    staging_directory = ledger.repository / ledger.artifact_root / ".tmp"
    staging_directory.mkdir(parents=True, exist_ok=True)
    raw_temp = staging_directory / (shipment_name + ".raw.txt")
    record_temp = staging_directory / (shipment_name + ".md")
    adoption_temp = staging_directory / (shipment_name + "-adoption.json")

    adapter_version = None
    preflight_issue = None
    if shutil.which(ADAPTER) is None:
        preflight_issue = "coderabbit binary is not on PATH"
    else:
        auth_run, auth_error = execute_command((ADAPTER, "auth", "status"), workplace=str(ledger.repository))
        if auth_run is None:
            preflight_issue = "auth status did not run: %s" % (auth_error or "error")
        elif auth_run.returncode != 0:
            preflight_issue = "auth status exited %d" % auth_run.returncode
    if preflight_issue is None:
        help_run, help_error = execute_command((ADAPTER, "review", "--help"), workplace=str(ledger.repository))
        help_text = ((help_run.stdout if help_run else "") or "") + ((help_run.stderr if help_run else "") or "")
        if help_run is None:
            preflight_issue = "review --help did not run: %s" % (help_error or "error")
        elif help_run.returncode != 0 or ADAPTER_HELP not in help_text:
            preflight_issue = "review --help does not advertise %s" % ADAPTER_HELP
    if preflight_issue is None:
        version_run, version_error = execute_command((ADAPTER, "--version"), workplace=str(ledger.repository))
        if version_run is None or version_run.returncode != 0:
            preflight_issue = "coderabbit --version failed: %s" % (version_error or "")
        else:
            version_match = SEMVER.search((version_run.stdout or "") + (version_run.stderr or ""))
            if version_match is None:
                preflight_issue = "coderabbit --version has no recognizable semver"
            else:
                version_tuple = tuple(int(part) for part in version_match.groups())
                if not (ADAPTER_MINIMUM <= version_tuple < ADAPTER_CEILING):
                    preflight_issue = "coderabbit version %s is outside %s" % (version_match.group(0), ADAPTER_RANGE)
                else:
                    adapter_version = version_match.group(0)

    adapter_arguments = (ADAPTER, "review", "--committed", "--base", base_branch, "--agent")
    command_text = " ".join(shlex.quote(part) for part in adapter_arguments)

    outcome = None
    adapter_exit = None
    findings = []
    completion_seen = False
    zero_marker = False
    standard_output = ""
    diagnostic_output = ""
    if options.auto:
        # Under --auto the adapter runs without consent only for a public
        # repository. Asked last, after the PR head is pinned and matched and
        # the preflight ran, so the answer covers the head the adapter is
        # about to send; a refusal publishes nothing.
        refusal = consent_refusal(ledger)
        if refusal is not None:
            emit_json(refusal)
            return BAD_ARGUMENT_EXIT

    if preflight_issue is not None:
        outcome = "unavailable"
    else:
        patience = adapter_patience()
        adapter_run, adapter_error = execute_command(list(adapter_arguments), workplace=str(ledger.repository), patience=patience, keep_partial=True)
        if adapter_error == "timeout":
            # Keep what the adapter printed before the kill; a timed-out run is
            # never parsed into findings and never adopted.
            outcome = "failed"
            standard_output = adapter_run.stdout
            diagnostic_output = adapter_run.stderr
            if diagnostic_output and not diagnostic_output.endswith("\n"):
                diagnostic_output += "\n"
            diagnostic_output += "adapter timed out after %d s" % patience
        elif adapter_run is None:
            outcome = "unavailable"
            preflight_issue = adapter_error or "adapter could not start"
        else:
            adapter_exit = adapter_run.returncode
            standard_output = adapter_run.stdout or ""
            diagnostic_output = adapter_run.stderr or ""
            reported_total, findings, completion_seen, zero_marker = parse_adapter_output(standard_output)
            auth_line = next((line for line in standard_output.splitlines() if line.startswith(PINNED_AUTH_ERROR)), None)
            if auth_line is not None and not completion_seen:
                # Not a review at all: the adapter could not authenticate.
                outcome = "unavailable"
                preflight_issue = "adapter authentication failed: " + auth_line
            elif adapter_exit < 0:
                outcome = "failed"
            elif reported_total is None or not completion_seen:
                outcome = "incomplete"
            elif adapter_exit != 0:
                outcome = "incomplete"
            elif findings:
                outcome = "match"
            elif diff_is_nonempty and zero_marker:
                outcome = "match"
            else:
                outcome = "incomplete"

    combined_output = standard_output
    if diagnostic_output:
        if combined_output and not combined_output.endswith("\n"):
            combined_output += "\n"
        combined_output += "--- stderr ---\n" + diagnostic_output
    raw_temp.write_text(combined_output, encoding="utf-8")
    raw_digest = core.sha256(raw_temp)

    rough_target = "%s/evidence/ship/%s.raw.txt" % (ledger.artifact_root, shipment_name)
    folio_target = "%s/evidence/ship/%s.md" % (ledger.artifact_root, shipment_name)
    adoption_target = "%s/evidence/ship/%s-adoption.json" % (ledger.artifact_root, shipment_name)

    witnessed = [
        "exit=%s" % ("null" if adapter_exit is None else adapter_exit),
        "completion_marker=%s" % ("present" if completion_seen else "absent"),
        "findings=%d" % len(findings),
    ]
    if preflight_issue:
        witnessed.append("preflight=" + trim_message(preflight_issue))
    if diagnostic_output:
        witnessed.append("stderr=" + trim_message(diagnostic_output, SUMMARY_TRUNCATION))

    front_matter = [
        "---",
        "schema: evidence-record/v1",
        "kind: local-review",
        "id: %s" % shipment_name,
        "owner: ship",
        "subject_head: %s" % local_head,
        "pr_head: %s" % remote_pr_head,
        "base_ref: %s" % base_branch,
        "base_sha: %s" % base_sha,
        "merge_base: %s" % (merge_base or "null"),
        "diff_nonempty: %s" % ("true" if diff_is_nonempty else "false"),
        "host: %s" % machine_tag(),
        "command: %s" % command_text,
        "expected: exit 0; completion marker; non-empty findings or an explicit zero-findings marker on a non-empty diff",
        "observed: %s" % "; ".join(witnessed),
        "exit_status: %s" % ("null" if adapter_exit is None else adapter_exit),
        "outcome: %s" % outcome,
        "fallback_used: false",
        "raw_output: %s" % rough_target,
        "artifact_digest: %s" % raw_digest,
        "recorded_at: %s" % serialize_clock(datetime.now(timezone.utc)),
        "---",
        "",
        "# Local review %s" % shipment_name,
        "",
        "Outcome: %s" % outcome,
        "",
    ]
    if preflight_issue:
        front_matter.extend(("Preflight: %s" % trim_message(preflight_issue), ""))
    record_temp.write_text("\n".join(front_matter), encoding="utf-8")

    adoption_record = None
    if outcome == "match":
        adoption_record = {
            "schema": "external-review-adoption/v1",
            "adapter": ADAPTER,
            "version": adapter_version,
            "command": list(adapter_arguments),
            "pr_head": remote_pr_head,
            "base_ref": base_branch,
            "base_sha": base_sha,
            "merge_base": merge_base,
            "raw_output": rough_target,
            "raw_output_sha256": raw_digest,
            "exit_status": adapter_exit,
            "findings": findings,
        }
        adoption_temp.write_text(json.dumps(adoption_record, indent=FORMAT_INDENT) + "\n", encoding="utf-8")

    published = False
    try:
        publish_stage(ledger, "%s/.tmp/%s" % (ledger.artifact_root, raw_temp.name), rough_target, "raw")
        publish_stage(ledger, "%s/.tmp/%s" % (ledger.artifact_root, record_temp.name), folio_target, "record")
        if adoption_record is not None:
            publish_stage(ledger, "%s/.tmp/%s" % (ledger.artifact_root, adoption_temp.name), adoption_target, "adoption")
        published = True
    finally:
        # A failed publication may owe the publisher a compensating retry, so
        # only a fully published transaction sweeps its temporary sources.
        if published:
            for remnant in (raw_temp, record_temp, adoption_temp):
                if remnant.exists():
                    remnant.unlink()

    emit_json({
        "outcome": outcome,
        "evidence": folio_target,
        "adoption": adoption_target if adoption_record is not None else None,
        "findings_count": len(findings),
    })
    return 0


def entry_point(argv=None):
    parser = argparse.ArgumentParser(prog="external-review-state.py")
    subparsers = parser.add_subparsers(dest="command")
    decide_parser = subparsers.add_parser("decide")
    decide_parser.add_argument("--repo", default=".")
    decide_parser.add_argument("--progress-path", required=True)
    decide_parser.add_argument("--input", required=True)
    decide_parser.add_argument("--now", default=None)
    decide_parser.set_defaults(func=run_decide)
    adopt_parser = subparsers.add_parser("adopt")
    adopt_parser.add_argument("--repo", default=".")
    adopt_parser.add_argument("--progress-path", required=True)
    adopt_parser.add_argument("--pr-number", required=True, type=int)
    adopt_parser.add_argument("--adapter", default=ADAPTER)
    adopt_parser.add_argument("--auto", action="store_true")
    adopt_parser.set_defaults(func=run_adopt)
    bind_parser = subparsers.add_parser("bind")
    bind_parser.add_argument("--repo", default=".")
    bind_parser.add_argument("--progress-path", required=True)
    bind_parser.add_argument("--event-id", required=True)
    bind_parser.add_argument("--adoption", required=True)
    bind_parser.set_defaults(func=run_bind)
    parsed_args = parser.parse_args(argv)
    if not getattr(parsed_args, "func", None):
        parser.print_usage(sys.stderr)
        return MODULE_FAIL
    try:
        return parsed_args.func(parsed_args)
    except CliError as failure:
        sys.stderr.write("%s\n" % failure)
        return failure.status
    except core.ArtifactBlocked as blocked_error:
        sys.stderr.write("%s\n" % blocked_error)
        return 2


if __name__ == "__main__":
    sys.exit(entry_point())
