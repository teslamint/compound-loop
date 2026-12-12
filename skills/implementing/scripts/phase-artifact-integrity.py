#!/usr/bin/env python3
"""Prepare standalone implementing state and publish owned phase artifacts."""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

from phase_artifact_core import ArtifactBlocked
from phase_artifact_core import compensate as compensate_phase_artifact
from phase_artifact_core import publish as publish_phase_artifact
from phase_artifact_core import read_journal as read_core_journal
from phase_artifact_core import validate_progress as validate_core_progress
from phase_artifact_core import validate_owned_finals
from phase_artifact_core import validate_pending_files
from review_event_core import verify_re_review as verify_re_review_operation

FEATURE_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class Blocked(RuntimeError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked("invalid arguments: " + message)


def reject(kind, detail):
    raise Blocked(kind + ": " + detail)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_scope_directory(path):
    path.mkdir(parents=True, exist_ok=True)


def replace_ledger(path, text):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(str(temporary), str(path))


def repo_relative(value):
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        reject("path boundary", value)
    return path


def is_within(path, root):
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def guard(repo, relative, allowed_root, allow_root=False):
    rel = repo_relative(relative)
    allowed = repo_relative(allowed_root)
    if rel != allowed and not is_within(Path(*rel.parts), Path(*allowed.parts)):
        reject("path boundary", relative + " outside " + allowed_root)
    if rel == allowed and not allow_root:
        reject("path boundary", relative + " must name a child")
    cursor = repo
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            reject("path boundary", "symlink component " + cursor.relative_to(repo).as_posix())
        if cursor.exists() and not is_within(cursor.resolve(), repo):
            reject("path boundary", "outside repository " + relative)
    if not is_within(cursor.parent.resolve(strict=False), repo):
        reject("path boundary", "outside repository " + relative)
    return cursor


def git_tracked(repo, relative):
    result = subprocess.run(
        ("git", "ls-files", "--", relative),
        cwd=str(repo),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        reject("artifact scope collision", "git index unavailable")
    return [line for line in result.stdout.splitlines() if line]


def fields(path, kind):
    if path.is_symlink() or not path.is_file():
        reject("invalid " + kind, str(path))
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        reject("invalid " + kind, str(path))
    values = {}
    for line in text.split("---", 2)[1].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            values[key.strip()] = value.strip()
    return values


def repository_file(repo, value, kind):
    repo_lexical = repo.absolute()
    candidate = Path(value)
    if candidate.is_absolute():
        try:
            relative = candidate.relative_to(repo_lexical).as_posix()
        except ValueError:
            reject("invalid " + kind + " path", value)
    else:
        relative = candidate.as_posix()
    rel = repo_relative(relative)
    cursor = repo_lexical
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            reject("invalid " + kind + " path", "symlink component " + cursor.relative_to(repo_lexical).as_posix())
    physical = repo_lexical.resolve(strict=True) / rel
    if not physical.is_file():
        reject("invalid " + kind + " path", value)
    return physical, rel.as_posix()


def validate_progress(repo, relative):
    rel = repo_relative(relative)
    if len(rel.parts) != 4 or rel.parts[:2] != (".release-loop", "runs") or rel.name != "progress.md":
        reject("path boundary", "invalid progress path " + relative)
    root = PurePosixPath(*rel.parts[:-1]).as_posix()
    path = guard(repo, relative, root)
    values = fields(path, "progress")
    if values.get("schema") != "release-loop/v1":
        reject("unknown schema", values.get("schema", "missing"))
    if values.get("artifact_root") != root:
        reject("path boundary", "artifact_root " + values.get("artifact_root", ""))
    if values.get("feature") != rel.parts[2]:
        reject("invalid progress", "feature does not match scope")
    return path, values


def add_allowed_path(allowed, root, relative):
    current = PurePosixPath(root)
    for part in PurePosixPath(relative).parts:
        current = current / part
        allowed.add(current.as_posix())


def audit_resume(repo, progress_relative, plan_relative):
    progress, values = validate_core_progress(repo, progress_relative)
    root = values["artifact_root"]
    expected_plan = plan_relative if plan_relative is not None else "null"
    if values.get("plan") != expected_plan:
        reject("invalid plan", "ledger plan path mismatch")
    tracked = git_tracked(repo, root)
    if tracked:
        reject("artifact scope collision", ", ".join(sorted(tracked)))
    journal_path, _, journal = read_core_journal(repo, root)
    validate_owned_finals(repo, root, journal)
    validate_pending_files(repo, root, journal)
    allowed = {progress.relative_to(repo).as_posix()}
    if journal_path.exists():
        allowed.add(journal_path.relative_to(repo).as_posix())
    temp_root = repo / root / ".tmp"
    if temp_root.exists():
        allowed.add(temp_root.relative_to(repo).as_posix())
    for target in journal["owned"]:
        add_allowed_path(allowed, root, target)
    pending = journal["pending"]
    if pending is not None:
        add_allowed_path(allowed, root, pending["source"])
        add_allowed_path(allowed, root, pending["target"])
    observed = {
        path.relative_to(repo).as_posix()
        for path in (repo / root).rglob("*")
    }
    foreign = sorted(observed - allowed)
    if foreign:
        reject("artifact scope collision", ", ".join(foreign))
    return progress


def initialize(repo, plan_value, phase="implement", subject=None):
    if phase == "implement":
        plan, plan_relative = repository_file(repo, plan_value, "plan")
        repo = repo.resolve(strict=True)
        values = fields(plan, "plan")
        if values.get("schema") != "plan/v1" or values.get("status") != "approved":
            reject("invalid plan", "approved plan/v1 required")
        stem = plan.stem
        if not FEATURE_PATTERN.fullmatch(stem) or stem == "resume":
            reject("invalid plan filename stem", stem)
    elif phase == "plan":
        plan, plan_relative = repository_file(repo, plan_value, "plan")
        repo = repo.resolve(strict=True)
        values = fields(plan, "plan")
        if values.get("schema") != "plan/v1" or values.get("status") not in ("draft", "approved"):
            reject("invalid plan", "draft plan/v1 required")
        stem = plan.stem
        if not FEATURE_PATTERN.fullmatch(stem) or stem == "resume":
            reject("invalid plan filename stem", stem)
    elif phase == "review":
        if plan_value is not None:
            reject("invalid arguments", "review initialization accepts no plan")
        repo = repo.resolve(strict=True)
        stem = subject if subject is not None else ""
        if not FEATURE_PATTERN.fullmatch(stem) or stem == "resume":
            reject("invalid subject", stem)
        plan_relative = None
    else:
        reject("invalid arguments", "unknown phase " + str(phase))
    root_rel = ".release-loop/runs/" + stem
    progress_rel = root_rel + "/progress.md"
    progress = guard(repo, progress_rel, root_rel)
    tracked = git_tracked(repo, root_rel)
    if progress.exists():
        audit_resume(repo, progress_rel, plan_relative)
        return progress, "resume"
    entries = [] if not progress.parent.exists() else [p.relative_to(repo).as_posix() for p in progress.parent.rglob("*")]
    if entries or tracked:
        reject("artifact scope collision", ", ".join(sorted(set(entries + tracked))))
    make_scope_directory(progress.parent)
    timestamp = now()
    branch_result = subprocess.run(("git", "symbolic-ref", "--short", "HEAD"), cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if branch_result.returncode or not branch_result.stdout.strip():
        reject("invalid repository", "detached HEAD")
    branch = branch_result.stdout.strip()
    base_result = subprocess.run(("git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"), cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base_text = base_result.stdout.strip()
    base_branch = base_text[len("origin/"):] if base_result.returncode == 0 and base_text.startswith("origin/") else "main"
    head_result = subprocess.run(("git", "rev-parse", "HEAD"), cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    head = head_result.stdout.strip()
    range_result = subprocess.run(("git", "merge-base", base_branch, "HEAD"), cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    range_base = range_result.stdout.strip()
    if head_result.returncode or range_result.returncode or not COMMIT_PATTERN.fullmatch(head) or not COMMIT_PATTERN.fullmatch(range_base):
        reject("invalid repository", "current commit range unavailable")
    body = (
        "---\n"
        "schema: release-loop/v1\n"
        "feature: " + stem + "\n"
        "artifact_root: " + root_rel + "\n"
        "phase: " + phase + "\n"
        "phase_status: in-progress\n"
        "started: " + timestamp + "\n"
        "updated: " + timestamp + "\n"
        "branch: " + branch + "\n"
        "base_branch: " + base_branch + "\n"
        "flags: []\n"
        "spec: null\n"
        "plan: " + (plan_relative if plan_relative is not None else "null") + "\n"
        "retro: null\n"
        "design_approved: null\n"
        "ship_approved: null\n"
        "final_action:\n"
        "  kind: merge-to-base\n"
        "  status: predicted\n"
        "  command: null\n"
        "  marker: null\n"
        "  updated: " + timestamp + "\n"
        "current_unit: null\n"
        "ci_attempts: 0\n"
        "review_rounds: 0\n"
        "feedback_rounds: 0\n"
        "comments_fixed: 0\n"
        "comments_deferred: 0\n"
        "pr: null\n"
        "merged: false\n"
        "blocked_reason: null\n"
        "review_counts:\n"
        "  completeness: exact\n"
        "  counting_started_at: " + timestamp + "\n"
        "  unit_passes: 0\n"
        "  fix_rounds: 0\n"
        "  final_passes: 0\n"
        "  standalone_passes: 0\n"
        "  findings_fixed: 0\n"
        "  findings_deferred: 0\n"
        "review_events: []\n"
        "finding_dispositions: []\n"
        "current_commit_range:\n"
        "  base: " + range_base + "\n"
        "  head: " + head + "\n"
        "review_gate:\n"
        "  event_id: null\n"
        "  head: null\n"
        "rewrite_approvals: []\n"
        "rewrite_results: []\n"
        "---\n\n## Log\n\n- standalone initialize: complete record published\n"
    )
    replace_ledger(progress, body)
    return progress, "new"


def release_reservation(repo, scope_value):
    repo = repo.resolve(strict=True)
    rel = repo_relative(scope_value)
    if len(rel.parts) != 3 or rel.parts[:2] != (".release-loop", "runs"):
        reject("path boundary", "invalid scope path " + scope_value)
    root_rel = rel.as_posix()
    target = guard(repo, root_rel, root_rel, allow_root=True)
    if not target.is_dir():
        reject("artifact scope collision", "scope is not a directory")
    if (target / "progress.md").exists():
        reject("artifact scope collision", "scope holds a ledger")
    entries = [p.relative_to(repo).as_posix() for p in target.rglob("*")]
    if entries:
        reject("artifact scope collision", ", ".join(sorted(entries)))
    target.rmdir()
    return {"scope": root_rel, "state": "released"}


def parser():
    root = Parser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    init = commands.add_parser("initialize")
    init.add_argument("--repo", required=True)
    init.add_argument("--plan")
    init.add_argument("--phase", choices=("implement", "plan", "review"), default="implement")
    init.add_argument("--subject")
    pub = commands.add_parser("publish")
    pub.add_argument("--repo", required=True)
    pub.add_argument("--progress-path", required=True)
    pub.add_argument("--source", required=True)
    pub.add_argument("--target", required=True)
    verification = commands.add_parser("verify-re-review")
    verification.add_argument("--repo", required=True)
    verification.add_argument("--progress-path", required=True)
    verification.add_argument("--event", required=True)
    compensation = commands.add_parser("compensate")
    compensation.add_argument("--repo", required=True)
    compensation.add_argument("--progress-path", required=True)
    reservation = commands.add_parser("release-reservation")
    reservation.add_argument("--repo", required=True)
    reservation.add_argument("--scope", required=True)
    return root


def main():
    try:
        args = parser().parse_args()
        if args.command == "verify-re-review":
            payload = verify_re_review_operation(args.repo, args.progress_path, args.event)
        else:
            repo = Path(args.repo).absolute()
            physical_repo = repo.resolve(strict=True)
            if args.command == "initialize":
                if args.phase == "review":
                    if args.plan is not None:
                        reject("invalid arguments", "review initialization accepts no plan")
                    if args.subject is None:
                        reject("invalid arguments", "review initialization requires --subject")
                    progress, state = initialize(repo, None, phase="review", subject=args.subject)
                else:
                    if args.plan is None:
                        reject("invalid arguments", "--plan is required")
                    if args.subject is not None:
                        reject("invalid arguments", "plan/implement initialization accepts no --subject")
                    progress, state = initialize(repo, args.plan, phase=args.phase)
                payload = {"artifact_root": progress.parent.relative_to(physical_repo).as_posix(), "progress_path": progress.relative_to(physical_repo).as_posix(), "state": state}
            elif args.command == "publish":
                target, sha, state = publish_phase_artifact(repo, args.progress_path, args.source, args.target)
                payload = {"progress_path": args.progress_path, "sha256": sha, "state": state, "target": target.relative_to(physical_repo).as_posix()}
            elif args.command == "release-reservation":
                payload = release_reservation(repo, args.scope)
            else:
                state = compensate_phase_artifact(repo, args.progress_path)
                payload = {"progress_path": args.progress_path, "state": state}
    except (Blocked, ArtifactBlocked, OSError, UnicodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
