#!/usr/bin/env bash
# Deterministic entry point for the reproducible-evidence conformance harness.
#
# Usage: bash scripts/test-reproducible-evidence.sh <unit|integration> [--case NAME]
#        bash scripts/test-reproducible-evidence.sh matrix [--transition Tn [--outcome all|forced-failure] [--fault NAME]]
#
# Implemented selectors dispatch below. Invalid selector combinations exit 2.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARNESS_DIR="tests/conformance/reproducible-evidence"

usage() {
  cat >&2 <<'USAGE'
usage: bash scripts/test-reproducible-evidence.sh <unit|integration> [--case NAME]
       bash scripts/test-reproducible-evidence.sh matrix [--transition Tn [--outcome all|forced-failure] [--fault NAME]]
USAGE
}

if [ "$#" -lt 1 ]; then
  usage
  exit 2
fi

mode="$1"
shift

case_name=""
transition=""
outcome="all"
fault=""
case_selected=0
transition_selected=0
outcome_selected=0
fault_selected=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --case)
      if [ "$#" -lt 2 ]; then
        echo "FAIL: [reproducible-evidence] --case requires a value" >&2
        exit 2
      fi
      case_name="$2"
      case_selected=1
      shift 2
      ;;
    --transition)
      if [ "$#" -lt 2 ]; then
        echo "FAIL: [reproducible-evidence] --transition requires a value" >&2
        exit 2
      fi
      transition="$2"
      transition_selected=1
      shift 2
      ;;
    --outcome)
      if [ "$#" -lt 2 ]; then
        echo "FAIL: [reproducible-evidence] --outcome requires a value" >&2
        exit 2
      fi
      outcome="$2"
      outcome_selected=1
      shift 2
      ;;
    --fault)
      if [ "$#" -lt 2 ]; then
        echo "FAIL: [reproducible-evidence] --fault requires a value" >&2
        exit 2
      fi
      fault="$2"
      fault_selected=1
      shift 2
      ;;
    *)
      echo "FAIL: [reproducible-evidence] unknown option: $1" >&2
      usage
      exit 2
      ;;
  esac
done

case "$mode" in
  unit|integration|matrix) ;;
  *)
    echo "FAIL: [reproducible-evidence] unknown mode: $mode" >&2
    usage
    exit 2
    ;;
esac

case "$outcome" in
  all|forced-failure) ;;
  *)
    echo "FAIL: [reproducible-evidence] unknown outcome: $outcome" >&2
    usage
    exit 2
    ;;
esac

if [ "$case_selected" -eq 1 ] && [ "$transition_selected" -eq 1 ]; then
  echo "FAIL: [reproducible-evidence] conflicting selectors: use either --case or --transition" >&2
  exit 2
fi
if [ "$mode" = "matrix" ]; then
  if [ "$case_selected" -eq 1 ]; then
    echo "FAIL: [reproducible-evidence] matrix mode requires --transition, not --case" >&2
    exit 2
  fi
  if [ "$transition_selected" -eq 0 ] && { [ "$outcome_selected" -eq 1 ] || [ "$fault_selected" -eq 1 ]; }; then
    echo "FAIL: [reproducible-evidence] --outcome and --fault require a matrix --transition selector" >&2
    exit 2
  fi
  if [ "$fault_selected" -eq 1 ] && [ "$outcome" != "forced-failure" ]; then
    echo "FAIL: [reproducible-evidence] --fault requires --outcome forced-failure" >&2
    exit 2
  fi
elif [ "$transition_selected" -eq 1 ] || [ "$outcome_selected" -eq 1 ] || [ "$fault_selected" -eq 1 ]; then
  echo "FAIL: [reproducible-evidence] --transition, --outcome, and --fault are matrix selectors" >&2
  exit 2
fi

selector="${mode}"
if [ -n "$case_name" ]; then
  selector="${mode}:${case_name}"
fi
if [ -n "$transition" ]; then
  selector="${selector}:${transition}"
fi
if [ -n "$fault" ]; then
  selector="${selector}:${fault}"
fi
run_aggregate() {
  local aggregate_mode="$1"
  shift
  local name
  local status
  for name in "$@"; do
    if [ "$aggregate_mode" = "matrix" ]; then
      if bash "$0" "$aggregate_mode" --transition "$name" --outcome all; then
        printf 'PASS: [reproducible-evidence] %s:%s\n' "$aggregate_mode" "$name"
      else
        status=$?
        printf 'FAIL: [reproducible-evidence] %s:%s\n' "$aggregate_mode" "$name" >&2
        return "$status"
      fi
    else
      if bash "$0" "$aggregate_mode" --case "$name"; then
        printf 'PASS: [reproducible-evidence] %s:%s\n' "$aggregate_mode" "$name"
      else
        status=$?
        printf 'FAIL: [reproducible-evidence] %s:%s\n' "$aggregate_mode" "$name" >&2
        return "$status"
      fi
    fi
  done
}

if [ "$case_selected" -eq 0 ] && [ "$transition_selected" -eq 0 ]; then
  case "$mode" in
    unit)
      run_aggregate unit corpus grader source-contract plan-matrix-contract event-binding event-approval \
        event-authority engine-boundary custody custody-archive custody-anchor publisher driver-selectors
      exit $?
      ;;
    integration)
      # semantic-evaluation stays an explicit selector: the gate is unmet
      # (docs/deviations/2026-09-28-semantic-gate-unmet.md).
      run_aggregate integration native-session native-omp native-claude native-codex native-chain \
        fake-recordings consumer-gates envelope-consumers issue37 scenario-chains \
        minimal-gate-evidence integration-materials
      exit $?
      ;;
    matrix)
      run_aggregate matrix T0 T1 T2 T3 T4 T5 T6 T7 T8 T9 T10 T11 T12 T13 T14 T15 T16 T17 T18 T19 T20
      exit $?
      ;;
  esac
fi


case "$mode:$case_name" in
  unit:corpus)
    exec python3 "$ROOT/$HARNESS_DIR/semantic-eval.py" check \
      --corpus "$ROOT/$HARNESS_DIR/corpus.json" \
      --labels "$ROOT/$HARNESS_DIR/labels.json"
    ;;
  unit:grader)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/semantic-eval.test.py"
    ;;
  unit:source-contract)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/source-contract.test.py"
    ;;
  unit:driver-selectors)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/driver-selectors.test.py"
    ;;
  unit:plan-matrix-contract)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/plan-matrix-contract.test.py"
    ;;
  unit:event-binding)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-binding.test.py"
    ;;
  unit:event-approval)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-approval.test.py"
    ;;
  unit:event-authority)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-authority.test.py"
    ;;
  unit:engine-boundary)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/engine-boundary.test.py"
    ;;
  integration:native-session)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-session.test.py"
    ;;
  integration:native-omp)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-omp.test.py"
    ;;
  integration:native-claude)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-claude.test.py"
    ;;
  integration:native-codex)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-codex.test.py"
    ;;
  integration:native-chain)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-chain.test.py"
    ;;
  integration:fake-recordings)
    cd "$ROOT" && python3 "$HARNESS_DIR/fake-recording-omp.test.py" \
      && python3 "$HARNESS_DIR/fake-recording-claude.test.py" \
      && exec python3 "$HARNESS_DIR/fake-recording-codex.test.py"
    ;;
  integration:consumer-gates)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/consumer-gates.test.py"
    ;;
  integration:envelope-consumers)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/envelope-consumers.test.py"
    ;;
  integration:issue37)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/issue37.test.py"
    ;;
  integration:scenario-chains)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/scenario-chains.test.py"
    ;;
  integration:minimal-gate-evidence)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/minimal-gate-evidence.test.py"
    ;;
  integration:integration-materials)
    cd "$ROOT" && bash scripts/test-release-loop-conformance.sh static \
      && python3 "$HARNESS_DIR/semantic-eval.py" check
    exit $?
    ;;
  integration:semantic-evaluation)
    response_root="$ROOT/$HARNESS_DIR/eval-outputs"
    for split in dev holdout; do
      if [ ! -d "$response_root/$split" ]; then
        echo "FAIL: [reproducible-evidence] semantic-evaluation missing eval outputs for $split: $response_root/$split" >&2
        exit 1
      fi
    done
    cd "$ROOT" && python3 "$HARNESS_DIR/semantic-eval.py" grade \
      --responses "$HARNESS_DIR/eval-outputs/dev" --split dev \
      && python3 "$HARNESS_DIR/semantic-eval.py" grade \
        --responses "$HARNESS_DIR/eval-outputs/holdout" --split holdout
    exit $?
    ;;
  unit:custody)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody.test.py"
    ;;
  unit:custody-archive)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody.test.py" ArchiveTests
    ;;
  unit:custody-anchor)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody.test.py" AnchorTests
    ;;
  unit:publisher)
    cd "$ROOT" && exec python3 "$HARNESS_DIR/publisher-hardening.test.py"
    ;;
esac

case "$mode:$transition" in
  matrix:T1)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-material-publish" ]; then
      echo "FAIL: [reproducible-evidence] T1 forced-failure requires --fault before-material-publish" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/source-contract.test.py" --matrix T1 --outcome "$outcome"
    ;;
  matrix:T0)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-owned-directory" ]; then
      echo "FAIL: [reproducible-evidence] T0 forced-failure requires --fault after-owned-directory" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-matrix.test.py" --matrix T0 --outcome "$outcome"
    ;;
  matrix:T2)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-event-reservation" ]; then
      echo "FAIL: [reproducible-evidence] T2 forced-failure requires --fault after-event-reservation" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-matrix.test.py" --matrix T2 --outcome "$outcome"
    ;;
  matrix:T14)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-manifest-binding-replace" ]; then
      echo "FAIL: [reproducible-evidence] T14 forced-failure requires --fault before-manifest-binding-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-matrix.test.py" --matrix T14 --outcome "$outcome"
    ;;
  matrix:T18)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-dispatch-binding-replace" ]; then
      echo "FAIL: [reproducible-evidence] T18 forced-failure requires --fault before-dispatch-binding-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-matrix.test.py" --matrix T18 --outcome "$outcome"
    ;;
  matrix:T5)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-gate-issue" ]; then
      echo "FAIL: [reproducible-evidence] T5 forced-failure requires --fault after-gate-issue" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-approval-matrix.test.py" --matrix T5 --outcome "$outcome"
    ;;
  matrix:T6)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-answer-reservation" ]; then
      echo "FAIL: [reproducible-evidence] T6 forced-failure requires --fault after-answer-reservation" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-approval-matrix.test.py" --matrix T6 --outcome "$outcome"
    ;;
  matrix:T7)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-answer-consumption" ]; then
      echo "FAIL: [reproducible-evidence] T7 forced-failure requires --fault after-answer-consumption" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-approval-matrix.test.py" --matrix T7 --outcome "$outcome"
    ;;
  matrix:T8)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-event-replace" ]; then
      echo "FAIL: [reproducible-evidence] T8 forced-failure requires --fault before-event-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-authority-matrix.test.py" --matrix T8 --outcome "$outcome"
    ;;
  matrix:T15)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-defer-replace" ]; then
      echo "FAIL: [reproducible-evidence] T15 forced-failure requires --fault before-defer-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-authority-matrix.test.py" --matrix T15 --outcome "$outcome"
    ;;
  matrix:T16)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-fixed-replace" ]; then
      echo "FAIL: [reproducible-evidence] T16 forced-failure requires --fault before-fixed-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-authority-matrix.test.py" --matrix T16 --outcome "$outcome"
    ;;
  matrix:T19)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-native-task-submit" ]; then
      echo "FAIL: [reproducible-evidence] T19 forced-failure requires --fault before-native-task-submit" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/native-matrix.test.py" --matrix T19 --outcome "$outcome" --fault "$fault"
    ;;
  matrix:T3)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-scratch-write" ]; then
      echo "FAIL: [reproducible-evidence] T3 forced-failure requires --fault after-scratch-write" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/replay-matrix.test.py" --matrix T3 --outcome "$outcome" --fault "$fault"
    ;;
  matrix:T4)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "publish-after-final" ]; then
      echo "FAIL: [reproducible-evidence] T4 forced-failure requires --fault publish-after-final" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody-matrix.test.py" --matrix T4 --outcome "$outcome"
    ;;
  matrix:T9)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "competing-ref-before-cas" ]; then
      echo "FAIL: [reproducible-evidence] T9 forced-failure requires --fault competing-ref-before-cas" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody-matrix.test.py" --matrix T9 --outcome "$outcome"
    ;;
  matrix:T10)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-bundle-publish" ]; then
      echo "FAIL: [reproducible-evidence] T10 forced-failure requires --fault before-bundle-publish" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody-matrix.test.py" --matrix T10 --outcome "$outcome"
    ;;
  matrix:T11)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-remote-push-before-ack" ]; then
      echo "FAIL: [reproducible-evidence] T11 forced-failure requires --fault after-remote-push-before-ack" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody-matrix.test.py" --matrix T11 --outcome "$outcome"
    ;;
  matrix:T20)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "competing-anchor-before-cas" ]; then
      echo "FAIL: [reproducible-evidence] T20 forced-failure requires --fault competing-anchor-before-cas" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/custody-matrix.test.py" --matrix T20 --outcome "$outcome"
    ;;
  matrix:T17)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "before-gate-replace" ]; then
      echo "FAIL: [reproducible-evidence] T17 forced-failure requires --fault before-gate-replace" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/event-authority-matrix.test.py" --matrix T17 --outcome "$outcome"
    ;;
  matrix:T12)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "restore-mid-member" ]; then
      echo "FAIL: [reproducible-evidence] T12 forced-failure requires --fault restore-mid-member" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/acceptance-matrix.test.py" --matrix T12 --outcome "$outcome"
    ;;
  matrix:T13)
    if [ "$outcome" = "forced-failure" ] && [ "$fault" != "after-frontmatter-before-commit" ]; then
      echo "FAIL: [reproducible-evidence] T13 forced-failure requires --fault after-frontmatter-before-commit" >&2
      exit 2
    fi
    cd "$ROOT" && exec python3 "$HARNESS_DIR/acceptance-matrix.test.py" --matrix T13 --outcome "$outcome"
    ;;
esac

echo "FAIL: [reproducible-evidence] case not implemented: $selector" >&2
exit 1
