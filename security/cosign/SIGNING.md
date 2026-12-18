# What is signed (Cosign)

Owner: Engineer 3. Decision: [ADR-0010](../../docs/decisions/0010-cosign-mode.md). Gates: `security/ci/cosign-sign.sh` (CI job 7 `cosign-sign`) and `security/ci/verify.sh` (CI job 8 `verify`), both run through `bash infrastructure/ci/run-gate.sh <gate> ...` (CONTRACT section 9, ADR-0013). This page lists exactly what is signed and what is not. Nothing here records a real signature: no signing has been run on GitHub Actions from this repository.

## Signed

| Artifact | Reference | Signed by | Signature location |
|---|---|---|---|
| Image `chronosml-producer` | `ghcr.io/<owner>/chronosml-producer@sha256:<digest>` | `cosign-sign` job | Signature object in the registry (tag `sha256-<digest>.sig`, next to the image in ghcr.io) |
| Image `chronosml-inference-api` | `ghcr.io/<owner>/chronosml-inference-api@sha256:<digest>` | `cosign-sign` job | same |
| Image `chronosml-forecaster` | `ghcr.io/<owner>/chronosml-forecaster@sha256:<digest>` | `cosign-sign` job | same |
| `model.json` of every candidate that passed the gates (Cleanlab, ModelScan) | the MLflow artifact `model.json` | `cosign-sign` gate with `--model <dir>` | `model.json.sig` next to the model in the MLflow artifacts (CONTRACT section 7); in keyless mode also `model.json.bundle` and `model.json.pem` |
| `provenance.json` (later, T-092) | next to the model | same gate | `provenance.json.sig` (not implemented yet) |

Images are always signed and verified by digest (`repo@sha256:<64 hex>`). The gates reject tag-only references (exit 2) because a tag can be moved to another image after signing. The three services are `producer`, `inference-api` and `forecaster`; the digests come from the `build` job (artifacts `digest-<service>`).

The owner in the image path follows ADR-0008 (placeholder `CHANGE_ME_OWNER` until it is known).

## Not signed

- Datasets (`data/creditcard.csv` and the data prepared for training). Their integrity comes from the DVC md5 recorded in `data/creditcard.csv.dvc`, in the model `metadata.json` (`data_version`) and in the provenance record. A signature would add nothing the md5 chain does not already pin, and the data are synthetic.
- Helm charts, Kubernetes manifests, GitOps values and the CI workflow: Git history, review and ArgoCD sync protect them.
- Base images pulled from third parties (scanned by Trivy, pinned by tag in the Dockerfiles).
- Model companion files `model.json.sha256` and `metadata.json` are not signed separately. The `model.json` signature covers the model bytes; the checksum is an additional consistency check.

## Modes

`COSIGN_MODE` selects the mode (default `keyless`).

- `keyless` (CI): the `cosign-sign` job signs with its GitHub OIDC identity (`id-token: write`, only in that job). The signing certificate comes from Fulcio and the entry goes to the Rekor transparency log. The `verify` gate pins the issuer `https://token.actions.githubusercontent.com` and the identity regexp `^https://github\.com/CHANGE_ME_OWNER/chronosml/\.github/workflows/ci\.yml@refs/heads/main$`. Set `CHRONOSML_SIGNER_IDENTITY_REGEXP` to change it once the owner is known (ADR-0008). Only artifacts signed by `ci.yml` on `refs/heads/main` verify.
- `key` (local, offline, tests): `COSIGN_KEY` is a private key file and `COSIGN_PASSWORD` its password. `verify` uses `COSIGN_PUBLIC_KEY`. The transparency log is not used (upload disabled on signing, ignored on verification), so such signatures never satisfy the keyless CI policy.

Key handling in key mode:

- Private keys are never committed. Generate them per environment with `cosign generate-key-pair` and keep the file outside the repository.
- The password comes from a secret (environment or secret store, ADR-0002), never from a file in Git and never as a default in a Dockerfile.
- Distribute only `cosign.pub` to verifiers.
- The tests generate a key pair and a random password in a temporary directory for each run.

`CHRONOSML_COSIGN_EXTRA_ARGS` passes extra flags to cosign (for example `--allow-http-registry` for a plain-http local registry). It is test only and must not be set in CI.

## Empty input

Pull requests push no images, so the gates may receive no input. `PUSH_IMAGE=false` gives exit 0 with `NOTHING TO SIGN: no pushed image digests` (verify: `NOTHING TO VERIFY`). `PUSH_IMAGE=true` with no input gives exit 1. `PUSH_IMAGE` unset or any other value gives exit 2. A missing `cosign` binary gives exit 2.

## Where verification happens

1. CI job `verify` (`security/ci/verify.sh`): images by digest from the `build` job, and a model directory when one is given.
2. Deploy time, T-085: the cluster side verifies the image signature before a pod runs the image (not implemented yet).
3. Promotion approval, T-077: the `model.json.sig` of the candidate is verified before the `champion` alias moves (not implemented yet). A failed verification blocks promotion and the previous model keeps serving.

## Commands

From the repository root, with cosign installed and an image digest from the `build` job:

```bash
# keyless, as in CI
bash infrastructure/ci/run-gate.sh cosign-sign ghcr.io/<owner>/chronosml-producer@sha256:<digest>
bash infrastructure/ci/run-gate.sh verify ghcr.io/<owner>/chronosml-producer@sha256:<digest>

# key mode, model artifact
cosign generate-key-pair
COSIGN_MODE=key COSIGN_KEY=cosign.key COSIGN_PASSWORD=<from a secret> bash infrastructure/ci/run-gate.sh cosign-sign --model <dir>
COSIGN_MODE=key COSIGN_PUBLIC_KEY=cosign.pub bash infrastructure/ci/run-gate.sh verify --model <dir>
```

Tests: `python -m pytest tests/security/test_t067_cosign.py` (live: pinned registry, key mode only). Keyless signing needs GitHub OIDC and is not covered by automated tests.
