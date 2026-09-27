"""Shared disposable fixtures for the U2 review-event tests.

Every fixture is a throwaway Git repository with a real ledger created by
phase-artifact-integrity.py. `FixtureObserver` is a labeled protocol fixture:
it exercises the observer protocol and never counts as a real native
observation or a real USER approval.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCRIPTS = ROOT / "skills" / "implementing" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import phase_artifact_core  # noqa: E402


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


events = load("review_event_integrity", "review-event-integrity.py")
initializer = load("phase_artifact_integrity", "phase-artifact-integrity.py")
contract = events.evidence_contract if hasattr(events, "evidence_contract") else load("evidence_contract", "evidence_contract.py")

evidence_observer = load("evidence_observer", "evidence_observer.py")

EVENTS_CLI = SCRIPTS / "review-event-integrity.py"
INIT_CLI = SCRIPTS / "phase-artifact-integrity.py"
FEATURE = "fx"
SCOPE = ".release-loop/runs/" + FEATURE
PROGRESS = SCOPE + "/progress.md"
PLAN = "docs/plans/" + FEATURE + ".md"
HEADER = "| ID | Statement | Layer | Obligation | Owner | Gate | Reviewer class |"
ROWS = (
    "| FX1 | Resume keeps the checkpoint digest. | integration | planning-time | planner | plan | independent-agent |",
    "| FX2 | Retry stops after three attempts. | unit | implementation-time | U1 | review | independent-agent |",
)
HUMAN_ROW = "| FX3 | Operators approve the migration window. | end-to-end | implementation-time | U2 | review | human |"
ENVIRONMENT = {
    "schema": "replay-environment/v1",
    "dimensions": [{"name": "python", "value": "3.12", "prerequisite_check": "python3 --version"}],
    "excluded": [{"name": "network", "reason": "The recipe reads only staged files."}],
}


def plan_text(rows=ROWS):
    table = "\n".join((HEADER, "|---|---|---|---|---|---|---|") + tuple(rows))
    return "---\nschema: plan/v1\nstatus: draft\ndate: 2026-09-24\n---\n\n# Fixture plan\n\n## Claim inventory\n\n" + table + "\n"


def git(repo, *args):
    result = subprocess.run(("git",) + args, cwd=str(repo), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _fixture_stage():
    empty = hashlib.sha256(b"").hexdigest()
    return {
        "argv": ["/tmp/fixture/replay"],
        "exit": 0,
        "duration_ms": 1,
        "stdout_sha256": empty,
        "stderr_sha256": empty,
        "truncated": False,
        "timed_out": False,
    }


FIXTURE_STAGES = {name: _fixture_stage() for name in ("setup", "execution", "predicate", "cleanup")}
# The fake host path gives sanitize_stage_records something to strip.
FIXTURE_STAGES["predicate"] = dict(FIXTURE_STAGES["predicate"], argv=["/Users/fixture/project/predicate"])  # portability-ok: synthetic path
FIXTURE_STAGE_SHA = evidence_observer.sha256_bytes(
    evidence_observer.canonical_bytes(evidence_observer.sanitize_stage_records(FIXTURE_STAGES))
)

DOCKER_CONTEXT = "colima-compound-loop-replay"
REPLAY_IMAGES = {
    "podmanimage": "sha256:8630ab77c5adf06e1f914483db4dd70e3fa59118160daab9b0ee75e685344221",
    "dockerimage": "sha256:d9c066a2a8594c709062de5210aea67dc81a3c008ce44b5daa28bbec53ad0a77",
}
_HOST_REPLAY_PROFILE = []


def host_replay_profile():
    """This host's compound-loop-replay profile: observed engine pins plus the fixture images."""
    if not _HOST_REPLAY_PROFILE:
        observed = load("evidence_runner", "evidence_runner.py").observed_profile(DOCKER_CONTEXT)
        _HOST_REPLAY_PROFILE.append(dict(observed, **REPLAY_IMAGES))
    return dict(_HOST_REPLAY_PROFILE[0])


def configure_replay_profile(repo):
    for key, value in sorted(host_replay_profile().items()):
        git(repo, "config", "--local", "compound-loop-replay." + key, value)


class Cancelled(BaseException):
    """Fixture-only stand-in for an operator cancellation signal."""


class FixtureObserver:
    """Protocol fixture for the U2 observer interface. Not a real observation."""

    def __init__(self, fresh=True, exclude_own=False):
        self.fresh = fresh
        self.exclude_own = exclude_own
        self.live = set()
        self.armed = []
        self.revoked = []
        self.dispatched = []
        self.submissions = 0
        self._next = 0

    async def dispatch(self, binding):
        self._next += 1
        handle = "worker-" + str(self._next)
        self.dispatched.append(dict(binding))
        self.live.add(handle)
        return {
            "worker_handle": handle,
            "native_session_ref": "session-" + str(self._next),
            "fresh_context": self.fresh,
            "excluded_producer_handles": ["producer-main"] + ([handle] if self.exclude_own else []),
        }

    async def is_live(self, worker_handle):
        return worker_handle in self.live

    async def owns(self, worker_handle, task_sha256):
        """True only for a worker this observer dispatched for that exact task."""
        return any(
            "worker-" + str(index + 1) == worker_handle and binding.get("task_sha256") == task_sha256
            for index, binding in enumerate(self.dispatched)
        )

    async def activate_replay(self, worker_handle, receipt):
        self.armed.append(worker_handle)

    async def revoke(self, worker_handle):
        self.revoked.append(worker_handle)
        self.live.discard(worker_handle)

    def kill(self, worker_handle):
        self.live.discard(worker_handle)

    # USER approval protocol (fixture controls; never a real USER answer) ----

    session = "session-main"
    presented = None
    answers = None

    def script_answer(self, request_sha256, answer_state="observed", answer="approve", observed_at="2099-01-01T00:00:00Z", session_ref=None, observation_ref="observation-1"):
        """Record what the fixture 'observes' for one request."""
        if self.answers is None:
            self.answers = {}
        self.answers[request_sha256] = {
            "request_sha256": request_sha256,
            "answer_state": answer_state,
            "answer": answer,
            "observation_ref": observation_ref,
            "session_ref": session_ref or self.session,
            "observed_at": observed_at,
        }

    async def present_user(self, request):
        if self.presented is None:
            self.presented = []
        self.presented.append(dict(request))
        request_sha256 = sha256((json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8"))
        seen = (self.answers or {}).get(request_sha256)
        return {
            "request_sha256": request_sha256,
            "answer_state": seen["answer_state"] if seen else "unavailable",
            "observation_ref": seen["observation_ref"] if seen else "observation-none",
        }

    async def observed_answer(self, request_sha256):
        return (self.answers or {}).get(request_sha256)

    async def current_session(self):
        return self.session

    # Completion protocol (fixture controls; never a real worker return) -----

    bodies = None
    runs = None

    def return_body(self, worker_handle, body):
        """Record the bytes the fixture 'worker' returned."""
        if self.bodies is None:
            self.bodies = {}
        self.bodies[worker_handle] = body

    def record_run(self, worker_handle, stage_results_sha256=None, *, observations=None, state="observed",
                   diagnostic=None, provenance=None, observed_at="2099-01-01T00:00:00Z"):
        if self.runs is None:
            self.runs = {}
        stages = evidence_observer.sanitize_stage_records(FIXTURE_STAGES if observations is None else observations)
        digest = evidence_observer.sha256_bytes(evidence_observer.canonical_bytes(stages))
        if stage_results_sha256 is not None and stage_results_sha256 != digest:
            raise AssertionError("stage digest does not match the sanitized observations")
        provenance = dict(provenance or {"engine": "fixture-engine"})
        self.runs[worker_handle] = {
            "state": state,
            "engine_invocation": provenance.get("executable") or "fixture-engine",
            "stage_results_sha256": digest,
            "observations": stages,
            "diagnostic": diagnostic,
            "provenance": provenance,
            "verifier": {"native_profile": "fixture-profile", "engine": provenance},
            "observed_at": observed_at,
        }

    def last_handle(self):
        return "worker-" + str(self._next)

    async def returned_body(self, worker_handle):
        return (self.bodies or {}).get(worker_handle)

    async def run_observation(self, worker_handle):
        return (self.runs or {}).get(worker_handle)

    async def seal_authority(self, binding):
        record = dict(binding)
        record.update({"schema": "observer-authority/v1", "native_profile": "fixture-profile", "sealed_at": "2026-09-24T00:00:00Z"})
        return record


def review_body(outcome="clean", inventory=(), tail=b"Reviewer notes.\n"):
    """A review-body/v1 reviewer output: one manifest line, then verbatim bytes."""
    manifest = {"finding_inventory": list(inventory), "outcome": outcome, "schema": "review-body/v1"}
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n" + tail


def finding(fingerprint, severity="P1", source="review-body"):
    return {"fingerprint": fingerprint, "severity": severity, "source": source}


class EventFixture:
    """A git repo with an initialized scope ledger.

    phase="plan" binds the committed draft plan (requirements_source plan);
    phase="review" has no plan (requirements_source caller-requirements).
    """

    def __init__(self, phase="plan", initialize=True, human=False):
        self._dir = tempfile.TemporaryDirectory()
        self.repo = Path(self._dir.name).resolve() / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "false"), ("core.safecrlf", "false"), ("commit.gpgsign", "false")):
            git(self.repo, "config", key, value)
        (self.repo / ".gitignore").write_text(".release-loop/\n", encoding="utf-8")
        (self.repo / "src.txt").write_text("v1\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.write(PLAN, plan_text(ROWS + ((HUMAN_ROW,) if human else ())))
        self.write("tests/check.sh", "#!/bin/sh\ntest \"$(cat src.txt)\" = v2\n")
        self.write("src.txt", "v2\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "head")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.phase = phase
        if initialize:
            code, payload, stderr = self.initialize()
            if code:
                raise AssertionError(stderr)

    def close(self):
        self._dir.cleanup()

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def init_argv(self):
        if self.phase == "plan":
            return ["initialize", "--repo", str(self.repo), "--phase", "plan", "--plan", PLAN]
        return ["initialize", "--repo", str(self.repo), "--phase", "review", "--subject", FEATURE]

    def initialize(self):
        """Run the real initializer CLI; returns (exit, json-or-None, stderr)."""
        result = subprocess.run([sys.executable, str(INIT_CLI)] + self.init_argv(), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        payload = json.loads(result.stdout) if result.stdout.strip() else None
        return result.returncode, payload, result.stderr

    # Operations -----------------------------------------------------------

    def argv(self, operation, *extra):
        return [operation, "--repo", str(self.repo), "--progress-path", PROGRESS] + list(extra)

    def run(self, operation, *extra, observer=None):
        """In-process invoke; returns (exit, envelope)."""
        return asyncio.run(events.invoke(self.argv(operation, *extra), observer=observer))

    def cli(self, operation, *extra):
        """Ordinary CLI (never has an observer); returns (exit, envelope, stderr)."""
        result = subprocess.run([sys.executable, str(EVENTS_CLI)] + self.argv(operation, *extra), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        lines = result.stdout.splitlines()
        if len(lines) != 1:
            raise AssertionError("expected one JSON line, got " + repr(result.stdout))
        return result.returncode, json.loads(lines[0]), result.stderr

    def allocate(self, kind="standalone", subject=FEATURE, head=None, *extra):
        return self.run("allocate", "--kind", kind, "--subject", subject, "--head", head or self.head, *extra)

    def collect(self, event_id):
        """Publish the event's replay manifest with the real U3 collector."""
        recipe = self.write(SCOPE + "/.tmp/recipe.sh", "sh tests/check.sh\n").relative_to(self.repo).as_posix()
        return contract.collect_contract(self.repo, PROGRESS, event_id, environment=ENVIRONMENT, materials=[{"path": recipe, "role": "recipe"}])

    def bind(self, event_id, manifest_path):
        return self.run("bind-manifest", "--event", event_id, "--manifest", manifest_path)

    def bound_event(self, observer=None):
        """Allocate, collect, and bind one standalone event; returns its id."""
        code, envelope = self.allocate()
        assert code == 0, envelope
        event_id = envelope["event_id"]
        collected = self.collect(event_id)
        code, envelope = self.bind(event_id, collected["manifest_path"])
        assert code == 0, envelope
        return event_id

    def dispatch(self, event_id, observer):
        return self.run("dispatch", "--event", event_id, observer=observer)

    def approve(self, event_id, observer):
        """Issue, present, reserve, and consume one fixture USER approval."""
        code, envelope = self.run("issue-approval", "--event", event_id, "--manifest", self.event(event_id)["manifest_path"])
        assert code == 0, envelope
        observer.script_answer(envelope["result"]["request_sha256"])
        for operation in ("present-approval", "reserve-answer", "consume-answer"):
            code, envelope = self.run(operation, "--event", event_id, observer=observer)
            assert code == 0, envelope

    def completed_event(self, observer, outcome="clean", inventory=(), kind="standalone", subject=FEATURE, re_review_of=None, approve=False):
        """Allocate, bind, dispatch, optionally approve, and complete one event; returns its id."""
        extra = ("--re-review-of", re_review_of) if re_review_of else ()
        code, envelope = self.allocate(kind, subject, None, *extra)
        assert code == 0, envelope
        event_id = envelope["event_id"]
        code, envelope = self.bind(event_id, self.collect(event_id)["manifest_path"])
        assert code == 0, envelope
        code, envelope = self.dispatch(event_id, observer)
        assert code == 0, envelope
        if approve:
            self.approve(event_id, observer)
        body = review_body(outcome, inventory)
        source = self.write(SCOPE + "/.tmp/body-" + event_id.replace(":", "-") + ".md", body.decode("utf-8"))
        observer.return_body(observer.last_handle(), body)
        observer.record_run(observer.last_handle())
        code, envelope = self.run("complete", "--event", event_id, "--body-source", source.relative_to(self.repo / SCOPE).as_posix(), observer=observer)
        assert code == 0, envelope
        return event_id

    def restore(self, event_id, dest="verification/restored"):
        """Copy the event's bound artifacts into `dest/members/` (the restored-generation layout), without custody."""
        row = self.event(event_id)
        scope = self.repo / SCOPE
        paths = [row["result_path"][len(SCOPE) + 1:] if row["result_path"].startswith(SCOPE + "/") else row["result_path"]]
        paths += [row[key] for key in (
            "manifest_path", "dispatch_receipt_path", "approval_request_path",
            "approval_receipt_path", "authority_path", "approval_path",
        ) if row.get(key)]
        replay_prefix = "evidence/replay/" + event_id.replace(":", "-") + "/"
        paths.extend(sorted(key for key in self.journal()["owned"] if key.startswith(replay_prefix)))
        for relative in paths:
            target = scope / dest / "members" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((scope / relative).read_bytes())
        return dest

    # Observations ---------------------------------------------------------

    def ledger_bytes(self):
        return (self.repo / PROGRESS).read_bytes()

    def event(self, event_id):
        _, _, rows = contract.ledger(self.repo, PROGRESS)
        matches = [row for row in rows if row["id"] == event_id]
        return matches[0] if len(matches) == 1 else None

    def event_rows(self):
        return contract.ledger(self.repo, PROGRESS)[2]

    def journal(self):
        return phase_artifact_core.read_journal(self.repo, SCOPE)[2]

    def scope_entries(self):
        root = self.repo / SCOPE
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) if root.exists() else None
