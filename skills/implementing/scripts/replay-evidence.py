#!/usr/bin/env python3
"""Validate, observe, and manage custody for reproducible replay evidence."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_contract
import evidence_runner
import evidence_store
import phase_artifact_core as core

SCHEMA = "replay-evidence-operation/v1"


class ArgumentBlocked(ValueError):
    """Invalid command-line input rendered through the JSON envelope."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgumentBlocked(message)


def _base(subparsers, operation, progress=True):
    command = subparsers.add_parser(operation)
    command.add_argument("--repo", required=True)
    if progress:
        command.add_argument("--progress-path", required=True)
    return command


def parser():
    root = Parser(description="Validate and observe replay evidence without independent acceptance.")
    commands = root.add_subparsers(dest="operation", required=True)
    validate = _base(commands, "validate")
    validate.add_argument("--manifest", required=True)
    run = _base(commands, "run")
    run.add_argument("--manifest", required=True)
    run.add_argument("--engine", choices=("podman", "docker"), required=True)
    archive = _base(commands, "archive")
    archive.add_argument("--manifest", required=True)
    restore = _base(commands, "restore", progress=False)
    restore.add_argument("--generation", required=True)
    restore.add_argument("--destination", required=True)
    restore.add_argument("--bundle")
    verify = _base(commands, "verify")
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--restored", required=True)
    return root


UNCERTIFIED = frozenset(("historical-uncertified", "custody-unproved"))


def _events_module():
    path = SCRIPTS / "review-event-integrity.py"
    module = sys.modules.get("review_event_integrity")
    if module is None:
        spec = importlib.util.spec_from_file_location("review_event_integrity", str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules["review_event_integrity"] = module
    return module


def _decide(repo, progress_path, manifest_path, restored):
    """accepted, blocked, or historical-uncertified for the manifest's exact event.

    Consumers advance only on accepted. Unanchored custody and plans that predate the
    claim-inventory contract stay historical-uncertified; every other failure blocks.
    """
    events = _events_module()
    try:
        checked = evidence_contract.validate_contract(repo, progress_path, manifest_path)
        result = events.decide(repo, progress_path, checked["event_id"], restored)
    except events.ArgumentBlocked as exc:
        raise ArgumentBlocked(str(exc)) from exc
    except events.Blocked as exc:
        return ("historical-uncertified" if exc.diagnostic in UNCERTIFIED else "blocked"), exc.diagnostic, exc.detail
    except core.ArtifactBlocked as exc:
        diagnostic, _, detail = str(exc).partition(": ")
        return ("historical-uncertified" if diagnostic in UNCERTIFIED else "blocked"), diagnostic, detail
    return "accepted", None, result


def _run_operation(args):
    repo = Path(args.repo).resolve(strict=True)
    if args.operation == "validate":
        result = evidence_contract.validate_contract(repo, args.progress_path, args.manifest)
    elif args.operation == "run":
        result = evidence_runner.run_replay(repo, args.progress_path, args.manifest, args.engine)
        if result["state"] == "blocked":
            return "blocked", result.get("diagnostic", "replay-blocked"), result
    elif args.operation == "archive":
        result = evidence_store.archive_generation(repo, args.progress_path, args.manifest)
    elif args.operation == "restore":
        result = evidence_store.restore_generation(repo, args.generation, args.destination, args.bundle)
    else:
        return _decide(repo, args.progress_path, args.manifest, args.restored)
    return "ok", None, result


def run(argv):
    operation = argv[0] if argv and not argv[0].startswith("-") else None
    try:
        args = parser().parse_args(argv)
        operation = args.operation
        if getattr(args, "generation", None) is not None and (
                len(args.generation) != 64 or any(char not in "0123456789abcdef" for char in args.generation)):
            raise ArgumentBlocked("--generation must be a lowercase SHA-256 digest")
        state, diagnostic, result = _run_operation(args)
    except ArgumentBlocked as exc:
        return 2, {"schema": SCHEMA, "operation": operation, "state": "argument-error",
                   "diagnostic": "invalid-arguments", "detail": str(exc)}
    except core.ArtifactBlocked as exc:
        diagnostic, _, detail = str(exc).partition(": ")
        return 1, {"schema": SCHEMA, "operation": operation, "state": "blocked",
                   "diagnostic": diagnostic, "detail": detail}
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        return 1, {"schema": SCHEMA, "operation": operation, "state": "blocked",
                   "diagnostic": "replay-evidence-io-error", "detail": str(exc)}
    if state == "accepted":
        return 0, {"schema": SCHEMA, "operation": operation, "state": state, "result": result}
    if state in ("blocked", "historical-uncertified") and operation == "verify":
        return 1, {"schema": SCHEMA, "operation": operation, "state": state,
                   "diagnostic": diagnostic, "detail": result}
    if state == "blocked":
        return 1, {"schema": SCHEMA, "operation": operation, "state": state,
                   "diagnostic": diagnostic, "result": result}
    return 0, {"schema": SCHEMA, "operation": operation, "state": "ok", "result": result}


def main(argv=None):
    code, payload = run(sys.argv[1:] if argv is None else argv)
    sys.stdout.write(evidence_contract.canonical_json(payload).rstrip("\n") + "\n")
    if code:
        sys.stderr.write(payload["diagnostic"] + ": " + str(payload.get("detail", "")) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
