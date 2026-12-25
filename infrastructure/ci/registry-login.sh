#!/usr/bin/env bash
# Logs in to a container registry, with retries when the registry does not answer.
# Usage: registry-login.sh <registry>
# Environment: REGISTRY_USER and REGISTRY_TOKEN. The token goes through standard input, never through
# the command line.
set -euo pipefail

registry="${1:-}"
if [ -z "$registry" ] || [ -z "${REGISTRY_USER:-}" ] || [ -z "${REGISTRY_TOKEN:-}" ]; then
  echo "usage: REGISTRY_USER=<user> REGISTRY_TOKEN=<token> registry-login.sh <registry>" >&2
  exit 64
fi

if [ "${2:-}" = "--once" ]; then
  printf '%s' "$REGISTRY_TOKEN" | docker login "$registry" --username "$REGISTRY_USER" --password-stdin
  exit
fi
exec bash "$(dirname "$0")/retry.sh" bash "$0" "$registry" --once
