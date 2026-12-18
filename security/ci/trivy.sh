#!/usr/bin/env bash
# Trivy CI gate (CONTRACT section 9 job 4, ADR-0013). Run from the repository root, normally:
#   bash infrastructure/ci/run-gate.sh trivy <image-ref>
# Usage:
#   trivy.sh <image-ref>          scan a container image (as called by the ci.yml trivy job)
#   trivy.sh --fs <dir>           scan a directory: vulnerabilities (dependency files) and secrets
#   trivy.sh --input <image.tar>  scan an image archive (docker save / OCI archive)
# Blocking: CRITICAL/HIGH vulnerabilities that have a fixed version; any secret in --fs mode.
# Policy files: security/trivy/trivy.yaml and security/trivy/.trivyignore (validated first).
# Reports: reports/trivy/trivy.json (gating scan), trivy.txt (table of the same scan) and
# trivy-full.txt (informational: all severities, unfixed included, never affects the exit code).
# Exit codes: trivy's own (0 pass, 1 blocked); 1 also for an invalid or expired .trivyignore entry;
#   2 when the gate cannot run (no argument, no trivy, missing input, no report): fail closed.
# Environment: TRIVY_* variables are honoured by trivy (TRIVY_CACHE_DIR, TRIVY_SKIP_DB_UPDATE, ...).
set -euo pipefail

config="security/trivy/trivy.yaml"
ignorefile="security/trivy/.trivyignore"
report_dir="reports/trivy"
json="${report_dir}/trivy.json"
table="${report_dir}/trivy.txt"
full="${report_dir}/trivy-full.txt"

usage() {
  echo "usage: trivy.sh <image-ref> | --fs <dir> | --input <image.tar>" >&2
}

if [ "$#" -eq 0 ]; then
  echo "BLOCKED: no scan target given"
  usage
  exit 2
fi

mode="image"
case "$1" in
  --fs) mode="fs" ;;
  --input) mode="input" ;;
  -*)
    echo "BLOCKED: unknown option $1"
    usage
    exit 2
    ;;
esac
if [ "$mode" = "image" ]; then
  target="$1"
  expected=1
else
  target="${2:-}"
  expected=2
fi
if [ "$#" -ne "$expected" ] || [ -z "$target" ]; then
  echo "BLOCKED: expected exactly one scan target for mode ${mode}"
  usage
  exit 2
fi

if ! command -v trivy >/dev/null 2>&1; then
  echo "BLOCKED: trivy not installed"
  exit 2
fi

for required in "$config" "$ignorefile"; do
  if [ ! -f "$required" ]; then
    echo "BLOCKED: required file ${required} not found (run from the repository root)"
    exit 2
  fi
done
if [ "$mode" = "fs" ] && [ ! -d "$target" ]; then
  echo "BLOCKED: directory ${target} not found"
  exit 2
fi
if [ "$mode" = "input" ] && [ ! -f "$target" ]; then
  echo "BLOCKED: image archive ${target} not found"
  exit 2
fi

# Validate .trivyignore: every entry needs, on the line directly above it, the comment
# '# owner=<name> justification=<text> expires=YYYY-MM-DD' with an expiry date not in the past.
validate_ignorefile() {
  local file="$1" today prev="" raw line n=0 problems=0 entries=0 owner justification expires
  local meta='^#[[:space:]]*owner=([^[:space:]]+)[[:space:]]+justification=(.+)[[:space:]]+expires=([0-9]{4}-[0-9]{2}-[0-9]{2})$'
  local date_ok='^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
  local id_ok='^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$'
  today="$(date -u +%Y-%m-%d)"
  while IFS= read -r raw || [ -n "$raw" ]; do
    n=$((n + 1))
    line="${raw%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    if [ -z "$line" ]; then
      prev=""
      continue
    fi
    if [ "${line:0:1}" = "#" ]; then
      prev="$line"
      continue
    fi
    entries=$((entries + 1))
    if ! [[ "$line" =~ $id_ok ]]; then
      echo "BLOCKED: ${file} line ${n}: '${line}' is not a single vulnerability or rule id"
      problems=$((problems + 1))
      prev=""
      continue
    fi
    if ! [[ "$prev" =~ $meta ]]; then
      echo "BLOCKED: ${file} line ${n}: entry ${line} is not preceded by '# owner=<name> justification=<text> expires=YYYY-MM-DD'"
      problems=$((problems + 1))
      prev=""
      continue
    fi
    owner="${BASH_REMATCH[1]}"
    justification="${BASH_REMATCH[2]}"
    expires="${BASH_REMATCH[3]}"
    if ! [[ "$justification" =~ [^[:space:]] ]]; then
      echo "BLOCKED: ${file} line ${n}: entry ${line} has an empty justification (owner ${owner})"
      problems=$((problems + 1))
    elif ! [[ "$expires" =~ $date_ok ]]; then
      echo "BLOCKED: ${file} line ${n}: entry ${line} has an invalid expiry date ${expires}"
      problems=$((problems + 1))
    elif [[ "$expires" < "$today" ]]; then
      echo "BLOCKED: ${file} line ${n}: exception for ${line} expired on ${expires} (owner ${owner}); renew it with a new justification or remove it"
      problems=$((problems + 1))
    fi
    prev=""
  done <"$file"
  if [ "$problems" -ne 0 ]; then
    echo "trivy gate: ${problems} invalid or expired exception entr(ies) in ${file}"
    return 1
  fi
  echo "trivy gate: ${file} valid (${entries} exception entries, checked on ${today})"
}

if ! validate_ignorefile "$ignorefile"; then
  exit 1
fi

mkdir -p "$report_dir"
rm -f "$json" "$table" "$full"

args=(--config "$config" --ignorefile "$ignorefile")
case "$mode" in
  fs)
    scan=(fs)
    suffix=("$target")
    ;;
  input)
    scan=(image --scanners vuln --input "$target")
    suffix=()
    ;;
  *)
    scan=(image --scanners vuln)
    suffix=("$target")
    ;;
esac

echo "trivy gate: ${mode} scan of ${target} (CRITICAL/HIGH with a fix block; config ${config})"
status=0
trivy "${scan[@]}" "${args[@]}" --format json --output "$json" ${suffix[@]+"${suffix[@]}"} || status=$?

# A fatal error (for example a failed vulnerability DB download) also exits 1 but writes no report.
if [ ! -s "$json" ]; then
  echo "BLOCKED: trivy did not produce a report (exit ${status}); a failed database download also ends here"
  exit 2
fi

if trivy convert --format table --output "$table" "$json"; then
  cat "$table"
else
  echo "warning: could not render the table report from ${json}"
fi

# Informational report: every severity, unfixed findings included. Never changes the exit code.
full_scanners=()
if [ "$mode" = "fs" ]; then
  full_scanners=(--scanners vuln)
fi
if trivy "${scan[@]}" ${full_scanners[@]+"${full_scanners[@]}"} --severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL --ignore-unfixed=false \
  --exit-code 0 --format table --output "$full" ${suffix[@]+"${suffix[@]}"} >/dev/null 2>&1; then
  echo "trivy gate: informational report (MEDIUM/LOW and unfixed included): ${full}"
else
  echo "warning: informational report ${full} could not be written"
fi

echo "trivy gate: trivy exit code ${status} (reports in ${report_dir}/)"
exit "$status"
