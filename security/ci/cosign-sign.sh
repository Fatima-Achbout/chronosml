#!/usr/bin/env bash
# Cosign signing gate (CONTRACT section 9 job 7, ADR-0010, ADR-0013). Run from the repository root:
#   bash infrastructure/ci/run-gate.sh cosign-sign <image@sha256:digest>... [--model <dir>]...
# Inputs:
#   <repo>@sha256:<64 hex>  image reference by digest; tag-only references are rejected (exit 2)
#   --model <dir>           sign <dir>/model.json with sign-blob; writes <dir>/model.json.sig and, in
#                           keyless mode, <dir>/model.json.bundle and <dir>/model.json.pem
# Environment:
#   COSIGN_MODE   keyless (default; GitHub OIDC, needs id-token: write) or key
#   COSIGN_KEY, COSIGN_PASSWORD   key mode only: private key file and its password (from a secret);
#                 the transparency log upload is disabled in key mode (local and test use)
#   PUSH_IMAGE    decides what an empty input means (pull requests push no images):
#                 'false' -> exit 0 with 'NOTHING TO SIGN: no pushed image digests';
#                 'true'  -> exit 1 (images were expected); unset or anything else -> exit 2
#   CHRONOSML_COSIGN_EXTRA_ARGS   TEST ONLY: extra flags for the image commands (not for sign-blob), for example --allow-http-registry
#                 for a local plain-http registry. Never set it in CI.
# Exit codes: 0 everything signed (or nothing to sign with PUSH_IMAGE=false); 1 signing failed or images
#   were expected; 2 the gate cannot run (cosign missing, bad input or configuration): fail closed.
set -euo pipefail

usage() {
  echo "usage: cosign-sign.sh [<repo>@sha256:<digest>]... [--model <dir>]..." >&2
}

images=()
models=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --model)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "BLOCKED: --model needs a directory"
        usage
        exit 2
      fi
      models+=("$2")
      shift 2
      ;;
    -*)
      echo "BLOCKED: unknown option $1"
      usage
      exit 2
      ;;
    *)
      if ! [[ "$1" =~ ^[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]]; then
        echo "BLOCKED: '$1' is not an image reference by digest (<repo>@sha256:<64 hex>); tag-only references are rejected"
        exit 2
      fi
      images+=("$1")
      shift
      ;;
  esac
done

if ! command -v cosign >/dev/null 2>&1; then
  echo "BLOCKED: cosign not installed"
  exit 2
fi

mode="${COSIGN_MODE:-keyless}"
case "$mode" in
  keyless) ;;
  key)
    if [ -z "${COSIGN_KEY:-}" ] || [ ! -f "${COSIGN_KEY}" ]; then
      echo "BLOCKED: COSIGN_MODE=key needs COSIGN_KEY pointing to a private key file"
      exit 2
    fi
    if [ -z "${COSIGN_PASSWORD:-}" ]; then
      echo "BLOCKED: COSIGN_MODE=key needs COSIGN_PASSWORD (from a secret)"
      exit 2
    fi
    ;;
  *)
    echo "BLOCKED: COSIGN_MODE must be keyless or key, got '${mode}'"
    exit 2
    ;;
esac

if [ "${#images[@]}" -eq 0 ] && [ "${#models[@]}" -eq 0 ]; then
  case "${PUSH_IMAGE-__unset__}" in
    false)
      echo "NOTHING TO SIGN: no pushed image digests"
      exit 0
      ;;
    true)
      echo "BLOCKED: PUSH_IMAGE=true but no image digest was given"
      exit 1
      ;;
    *)
      echo "BLOCKED: no input and PUSH_IMAGE is '${PUSH_IMAGE-unset}' (must be explicitly true or false)"
      exit 2
      ;;
  esac
fi

extra=()
if [ -n "${CHRONOSML_COSIGN_EXTRA_ARGS:-}" ]; then
  read -r -a extra <<<"${CHRONOSML_COSIGN_EXTRA_ARGS}"
  echo "warning: CHRONOSML_COSIGN_EXTRA_ARGS is set (${CHRONOSML_COSIGN_EXTRA_ARGS}); it is for tests only"
fi

# Check the model inputs before signing anything.
for dir in ${models[@]+"${models[@]}"}; do
  if [ ! -f "${dir}/model.json" ]; then
    echo "BLOCKED: ${dir}/model.json not found"
    exit 2
  fi
done

failed=0
echo "cosign-sign: mode ${mode}, ${#images[@]} image(s), ${#models[@]} model(s)"

for ref in ${images[@]+"${images[@]}"}; do
  if [ "$mode" = "key" ]; then
    cmd=(cosign sign --key "$COSIGN_KEY" --tlog-upload=false --yes)
  else
    cmd=(cosign sign --yes)
  fi
  if "${cmd[@]}" ${extra[@]+"${extra[@]}"} "$ref"; then
    echo "SIGNED image ${ref}"
  else
    echo "BLOCKED: signing ${ref} failed"
    failed=1
  fi
done

for dir in ${models[@]+"${models[@]}"}; do
  blob="${dir}/model.json"
  sig="${dir}/model.json.sig"
  rm -f "$sig" "${dir}/model.json.bundle" "${dir}/model.json.pem"
  if [ "$mode" = "key" ]; then
    cmd=(cosign sign-blob --key "$COSIGN_KEY" --tlog-upload=false --yes --output-signature "$sig")
    outputs=("$sig")
  else
    cmd=(cosign sign-blob --yes --output-signature "$sig" --output-certificate "${dir}/model.json.pem" --bundle "${dir}/model.json.bundle")
    outputs=("$sig" "${dir}/model.json.pem" "${dir}/model.json.bundle")
  fi
  if "${cmd[@]}" "$blob" >/dev/null; then
    missing=0
    for out in "${outputs[@]}"; do
      if [ ! -s "$out" ]; then
        echo "BLOCKED: ${out} was not written"
        missing=1
      fi
    done
    if [ "$missing" -eq 0 ]; then
      echo "SIGNED model ${blob} -> ${sig}"
    else
      failed=1
    fi
  else
    echo "BLOCKED: signing ${blob} failed"
    failed=1
  fi
done

if [ "$failed" -ne 0 ]; then
  echo "cosign-sign: FAILED"
  exit 1
fi
echo "cosign-sign: all inputs signed"
