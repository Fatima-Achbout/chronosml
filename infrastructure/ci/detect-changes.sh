#!/usr/bin/env bash
# Decide whether the ML gates (cleanlab, modelscan) must run (CONTRACT.md section 9).
# Inputs (environment): EVENT_NAME, BASE_SHA, HEAD_SHA, RETRAINING.
# Output: 'run=true' or 'run=false' appended to $GITHUB_OUTPUT (stdout when unset).
# Rule: run when data/, models/, mlops/, security/cleanlab_check.py, security/cleanlab/,
# security/modelscan/ or security/policy/ changed (git diff --name-only), or when a
# workflow_dispatch has retraining=true. When the diff cannot be computed, run (fail closed).
set -u

emit() {
  echo "run=$1" >> "${GITHUB_OUTPUT:-/dev/stdout}"
  echo "ML gates: run=$1 ($2)"
}

if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then
  if [ "${RETRAINING:-false}" = "true" ]; then
    emit true "retraining input is true"
  else
    emit false "manual run without retraining"
  fi
  exit 0
fi

base="${BASE_SHA:-}"
head="${HEAD_SHA:-HEAD}"
case "$base" in
  "" | 0000000000000000000000000000000000000000)
    emit true "no base commit to compare with"
    exit 0
    ;;
esac

if ! changed="$(git diff --name-only "$base" "$head" 2>/dev/null)"; then
  emit true "git diff failed"
  exit 0
fi

if printf '%s\n' "$changed" | grep -Eq '^(data|models|mlops)/|^security/(cleanlab_check\.py$|cleanlab/|modelscan/|policy/)'; then
  emit true "data/, models/, mlops/ or the ML gate files (security/cleanlab*, modelscan, policy) changed"
else
  emit false "no change in data/, models/, mlops/ or the ML gate files"
fi
