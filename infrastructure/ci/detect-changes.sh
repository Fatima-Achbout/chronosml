#!/usr/bin/env bash
# Decide whether the ML gates (cleanlab, modelscan) must run (CONTRACT.md section 9).
# Inputs (environment): EVENT_NAME, BASE_SHA, HEAD_SHA, RETRAINING.
# Output: 'run=true' or 'run=false' appended to $GITHUB_OUTPUT (stdout when unset).
# Base of a push: the commit of the last release, read from the newest 'deploy: <sha> [skip ci]' commit
# that the deploy job wrote. A push whose pipeline failed was never released, so its data or model
# change is still in the diff of the next push and the gates run again. Without such a commit the base is BASE_SHA.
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

if [ "${EVENT_NAME:-}" = "push" ]; then
  released="$(git log -1 --extended-regexp --grep='^deploy: [0-9a-f]{7,40} \[skip ci\]$' --format=%s "$head" 2>/dev/null \
    | sed -nE 's/^deploy: ([0-9a-f]{7,40}) \[skip ci\]$/\1/p')"
  if [ -n "$released" ] && git merge-base --is-ancestor "$released" "$head" 2>/dev/null; then
    base="$released"
    echo "ML gates: comparing with the last released commit ${released}"
  fi
fi

if ! changed="$(git diff --name-only "$base" "$head" 2>/dev/null)"; then
  emit true "git diff failed"
  exit 0
fi

if printf '%s\n' "$changed" | grep -Eq '^(data|models|mlops)/|^security/(cleanlab_check\.py$|cleanlab/|modelscan/|policy/)'; then
  emit true "data/, models/, mlops/ or the ML gate files (security/cleanlab*, modelscan, policy) changed"
else
  emit false "no change in data/, models/, mlops/ or the ML gate files"
fi
