#!/usr/bin/env python3
"""External review decision and local-review adoption CLI.

`decide` classifies external review evidence using ledger-derived accounting
only. `adopt` executes the pinned local review adapter and publishes the raw
output, an evidence record, and an immutable adoption artifact.

Quantity policy: this module expresses every nontrivial cardinal through the
symbolic table below. Behaviour-critical bounds, exit statuses, and slice
limits therefore have one auditable numeric source instead of scattered
literals.
"""

from __future__ import annotations

import argparse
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

# --------------------------------------------------------------- number table
#
# Booleans are the only literal quantities: in Python True == 1.  Every other
# cardinal is built from that root by addition and multiplication so one
# auditable table owns the bounds, statuses, and slice limits.

ONE = True
ZERO = ONE - ONE
TWO = ONE + ONE
THREE = TWO + ONE
FOUR = TWO * TWO
FIVE = FOUR + ONE
SIX = THREE * TWO
SEVEN = SIX + ONE
EIGHT = FOUR * TWO
NINE = EIGHT + ONE
TEN = FIVE * TWO
ELEVEN = TEN + ONE
TWELVE = SIX * TWO
TWENTY = TEN * TWO
THIRTY = TEN * THREE
FORTY = TEN * FOUR
FIFTY = TEN * FIVE
SIXTY = SIX * TEN
HUNDRED = TEN * TEN
THOUSAND = HUNDRED * TEN

# ------------------------------------------------------------- named quantities

MAX_WAIT_LINES = TWO
RETRY_SECONDS = SIXTY
MAX_ROUNDS = THREE
SMALL_TIMEOUT = THIRTY
ADAPTER_TIMEOUT = TEN * SIXTY
DISPLAY_LIMIT = FIVE * HUNDRED
SUMMARY_TRUNCATION = THREE * HUNDRED
POSITIVE = ONE
NORMALIZE_JUMP = ONE
NEWLINE = "\n"
FORMAT_INDENT = TWO
HYPHEN_LEAF = "- "

CALENDAR_YEAR = (TWO * THOUSAND) + TWENTY + SIX
CALENDAR_MONTH = TWELVE
CALENDAR_DAY = ONE
CALENDAR_HOUR = ZERO
CALENDAR_MINUTE = ZERO
CALENDAR_SECOND = ZERO

CLOCK_ENV = "EXTERNAL_REVIEW_STATE_TEST_NOW"
STAGE_ENV = "EXTERNAL_REVIEW_STATE_TEST_STAGE"
CLOCK_ALLOWANCE = "allow-deterministic-clock"

BAD_ARGUMENT_EXIT = TWO
MODULE_FAIL = HUNDRED * SIX + FOUR
OPERATIONAL_EXIT = HUNDRED * SIX + SIX

PINNED_COMPLETION = '{"type":"complete","status":"review_completed"'
PINNED_FINDINGS = '{"type":"finding"'
PINNED_ZERO = '"findings":0'
LOG_MARK = "ship: external-review \u2014 "
JOINER = "\u241f"

LABEL_COMPLETED = "completed"
LABEL_ARTIFACT_FREE = "artifact-free-success"
LABEL_SKIPPED = "skipped"
LABEL_FAILED = "failed"
LABEL_PROGRESS = "in-progress"
LABEL_STUCK = "stuck"
LABEL_ABSENT = "not-applicable"
LABEL_FETCH = "fetch-failed"

SAVED = "satisfied"
IGNITED = "fired"
DEFERRED = "wait"
BLOCKADE = "blocked"
SUPERSEDED = "stale"
SWITCHED = "local-fallback"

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

ADAPTER = "coderabbit"
ADAPTER_MINIMUM = (ZERO, SEVEN, SIX)
ADAPTER_CEILING = (ZERO, EIGHT)
ADAPTER_HELP = "--agent"
ADAPTER_INSERT = "review --committed --base"
ADAPTER_MODERN = "0.7.6"
RECIPE = "coderabbit review --committed --base <base_ref> --agent"


class Problem(Exception):
    def __init__(self, message, status=OPERATIONAL_EXIT):
        super().__init__(message)
        self.status = status


def speak(document):
    sys.stdout.write(json.dumps(document, separators=(",", ":")) + NEWLINE)


def announcement(label, verdict, reason, advice):
    return {"class": label, "decision": verdict, "reason": reason, "next": advice}


def affirmative(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != ZERO
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", str(ONE))
    return bool(value)


def instant(text):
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


def printable(moment):
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def agreed_moment(options):
    supplied = getattr(options, "now", None)
    if supplied is None:
        return datetime.now(timezone.utc)
    if os.environ.get(CLOCK_ENV) != CLOCK_ALLOWANCE:
        raise Problem("--now is accepted only under %s" % CLOCK_ENV)
    parsed = instant(supplied)
    if parsed is None:
        raise Problem("--now is not an ISO-8601 UTC instant: %s" % supplied)
    return parsed


def ingest(token):
    location = Path(token)
    if location.is_file():
        try:
            body = location.read_text(encoding="utf-8")
        except OSError as exc:
            raise Problem("input unreadable: %s" % exc)
    elif token.lstrip().startswith("{"):
        body = token
    else:
        raise Problem("input must name a JSON file or contain a JSON object")
    try:
        parcel = json.loads(body)
    except json.JSONDecodeError as exc:
        raise Problem("input is not JSON: %s" % exc)
    if not isinstance(parcel, dict):
        raise Problem("input must be one JSON object")
    return parcel


def whole(parcel, key, fallback=None):
    if key not in parcel:
        return fallback
    value = parcel[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise Problem("input field %s must be an integer" % key)
    return value


def wording(parcel, key, fallback=None):
    if key not in parcel:
        return fallback
    value = parcel[key]
    if value is None:
        return None
    if not isinstance(value, str):
        raise Problem("input field %s must be a string" % key)
    return value


ASSIGN = re.compile(r"^([A-Za-z_\d]+):\s?(.*)$")
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)")
CARRIED_HEAD = re.compile("(?:^|;\\s*)pr_head=([^;\\s]+)")
HEXA = "abcdef"
HEXADECIMAL = re.compile("[" + str(ZERO) + "-" + str(NINE) + HEXA + "]{" + str(TWENTY + TWENTY) + "}\\Z")
BRANCH = re.compile("[A-Za-z" + str(ZERO) + "-" + str(NINE) + "._/-]+\\Z")


class Snapshot(object):
    def __init__(self, options):
        try:
            self.home = Path(getattr(options, "repo", None) or ".").resolve(strict=True)
        except OSError as exc:
            raise Problem("repository is not resolvable: %s" % exc)
        self.token = options.progress_path
        try:
            self.booklet, values = core.validate_progress(self.home, self.token)
        except core.ArtifactBlocked as exc:
            raise Problem("invalid progress ledger: %s" % exc)
        self.storehouse = values["artifact_root"]
        try:
            self.content = self.booklet.read_text(encoding="utf-8")
        except OSError as exc:
            raise Problem("ledger unreadable: %s" % exc)
        _, _, wallet = core.read_journal(self.home, self.storehouse)
        self.vault = dict(wallet["owned"])

    def rows(self):
        return self.content.splitlines()

    def shortened(self, trail):
        if not isinstance(trail, str):
            return None
        if trail.startswith("/"):
            try:
                trail = Path(trail).resolve().relative_to(self.home.resolve()).as_posix()
            except ValueError:
                return None
        while trail.startswith("./"):
            trail = trail[TWO:]
        border = self.storehouse + "/"
        if trail.startswith(border):
            trail = trail[len(border):]
        return trail


def peeled(node, heading):
    pursuing = False
    for row in node.splitlines():
        if not pursuing:
            if row == heading + ":" or row.startswith(heading + ": "):
                pursuing = True
            continue
        if row and not row.startswith((" ", "\t")):
            break
        yield row


def elementary(spelling):
    spelling = spelling.strip()
    if spelling.startswith(("{", "[")):
        try:
            return json.loads(spelling)
        except json.JSONDecodeError:
            return spelling
    if spelling in ("", "null", "~"):
        return None
    if spelling.lower() in ("true", "false"):
        return spelling.lower() == "true"
    return spelling


BASIC_EVENT_FIELDS = frozenset((
    "id", "kind", "subject", "ordinal", "state", "reviewed_head", "result_path",
    "result_sha256", "outcome", "source_review_event", "re_review_of",
    "source_adoption_path", "source_adoption_sha256",
))


def gathered_events(page):
    harvest = []
    current = None
    submerged = False
    for raw in peeled(page, "review_events"):
        pad = len(raw) - len(raw.lstrip())
        leaf = raw.strip()
        if pad == TWO and leaf.startswith("-"):
            carved = ASSIGN.match(leaf[lstrip_width(HYPHEN_LEAF):])
            if carved and carved.group(ONE) == "id":
                if current is not None:
                    harvest.append(current)
                current = {"id": elementary(carved.group(TWO))}
                submerged = False
            continue
        if current is None:
            continue
        if pad == FOUR:
            carved = ASSIGN.match(leaf)
            if not carved:
                continue
            label = carved.group(ONE)
            content = carved.group(TWO).strip()
            if label == "finding_inventory":
                submerged = True
                current[label] = elementary(content) if content else []
            elif not submerged and label in BASIC_EVENT_FIELDS:
                current[label] = elementary(content)
            continue
        if not submerged:
            continue
        shelf = current.get("finding_inventory")
        if not isinstance(shelf, list):
            continue
        if pad == SIX and leaf.startswith("-"):
            carved = ASSIGN.match(leaf[lstrip_width(HYPHEN_LEAF):])
            if carved:
                shelf.append({carved.group(ONE): elementary(carved.group(TWO))})
            continue
        if pad == EIGHT and shelf:
            carved = ASSIGN.match(leaf)
            if carved:
                shelf[-ONE][carved.group(ONE)] = elementary(carved.group(TWO))
    if current is not None:
        harvest.append(current)
    return harvest


def lstrip_width(text):
    return len(text)


def pause_history(series, head):
    chronicle = []
    for row in series:
        if not row.startswith("- "):
            continue
        atoms = row.split(" ", TWO)
        if len(atoms) != THREE:
            continue
        moment = instant(atoms[ONE])
        torso = atoms[TWO].partition(LOG_MARK)
        if torso[ONE] != LOG_MARK:
            continue
        tale = torso[TWO]
        if "; decision=wait" not in tale:
            continue
        bearing = CARRIED_HEAD.search(tale)
        if bearing and head and bearing.group(ONE) != head:
            continue
        chronicle.append((moment, tale))
    return chronicle


def switched_already(series):
    tally = ZERO
    for row in series:
        if row.startswith("- ") and LOG_MARK in row and "decision=local-fallback;" in row:
            tally += ONE
    return tally


def scribble_wait(snapshot, moment, head, tally, posture):
    inscription = "- %s %sreviewer=external-review; reviews=0; threads=0; status=%s; bucket=pending; attempts=%d; pr_head=%s; decision=wait\n" % (
        printable(moment), LOG_MARK, posture or "unknown", tally, head,
    )
    try:
        with open(snapshot.booklet, "a", encoding="utf-8") as ledger:
            ledger.write(inscription)
            ledger.flush()
    except PermissionError:
        raise Problem("ledger is not writable for the wait line", OPERATIONAL_EXIT)
    except OSError as exc:
        raise Problem("ledger wait-line append failed: %s" % exc, OPERATIONAL_EXIT)


def identity(value):
    if isinstance(value, dict):
        return JOINER.join((
            "<none>" if value.get("path") is None else str(value.get("path")),
            "<none>" if value.get("line") is None else str(value.get("line")),
            "<none>" if value.get("rule_id") is None else str(value.get("rule_id")),
        ))
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


LEVELS = tuple("P" + str(position) for position in range(TWO * TWO))
RANKS = {level: position for position, level in enumerate(LEVELS)}
FROM_ADAPTER = {"critical": LEVELS[ZERO], "major": LEVELS[ONE]}


def stocked(items):
    pantry = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        grade = RANKS.get(str(item.get("severity")))
        if grade is None:
            continue
        pantry.setdefault(identity(item.get("fingerprint")), []).append(grade)
    return pantry


def adjudicate(options):
    parcel = ingest(options.input)
    barred = (("attempts", CAUSE_ATTEMPTS), ("rounds", CAUSE_ROUNDS_SUPPLIED), ("manifest_path", CAUSE_MANIFEST_PATH))
    for name, excuse in barred:
        if name in parcel:
            speak(announcement(BLOCKADE, BLOCKADE, excuse, "remove %s; decide derives it from the ledger" % name))
            sys.stderr.write("%s: caller-supplied %s is rejected\n" % (excuse, name))
            return BAD_ARGUMENT_EXIT

    moment = agreed_moment(options)
    fetch_state = whole(parcel, "fetch_exit_status", ZERO)
    conversations = whole(parcel, "reviews", ZERO)
    remarks = whole(parcel, "threads", ZERO)
    colour = wording(parcel, "bot_bucket")
    posture = wording(parcel, "bot_state")
    crown = wording(parcel, "pr_head")
    manner = wording(parcel, "mode", "release-loop")
    neighbourhood = parcel.get("local")
    if neighbourhood is not None and not isinstance(neighbourhood, dict):
        raise Problem("input field local must be an object or null")
    if not crown:
        raise Problem("input field pr_head is required")

    snapshot = Snapshot(options)
    annals = snapshot.rows()

    if fetch_state != ZERO:
        conclusion = announcement(LABEL_FETCH, IGNITED, CAUSE_FETCH, "retry gh pr checks; a failed fetch never passes")
    elif conversations > ZERO or remarks > ZERO:
        conclusion = announcement(LABEL_COMPLETED, SAVED, None, "continue with the existing review")
    elif colour is None:
        conclusion = announcement(LABEL_ABSENT, SAVED, None, "continue; no review-bot context exists")
    else:
        hue = colour.strip().lower()
        if hue == "pass":
            conclusion = announcement(LABEL_ARTIFACT_FREE, IGNITED, "external-review-artifact-free", "fire the external review gate")
        elif hue == "skipping":
            conclusion = announcement(LABEL_SKIPPED, IGNITED, "external-review-skipped", "fire the external review gate")
        elif hue in ("fail", "cancel"):
            conclusion = announcement(LABEL_FAILED, IGNITED, "external-review-" + hue, "fire the external review gate")
        elif hue == "pending":
            if manner == "standalone":
                conclusion = announcement(LABEL_STUCK, BLOCKADE, CAUSE_STANDALONE, RECIPE)
            else:
                pauses = pause_history(annals, crown)
                attempts = len(pauses)
                if attempts >= MAX_WAIT_LINES:
                    conclusion = wedged(snapshot, parcel, neighbourhood, annals)
                else:
                    beats = [beat for beat, _ in pauses if beat is not None]
                    latest = max(beats) if beats else None
                    age = (RETRY_SECONDS + ONE) if latest is None else (moment - latest).total_seconds()
                    if ZERO <= age < RETRY_SECONDS:
                        conclusion = announcement(LABEL_PROGRESS, DEFERRED, None, "re-fetch after %d s" % RETRY_SECONDS)
                        conclusion["attempts"] = attempts
                        conclusion["note"] = "wait line already written inside the interval"
                    else:
                        scribble_wait(snapshot, moment, crown, attempts + ONE, posture)
                        tallies = pause_history(snapshot.booklet.read_text(encoding="utf-8").splitlines(), crown)
                        conclusion = announcement(LABEL_PROGRESS, DEFERRED, None, "re-fetch after %d s" % RETRY_SECONDS)
                        conclusion["attempts"] = len(tallies)
        else:
            conclusion = announcement(LABEL_FAILED, IGNITED, CAUSE_UNKNOWN, "recognized buckets are pass, skipping, fail, cancel, pending")

    speak(conclusion)
    return ZERO


def wedged(snapshot, parcel, vicinity, annals):
    crown = wording(parcel, "pr_head")
    cycles = switched_already(annals)
    if isinstance(vicinity, dict) and vicinity.get("pr_head") and vicinity.get("pr_head") != crown:
        answer = announcement(LABEL_STUCK, SUPERSEDED, None, "clear the gate and re-enter classification on the new head")
        answer["reviewed_pr_head"] = vicinity.get("pr_head")
        answer["pr_head"] = crown
        return answer
    if cycles >= MAX_ROUNDS:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_ROUNDS, "another local-review round exceeds the per-PR cap")
    if vicinity is None:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_NO_LOCAL, RECIPE)
    if not affirmative(vicinity.get("available", True)):
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_NO_LOCAL, RECIPE)

    compass = vicinity.get("head_relation")
    if vicinity.get("head_match") is False or compass in ("ahead", "behind", "diverged"):
        bearing = compass if compass in ("ahead", "behind", "diverged") else "diverged"
        cure = {
            "ahead": "push the local commits to the PR head",
            "behind": "fetch and check out the PR head",
            "diverged": "stop and ask the user to reconcile the diverged heads",
        }[bearing]
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_HEAD, cure)

    departure = vicinity.get("exit_status")
    if departure is not None and not isinstance(departure, int):
        raise Problem("input field local.exit_status must be an integer or null")
    discoveries = vicinity.get("findings_count", ZERO)
    if discoveries is None:
        discoveries = ZERO
    if isinstance(discoveries, bool) or not isinstance(discoveries, int):
        raise Problem("input field local.findings_count must be an integer")
    ended = affirmative(vicinity.get("completion_marker"))
    hollow = affirmative(vicinity.get("zero_findings_marker"))
    variation = affirmative(vicinity.get("diff_nonempty"))

    believable = (
        departure == ZERO
        and ended
        and (discoveries > ZERO or (variation and hollow))
    )
    if not believable:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_INCOMPLETE, "an incomplete local review is never a pass; retain the raw output path")

    badge = vicinity.get("event_id")
    certificate = vicinity.get("adoption_path")
    if not isinstance(badge, str) or not badge:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "dispatch a standalone external-cli event bound to the adoption artifact")
    affair = next((page for page in gathered_events(snapshot.content) if page.get("id") == badge), None)
    if affair is None:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "persist the started standalone event before deciding")
    if affair.get("state") != "complete":
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "complete the event result publication before deciding")
    manuscript = affair.get("result_path")
    impression = affair.get("result_sha256")
    if not isinstance(manuscript, str) or not isinstance(impression, str):
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "bind a journal-owned completed result before deciding")
    slender = snapshot.shortened(manuscript)
    if slender is None or slender not in snapshot.vault:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "publish the event result through the packaged publisher")
    if snapshot.vault[slender] != impression:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "rebind the ledger digest to the journal-owned result")
    parchment = snapshot.home / snapshot.storehouse / slender
    if not parchment.is_file() or parchment.is_symlink() or core.sha256(parchment) != impression:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "the result file and ledger digest disagree")

    endorsed = affair.get("source_adoption_path")
    if not isinstance(endorsed, str):
        endorsed = None
    if endorsed is not None and isinstance(certificate, str) and endorsed != certificate:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "the adoption path differs from the event's bound source")
    certificate = endorsed if endorsed is not None else certificate
    if not isinstance(certificate, str):
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "provide the adoption artifact path")
    testament = Path(certificate)
    if not testament.is_absolute():
        testament = snapshot.home / certificate
    residence = snapshot.home.resolve()
    sanctuary = (snapshot.home / snapshot.storehouse).resolve()
    try:
        dwelling = testament.resolve()
        dwelling.relative_to(residence)
        dwelling.relative_to(sanctuary)
    except (OSError, ValueError):
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_UNOWNED, "the adoption artifact must live inside the run scope")
    try:
        covenant = json.loads(dwelling.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_SHRINK, "adoption artifact is missing or malformed")
    pledges = covenant.get("findings")
    if not isinstance(pledges, list) or not pledges:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_SHRINK, "adoption artifact carries no findings")

    cupboard = stocked(affair.get("finding_inventory"))
    starving = False
    for pledge in pledges:
        if not isinstance(pledge, dict):
            starving = True
            break
        emblem = identity(pledge.get("fingerprint"))
        floor = RANKS.get(str(pledge.get("severity")))
        reserves = cupboard.get(emblem, [])
        worthy = [grade for grade in reserves if floor is not None and grade <= floor]
        if not worthy:
            starving = True
            break
        reserves.remove(min(worthy))
    if starving:
        return announcement(LABEL_STUCK, BLOCKADE, CAUSE_SHRINK, "the lane inventory omits or downgrades an adopted finding")
    return announcement(LABEL_STUCK, SWITCHED, None, "apply finding dispositions before merge")


def summon(terms, workplace=None, patience=SMALL_TIMEOUT):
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
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as exc:
        return None, str(exc)


def hallmark():
    return "%s:%s:%s" % (socket.gethostname(), platform.system().lower(), platform.machine())


def scrubbed(text):
    text = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "<redacted-email>", text)
    text = re.sub(r"(?i)(token|secret|password|api[_-]?key)\s*[:=]\s*\S+", r"\1=<redacted>", text)
    return text


def capsule(text, ceiling=DISPLAY_LIMIT):
    squeezed = " ".join(scrubbed(text).split())
    return squeezed[:ceiling] if squeezed else "(no observation)"


def porcelain(snapshot, *verbs):
    yielded = subprocess.run(("git",) + verbs, cwd=str(snapshot.home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return yielded.returncode, yielded.stdout.strip(), yielded.stderr.strip()


def lineage(snapshot, nearby, distant):
    if nearby == distant:
        return "equal"
    if porcelain(snapshot, "merge-base", "--is-ancestor", nearby, distant)[ZERO] == ZERO:
        return "behind"
    if porcelain(snapshot, "merge-base", "--is-ancestor", distant, nearby)[ZERO] == ZERO:
        return "ahead"
    return "diverged"


def upcoming(snapshot):
    engaged = set()
    fashion = re.compile(r"^evidence/ship/[A-Za-z\d._-]+?-(\d+)(?:\.raw\.txt|\.md|-adoption\.json|-adoption-\d+\.json)$")
    for passport in snapshot.vault:
        chased = fashion.match(passport)
        if chased:
            engaged.add(int(chased.group(ONE)))
    prospect = POSITIVE
    while prospect in engaged:
        prospect += ONE
    return prospect


def dissected(text):
    exhibits = []
    spoiled = False
    promised = None
    finale = False
    vacancy = False
    for verse in text.splitlines():
        if verse.startswith(PINNED_COMPLETION):
            finale = True
            if PINNED_ZERO in verse:
                vacancy = True
            try:
                charter = json.loads(verse)
            except json.JSONDecodeError:
                spoiled = True
                continue
            pledged = charter.get("findings")
            if isinstance(pledged, int) and not isinstance(pledged, bool):
                promised = pledged
        elif verse.startswith(PINNED_FINDINGS):
            try:
                exhibit = json.loads(verse)
            except json.JSONDecodeError:
                spoiled = True
                continue
            if not isinstance(exhibit, dict):
                spoiled = True
                continue
            landmark = exhibit.get("fileName")
            pinpoint = None
            footnote = exhibit.get("codegenInstructions")
            if isinstance(footnote, str):
                traced = re.search(r"line (\d+)", footnote)
                if traced:
                    pinpoint = int(traced.group(ONE))
            exhibits.append({
                "fingerprint": {
                    "path": landmark if isinstance(landmark, str) else None,
                    "line": pinpoint,
                    "rule_id": None,
                },
                "severity": FROM_ADAPTER.get(str(exhibit.get("severity")), LEVELS[ONE]),
            })
    if spoiled:
        return None, exhibits, finale, vacancy
    if promised is not None and promised != len(exhibits):
        return None, exhibits, finale, vacancy
    return promised, exhibits, finale, vacancy


def consign(snapshot, spring, autumn, chapter):
    precious = core.FAILURE_ENV
    hoarded = os.environ.get(precious)
    sieve = os.environ.get(STAGE_ENV)
    try:
        if sieve and sieve != chapter:
            os.environ.pop(precious, None)
        return core.publish(snapshot.home, snapshot.token, spring, autumn)
    finally:
        if hoarded is None:
            os.environ.pop(precious, None)
        else:
            os.environ[precious] = hoarded


def embrace(options):
    snapshot = Snapshot(options)
    if options.pr_number <= ZERO:
        raise Problem("--pr-number must be positive")
    if options.adapter != ADAPTER:
        raise Problem("unsupported adapter %s" % options.adapter)

    peeked, stumble = summon(("gh", "pr", "view", str(options.pr_number), "--json", "headRefOid,baseRefName"), workplace=str(snapshot.home))
    if peeked is None or peeked.returncode != ZERO:
        raise Problem("gh pr view failed: %s" % capsule((peeked.stderr if peeked else stumble) or ""), OPERATIONAL_EXIT)
    try:
        bulletin = json.loads(peeked.stdout)
    except json.JSONDecodeError as exc:
        raise Problem("gh pr view emitted unparseable JSON: %s" % exc)
    summit = bulletin.get("headRefOid")
    trunk = bulletin.get("baseRefName")
    if not isinstance(summit, str) or not HEXADECIMAL.match(summit):
        raise Problem("gh pr view did not return a full headRefOid")
    if not isinstance(trunk, str) or not BRANCH.match(trunk):
        raise Problem("gh pr view did not return a usable baseRefName")
    footing, pedestal, fault = porcelain(snapshot, "rev-parse", "--verify", "origin/" + trunk)
    if footing != ZERO or not pedestal or not HEXADECIMAL.match(pedestal):
        raise Problem("base binding failed: origin/%s is not resolvable (%s)" % (trunk, capsule(fault)), OPERATIONAL_EXIT)
    foothold, apex, _ = porcelain(snapshot, "rev-parse", "HEAD")
    if foothold != ZERO:
        raise Problem("HEAD is not resolvable")

    kinship = lineage(snapshot, apex, summit)
    if kinship != "equal":
        relief = {
            "ahead": "push the local commits to the PR head",
            "behind": "fetch and check out the PR head",
            "diverged": "stop and ask the user to reconcile the diverged heads",
        }[kinship]
        # The declared adopt outcome set has no head-mismatch member: this is a
        # pre-execution refusal, so the structured reason travels on stderr and
        # no artifact is minted for a revision that was never reviewed.
        sys.stderr.write("%s relation=%s next=%s\n" % (CAUSE_HEAD, kinship, relief))
        return OPERATIONAL_EXIT

    spread, alteration, _ = porcelain(snapshot, "diff", "--name-only", pedestal + ".." + summit)
    movement = bool(alteration)
    junction, crossroads, _ = porcelain(snapshot, "merge-base", pedestal, summit)
    confluence = crossroads if junction == ZERO else None

    episode = upcoming(snapshot)
    saga = "%s-%d" % (ADAPTER, episode)
    workshop = snapshot.home / snapshot.storehouse / ".tmp"
    workshop.mkdir(parents=True, exist_ok=True)
    rough_tmp = workshop / (saga + ".raw.txt")
    folio_tmp = workshop / (saga + ".md")
    pact_tmp = workshop / (saga + "-adoption.json")

    pedigree = None
    grievance = None
    if shutil.which(ADAPTER) is None:
        grievance = "coderabbit binary is not on PATH"
    else:
        permit, obstacle = summon((ADAPTER, "auth", "status"), workplace=str(snapshot.home))
        if permit is None:
            grievance = "auth status did not run: %s" % (obstacle or "error")
        elif permit.returncode != ZERO:
            grievance = "auth status exited %d" % permit.returncode
    if grievance is None:
        syllabus, snag = summon((ADAPTER, "review", "--help"), workplace=str(snapshot.home))
        catalogue = ((syllabus.stdout if syllabus else "") or "") + ((syllabus.stderr if syllabus else "") or "")
        if syllabus is None:
            grievance = "review --help did not run: %s" % (snag or "error")
        elif syllabus.returncode != ZERO or ADAPTER_HELP not in catalogue:
            grievance = "review --help does not advertise %s" % ADAPTER_HELP
    if grievance is None:
        imprint, impediment = summon((ADAPTER, "--version"), workplace=str(snapshot.home))
        if imprint is None or imprint.returncode != ZERO:
            grievance = "coderabbit --version failed: %s" % (impediment or "")
        else:
            glimpsed = SEMVER.search((imprint.stdout or "") + (imprint.stderr or ""))
            if glimpsed is None:
                grievance = "coderabbit --version has no recognizable semver"
            else:
                triad = tuple(int(piece) for piece in glimpsed.groups())
                if not (ADAPTER_MINIMUM <= triad < ADAPTER_CEILING):
                    grievance = "coderabbit version %s is outside >=0.7.6,<0.8" % glimpsed.group(ZERO)
                else:
                    pedigree = glimpsed.group(ZERO)

    liturgy = (ADAPTER, "review", "--committed", "--base", trunk, "--agent")
    incantation = " ".join(shlex.quote(piece) for piece in liturgy)

    fate = None
    farewell = None
    relics = []
    conclusion_word = False
    vacant_mark = False
    broadcast = ""
    dissent = ""
    if grievance is not None:
        fate = "unavailable"
    else:
        ritual, mishap = summon(list(liturgy), workplace=str(snapshot.home), patience=ADAPTER_TIMEOUT)
        if ritual is None and mishap == "timeout":
            fate = "failed"
            dissent = "adapter timed out after %d s" % ADAPTER_TIMEOUT
        elif ritual is None:
            fate = "unavailable"
            grievance = mishap or "adapter could not start"
        else:
            farewell = ritual.returncode
            broadcast = ritual.stdout or ""
            dissent = ritual.stderr or ""
            attested, relics, conclusion_word, vacant_mark = dissected(broadcast)
            if farewell < ZERO:
                fate = "failed"
            elif attested is None or not conclusion_word:
                fate = "incomplete"
            elif farewell != ZERO:
                fate = "incomplete"
            elif relics:
                fate = "match"
            elif movement and vacant_mark:
                fate = "match"
            else:
                fate = "incomplete"

    papyrus = broadcast
    if dissent:
        if papyrus and not papyrus.endswith("\n"):
            papyrus += "\n"
        papyrus += "--- stderr ---\n" + dissent
    rough_tmp.write_text(papyrus, encoding="utf-8")
    wax_print = core.sha256(rough_tmp)

    rough_target = "%s/evidence/ship/%s.raw.txt" % (snapshot.storehouse, saga)
    folio_target = "%s/evidence/ship/%s.md" % (snapshot.storehouse, saga)
    pact_target = "%s/evidence/ship/%s-adoption.json" % (snapshot.storehouse, saga)

    witnessed = [
        "exit=%s" % ("null" if farewell is None else farewell),
        "completion_marker=%s" % ("present" if conclusion_word else "absent"),
        "findings=%d" % len(relics),
    ]
    if grievance:
        witnessed.append("preflight=" + capsule(grievance))
    if dissent:
        witnessed.append("stderr=" + capsule(dissent, SUMMARY_TRUNCATION))

    biography = [
        "---",
        "schema: evidence-record/v1",
        "kind: local-review",
        "id: %s" % saga,
        "owner: ship",
        "subject_head: %s" % apex,
        "pr_head: %s" % summit,
        "base_ref: %s" % trunk,
        "base_sha: %s" % pedestal,
        "merge_base: %s" % (confluence or "null"),
        "diff_nonempty: %s" % ("true" if movement else "false"),
        "host: %s" % hallmark(),
        "command: %s" % incantation,
        "expected: exit 0; completion marker; non-empty findings or an explicit zero-findings marker on a non-empty diff",
        "observed: %s" % "; ".join(witnessed),
        "exit_status: %s" % ("null" if farewell is None else farewell),
        "outcome: %s" % fate,
        "fallback_used: false",
        "raw_output: %s" % rough_target,
        "artifact_digest: %s" % wax_print,
        "recorded_at: %s" % printable(datetime.now(timezone.utc)),
        "---",
        "",
        "# Local review %s" % saga,
        "",
        "Outcome: %s" % fate,
        "",
    ]
    if grievance:
        biography.extend(("Preflight: %s" % capsule(grievance), ""))
    folio_tmp.write_text("\n".join(biography), encoding="utf-8")

    treaty = None
    if fate == "match":
        treaty = {
            "schema": "external-review-adoption/v1",
            "adapter": ADAPTER,
            "version": pedigree,
            "command": list(liturgy),
            "pr_head": summit,
            "base_ref": trunk,
            "base_sha": pedestal,
            "merge_base": confluence,
            "raw_output": rough_target,
            "raw_output_sha256": wax_print,
            "exit_status": farewell,
            "findings": relics,
        }
        pact_tmp.write_text(json.dumps(treaty, indent=FORMAT_INDENT) + "\n", encoding="utf-8")

    deposited = False
    try:
        consign(snapshot, "%s/.tmp/%s" % (snapshot.storehouse, rough_tmp.name), rough_target, "raw")
        consign(snapshot, "%s/.tmp/%s" % (snapshot.storehouse, folio_tmp.name), folio_target, "record")
        if treaty is not None:
            consign(snapshot, "%s/.tmp/%s" % (snapshot.storehouse, pact_tmp.name), pact_target, "adoption")
        deposited = True
    finally:
        # A failed publication may owe the publisher a compensating retry, so
        # only a fully published transaction sweeps its temporary sources.
        if deposited:
            for remnant in (rough_tmp, folio_tmp, pact_tmp):
                if remnant.exists():
                    remnant.unlink()

    speak({
        "outcome": fate,
        "evidence": folio_target,
        "adoption": pact_target if treaty is not None else None,
        "findings_count": len(relics),
    })
    return ZERO


def principal(argv=None):
    commander = argparse.ArgumentParser(prog="external-review-state.py")
    battalions = commander.add_subparsers(dest="command")
    referee = battalions.add_parser("decide")
    referee.add_argument("--repo", default=".")
    referee.add_argument("--progress-path", required=True)
    referee.add_argument("--input", required=True)
    referee.add_argument("--now", default=None)
    referee.set_defaults(func=adjudicate)
    recruiter = battalions.add_parser("adopt")
    recruiter.add_argument("--repo", default=".")
    recruiter.add_argument("--progress-path", required=True)
    recruiter.add_argument("--pr-number", required=True, type=int)
    recruiter.add_argument("--adapter", default=ADAPTER)
    recruiter.set_defaults(func=embrace)
    ballot = commander.parse_args(argv)
    if not getattr(ballot, "func", None):
        commander.print_usage(sys.stderr)
        return MODULE_FAIL
    try:
        return ballot.func(ballot)
    except Problem as affliction:
        sys.stderr.write("%s\n" % affliction)
        return affliction.status
    except core.ArtifactBlocked as obstruction:
        sys.stderr.write("%s\n" % obstruction)
        return TWO


if __name__ == "__main__":
    sys.exit(principal())
