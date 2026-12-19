#!/usr/bin/env bash
# Configuration scan gate (project.txt section 17 Sprint 5 task 1, CONTRACT section 9, ADR-0013).
# Run from the repository root, normally:
#   bash infrastructure/ci/run-gate.sh config-scan
# What it does:
#   1. renders every chart of infrastructure/helm with every gitops/envs/*/values-*.yaml into a temporary
#      directory (helm template; no helm binary gives exit 2),
#   2. runs 'trivy config' (HIGH and CRITICAL) on the rendered manifests, docker-compose.yml, the Compose
#      stub override and every Dockerfile,
#   3. runs security/config/check_config.py (ChronosML rules for pods, Compose, k6 scripts and Chaos Mesh
#      manifests, exceptions from security/exceptions.json) and prints its report.
# Reports: reports/config-scan/result.txt (readable), findings.json, trivy-config.json.
# Exit codes: 0 pass, 1 blocked (a finding or an invalid or expired exception), 2 the gate cannot run or
#   decide (missing tool or input, helm or trivy failure, no report): fail closed.
# Environment: TRIVY_* variables are honoured by trivy (for example TRIVY_SKIP_CHECK_UPDATE=true offline).
set -euo pipefail

report_dir="reports/config-scan"
chart_root="infrastructure/helm"
policy="security/config/check_config.py"
compose_files=(docker-compose.yml infrastructure/stubs/compose.stubs.yml)
k6_dir="tests/load/k6"
chaos_dir="infrastructure/chaos"
secrets_file="security/SECRETS.md"
exceptions_file="security/exceptions.json"

if [ "$#" -ne 0 ]; then
  echo "BLOCKED: config-scan.sh takes no argument (got: $*)"
  exit 2
fi

for tool in helm trivy; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "BLOCKED: ${tool} not installed"
    exit 2
  fi
done

python_bin=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    python_bin="$candidate"
    break
  fi
done
if [ -z "$python_bin" ]; then
  echo "BLOCKED: python not installed"
  exit 2
fi
if ! "$python_bin" -c 'import yaml' >/dev/null 2>&1; then
  echo "BLOCKED: PyYAML is not available for ${python_bin}"
  exit 2
fi

for required in "$policy" "$secrets_file" "$exceptions_file" "${compose_files[@]}"; do
  if [ ! -f "$required" ]; then
    echo "BLOCKED: required file ${required} not found (run from the repository root)"
    exit 2
  fi
done
for required in "$chart_root" "$k6_dir" "$chaos_dir" gitops/envs; do
  if [ ! -d "$required" ]; then
    echo "BLOCKED: required directory ${required} not found (run from the repository root)"
    exit 2
  fi
done

init_sql=""
for candidate in application/db/init.sql tests/fixtures/db/init.sql; do
  if [ -f "$candidate" ]; then
    init_sql="$candidate"
    break
  fi
done
if [ -z "$init_sql" ]; then
  echo "BLOCKED: no DDL file (application/db/init.sql) for the chronosml-data chart (postgres.initSql)"
  exit 2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
stage="${work}/stage"
mkdir -p "$stage"
# helm writes its caches under HOME by default; keep them in the temporary directory.
export HELM_CACHE_HOME="${work}/helm/cache" HELM_CONFIG_HOME="${work}/helm/config" HELM_DATA_HOME="${work}/helm/data"

mkdir -p "$report_dir"
rm -f "${report_dir}/result.txt" "${report_dir}/findings.json" "${report_dir}/trivy-config.json"

# 1. Render every chart with every values file.
mapfile -t values_files < <(find gitops/envs -type f -name 'values-*.yaml' | LC_ALL=C sort)
if [ "${#values_files[@]}" -eq 0 ]; then
  echo "BLOCKED: no gitops/envs/*/values-*.yaml file to render"
  exit 2
fi
for values in "${values_files[@]}"; do
  base="$(basename "$values" .yaml)"
  release="${base#values-}"
  case "$base" in
    values-data) chart="chronosml-data" ;;
    values-obs) chart="chronosml-obs" ;;
    values-mlops) chart="chronosml-mlops" ;;
    *) chart="chronosml-service" ;;
  esac
  namespace="$(sed -n 's/^namespace:[[:space:]]*\([A-Za-z0-9._-][A-Za-z0-9._-]*\).*$/\1/p' "$values" | head -n 1)"
  if [ -z "$namespace" ]; then
    echo "BLOCKED: ${values} has no 'namespace:' key"
    exit 2
  fi
  extra=()
  if [ "$chart" = "chronosml-data" ]; then
    extra=(--set-file "postgres.initSql=${init_sql}")
  fi
  out="${stage}/${values%.yaml}.rendered.yaml"
  mkdir -p "$(dirname "$out")"
  if ! helm template "$release" "${chart_root}/${chart}" --namespace "$namespace" --values "$values" \
    ${extra[@]+"${extra[@]}"} >"$out" 2>"${work}/helm.err"; then
    echo "BLOCKED: helm template failed for ${values} with chart ${chart}:"
    sed 's/^/  /' "${work}/helm.err"
    exit 2
  fi
  echo "config-scan gate: rendered ${chart} with ${values}"
done

# 2. Stage the Compose files and Dockerfiles next to the rendered manifests and run trivy config.
mapfile -t dockerfiles < <(find application infrastructure models mlops security -type f \
  \( -name Dockerfile -o -name 'Dockerfile.*' \) ! -name '*.dockerignore' 2>/dev/null | LC_ALL=C sort)
for file in "${compose_files[@]}" ${dockerfiles[@]+"${dockerfiles[@]}"}; do
  mkdir -p "${stage}/$(dirname "$file")"
  cp "$file" "${stage}/${file}"
done

echo "config-scan gate: trivy config (HIGH/CRITICAL) on ${#values_files[@]} rendered releases, ${#compose_files[@]} Compose files and ${#dockerfiles[@]} Dockerfiles"
trivy_json="${report_dir}/trivy-config.json"
trivy_status=0
trivy config --severity HIGH,CRITICAL --exit-code 0 --format json --output "$trivy_json" "$stage" || trivy_status=$?
if [ "$trivy_status" -ne 0 ] || [ ! -s "$trivy_json" ]; then
  echo "BLOCKED: trivy config did not produce a report (exit ${trivy_status})"
  exit 2
fi

# 3. ChronosML rules and exceptions.
status=0
"$python_bin" "$policy" --rendered "$stage" --compose "${compose_files[@]}" --k6 "$k6_dir" --chaos "$chaos_dir" \
  --secrets "$secrets_file" --exceptions "$exceptions_file" --trivy-report "$trivy_json" --trivy-root "$stage" \
  --report-dir "$report_dir" || status=$?
exit "$status"
