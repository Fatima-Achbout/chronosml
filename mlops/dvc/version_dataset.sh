#!/usr/bin/env bash
# Generate the default SYNTHETIC dataset, version it with DVC and push it to MinIO.
#
# Run from the root of the git repository (inside the mlops/dvc image: /repo):
#   docker run --rm --entrypoint bash -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
#     -v "$PWD:/repo" chronosml-dvc:local /app/version_dataset.sh
#
# Environment:
#   AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY  required (never stored in .dvc/config)
#   DVC_REMOTE                                remote name (default: minio)
#   DVC_DATASET                               dataset path (default: data/creditcard.csv)
# Fails closed: any missing input or failing step gives a non-zero exit and a readable reason.
set -euo pipefail

remote="${DVC_REMOTE:-minio}"
dataset="${DVC_DATASET:-data/creditcard.csv}"

fail() {
  echo "version_dataset.sh: $*" >&2
  exit 1
}

[ -n "${AWS_ACCESS_KEY_ID:-}" ] || fail "AWS_ACCESS_KEY_ID is not set (MinIO access key, see .env.example)"
[ -n "${AWS_SECRET_ACCESS_KEY:-}" ] || fail "AWS_SECRET_ACCESS_KEY is not set (MinIO secret key, see .env.example)"
command -v dvc >/dev/null 2>&1 || fail "dvc is not installed (use the mlops/dvc image)"
[ -f .dvc/config ] || fail ".dvc/config not found: run from the repository root"
[ -f data/generate_dataset.py ] || fail "data/generate_dataset.py not found: run from the repository root"

echo "== generate (synthetic data) =="
python data/generate_dataset.py --out "$dataset"

echo "== dvc add =="
dvc add "$dataset"

echo "== dvc push -r $remote =="
dvc push -r "$remote"

md5="$(sed -n 's/^[[:space:]-]*md5: *//p' "$dataset.dvc" | head -n 1)"
[ -n "$md5" ] || fail "no md5 found in $dataset.dvc"
echo "data_version (DVC md5): $md5"
