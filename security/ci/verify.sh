#!/usr/bin/env bash
# Cosign verification gate (CONTRACT section 9 job 8, ADR-0010, ADR-0013). Run from the repository root:
#   bash infrastructure/ci/run-gate.sh verify <image@sha256:digest>... [--model <dir>]...
# Inputs are the same as cosign-sign.sh: image references by digest (tag-only references are rejected,
# exit 2) and --model <dir> (verifies <dir>/model.json against <dir>/model.json.sig, and in keyless mode
# <dir>/model.json.bundle).
# Environment:
#   COSIGN_MODE   keyless (default) or key
#   keyless: verification pins --certificate-oidc-issuer https://token.actions.githubusercontent.com and
#     --certificate-identity-regexp ${CHRONOSML_SIGNER_IDENTITY_REGEXP}. Default: the workflow
#     .github/workflows/ci.yml of this repository on refs/heads/main (the repository URL keeps the ADR-0008
#     placeholder CHANGE_ME_OWNER until the owner is known).
#   key: COSIGN_PUBLIC_KEY, a public key file; the transparency log is not consulted.
#   PUSH_IMAGE    empty input: 'false' -> exit 0 with 'NOTHING TO VERIFY'; 'true' -> exit 1; otherwise exit 2
#   CHRONOSML_COSIGN_EXTRA_ARGS   TEST ONLY: extra flags for the image commands (not for verify-blob), for example --allow-http-registry
# Exit codes: 0 every input verified (or nothing to verify with PUSH_IMAGE=false); 1 a signature is missing
#   or invalid; 2 the gate cannot run (cosign missing, bad input or configuration): fail closed.
set -euo pipefail

issuer="https://token.actions.githubusercontent.com"
default_identity='^https://github\.com/CHANGE_ME_OWNER/chronosml/\.github/workflows/ci\.yml@refs/heads/main$'
identity="${CHRONOSML_SIGNER_IDENTITY_REGEXP:-$default_identity}"

usage() {
  echo "usage: verify.sh [<repo>@sha256:<digest>]... [--model <dir>]..." >&2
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
    if [ -z "${COSIGN_PUBLIC_KEY:-}" ] || [ ! -f "${COSIGN_PUBLIC_KEY}" ]; then
      echo "BLOCKED: COSIGN_MODE=key needs COSIGN_PUBLIC_KEY pointing to a public key file"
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
      echo "NOTHING TO VERIFY: no pushed image digests"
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

for dir in ${models[@]+"${models[@]}"}; do
  if [ ! -f "${dir}/model.json" ]; then
    echo "BLOCKED: ${dir}/model.json not found"
    exit 2
  fi
done

failed=0
echo "verify: mode ${mode}, ${#images[@]} image(s), ${#models[@]} model(s)"
if [ "$mode" = "keyless" ]; then
  echo "verify: pinned issuer ${issuer}"
  echo "verify: pinned identity regexp ${identity}"
fi

for ref in ${images[@]+"${images[@]}"}; do
  if [ "$mode" = "key" ]; then
    cmd=(cosign verify --key "$COSIGN_PUBLIC_KEY" --insecure-ignore-tlog=true)
  else
    cmd=(cosign verify --certificate-oidc-issuer "$issuer" --certificate-identity-regexp "$identity")
  fi
  if "${cmd[@]}" ${extra[@]+"${extra[@]}"} "$ref" >/dev/null; then
    echo "VERIFIED image ${ref}"
  else
    echo "BLOCKED: no valid signature for image ${ref}"
    failed=1
  fi
done

for dir in ${models[@]+"${models[@]}"}; do
  blob="${dir}/model.json"
  sig="${dir}/model.json.sig"
  bundle="${dir}/model.json.bundle"
  if [ "$mode" = "key" ]; then
    if [ ! -s "$sig" ]; then
      echo "BLOCKED: ${sig} not found; the model is not signed"
      failed=1
      continue
    fi
    cmd=(cosign verify-blob --key "$COSIGN_PUBLIC_KEY" --signature "$sig" --insecure-ignore-tlog=true)
  else
    if [ ! -s "$bundle" ]; then
      echo "BLOCKED: ${bundle} not found; the model is not signed"
      failed=1
      continue
    fi
    cmd=(cosign verify-blob --bundle "$bundle" --certificate-oidc-issuer "$issuer" --certificate-identity-regexp "$identity")
  fi
  if "${cmd[@]}" "$blob"; then
    echo "VERIFIED model ${blob}"
  else
    echo "BLOCKED: signature of ${blob} is invalid"
    failed=1
  fi
done

if [ "$failed" -ne 0 ]; then
  echo "verify: FAILED"
  exit 1
fi
echo "verify: all inputs verified"
