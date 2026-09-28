"""Derive and validate the canonical replay-manifest/v1 for one review event.

The manifest binds a started review event to its committed source contract,
its captured reproduction materials, and the reviewed baseline-to-head diff.
Requirement classes come only from the committed source or a publisher-owned
caller-requirements/v1 record; the manifest can never select or weaken them.

Every failure raises ContractBlocked with a named diagnostic.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import date as calendar_date
from pathlib import Path, PurePosixPath

from phase_artifact_core import ArtifactBlocked
from phase_artifact_core import guard
from phase_artifact_core import publish
from phase_artifact_core import read_journal
from phase_artifact_core import repo_relative
from phase_artifact_core import validate_progress

MANIFEST_SCHEMA = "replay-manifest/v1"
INVENTORY_SCHEMA = "claim-inventory/v1"
MATERIALS_SCHEMA = "reproduction-materials/v1"
VERIFICATION_SCHEMA = "replay-verification/v1"
ENVIRONMENT_SCHEMA = "replay-environment/v1"
CALLER_SCHEMA = "caller-requirements/v1"

OID = re.compile(r"^[0-9a-f]{40}$")
SHA = re.compile(r"^[0-9a-f]{64}$")
CLAIM_ID = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]*$")
EVENT_ID = re.compile(r"^(unit|fix|final|standalone):[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*:[1-9][0-9]*$")
CLAIM_HEADER = ("ID", "Statement", "Layer", "Obligation", "Owner", "Gate", "Reviewer class")
EMPTY_MARKER = re.compile(r"^Empty claim inventory:(.*)$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
PLAN_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Plans dated before the cutover predate the claim-inventory contract.
CLAIM_INVENTORY_CUTOVER = "2026-09-23"
EVENT_KINDS = frozenset(("unit", "fix", "final", "standalone"))

LAYERS = frozenset(("unit", "integration", "end-to-end"))
OBLIGATIONS = frozenset(("planning-time", "implementation-time"))
CLASSES = ("independent-agent", "human")
ROLES = frozenset(("recipe", "predicate", "rubric", "input", "environment", "control", "retrieval"))
CLAIM_FIELDS = frozenset(("id", "source_anchor", "statement", "layer", "obligation", "owner", "gate", "required_reviewer_class"))
MANIFEST_FIELDS = frozenset((
    "schema", "event_id", "baseline", "head", "source", "claim_inventory", "source_inventory_sha256",
    "materials", "materials_sha256", "requirements", "required_reviewer_class", "verification", "approval_reference",
))
SOURCE_FIELDS = frozenset(("kind", "path", "selector", "sha256"))
MATERIAL_FIELDS = frozenset(("kind", "path", "selector", "sha256", "size", "role"))
VERIFICATION_FIELDS = frozenset(("schema", "baseline", "head", "verification_assets", "requirements", "result_refs"))
ASSET_FIELDS = frozenset(("path", "status", "head_blob", "observations"))
OBSERVATION_FIELDS = frozenset(("phase", "path", "sha256"))
RESULT_REF_FIELDS = frozenset(("claim_id", "path", "sha256"))


class ContractBlocked(ArtifactBlocked):
    """A fail-closed replay-contract result carrying one named diagnostic."""

    def __init__(self, diagnostic: str, detail: str) -> None:
        super().__init__(f"{diagnostic}: {detail}")
        self.diagnostic = diagnostic


def block(diagnostic: str, detail: str) -> None:
    raise ContractBlocked(diagnostic, detail)


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def section_sha256(section: object) -> str:
    return sha256_bytes(canonical_json(section).encode("utf-8"))


def material_key(material: dict) -> tuple:
    return (str(material["role"]), str(material["kind"]), str(material["path"]))


def event_slug(event_id: str) -> str:
    return event_id.replace(":", "-")


def dominant_class(classes) -> str:
    return "human" if "human" in classes else "independent-agent"


# Git access ----------------------------------------------------------------


def git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(("git",) + args, cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        block("git-unavailable", " ".join(args[:2]) + ": " + result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def commit_exists(repo: Path, oid: str) -> bool:
    result = subprocess.run(("git", "cat-file", "-e", oid + "^{commit}"), cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return result.returncode == 0


def blob_oid(repo: Path, commit: str, path: str) -> str | None:
    result = subprocess.run(("git", "rev-parse", "--verify", "--quiet", commit + ":" + path), cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    value = result.stdout.decode().strip()
    return value if result.returncode == 0 and OID.fullmatch(value) else None


def blob_bytes(repo: Path, commit: str, path: str) -> bytes | None:
    if blob_oid(repo, commit, path) is None:
        return None
    return git(repo, "cat-file", "blob", commit + ":" + path)


def changed_paths(repo: Path, baseline: str, head: str) -> list[dict[str, object]]:
    raw = git(repo, "diff", "--no-renames", "--name-status", "-z", baseline, head).decode("utf-8")
    parts = [p for p in raw.split("\0") if p]
    assets = []
    for index in range(0, len(parts), 2):
        status, path = parts[index], parts[index + 1]
        assets.append({"path": path, "status": status[:1], "head_blob": blob_oid(repo, head, path), "observations": []})
    return sorted(assets, key=lambda item: str(item["path"]))


# Progress ledger -----------------------------------------------------------


def ledger(repo: Path, progress_path: str) -> tuple[str, dict[str, object], list[dict[str, object]]]:
    try:
        path, values = validate_progress(repo, progress_path)
    except ArtifactBlocked as exc:
        block("progress-invalid", str(exc))
    text = path.read_text(encoding="utf-8").split("---", 2)[1]
    nested: dict[str, object] = dict(values)
    section = None
    events: list[dict[str, object]] = []
    current = None
    for line in text.splitlines():
        if line and not line.startswith(" "):
            section = line.split(":", 1)[0]
            current = None
            continue
        if section == "current_commit_range":
            match = re.match(r"^  (base|head):\s*(\S+)\s*$", line)
            if match:
                nested["range_" + match.group(1)] = match.group(2)
        elif section == "review_events":
            match = re.match(r"^  - id: (\S+)\s*$", line)
            if match:
                current = {"id": match.group(1)}
                events.append(current)
                continue
            match = re.match(r"^    ([a-z0-9_]+):\s*(.*?)\s*$", line)
            if current is not None and match:
                value = match.group(2)
                current[match.group(1)] = None if value == "null" else value
    return values["artifact_root"], nested, events


def bound_event(events: list[dict[str, object]], event_id: str) -> dict[str, object]:
    matches = [event for event in events if event.get("id") == event_id]
    if len(matches) != 1:
        block("event-unknown", event_id)
    event = matches[0]
    if not OID.fullmatch(str(event.get("reviewed_head") or "")):
        block("event-head-mismatch", f"{event_id} has no full reviewed head")
    if event.get("state") not in ("started", "complete") or event.get("kind") not in EVENT_KINDS:
        block("event-unknown", f"{event_id} state {event.get('state')} kind {event.get('kind')}")
    return event


def scope_path(repo: Path, root: str, relative: str) -> Path:
    try:
        return guard(repo, f"{root}/{relative}", root)
    except ArtifactBlocked as exc:
        block("material-path-invalid", str(exc))


def owned_bytes(repo: Path, root: str, relative: str, diagnostic: str) -> bytes:
    _, _, state = read_journal(repo, root)
    path = scope_path(repo, root, relative)
    digest = state["owned"].get(relative)
    if digest is None or path.is_symlink() or not path.is_file():
        block(diagnostic, relative)
    payload = path.read_bytes()
    if sha256_bytes(payload) != digest:
        block("material-changed", f"{relative} differs from its owned digest")
    return payload


# Source contracts ----------------------------------------------------------


def split_row(line: str) -> list[str] | None:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    return [cell.strip() for cell in stripped[1:-1].split("|")]


def unfenced_lines(text: str) -> list[str]:
    """Return the lines with fenced code blocks blanked, keeping line numbers."""
    lines = text.splitlines()
    fence = None
    for index, line in enumerate(lines):
        match = FENCE.match(line)
        if fence is None and match:
            token = match.group(1)
            fence = (token[0], len(token))
            lines[index] = ""
        elif fence is not None:
            if (
                match
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= fence[1]
                and not match.group(2).strip()
            ):
                fence = None
            lines[index] = ""
    return lines


def plan_date(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].rstrip() != "---":
        block("plan-date-invalid", "missing or malformed plan frontmatter date")
    end = next(
        (index for index in range(1, len(lines)) if lines[index].rstrip() == "---"),
        None,
    )
    if end is None:
        block("plan-date-invalid", "missing or malformed plan frontmatter date")

    seen = set()
    date_value = None
    for line in lines[1:end]:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#") or line.startswith((" ", "\t")):
            continue
        if ":" not in line:
            continue
        key, _, raw_value = line.partition(":")
        key = key.strip()
        if key in seen:
            if key == "date":
                block("plan-date-duplicate", "plan frontmatter contains duplicate date keys")
            block("plan-frontmatter-duplicate", f"duplicate top-level key '{key}'")
        seen.add(key)
        if key == "date":
            value = raw_value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            date_value = value

    if date_value is None or not PLAN_DATE.fullmatch(date_value):
        block("plan-date-invalid", "missing or malformed plan frontmatter date")
    try:
        calendar_date.fromisoformat(date_value)
    except ValueError:
        block("plan-date-invalid", f"'{date_value}' is not a valid calendar date")
    return date_value


def claim_shaped(line: str) -> bool:
    cells = split_row(line)
    return cells is not None and len(cells) == len(CLAIM_HEADER) and bool(CLAIM_ID.fullmatch(cells[0])) and cells[0] != CLAIM_HEADER[0]


def claim_header_shaped(line: str) -> bool:
    cells = split_row(line)
    return (
        cells is not None
        and cells[0] == CLAIM_HEADER[0]
        and any(cell in ("Statement", "Layer", "Obligation", "Gate", "Reviewer class") for cell in cells[1:])
    )


def plan_inventory(path: str, text: str) -> dict[str, object]:
    lines = unfenced_lines(text)
    date = plan_date(text)
    current_contract = date is not None and date >= CLAIM_INVENTORY_CUTOVER
    first = 0
    last = len(lines)
    if current_contract:
        sections = [index for index, line in enumerate(lines) if line.rstrip() == "## Claim inventory"]
        if not sections:
            block("source-contract-missing", f"{path} declares no claim inventory section")
        if len(sections) != 1:
            block("source-contract-ambiguous", f"{path} declares more than one claim inventory section")
        first = sections[0] + 1
        last = next((index for index in range(first, len(lines)) if lines[index].startswith("## ")), len(lines))
        outside = lines[:first - 1] + lines[last:]
        if any(
            split_row(line) == list(CLAIM_HEADER)
            or claim_header_shaped(line)
            or EMPTY_MARKER.match(line.strip())
            or claim_shaped(line)
            for line in outside
        ):
            block("source-contract-ambiguous", f"{path} declares claim inventory content outside its section")

    indices = range(first, last) if current_contract else range(len(lines))
    headers = [index for index in indices if split_row(lines[index]) == list(CLAIM_HEADER)]
    indices = range(first, last) if current_contract else range(len(lines))
    markers = [index for index in indices if EMPTY_MARKER.match(lines[index].strip())]
    if len(headers) + len(markers) == 0:
        if date is not None and date < CLAIM_INVENTORY_CUTOVER:
            block("historical-uncertified", f"{path} dated {date} predates the claim-inventory contract")
        block("source-contract-missing", f"{path} declares no claim inventory")
    if len(headers) + len(markers) > 1:
        block("source-contract-ambiguous", f"{path} declares more than one claim inventory")
    if markers:
        reason = EMPTY_MARKER.match(lines[markers[0]].strip()).group(1).strip()
        if not reason:
            block("empty-inventory-reason", path)
        if any(claim_shaped(lines[index]) for index in (range(first, last) if current_contract else range(len(lines)))):
            block("source-contract-ambiguous", f"{path} declares an empty inventory and claim rows")
        return {"schema": INVENTORY_SCHEMA, "empty_reason": reason, "claims": []}
    start = headers[0]
    if start + 1 >= len(lines) or not all(set(cell) <= set("-: ") and cell for cell in (split_row(lines[start + 1]) or [""])):
        block("source-contract-invalid", f"{path}:{start + 1} claim table has no separator row")
    claims = []
    end = len(lines)
    for index in range(start + 2, len(lines)):
        cells = split_row(lines[index])
        if cells is None:
            end = index
            break
        if len(cells) != len(CLAIM_HEADER):
            block("source-contract-invalid", f"{path}:{index + 1} has {len(cells)} cells")
        ident, statement, layer, obligation, owner, gate, reviewer = cells
        if not CLAIM_ID.fullmatch(ident) or not statement or not owner or not gate:
            block("source-contract-invalid", f"{path}:{index + 1} has an empty or malformed field")
        if layer not in LAYERS or obligation not in OBLIGATIONS or reviewer not in CLASSES:
            block("source-contract-invalid", f"{path}:{index + 1} has an unknown layer, obligation, or reviewer class")
        claims.append({
            "id": ident, "source_anchor": f"{path}#L{index + 1}", "statement": statement, "layer": layer,
            "obligation": obligation, "owner": owner, "gate": gate, "required_reviewer_class": reviewer,
        })
    if not claims:
        block("source-contract-missing", f"{path} claim table has no rows")
    if any(claim_shaped(line) for line in lines[:start] + lines[end:]):
        block("source-contract-ambiguous", f"{path} has claim-shaped rows outside the claim table")
    ids = [claim["id"] for claim in claims]
    if len(set(ids)) != len(ids):
        block("source-contract-ambiguous", f"{path} repeats a claim ID")
    return {"schema": INVENTORY_SCHEMA, "empty_reason": None, "claims": sorted(claims, key=lambda c: c["id"])}


def caller_inventory(repo: Path, root: str, head: str, event: dict[str, object], relative: str) -> dict[str, object]:
    payload = owned_bytes(repo, root, relative, "caller-requirements-not-owned")
    try:
        record = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        block("caller-requirements-invalid", "not JSON")
    if not isinstance(record, dict) or set(record) != {"schema", "event_id", "requirements"} or record["schema"] != CALLER_SCHEMA:
        block("caller-requirements-invalid", "shape")
    if record["event_id"] != event["id"] or not isinstance(record["requirements"], list) or not record["requirements"]:
        block("caller-requirements-invalid", "event binding or empty rows")
    rows = record["requirements"]
    ids = []
    claims = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "source_ref", "source_sha256", "layer", "owner", "required_reviewer_class"}:
            block("caller-requirements-invalid", "row shape")
        if not isinstance(row["id"], str) or not CLAIM_ID.fullmatch(row["id"]) or row["required_reviewer_class"] not in CLASSES:
            block("caller-requirements-invalid", f"row {row.get('id')!r}")
        if not isinstance(row["layer"], str) or row["layer"] not in LAYERS:
            block("caller-requirements-invalid", f"row {row['id']!r} layer")
        owner = row["owner"]
        if (not isinstance(owner, str) or not owner.strip() or owner != owner.strip()
                or "\n" in owner or "\r" in owner):
            block("caller-requirements-invalid", f"row {row['id']!r} owner")
        ids.append(row["id"])
        ref = row["source_ref"]
        if not isinstance(ref, str) or not ref.startswith("reviewed-head:"):
            block("invalid-selector", f"{row['id']} source_ref must be reviewed-head:<path>")
        source_path = ref[len("reviewed-head:"):]
        try:
            repo_relative(source_path)
        except ArtifactBlocked as exc:
            block("material-path-invalid", str(exc))
        data = blob_bytes(repo, head, source_path)
        if data is None or sha256_bytes(data) != row["source_sha256"]:
            block("material-changed", f"{row['id']} source {source_path}")
        try:
            statement = data.decode("utf-8").strip()
        except UnicodeDecodeError:
            block("caller-requirements-invalid", f"{row['id']} source is not valid UTF-8")
        if not statement:
            block("caller-requirements-invalid", f"{row['id']} source is empty")
        claims.append({
            "id": row["id"], "source_anchor": ref, "statement": statement, "layer": row["layer"],
            "obligation": "implementation-time", "owner": row["owner"], "gate": str(event["kind"]),
            "required_reviewer_class": row["required_reviewer_class"],
        })
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        block("caller-requirements-invalid", "rows must be unique and sorted by id")
    return {"schema": INVENTORY_SCHEMA, "empty_reason": None, "claims": claims}


def derive_source(repo: Path, root: str, values: dict[str, object], event: dict[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    head = str(event["reviewed_head"])
    plan = values.get("plan")
    plan = None if plan in (None, "", "null") else str(plan)
    caller_relative = f"evidence/caller-requirements/{event_slug(str(event['id']))}.json"
    caller_path = scope_path(repo, root, caller_relative)
    caller_present = caller_path.exists() or caller_path.is_symlink()
    declared = event.get("requirements_source")
    if declared is not None and declared not in ("plan", "caller-requirements"):
        block("source-contract-ambiguous", f"unknown requirements_source {declared}")
    if declared == "plan":
        if plan is None:
            block("source-contract-missing", "requirements_source is plan but the ledger binds no plan")
    elif declared == "caller-requirements":
        if plan is not None:
            block("source-contract-ambiguous", "requirements_source is caller-requirements but the ledger binds a plan")
        if not caller_present:
            block("source-contract-missing", "requirements_source is caller-requirements but the caller record is absent")
        inventory = caller_inventory(repo, root, head, event, caller_relative)
        digest = sha256_bytes(owned_bytes(repo, root, caller_relative, "caller-requirements-not-owned"))
        return {"kind": "caller-requirements", "path": caller_relative, "selector": None, "sha256": digest}, inventory
    elif plan is not None and caller_present:
        block("source-contract-ambiguous", "both a plan and caller requirements are bound")
    if plan is not None:
        try:
            repo_relative(plan)
        except ArtifactBlocked as exc:
            block("material-path-invalid", str(exc))
        data = blob_bytes(repo, head, plan)
        if data is None:
            block("source-contract-missing", f"{plan} is absent at {head}")
        inventory = plan_inventory(plan, data.decode("utf-8"))
        source = {"kind": "plan", "path": plan, "selector": head, "sha256": sha256_bytes(data)}
        return source, inventory
    if not caller_present:
        block("source-contract-missing", "no plan and no caller requirements record")
    inventory = caller_inventory(repo, root, head, event, caller_relative)
    digest = sha256_bytes(owned_bytes(repo, root, caller_relative, "caller-requirements-not-owned"))
    return {"kind": "caller-requirements", "path": caller_relative, "selector": None, "sha256": digest}, inventory


# Environment ---------------------------------------------------------------


def check_environment(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {"schema", "dimensions", "excluded"} or value["schema"] != ENVIRONMENT_SCHEMA:
        block("environment-invalid", "shape")
    names = []
    if not isinstance(value["dimensions"], list) or not value["dimensions"] or not isinstance(value["excluded"], list):
        block("environment-invalid", "dimensions")
    for item in value["dimensions"]:
        if not isinstance(item, dict) or set(item) != {"name", "value", "prerequisite_check"} or not all(isinstance(item[k], str) and item[k].strip() for k in item):
            block("environment-invalid", f"dimension {item!r} needs name, value, and prerequisite_check")
        names.append(item["name"])
    for item in value["excluded"]:
        if not isinstance(item, dict) or set(item) != {"name", "reason"} or not all(isinstance(item[k], str) and item[k].strip() for k in item):
            block("environment-invalid", f"excluded dimension {item!r} needs name and reason")
        names.append(item["name"])
    if len(set(names)) != len(names):
        block("environment-invalid", "duplicate dimension name")


# Collection ----------------------------------------------------------------


def capture(repo: Path, progress_path: str, root: str, source_relative: str, role: str) -> dict[str, object]:
    if role not in ROLES:
        block("manifest-shape", f"unknown role {role}")
    try:
        source = guard(repo, source_relative, f"{root}/.tmp")
    except ArtifactBlocked as exc:
        block("material-path-invalid", str(exc))
    if source.is_symlink() or not source.is_file():
        block("material-path-invalid", source_relative)
    payload = source.read_bytes()
    digest = sha256_bytes(payload)
    target = f"{root}/evidence/materials/{digest}"
    publish(repo, progress_path, source_relative, target)
    return {"kind": "owned", "path": f"evidence/materials/{digest}", "selector": None, "sha256": digest, "size": len(payload), "role": role}


def write_scratch(repo: Path, root: str, relative: str, payload: bytes) -> str:
    path = guard(repo, f"{root}/.tmp/{relative}", f"{root}/.tmp")
    if path.is_symlink() or (path.exists() and path.read_bytes() != payload):
        block("manifest-conflict", f"scratch {relative} holds different bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path.relative_to(repo.resolve()).as_posix()


def collect_contract(repo, progress_path, event_id, *, environment=None, materials=()):
    """Collect, capture, and publish the event's replay-manifest/v1.

    `environment` is the replay-environment/v1 declaration. `materials` lists
    harness scratch files as {"path": <repo-relative .tmp path>, "role": <role>}.
    Returns manifest_path, manifest_sha256, and source_inventory_sha256.
    """
    repo = Path(repo).resolve(strict=True)
    root, values, events = ledger(repo, progress_path)
    event = bound_event(events, event_id)
    if event.get("state") != "started":
        block("event-unknown", f"{event_id} is not started")
    head = str(event["reviewed_head"])
    baseline = str(values.get("range_base") or "")
    if not OID.fullmatch(baseline) or not commit_exists(repo, baseline) or not commit_exists(repo, head):
        block("baseline-mismatch", "current_commit_range.base and the reviewed head must be full commits")
    source, inventory = derive_source(repo, root, values, event)
    check_environment(environment)
    slug = event_slug(event_id)
    captured = []
    if not any(isinstance(item, dict) and item.get("role") in ("recipe", "predicate") for item in materials):
        block("material-omitted", "collection needs at least one recipe or predicate material")
    for item in materials:
        if not isinstance(item, dict) or set(item) != {"path", "role"}:
            block("manifest-shape", "material request needs path and role")
        captured.append(capture(repo, progress_path, root, item["path"], item["role"]))
    env_scratch = write_scratch(repo, root, f"evidence-contract/{slug}/environment.json", canonical_json(environment).encode("utf-8"))
    captured.append(capture(repo, progress_path, root, env_scratch, "environment"))
    if source["kind"] == "plan":
        data = blob_bytes(repo, head, str(source["path"]))
        captured.append({"kind": "git", "path": source["path"], "selector": "reviewed-head", "sha256": source["sha256"], "size": len(data), "role": "input"})
    unique = {}
    for item in captured:
        unique[(item["kind"], item["path"], item["role"])] = item
    material_section = {"schema": MATERIALS_SCHEMA, "materials": sorted(unique.values(), key=material_key)}
    ids = [claim["id"] for claim in inventory["claims"]]
    required = dominant_class([claim["required_reviewer_class"] for claim in inventory["claims"]])
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "event_id": event_id,
        "baseline": baseline,
        "head": head,
        "source": source,
        "claim_inventory": inventory,
        "source_inventory_sha256": section_sha256(inventory),
        "materials": material_section,
        "materials_sha256": section_sha256(material_section),
        "requirements": ids,
        "required_reviewer_class": required,
        "verification": {
            "schema": VERIFICATION_SCHEMA, "baseline": baseline, "head": head,
            "verification_assets": changed_paths(repo, baseline, head), "requirements": ids, "result_refs": [],
        },
        "approval_reference": f"reviews/approvals/{slug}.json" if required == "human" else None,
    }
    payload = canonical_json(manifest).encode("utf-8")
    target = f"{root}/evidence/manifests/{slug}.json"
    existing = scope_path(repo, root, f"evidence/manifests/{slug}.json")
    if existing.is_file() and not existing.is_symlink() and existing.read_bytes() != payload:
        block("manifest-conflict", f"{target} is already bound to different bytes; changed digests need a new event")
    scratch = write_scratch(repo, root, f"evidence-contract/{slug}/manifest.json", payload)
    try:
        publish(repo, progress_path, scratch, target)
    except ContractBlocked:
        raise
    except ArtifactBlocked as exc:
        if str(exc).startswith("injected"):
            raise
        block("manifest-conflict", str(exc))
    checked = validate_contract(repo, progress_path, target)
    return {key: checked[key] for key in ("manifest_path", "manifest_sha256", "source_inventory_sha256")}


# Validation ----------------------------------------------------------------


def expect_fields(value: object, fields: frozenset, label: str) -> dict:
    if not isinstance(value, dict) or set(value) != fields:
        extra = sorted(set(value) - fields) if isinstance(value, dict) else []
        missing = sorted(fields - set(value)) if isinstance(value, dict) else sorted(fields)
        block("manifest-shape", f"{label} fields: unknown {extra}, missing {missing}")
    return value


def check_shape(manifest: object) -> dict:
    manifest = expect_fields(manifest, MANIFEST_FIELDS, "manifest")
    if manifest["schema"] != MANIFEST_SCHEMA or not isinstance(manifest["event_id"], str) or not EVENT_ID.fullmatch(manifest["event_id"]):
        block("manifest-shape", "schema or event_id")
    for key in ("baseline", "head"):
        if not isinstance(manifest[key], str) or not OID.fullmatch(manifest[key]):
            block("manifest-shape", f"{key} must be a full object ID")
    source = expect_fields(manifest["source"], SOURCE_FIELDS, "source")
    if source["kind"] not in ("plan", "caller-requirements"):
        block("manifest-shape", "source kind")
    inventory = expect_fields(manifest["claim_inventory"], frozenset(("schema", "empty_reason", "claims")), "claim_inventory")
    if inventory["schema"] != INVENTORY_SCHEMA or not isinstance(inventory["claims"], list):
        block("manifest-shape", "claim_inventory schema")
    for claim in inventory["claims"]:
        expect_fields(claim, CLAIM_FIELDS, "claim")
        if not isinstance(claim["obligation"], str) or claim["obligation"] not in OBLIGATIONS or claim["required_reviewer_class"] not in CLASSES:
            block("manifest-shape", f"claim {claim['id']!r} obligation or reviewer class")
        if not isinstance(claim["layer"], str) or claim["layer"] not in LAYERS:
            block("manifest-shape", f"claim {claim['id']!r} layer")
        owner = claim["owner"]
        if (not isinstance(owner, str) or not owner.strip() or owner != owner.strip()
                or "\n" in owner or "\r" in owner):
            block("manifest-shape", f"claim {claim['id']!r} owner")
    materials = expect_fields(manifest["materials"], frozenset(("schema", "materials")), "materials")
    if materials["schema"] != MATERIALS_SCHEMA or not isinstance(materials["materials"], list):
        block("manifest-shape", "materials schema")
    for material in materials["materials"]:
        expect_fields(material, MATERIAL_FIELDS, "material")
        if material["role"] not in ROLES or material["kind"] not in ("owned", "git"):
            block("manifest-shape", f"material role or kind {material['role']!r}")
        if not isinstance(material["size"], int) or isinstance(material["size"], bool) or material["size"] < 0:
            block("manifest-shape", "material size")
        if not isinstance(material["sha256"], str) or not SHA.fullmatch(material["sha256"]) or not isinstance(material["path"], str):
            block("manifest-shape", "material digest or path")
    if materials["materials"] != sorted(materials["materials"], key=material_key):
        block("manifest-shape", "materials are not in canonical order")
    verification = expect_fields(manifest["verification"], VERIFICATION_FIELDS, "verification")
    if verification["schema"] != VERIFICATION_SCHEMA:
        block("manifest-shape", "verification schema")
    for key in ("verification_assets", "requirements", "result_refs"):
        if not isinstance(verification[key], list):
            block("manifest-shape", f"verification {key} must be a list")
    for asset in verification["verification_assets"]:
        expect_fields(asset, ASSET_FIELDS, "verification asset")
        if not isinstance(asset["path"], str) or not isinstance(asset["observations"], list):
            block("manifest-shape", "verification asset path or observations")
        for observation in asset["observations"]:
            expect_fields(observation, OBSERVATION_FIELDS, "observation")
            if observation["phase"] not in ("red", "green"):
                block("manifest-shape", "observation phase")
        if asset["observations"] != sorted(asset["observations"], key=lambda o: (str(o["phase"]), str(o["path"]))):
            block("manifest-shape", "observations are not in canonical order")
    if verification["verification_assets"] != sorted(verification["verification_assets"], key=lambda a: a["path"]):
        block("manifest-shape", "verification assets are not in canonical order")
    for ref in verification["result_refs"]:
        expect_fields(ref, RESULT_REF_FIELDS, "result reference")
    if verification["result_refs"] != sorted(verification["result_refs"], key=lambda r: (str(r["claim_id"]), str(r["path"]))):
        block("manifest-shape", "result references are not in canonical order")
    if manifest["required_reviewer_class"] not in CLASSES:
        block("manifest-shape", "required_reviewer_class")
    return manifest


def check_reference(repo: Path, root: str, relative: object, label: str) -> None:
    if not isinstance(relative, str):
        block("manifest-shape", label)
    parts = PurePosixPath(relative).parts
    if ".tmp" in parts or "scratch" in parts:
        block("temporary-reference", f"{label} {relative}")
    if PurePosixPath(relative).is_absolute() or ".." in parts or not parts:
        block("material-path-invalid", f"{label} {relative}")


def check_owned_ref(repo: Path, root: str, owned: dict, relative: str, digest: str, label: str) -> bytes:
    check_reference(repo, root, relative, label)
    path = scope_path(repo, root, relative)
    if owned.get(relative) is None or path.is_symlink() or not path.is_file():
        block("material-not-owned", f"{label} {relative}")
    payload = path.read_bytes()
    if sha256_bytes(payload) != digest or owned[relative] != digest:
        block("material-changed", f"{label} {relative}")
    return payload


def validate_contract(repo, progress_path, manifest_path):
    """Validate one publisher-owned replay-manifest/v1 against its event and source."""
    repo = Path(repo).resolve(strict=True)
    root, values, events = ledger(repo, progress_path)
    rel = PurePosixPath(str(manifest_path))
    if ".tmp" in rel.parts:
        block("temporary-reference", str(manifest_path))
    if rel.is_absolute() or ".." in rel.parts or PurePosixPath(root) not in rel.parents:
        block("material-path-invalid", f"manifest {manifest_path} outside {root}")
    key = rel.relative_to(PurePosixPath(root)).as_posix()
    _, _, state = read_journal(repo, root)
    owned = state["owned"]
    path = scope_path(repo, root, key)
    if owned.get(key) is None or path.is_symlink() or not path.is_file():
        block("manifest-not-owned", str(manifest_path))
    payload = path.read_bytes()
    manifest_sha = sha256_bytes(payload)
    if owned[key] != manifest_sha:
        block("manifest-not-owned", f"{manifest_path} differs from its owned digest")
    try:
        manifest = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        block("manifest-shape", "not JSON")
    manifest = check_shape(manifest)
    if canonical_json(manifest).encode("utf-8") != payload:
        block("manifest-shape", "non-canonical serialization")

    event = bound_event(events, manifest["event_id"])
    head = str(event["reviewed_head"])
    if manifest["head"] != head or manifest["verification"]["head"] != head:
        block("event-head-mismatch", f"{manifest['event_id']} reviewed {head}")
    if manifest["baseline"] != values.get("range_base") or manifest["verification"]["baseline"] != manifest["baseline"]:
        block("baseline-mismatch", f"expected {values.get('range_base')}")
    if manifest["source_inventory_sha256"] != section_sha256(manifest["claim_inventory"]):
        block("digest-mismatch", "source_inventory_sha256")
    if manifest["materials_sha256"] != section_sha256(manifest["materials"]):
        block("digest-mismatch", "materials_sha256")

    source, derived = derive_source(repo, root, values, event)
    if manifest["source"] != source:
        block("claim-wrong-source", f"manifest source {manifest['source']['path']} is not {source['path']}")
    claims = manifest["claim_inventory"]["claims"]
    ids = [claim["id"] for claim in claims]
    if len(set(ids)) != len(ids):
        block("claim-duplicate", ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
    expected = {claim["id"]: claim for claim in derived["claims"]}
    omitted = sorted(set(expected) - set(ids))
    if omitted:
        block("claim-omitted", ", ".join(omitted))
    extra = sorted(set(ids) - set(expected))
    if extra:
        block("claim-extra", ", ".join(extra))
    for claim in claims:
        want = expected[claim["id"]]
        if claim["source_anchor"] != want["source_anchor"]:
            block("claim-wrong-source", f"{claim['id']} anchor {claim['source_anchor']}")
        if CLASSES.index(claim["required_reviewer_class"]) < CLASSES.index(want["required_reviewer_class"]):
            block("reviewer-class-downgrade", f"{claim['id']} requires {want['required_reviewer_class']}")
        if claim != want:
            block("claim-mismatch", claim["id"])
    if [claim["id"] for claim in claims] != [claim["id"] for claim in derived["claims"]]:
        block("claim-mismatch", "claim order is not canonical")
    if manifest["claim_inventory"]["empty_reason"] != derived["empty_reason"]:
        block("empty-inventory-reason", "empty_reason differs from the source")
    required = dominant_class([claim["required_reviewer_class"] for claim in derived["claims"]])
    if manifest["required_reviewer_class"] != required:
        if required == "human":
            block("reviewer-class-downgrade", "manifest class is weaker than the source")
        block("reviewer-class-conflict", "manifest class differs from the source")
    if manifest["requirements"] != ids or manifest["verification"]["requirements"] != ids:
        block("requirements-mismatch", "requirements must equal the claim IDs")

    roles = []
    for material in manifest["materials"]["materials"]:
        roles.append(material["role"])
        if material["kind"] == "owned":
            if material["selector"] is not None:
                block("invalid-selector", f"owned material {material['path']} has a selector")
            payload_bytes = check_owned_ref(repo, root, owned, material["path"], material["sha256"], "material")
            if len(payload_bytes) != material["size"]:
                block("material-changed", f"material {material['path']} size")
            if material["role"] == "environment":
                try:
                    check_environment(json.loads(payload_bytes.decode("utf-8")))
                except (UnicodeError, json.JSONDecodeError):
                    block("environment-invalid", "not JSON")
        else:
            check_reference(repo, root, material["path"], "material")
            selector = material["selector"]
            if selector == "reviewed-head":
                commit = head
            elif isinstance(selector, str) and OID.fullmatch(selector) and commit_exists(repo, selector):
                commit = selector
            else:
                block("invalid-selector", f"{material['path']} selector {selector!r}")
            data = blob_bytes(repo, commit, material["path"])
            if data is None or sha256_bytes(data) != material["sha256"] or len(data) != material["size"]:
                block("material-changed", f"material {material['path']} at {commit}")
    if roles.count("environment") != 1:
        block("environment-missing", "exactly one environment material is required")
    keys = [(m["kind"], m["path"], m["role"]) for m in manifest["materials"]["materials"]]
    if len(set(keys)) != len(keys):
        block("material-duplicate", "a material entry repeats kind, path, and role")
    if not ({"recipe", "predicate"} & set(roles)):
        block("material-omitted", "no recipe or predicate material")
    if source["kind"] == "plan":
        inputs = [m for m in manifest["materials"]["materials"] if m["kind"] == "git" and m["role"] == "input" and m["path"] == source["path"]]
        if len(inputs) != 1 or inputs[0]["sha256"] != source["sha256"] or inputs[0]["selector"] not in ("reviewed-head", head):
            block("material-omitted", f"source plan {source['path']} at the reviewed head is not bound as input")

    actual = changed_paths(repo, manifest["baseline"], head)
    declared = manifest["verification"]["verification_assets"]
    declared_paths = [asset["path"] for asset in declared]
    actual_paths = [asset["path"] for asset in actual]
    missing = sorted(set(actual_paths) - set(declared_paths))
    if missing:
        block("asset-coverage-incomplete", ", ".join(missing))
    surplus = sorted(set(declared_paths) - set(actual_paths))
    if surplus or len(set(declared_paths)) != len(declared_paths):
        block("asset-coverage-extra", ", ".join(surplus) or "duplicate asset")
    by_path = {asset["path"]: asset for asset in actual}
    for asset in declared:
        want = by_path[asset["path"]]
        if asset["status"] != want["status"] or asset["head_blob"] != want["head_blob"]:
            block("material-changed", f"verification asset {asset['path']}")
        for observation in asset["observations"]:
            check_owned_ref(repo, root, owned, observation["path"], observation["sha256"], "observation")
    for ref in manifest["verification"]["result_refs"]:
        if ref["claim_id"] not in expected:
            block("claim-extra", f"result reference {ref['claim_id']}")
        check_owned_ref(repo, root, owned, ref["path"], ref["sha256"], "result reference")

    reserved = f"reviews/approvals/{event_slug(manifest['event_id'])}.json" if required == "human" else None
    if manifest["approval_reference"] != reserved:
        block("approval-reference-invalid", f"expected {reserved}")
    return {
        "manifest_path": rel.as_posix(),
        "manifest_sha256": manifest_sha,
        "source_inventory_sha256": manifest["source_inventory_sha256"],
        "materials_sha256": manifest["materials_sha256"],
        "event_id": manifest["event_id"],
        "head": head,
        "requirements": ids,
        "required_reviewer_class": required,
    }
