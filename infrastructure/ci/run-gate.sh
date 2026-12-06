#!/usr/bin/env bash
# CI security gate runner (CONTRACT.md section 9, ADR-0013).
# Usage: run-gate.sh <gate> [args...]
#   Resolves the entrypoint ${SECURITY_DIR:-security/ci}/<gate>.sh
#   (gate 'cleanlab' maps to security/cleanlab_check.py, run with python).
#   A missing or non-executable entrypoint is a blocking failure (exit 2).
#   Output is teed to reports/<gate>/report.txt; the exit code is the gate's.
set -u -o pipefail

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "usage: run-gate.sh <gate> [args...]" >&2
  exit 64
fi

gate="$1"
shift

case "$gate" in
  *[!a-z0-9_-]*)
    echo "invalid gate name: $gate (allowed: a-z 0-9 _ -)" >&2
    exit 64
    ;;
esac

security_dir="${SECURITY_DIR:-security/ci}"

if [ "$gate" = "cleanlab" ]; then
  entry="security/cleanlab_check.py"
  if [ -f "$entry" ] && [ -r "$entry" ]; then
    runner=(python "$entry")
  else
    runner=()
  fi
else
  entry="${security_dir}/${gate}.sh"
  if [ -f "$entry" ] && [ -x "$entry" ]; then
    runner=("$entry")
  else
    runner=()
  fi
fi

if [ "${#runner[@]}" -eq 0 ]; then
  echo "BLOCKED: gate ${gate} not delivered (CONTRACT section 9)"
  exit 2
fi

report_dir="reports/${gate}"
mkdir -p "$report_dir"
"${runner[@]}" "$@" 2>&1 | tee "${report_dir}/report.txt"
exit "${PIPESTATUS[0]}"
