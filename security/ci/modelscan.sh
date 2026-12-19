#!/usr/bin/env bash
# ModelScan gate (CONTRACT section 7 and section 9 job 6, VP-4, ADR-0013). Run from the repository root:
#   bash infrastructure/ci/run-gate.sh modelscan [--model] [<model_dir> ...]
# Model directories: the arguments (with or without the --model flag used by mlops/pipeline), else the
# environment variable MODEL_DIR, else tests/fixtures/model (the committed fixture, used when CI has no
# candidate model: the gate then checks the fixture and says so).
# Per directory: (1) format allow-list and sha256/metadata verification with the vendored copy of
# models/artifact/chronosml_artifact.py (security/modelscan/chronosml_artifact.py); (2)
# 'modelscan -p <dir> -r json'. Policy and exit-code mapping: security/modelscan/README.md.
# Reports under reports/modelscan/: result.txt (ends with 'RESULT: PASSED' or 'RESULT: BLOCKED (<reason>)'),
# summary.json (result and model_sha256), modelscan-<n>.json and modelscan-<n>.log (raw modelscan output).
# Exit codes: 0 pass; 1 blocked (format violation, tampered sha256, issue, modelscan error);
#   2 the gate cannot run or decide (no modelscan, no python, missing directory or report): fail closed.
set -euo pipefail

report_dir="reports/modelscan"
default_dir="tests/fixtures/model"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
policy="${here}/../modelscan/modelscan_policy.py"

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '%s' "$s"
}

# Print a blocking reason, leave a minimal report behind and stop.
early_block() {
  local code="$1" reason="$2"
  echo "BLOCKED: ${reason}"
  echo "RESULT: BLOCKED (${reason})"
  if [ -d "$report_dir" ]; then
    {
      echo "BLOCKED: ${reason}"
      echo "RESULT: BLOCKED (${reason})"
    } >"${report_dir}/result.txt" 2>/dev/null || true
    printf '{"exit_code": %s, "gate": "modelscan", "model_sha256": null, "models": [], "reason": "%s", "result": "BLOCKED"}\n' \
      "$code" "$(json_escape "$reason")" >"${report_dir}/summary.json" 2>/dev/null || true
  fi
  exit "$code"
}

if ! mkdir -p "$report_dir" 2>/dev/null; then
  early_block 2 "cannot create ${report_dir} (run from a writable repository root)"
fi
# Never leave the outputs of an earlier run behind: a stale summary.json must not be trusted.
rm -f "${report_dir}"/result.txt "${report_dir}"/summary.json "${report_dir}"/modelscan-*.json "${report_dir}"/modelscan-*.log

dirs=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --model)
      if [ "$#" -lt 2 ]; then
        early_block 2 "option --model needs a directory"
      fi
      dirs+=("$2")
      shift 2
      ;;
    --model=*)
      dirs+=("${1#--model=}")
      shift
      ;;
    -*)
      early_block 2 "unknown option $1 (usage: modelscan.sh [--model] [<model_dir> ...])"
      ;;
    *)
      dirs+=("$1")
      shift
      ;;
  esac
done

if [ "${#dirs[@]}" -eq 0 ]; then
  if [ -n "${MODEL_DIR:-}" ]; then
    dirs=("$MODEL_DIR")
  else
    dirs=("$default_dir")
    echo "modelscan gate: no model directory given and MODEL_DIR is unset; checking the committed fixture ${default_dir}"
  fi
fi

if ! command -v modelscan >/dev/null 2>&1; then
  early_block 2 "modelscan not installed"
fi
py=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    py="$candidate"
    break
  fi
done
if [ -z "$py" ]; then
  early_block 2 "python not installed"
fi
if [ ! -f "$policy" ]; then
  early_block 2 "policy helper security/modelscan/modelscan_policy.py not found"
fi
for d in "${dirs[@]}"; do
  if [ -z "$d" ]; then
    early_block 2 "empty model directory argument"
  fi
  if [ ! -d "$d" ]; then
    early_block 2 "model directory not found: ${d}"
  fi
done

echo "modelscan gate: $(modelscan --version 2>&1 | tail -n 1); directories: ${dirs[*]}"
entries=()
i=0
for d in "${dirs[@]}"; do
  i=$((i + 1))
  json="${report_dir}/modelscan-${i}.json"
  log="${report_dir}/modelscan-${i}.log"
  rc=0
  # Always scan, even when the format check will block: the report must name an unsafe global.
  modelscan -p "$d" -r json -o "$json" >"$log" 2>&1 || rc=$?
  entries+=(--entry "$d" "$rc" "$json")
done

status=0
"$py" "$policy" --report-dir "$report_dir" "${entries[@]}" || status=$?
exit "$status"
