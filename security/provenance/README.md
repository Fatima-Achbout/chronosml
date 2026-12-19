# Provenance of model artifacts and deployments (T-092)

Owner: Engineer 3. Implements project.txt section 17 Sprint 6 task 3 (verify model artifact and deployment provenance evidence), NF-04 (integrity) and NF-05 (traceability). All data is SYNTHETIC. Nothing in this folder records a real run: a provenance record is produced by running the scripts on the output of a pipeline run.

## Files

| File | Role |
|---|---|
| `collect.py` | Builds `provenance.json` for one model version and signs it (`provenance.json.sig`) through `security/ci/cosign-sign.sh`. |
| `verify.py` | Recomputes every hash, verifies `model.json.sig` and `provenance.json.sig` through `security/ci/verify.sh` and checks the chain. |
| `provchain.py` | Shared helpers (hashing, gate status rules, signing and verification wrappers). Standard library only. |
| `Dockerfile` | Test image: `python:3.12-slim-bookworm`, bash and the pinned cosign binary, `USER 10001`. The scripts are mounted, not copied. |

## Usage

Run from the repository root. `<run>` is a run directory that holds every input (the files are recorded relative to it, so the directory can be moved):

```
<run>/model/model.json, metadata.json, model.json.sha256, model.json.sig
<run>/lineage.json                     pipeline lineage (MLflow version, alias history, git sha, data_version)
<run>/approval.json                    output of security/policy/approve.py
<run>/reports/<gate>/report.txt        cleanlab, modelscan, cosign-sign, verify (+ summary.json for cleanlab, modelscan)
<run>/digests/*.txt                    optional, "<image> <digest>" lines from the CI build job
```

```bash
# key mode (local, tests); keyless needs GitHub OIDC (see security/cosign/SIGNING.md)
COSIGN_MODE=key COSIGN_KEY=cosign.key COSIGN_PASSWORD=<from a secret> \
  python security/provenance/collect.py --root <run> --dataset <run>/data/dataset.csv \
  [--image training=<repo>@sha256:<digest>] [--image runner=<repo>@sha256:<digest>]

COSIGN_MODE=key COSIGN_PUBLIC_KEY=cosign.pub python security/provenance/verify.py --root <run>
```

Needs `bash` and `cosign` on the PATH.

## What provenance.json holds

- `model`: name, version, sha256 of `model.json`.
- `mlflow`: run id (option `--mlflow-run-id`, else `mlflow_run_id` of `metadata.json` or `lineage.json`, else the pipeline `run_id` of `lineage.json`), candidate version and the champion alias history (`alias_history` of `lineage.json` plus the change made by this run).
- `data`: `data_version` (DVC md5) and the dataset sha256 (computed from `--dataset`, else `data_sha256` of `lineage.json` or the cleanlab summary).
- `git_sha`, `cosign_mode`, `created_at`.
- `gates`: status of cleanlab, modelscan, cosign-sign and verify, recomputed by the collector from the reports.
- `approval`: decision and model sha256 of `approval.json`.
- `images`: image references by digest (from `digests/*.txt` and `--image role=ref`) with their verification result read from the verify gate report (`verified`, `failed` or `not_reported`). An image without a `VERIFIED image <ref>` line is `not_reported` and `verify.py` rejects it.
- `signatures`: location of `model.json.sig` and `provenance.json.sig`.
- `files`: every input with its relative path and sha256.

## Chain checked by verify.py

| Link | Meaning |
|---|---|
| `<role>` (`model.json`, `metadata.json`, `approval.json`, `lineage.json`, `gate:<gate>`, ...) | The file still has the sha256 recorded at collection. |
| `provenance.json.sig`, `model.json.sig` | The signature exists and verifies with `security/ci/verify.sh` (keyless also needs the `.bundle`). |
| `gate:<gate> status` | The gate passed, recomputed from its report. |
| `chain:model_sha256` | recomputed `model.json` sha256 == `model.json.sha256` == provenance == approval == sha scanned by modelscan. The signature covers the same bytes. |
| `chain:approval` | The approval is positive and its candidate version equals the lineage and provenance versions. |
| `chain:data_version` | `data_version` of `metadata.json` == `lineage.json` == provenance == dataset hash (md5 or sha256) of the cleanlab summary. |
| `chain:dataset_sha256` | dataset sha256 of provenance == cleanlab == lineage (== the dataset file when recorded). |
| `image:<name>` | The image has a verified result in the verify gate report. |

Output: `ok   <link>: ...` or `BROKEN LINK <link>: <reason>` per check, then `result: VERIFIED` or `result: BROKEN (<links>)`.

## Exit codes

| Script | 0 | 1 | 2 |
|---|---|---|---|
| `collect.py` | `provenance.json` and `provenance.json.sig` written | refused: a gate did not pass, the approval is negative, or signing failed (no unsigned `provenance.json` is left) | missing or invalid input, an input outside `--root`, cosign or bash unavailable |
| `verify.py` | every link verified | at least one broken link, named in the output, including a missing signature | a required file is missing or unreadable, cosign or bash cannot run |

Fail closed: exit 0 only when every link is verified.

## Limits

- A signature proves that the holder of the key (or the CI identity in keyless mode) signed the record; it does not prove the scans were correct. The gate reports are inputs of the chain, not independent measurements.
- Image signatures are not verified again by `verify.py` (no registry access): it checks the result the verify gate recorded and the hash of that report.
- The cleanlab and modelscan summaries come from T-075 and T-076; this folder only reads them.

Tests: `python -m pytest tests/security/test_t092_provenance.py` (host tests with a fake signer, live tests with the Docker image and cosign in key mode, keys generated in a temporary directory).
