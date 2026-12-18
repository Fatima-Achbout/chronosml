#!/usr/bin/env bash
# Semgrep CI gate (CONTRACT section 9 job 2, ADR-0013). Run from the repository root,
# normally through: bash infrastructure/ci/run-gate.sh semgrep
#
# Scans the repository with the ChronosML rules only (no registry pack, metrics off),
# honouring the repository-root .semgrepignore (this script never overrides it), then
# hands the JSON to security/ci/semgrep_policy.py, which decides the exit code:
#   0  no blocking finding
#   1  blocking finding, or an invalid / expired exception entry
#   2  gate could not run (semgrep or an input is missing): fail closed
# Optional: SEMGREP_EXTRA_CONFIG adds one more rule file or directory (not a registry pack).
# Results are suppressed only through security/exceptions.json (see security/semgrep/TRIAGE.md):
# --disable-nosem makes '# nosemgrep' comments without an exception entry visible to the policy.
set -euo pipefail

if ! command -v semgrep >/dev/null 2>&1; then
  echo "BLOCKED: semgrep not installed"
  exit 2
fi

python_bin=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    python_bin="$candidate"
    break
  fi
done
if [ -z "$python_bin" ]; then
  echo "BLOCKED: python not installed (needed by security/ci/semgrep_policy.py)"
  exit 2
fi

rules="security/semgrep/chronosml.yml"
policy="security/ci/semgrep_policy.py"
exceptions="security/exceptions.json"
for required in "$rules" "$policy" "$exceptions" ".semgrepignore"; do
  if [ ! -f "$required" ]; then
    echo "BLOCKED: required file ${required} not found (run from the repository root)"
    exit 2
  fi
done

report_dir="reports/semgrep"
report="${report_dir}/semgrep.json"
mkdir -p "$report_dir"
rm -f "$report"

extra=()
if [ -n "${SEMGREP_EXTRA_CONFIG:-}" ]; then
  extra=(--config "$SEMGREP_EXTRA_CONFIG")
fi

echo "semgrep gate: scanning the repository with ${rules} (metrics off, .semgrepignore honoured)"
status=0
semgrep scan --config security/semgrep/chronosml.yml --metrics=off --json \
  ${extra[@]+"${extra[@]}"} --disable-version-check --disable-nosem --output "$report" . || status=$?

# Exit 0 = scan finished; 1 is only used with --error, which is not passed. Anything else is a failure.
if [ "$status" -ne 0 ] || [ ! -s "$report" ]; then
  echo "BLOCKED: semgrep did not complete (exit ${status}, report ${report} missing or empty)"
  exit 2
fi

exec "$python_bin" "$policy" --report "$report" --exceptions "$exceptions"
