#!/usr/bin/env bash
# Runs a command again when it fails, with a growing delay, for CI steps that depend on the network.
# Usage: retry.sh <command> [args...]
# Environment:
#   RETRY_ATTEMPTS   total number of attempts (default 5)
#   RETRY_DELAY      seconds before the second attempt, doubled after each failure (default 5)
# The exit code is that of the last attempt: a lasting failure still fails the job (fail closed).
# The command must be safe to repeat and must not read standard input.
# Never use it for tests or for a scan gate: a finding is a result, not a network error.
set -u

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "usage: retry.sh <command> [args...]" >&2
  exit 64
fi

attempts="${RETRY_ATTEMPTS:-5}"
delay="${RETRY_DELAY:-5}"
if ! [[ "$attempts" =~ ^[1-9][0-9]?$ && "$delay" =~ ^(0|[1-9][0-9]{0,2})$ ]]; then
  echo "retry.sh: RETRY_ATTEMPTS must be 1 to 99 and RETRY_DELAY 0 to 999" >&2
  exit 64
fi

attempt=1
while true; do
  status=0
  "$@" || status=$?
  if [ "$status" -eq 0 ]; then
    exit 0
  fi
  if [ "$attempt" -ge "$attempts" ]; then
    echo "::error::'$1' failed ${attempts} time(s), last exit code ${status}" >&2
    exit "$status"
  fi
  echo "::warning::'$1' failed with exit code ${status} (attempt ${attempt} of ${attempts}); next attempt in ${delay} s" >&2
  sleep "$delay"
  delay=$((delay * 2))
  attempt=$((attempt + 1))
done
