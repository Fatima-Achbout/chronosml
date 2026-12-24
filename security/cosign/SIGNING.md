# What is signed (Cosign)

Owner: Engineer 3. Decision: [ADR-0010](../../docs/decisions/0010-cosign-mode.md). Gates: `security/ci/cosign-sign.sh` (CI job 7 `cosign-sign`) and `security/ci/verify.sh` (CI job 8 `verify`), both run through `bash infrastructure/ci/run-gate.sh <gate> ...` (CONTRACT section 9, ADR-0013). This page lists exactly what is signed and what is not. Nothing here records a real signature: no signing has been run on GitHub Actions from this repository.

## Signed

| Artifact | Reference | Signed by | Signature location |
|---|---|---|---|
| Image `chronosml-producer` | `ghcr.io/<owner>/chronosml-producer@sha256:<digest>` | `cosign-sign` job | Signature object in the registry (tag `sha256-<digest>.sig`, next to the image in ghcr.io) |
| Image `chronosml-inference-api` | `ghcr.io/<owner>/chronosml-inference-api@sha256:<digest>` | `cosign-sign` job | same |
| Image `chronosml-forecaster` | `ghcr.io/<owner>/chronosml-forecaster@sha256:<digest>` | `cosign-sign` job | same |
| Image `chronosml-console` | `ghcr.io/<owner>/chronosml-console@sha256:<digest>` | `cosign-sign` job | same |
| `model.json` of every candidate that passed the gates (Cleanlab, ModelScan) | the MLflow artifact `model.json` | `cosign-sign` gate with `--model <dir>` | `model.json.sig` next to the model in the MLflow artifacts (CONTRACT section 7); in keyless mode also `model.json.bundle` and `model.json.pem` |
| `provenance.json` (T-092) | next to the model (`<run>/provenance.json`) | `security/ci/cosign-sign.sh` (as a blob, by `security/provenance/collect.py`) | `provenance.json.sig` (and `provenance.json.pem`, `provenance.json.bundle` in keyless mode) next to it |

Images are always signed and verified by digest (`repo@sha256:<64 hex>`). The gates reject tag-only references (exit 2) because a tag can be moved to another image after signing. The four services are `producer`, `inference-api`, `forecaster` and `console`; the digests come from the `build` job (artifacts `digest-<service>`).

The owner in the image path follows ADR-0008 (`fatima-achbout`).

## Not signed

- Datasets (`data/creditcard.csv` and the data prepared for training). Their integrity comes from the DVC md5 recorded in `data/creditcard.csv.dvc`, in the model `metadata.json` (`data_version`) and in the provenance record. A signature would add nothing the md5 chain does not already pin, and the data are synthetic.
- Helm charts, Kubernetes manifests, GitOps values and the CI workflow: Git history, review and ArgoCD sync protect them.
- Base images pulled from third parties (scanned by Trivy, pinned by tag in the Dockerfiles).
- Model companion files `model.json.sha256` and `metadata.json` are not signed separately. The `model.json` signature covers the model bytes; the checksum is an additional consistency check.

## Modes

`COSIGN_MODE` selects the mode (default `keyless`).

- `keyless` (CI): the `cosign-sign` job signs with its GitHub OIDC identity (`id-token: write`, only in that job). The signing certificate comes from Fulcio and the entry goes to the Rekor transparency log. The `verify` gate pins the issuer `https://token.actions.githubusercontent.com` and the identity regexp `^https://github\.com/Fatima-Achbout/chronosml/\.github/workflows/ci\.yml@refs/heads/main$`. Set `CHRONOSML_SIGNER_IDENTITY_REGEXP` to change it if the repository moves (ADR-0008). Only artifacts signed by `ci.yml` on `refs/heads/main` verify.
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
2. Deploy time, T-085: `security/deploy/verify_release.py` verifies the release in Git before it is deployed, redeployed, scaled out or rolled back (see "Deploy-time verification" below).
3. Promotion approval, T-077: the `model.json.sig` of the candidate is verified before the `champion` alias moves (not implemented yet). A failed verification blocks promotion and the previous model keeps serving.

## Deploy-time verification (T-085)

`security/deploy/verify_release.py` reads `gitops/envs/<env>/values-*.yaml` (and rendered manifests with `--rendered` or `--render`). It:

1. Blocks a mutable or invalid tag (`latest`, empty, a branch name) and the CI placeholders (tag `0000000`, `CHANGE_ME_OWNER`) without any lookup.
2. Resolves each `repository:tag` to a digest through the registry API, then runs `security/ci/verify.sh <repository>@<digest>`. The mode follows `COSIGN_MODE` as for the CI `verify` gate.
3. Checks that every pod template has one image per container role (also across all pod templates, so scale-out never changes the image), that the KEDA bounds stay min 1 / max 4 (CONTRACT section 4), that secret references are identical between the stable and the canary pod templates (`--baseline-rendered`), and that no literal secret value appears in values or manifests.
4. For a rollback, `--rollback-to <service>=<tag>` verifies the rollback target before `gitops_rollback.py` writes it.

Exit codes: 0 verified, 1 blocked, 2 error (fail closed). Run it before the deploy commit is pushed and before a rollback commit is pushed.

### Residual risk

The local Kind cluster has no admission controller (sigstore policy-controller or Kyverno). Nothing in the cluster refuses a pod whose image is unsigned: in-cluster enforcement relies on the CI `verify` gate and on this GitOps-side check, both run before the change reaches Git or ArgoCD. An operator who applies a manifest by hand with `kubectl`, or who skips the check, can run an unsigned image. ArgoCD self-heal reverts drift from Git but does not verify signatures. Adding an admission controller is a possible follow-up and is not part of this repository.

## Provenance chain (T-092)

`security/provenance/collect.py` builds `provenance.json` for a model version: the `model.json` sha256 and metadata, the MLflow run id, version and champion alias history (from `lineage.json`), `data_version` (DVC md5) and the dataset sha256, the git sha, training and runner image digests, the CI image digests from `digests/*.txt` with their verification results, the sha256 and status of the four gate reports (cleanlab, modelscan, cosign-sign, verify), the sha256 of `approval.json` and the signature locations. It then signs the record with `security/ci/cosign-sign.sh` (the record is signed as a blob, the gate is not modified) and writes `provenance.json.sig`.

`security/provenance/verify.py` recomputes every hash from the files, verifies `model.json.sig` and `provenance.json.sig` with `security/ci/verify.sh` and checks the chain: approval model sha == sha scanned by modelscan == signed sha == `model.json.sha256`, and `data_version` == the dataset hash of the cleanlab summary. It prints `BROKEN LINK <link>: <reason>` for each broken link. Exit 0 verified, exit 1 a broken link (including a missing signature), exit 2 a missing input or a tool that cannot run.

```bash
COSIGN_MODE=key COSIGN_KEY=cosign.key COSIGN_PASSWORD=<from a secret> python security/provenance/collect.py --root <run> --dataset <run>/data/dataset.csv
COSIGN_MODE=key COSIGN_PUBLIC_KEY=cosign.pub python security/provenance/verify.py --root <run>
```

Details, the list of links and the exit codes: [security/provenance/README.md](../provenance/README.md). Tests: `python -m pytest tests/security/test_t092_provenance.py` (live: key mode, keys generated in a temporary directory). Image signatures are not re-verified against a registry by `verify.py`; it checks the result recorded by the `verify` gate and the hash of that report.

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

Deploy-time verification (needs PyYAML, bash and cosign on the PATH, or the pinned cosign image):

```bash
COSIGN_MODE=key COSIGN_PUBLIC_KEY=cosign.pub python security/deploy/verify_release.py --env local
COSIGN_MODE=key COSIGN_PUBLIC_KEY=cosign.pub python security/deploy/verify_release.py --env local --rollback-to inference-api=<TAG>
```

Tests: `python -m pytest tests/security/test_t085_deploy_verify.py` (live: pinned registry, key mode). `python -m pytest tests/security/test_t067_cosign.py` (live: pinned registry, key mode only). Keyless signing needs GitHub OIDC and is not covered by automated tests.
