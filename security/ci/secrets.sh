#!/usr/bin/env bash
# Secret scanning CI gate 'secrets' (NF-03, CONTRACT section 9, ADR-0013). Run from the repository root:
#   bash infrastructure/ci/run-gate.sh secrets [--image <ref>]
# Usage:
#   secrets.sh                 scan the git-tracked files of the current directory
#   secrets.sh --image <ref>   inspect a local Docker image (Config.Env and docker history)
#   secrets.sh --root <dir>    scan another directory
# Scanner: security/secrets/check_secrets.py (standard library only), see security/SECRETS.md.
# Exit codes: 0 clean, 1 finding, 2 the gate cannot run (no python, no scanner): fail closed.
# CI wiring (a job that calls run-gate.sh) is added in T-069.
set -euo pipefail

scanner="security/secrets/check_secrets.py"

if [ ! -f "$scanner" ]; then
  echo "BLOCKED: ${scanner} not found (run from the repository root)"
  exit 2
fi

if command -v python3 >/dev/null 2>&1; then
  py=python3
elif command -v python >/dev/null 2>&1; then
  py=python
else
  echo "BLOCKED: python not installed"
  exit 2
fi

status=0
"$py" "$scanner" "$@" || status=$?
if [ "$status" -ne 0 ] && [ "$status" -ne 1 ]; then
  echo "BLOCKED: secrets scanner could not complete (exit ${status})"
  exit 2
fi
exit "$status"
