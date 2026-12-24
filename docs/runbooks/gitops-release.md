# GitOps release runbook

## Purpose

This runbook shows how a ChronosML release moves from a Git commit to a running, verified version on the local Kind cluster. It covers the CI checks, artifact creation, signing, verification, deployment through GitOps and the checks an operator runs afterwards. It also states which artifacts are signed. It supports the Sprint 3 checkpoint in project.txt section 8.

This is a demo on simulated data. Every command below that needs a live GitHub Actions run, a Kind cluster or ArgoCD is a manual step. Nothing here records a real result. Evidence fields are placeholders to fill during a real run (see "Manual evidence steps").

Related documents: [CONTRACT section 9](../CONTRACT.md), [ADR-0008](../decisions/0008-image-registry-and-repository-url.md), [ADR-0010](../decisions/0010-cosign-mode.md), [ADR-0013](../decisions/0013-ci-security-gate-entrypoint.md), [ADR-0015](../decisions/0015-canary-analysis-thresholds.md), [kind-cluster runbook](kind-cluster.md).

## Release flow

The workflow is `.github/workflows/ci.yml`. The 9 jobs of CONTRACT section 9 run in this order. Each job has `needs` on the previous one, so a failure stops every later job.

| # | Job | Blocks | Notes |
|---|---|---|---|
| 1 | `test` | `semgrep` and all later jobs | Repository, static and stub tests, Dockerfile policy. |
| 2 | `semgrep` | `build` and later | Gate `semgrep`, fails on ERROR severity (E3 policy). |
| 3 | `build` | `trivy` and later | One matrix entry per service. Pushes to `ghcr.io` only on a push to `main`. |
| 4 | `trivy` | `cleanlab` and later | Image scan, fails on CRITICAL/HIGH fixed vulnerabilities (E3 policy). |
| 5 | `cleanlab` | `modelscan` and later | Conditional, see below. |
| 6 | `modelscan` | `cosign-sign` and later | Conditional, see below. |
| 7 | `cosign-sign` | `verify` and `deploy` | Signs the artifacts listed under "Signed artifacts". |
| 8 | `verify` | `deploy` | Runs `cosign verify` on the signed artifacts. |
| 9 | `deploy` | nothing | Runs only on a push to `main`. Updates image tags in `gitops/`. |

### Fail-closed gates (ADR-0013)

Jobs 2, 4, 5, 6, 7 and 8 call a gate through `infrastructure/ci/run-gate.sh`. The script resolves `security/ci/<job-name>.sh` (for `cleanlab`, `security/cleanlab_check.py`). A missing entrypoint exits with code 2 and the message `BLOCKED`. An entrypoint that is a readable regular file runs with `bash <entry>`, with or without the executable bit (Windows checkouts cannot record file modes). A gate that is not delivered therefore blocks the release and is never skipped. The `build` job also fails when a service `Dockerfile` is missing. Each gate uploads its report as a CI artifact named `report-<gate>`.

### Conditional jobs 5 and 6

`cleanlab` and `modelscan` run their gate only when `infrastructure/ci/detect-changes.sh` reports changes under the data, model or MLOps folders since the last released commit (the newest `deploy: <sha> [skip ci]` commit), or when the workflow is started manually with the `retraining` input set to true. When the gate is not needed, the job still succeeds, so the chain continues to job 7. The job is not skipped, which keeps `cosign-sign` reachable.

### Merge requests and pushes

On a pull request the jobs 1 to 8 run, but images are built without pushing, so no digest exists and no image is signed. Job 9 `deploy` and the push to `ghcr.io` only happen on a push to `main`.

## Artifacts and tags

| Artifact | Name | Tag or version |
|---|---|---|
| Producer image | `ghcr.io/<owner>/chronosml-producer` | Git short SHA (first 7 characters of the commit) |
| Inference API image | `ghcr.io/<owner>/chronosml-inference-api` | Git short SHA |
| Forecaster image | `ghcr.io/<owner>/chronosml-forecaster` | Git short SHA |
| Web console image | `ghcr.io/<owner>/chronosml-console` | Git short SHA |
| MLflow server image | `ghcr.io/<owner>/chronosml-mlflow` | Git short SHA |
| Model artifact | `model.json` (MLflow model `chronosml-fraud`) | MLflow integer version, alias `champion` |

- `<owner>` is the lowercase GitHub owner. It is `fatima-achbout` (ADR-0008).
- The `build` job records one line per image in the `digest-<service>` CI artifact: image reference and registry digest (`sha256:<digest>`).
- A tag can move, a digest cannot. Signing and verification therefore use `<image>@sha256:<digest>`.
- Images are never tagged only `latest` (CONTRACT section 8 rule 7).

## Signed artifacts

The signed artifacts are:

1. The four service images and the MLflow server image, signed by digest: `chronosml-producer`, `chronosml-inference-api`, `chronosml-forecaster`, `chronosml-console`, `chronosml-mlflow`.
2. The model artifact `model.json`, with the signature stored next to it as `model.json.sig` (CONTRACT section 7).

Nothing else is signed. Companion files such as `model.json.sha256` and `metadata.json` are not signed.

### Signing mode (to be confirmed by E3)

ADR-0010 is still Proposed. The proposed default is keyless signing with GitHub OIDC, and E3 decides. The `cosign-sign` job already has `id-token: write` for that mode. The identity values below are placeholders. Do not invent them: E3 supplies the final certificate identity and issuer.

Verification of an image, keyless template:

```bash
cosign verify \
  --certificate-identity "<CERTIFICATE_IDENTITY_FROM_E3>" \
  --certificate-oidc-issuer "<OIDC_ISSUER_FROM_E3>" \
  ghcr.io/<owner>/chronosml-<service>@sha256:<digest>
```

Verification of the model artifact, keyless template:

```bash
cosign verify-blob \
  --signature model.json.sig \
  --certificate-identity "<CERTIFICATE_IDENTITY_FROM_E3>" \
  --certificate-oidc-issuer "<OIDC_ISSUER_FROM_E3>" \
  model.json
```

If E3 chooses a key pair instead, replace the two certificate options with `--key <PUBLIC_KEY_FROM_E3>`. The private key then needs a sealed secret (ADR-0002). In CI the `verify` job runs the E3 verify command and policy, and the exact command is the one delivered by E3.

## Deploy

1. The `deploy` job runs after `verify` succeeded, on a push to `main` only.
2. It runs `infrastructure/scripts/update_image_tag.py` on the three files `gitops/envs/local/values-<service>.yaml`, and on `values-mlops.yaml` (`--parent mlflow`), writing the Git short SHA as the image tag.
3. If nothing changed, no commit is made. Otherwise it commits `deploy: <short sha> [skip ci]` and pushes it to `main`.
4. ArgoCD (`gitops/argocd/`, auto-sync with prune and self-heal) detects the new commit and syncs the application.
5. The inference API is rolled out by Argo Rollouts as a canary (ADR-0015). The steps are:
   1. set weight 25 percent (one pod out of at most four),
   2. pause 60 seconds,
   3. analysis `chronosml-canary-health` (aborts when the 5xx ratio is not below 1 percent),
   4. set weight 50 percent,
   5. pause 60 seconds,
   6. set weight 100 percent.

The p99 objective of 20 ms is reported but does not abort the canary (ADR-0015).

## Verify

Run these after the `deploy` job. Replace the placeholders. All commands need the Kind cluster from the [kind-cluster runbook](kind-cluster.md).

1. ArgoCD application state and history:

   ```bash
   argocd app get chronosml-inference-api
   argocd app history chronosml-inference-api
   ```

2. Canary progress and final state:

   ```bash
   kubectl argo rollouts get rollout inference-api -n chronosml-app
   ```

   Expected: status `Healthy`, the new revision at 100 percent, and the image tag equal to the short SHA of the release.

3. Image signature: run the `cosign verify` template from "Signed artifacts" with the digest of the running image. To read the digest of a running pod:

   ```bash
   kubectl get pods -n chronosml-app -l app=inference-api -o jsonpath='{.items[*].status.containerStatuses[*].imageID}'
   ```

4. Active model version, through the `/ready` endpoint of the inference API:

   ```bash
   kubectl port-forward -n chronosml-app svc/inference-api 8000:8000
   curl -s http://127.0.0.1:8000/ready
   ```

   Expected: HTTP 200 and a JSON body whose `model_version` field is the active model version.

## Blocked release

When a gate fails, the following holds:

- Every later job is not run, because each job depends on the previous one.
- The `deploy` job does not run, so nothing is pushed to `gitops/`.
- ArgoCD sees no new commit, so it syncs nothing, and the previous version keeps running (project.txt section 11, NF-08).
- A gate whose entrypoint is missing blocks in the same way (fail closed, ADR-0013).
- For a model that fails `cleanlab`, `modelscan` or signature verification, `champion` is not changed and the previous model keeps serving (CONTRACT section 7).
- The report of the failed gate is in the CI artifact `report-<gate>`.

To check a blocked release, confirm that `argocd app history chronosml-inference-api` shows no new revision and that `kubectl argo rollouts get rollout inference-api -n chronosml-app` still shows the previous revision as stable.

## Deliverables of E2 and E3

The repository paths below belong to Engineer 2 or Engineer 3. They may be missing at the time of reading. This runbook depends on them and does not create them.

- E2: `application/producer/Dockerfile`, `application/inference-api/Dockerfile`, `application/forecaster/Dockerfile`, `application/console/Dockerfile` (the `build` job fails closed without them).
- E3: `security/ci/semgrep.sh`, `security/ci/trivy.sh`, `security/cleanlab_check.py`, `security/ci/modelscan.sh`, `security/ci/cosign-sign.sh`, `security/ci/verify.sh` (ADR-0013).

## Manual evidence steps

Fill in during a real run. Leave the placeholders when nothing was run. Never paste real digests or signature values into this file: store them in the evidence pack (`docs/evidence/README.md`).

| Item | Value |
|---|---|
| Commit short SHA | `<SHORT_SHA>` |
| CI run URL | `<CI_RUN_URL>` |
| Result of the 9 jobs (pass, fail, conditional not needed) | `<JOB_RESULTS>` |
| Image digests (stored in the evidence pack) | `<EVIDENCE_PACK_REFERENCE>` |
| Signature verification output (images and `model.json`) | `<VERIFY_OUTPUT_REFERENCE>` |
| ArgoCD history output | `<ARGOCD_HISTORY_REFERENCE>` |
| Rollout status output | `<ROLLOUT_OUTPUT_REFERENCE>` |
| `/ready` `model_version` output | `<READY_OUTPUT_REFERENCE>` |
| Timestamps (CI start, deploy commit, rollout healthy) | `<TIMESTAMPS_UTC>` |
| Operator | `<OPERATOR>` |
