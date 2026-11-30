#!/usr/bin/env python3
"""Plan, execute, and score model-based test-integrity reviews."""
import argparse
import hashlib
import json
import os
import re
import shutil
import shlex
import subprocess
import sys
import time
from pathlib import Path

CHECKS_PATH = Path(__file__).resolve().parents[1] / "skills/reviewing/references/test-integrity.md"
SEVERITIES = ("P0", "P1", "P2", "P3")
# Case ids become file names under the plan directory; allow no path syntax.
CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
TIMEOUT_SECONDS = 120


def fail(message):
    print("ERROR: " + message, file=sys.stderr)
    raise SystemExit(1)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError) as exc:
        fail("cannot read JSON file %s: %s" % (path, exc))


def corpus_cases(paths):
    cases = []
    seen = set()
    classes = {}
    for path in paths:
        corpus = load_json(path)
        if corpus.get("schema") != "c2-ti/v1" or not isinstance(corpus.get("cases"), list):
            fail("invalid c2-ti/v1 corpus: " + str(path))
        for item in corpus.get("classes", []):
            if isinstance(item, dict) and item.get("id"):
                classes[item["id"]] = item.get("severity")
        for case in corpus["cases"]:
            if not isinstance(case, dict) or not all(key in case for key in ("id", "class", "kind", "file", "source", "expected_findings")):
                fail("invalid case in corpus: " + str(path))
            case_id = case["id"]
            if not isinstance(case_id, str) or not CASE_ID.fullmatch(case_id) or ".." in case_id or case_id in seen:
                fail("invalid or duplicate case id: " + repr(case_id))
            seen.add(case_id)
            expected = case["expected_findings"]
            # Each positive case carries its own expected severity: one class
            # can hold both P1 and P2 cases, so the gate never uses the class
            # severity to decide which cases count toward P0/P1 recall.
            if not isinstance(expected, list) or (expected and (len(expected) != 1 or not isinstance(expected[0], dict) or expected[0].get("seed_id") != case_id or expected[0].get("severity") not in SEVERITIES)):
                fail("invalid expected_findings for case: " + repr(case_id))
            cases.append(case)
    cases.sort(key=lambda case: case["id"])
    return cases, classes


def checks_text():
    text = CHECKS_PATH.read_text(encoding="utf-8")
    start = text.index("## Checks\n")
    end = text.find("\n## ", start + len("## Checks\n"))
    return text[start:] if end < 0 else text[start:end] + "\n"


def make_request(case, checks):
    system = checks + '\nReturn only JSON with this shape: {"findings":[{"integrity_class":"<one of: network-isolation, shared-temporary-directories, verifier-fail-open, assertion-specificity, hidden-environment-dependencies, fixture-git-signing-hooks>","severity":"P0|P1|P2|P3","line":1,"evidence":"<string>"}]}. Use an empty findings list when no integrity defect is present.'
    user = "Fixture file: " + case["file"] + "\n\nSource:\n" + case["source"]
    return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}


def plan(args):
    cases, _ = corpus_cases(args.corpus)
    out = Path(args.out)
    requests = out / "requests"
    requests.mkdir(parents=True, exist_ok=True)
    checks = checks_text()
    entries = []
    total_bytes = 0
    for case in cases:
        payload = (json.dumps(make_request(case, checks), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        path = requests / (case["id"] + ".json")
        path.write_bytes(payload)
        total_bytes += len(payload)
        entries.append({"case_id": case["id"], "request": "requests/" + path.name, "sha256": digest(payload), "bytes": len(payload)})
    manifest = {"schema": "c2-ti-model-plan/v1", "request_count": len(entries), "total_bytes": total_bytes, "requests": entries}
    (out / "plan.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("planned %d requests (%d bytes)" % (len(entries), total_bytes))


def run(args):
    plan_path = Path(args.plan).resolve()
    plan_bytes = plan_path.read_bytes()
    if args.approval != digest(plan_bytes):
        fail("approval digest does not match plan.json")
    try:
        argv = shlex.split(args.command)
    except ValueError as exc:
        fail("invalid command template: " + str(exc))
    if not argv:
        fail("command must not be empty")
    manifest = json.loads(plan_bytes.decode("utf-8"))
    # Check every entry and request digest before the first model call.
    requests = []
    for entry in manifest.get("requests", []):
        case_id = entry.get("case_id")
        if not isinstance(case_id, str) or not CASE_ID.fullmatch(case_id) or ".." in case_id or entry.get("request") != "requests/" + case_id + ".json":
            fail("invalid plan entry: " + repr(case_id))
        request_bytes = (plan_path.parent / entry["request"]).read_bytes()
        if digest(request_bytes) != entry.get("sha256"):
            fail("request digest mismatch: " + case_id)
        requests.append((case_id, request_bytes))
    # One run owns one fresh directory, published only after every case succeeds,
    # so responses from different runs can never mix.
    responses = Path(args.responses).resolve()
    partial = responses.with_name(responses.name + ".partial")
    if responses.exists() or partial.exists():
        fail("response directory already exists: " + str(responses))
    partial.mkdir(parents=True)
    try:
        for case_id, request_bytes in requests:
            try:
                result = subprocess.run(argv, input=request_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=args.timeout, check=False)
            except subprocess.TimeoutExpired:
                fail("command timed out for case " + case_id)
            if result.returncode != 0:
                fail("command failed for case %s (exit %d)" % (case_id, result.returncode))
            (partial / (case_id + ".json")).write_bytes(result.stdout)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    partial.rename(responses)
    print("stored %d raw responses in %s" % (len(requests), responses))


def parse_findings(path, known_classes):
    try:
        raw = path.read_text(encoding="utf-8")
        value = json.loads(raw)
        if isinstance(value, dict) and "result" in value:
            value = value["result"]
            if isinstance(value, str):
                value = json.loads(value)
        if not isinstance(value, dict) or not isinstance(value.get("findings"), list):
            return None
        found = []
        for finding in value["findings"]:
            if not isinstance(finding, dict):
                return None
            cls, severity = finding.get("integrity_class"), finding.get("severity")
            line, evidence = finding.get("line"), finding.get("evidence")
            if not isinstance(cls, str) or cls not in known_classes or not isinstance(severity, str) or severity not in SEVERITIES:
                return None
            if not isinstance(line, int) or isinstance(line, bool) or line < 1 or not isinstance(evidence, str):
                return None
            found.append(finding)
        return found
    except (OSError, UnicodeError, ValueError):
        return None


def score(args):
    cases, classes = corpus_cases(args.corpus)
    # The scored cases must be exactly the approved plan's cases.
    plan_ids = sorted(entry.get("case_id") for entry in load_json(args.plan).get("requests", []))
    if plan_ids != sorted(case["id"] for case in cases):
        fail("corpus cases do not match the plan's cases")
    response_dirs = [Path(item) for item in args.responses]
    if len(response_dirs) != args.repeat:
        fail("--repeat %d requires exactly %d response directories" % (args.repeat, args.repeat))
    if args.repeat < 1:
        fail("--repeat must be at least 1")
    if len({item.resolve() for item in response_dirs}) != len(response_dirs):
        fail("each repeat needs its own response directory")
    expected_files = {case["id"] + ".json" for case in cases}
    for response_dir in response_dirs:
        extra = sorted(item.name for item in response_dir.glob("*") if item.name not in expected_files) if response_dir.is_dir() else []
        if extra:
            fail("unexpected files in %s: %s" % (response_dir, ", ".join(extra)))
    predictions = []
    malformed = []
    for response_dir in response_dirs:
        batch = {}
        for case in cases:
            findings = parse_findings(response_dir / (case["id"] + ".json"), classes)
            if findings is None:
                malformed.append({"case_id": case["id"], "response_dir": str(response_dir)})
                batch[case["id"]] = None
            else:
                batch[case["id"]] = findings
        predictions.append(batch)
    # Determinism is judged on detected seed ids (issue #28): wording and extra
    # findings do not count here. Extra findings still lower each repeat's own
    # precision and false-positive counts below.
    repeat_mismatch = []
    if args.repeat > 1:
        for case in cases:
            if not case["expected_findings"]:
                continue
            detected = [None if batch[case["id"]] is None else any(f["integrity_class"] == case["class"] for f in batch[case["id"]]) for batch in predictions]
            if any(item != detected[0] for item in detected[1:]):
                repeat_mismatch.append(case["id"])

    def evaluate(batch):
        tp = fp = expected_positive = p01_tp = p01_expected = p01_negative_fp = severity_match = predicted_count = 0
        per_class = {}
        details = []
        for class_id in sorted(classes):
            per_class[class_id] = {"expected": 0, "true_positive": 0, "false_positive": 0, "severity_agreement": 0}
        for case in cases:
            expected = bool(case["expected_findings"])
            class_id = case["class"]
            case_severity = case["expected_findings"][0]["severity"] if expected else None
            if expected:
                expected_positive += 1
                per_class.setdefault(class_id, {"expected": 0, "true_positive": 0, "false_positive": 0, "severity_agreement": 0})["expected"] += 1
                if case_severity in ("P0", "P1"):
                    p01_expected += 1
            findings = batch[case["id"]]
            if findings is None:
                details.append({"case_id": case["id"], "status": "malformed-or-missing"})
                continue
            predicted = set(f["integrity_class"] for f in findings)
            predicted_count += len(findings)
            if expected and class_id in predicted:
                tp += 1
                per_class[class_id]["true_positive"] += 1
                if case_severity in ("P0", "P1"):
                    p01_tp += 1
                if any(f["integrity_class"] == class_id and f["severity"] == case_severity for f in findings):
                    severity_match += 1
                    per_class[class_id]["severity_agreement"] += 1
            for f in findings:
                pred_class = f["integrity_class"]
                correct = expected and pred_class == class_id
                if not correct:
                    fp += 1
                    per_class.setdefault(pred_class, {"expected": 0, "true_positive": 0, "false_positive": 0, "severity_agreement": 0})["false_positive"] += 1
                    if not expected and f["severity"] in ("P0", "P1"):
                        p01_negative_fp += 1
            details.append({"case_id": case["id"], "expected_class": class_id if expected else None, "predicted_classes": sorted(predicted)})
        precision = float(tp) / predicted_count if predicted_count else (1.0 if expected_positive == 0 else 0.0)
        return {
            "positive_recall": float(tp) / expected_positive if expected_positive else 1.0,
            "p0_p1_recall": float(p01_tp) / p01_expected if p01_expected else 1.0,
            "precision": precision,
            "clean_negative_p0_p1_false_positives": p01_negative_fp,
            "severity_agreement_count": severity_match,
            "predicted_finding_count": predicted_count,
            "true_positive_count": tp,
            "false_positive_count": fp,
            "per_class": per_class,
            "cases": details,
        }

    repeats = [evaluate(batch) for batch in predictions]
    # The gate must hold in every repeat. The headline is the repeat with the
    # worst precision, so its per-class figures, case list and counts agree with
    # the headline precision instead of describing another repeat.
    headline = min(range(len(repeats)), key=lambda index: (repeats[index]["precision"], -repeats[index]["clean_negative_p0_p1_false_positives"], -repeats[index]["false_positive_count"]))
    report = dict(repeats[headline])
    report["headline_repeat"] = headline + 1
    # Worst figures are reported separately so every headline count keeps
    # describing the headline repeat.
    report["worst"] = {
        "positive_recall": min(item["positive_recall"] for item in repeats),
        "p0_p1_recall": min(item["p0_p1_recall"] for item in repeats),
        "precision": min(item["precision"] for item in repeats),
        "clean_negative_p0_p1_false_positives": max(item["clean_negative_p0_p1_false_positives"] for item in repeats),
    }
    report = dict(report, malformed_responses=malformed, repeat_mismatches=repeat_mismatch)
    report["repeats"] = [{key: item[key] for key in ("positive_recall", "p0_p1_recall", "precision", "clean_negative_p0_p1_false_positives", "false_positive_count", "true_positive_count")} for item in repeats]
    print(json.dumps(report, indent=2, sort_keys=True))
    worst = report["worst"]
    if worst["p0_p1_recall"] < 1.0 or worst["precision"] < 0.90 or worst["clean_negative_p0_p1_false_positives"] or malformed or repeat_mismatch:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    plan_parser = sub.add_parser("plan")
    plan_parser.add_argument("--corpus", action="append", required=True)
    plan_parser.add_argument("--out", required=True)
    plan_parser.set_defaults(func=plan)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--plan", required=True)
    run_parser.add_argument("--command", required=True)
    run_parser.add_argument("--approval", required=True)
    run_parser.add_argument("--responses", required=True, help="fresh directory for this run's raw responses")
    run_parser.add_argument("--timeout", type=float, default=TIMEOUT_SECONDS)
    run_parser.set_defaults(func=run)
    score_parser = sub.add_parser("score")
    score_parser.add_argument("--plan", required=True)
    score_parser.add_argument("--responses", nargs="+", required=True)
    score_parser.add_argument("--corpus", action="append", required=True)
    score_parser.add_argument("--repeat", type=int, default=1)
    score_parser.set_defaults(func=score)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
