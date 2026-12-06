# Runbook: Scenario 1, blocked release (poisoned data)

## Purpose

Show, from the platform side, that a model built from poisoned data is not deployed and that the previous approved model keeps serving (project.txt section 5 scenario 1, NF-08, section 11). This is the Engineer 1 part of the scenario: Engineer 1 enforces the deployment-side checks (CI job chain, GitOps, ArgoCD). Engineer 2 and Engineer 3 own the data checks, the retraining and the signing policy.

Dependencies on other engineers:

- E3 deliverable: the `cleanlab` and `modelscan` gates (`security/cleanlab_check.py`, `security/ci/modelscan.sh`), the `cosign-sign` and `verify` gates and the thresholds. This runbook does not create or edit them. A missing gate already blocks the release (fail closed, ADR-0013).
- E2 and E3 deliverable: the deliberately poisoned dataset and the way it enters the pipeline. It is referenced here only. This runbook does not create it.

This is a demonstration on simulated data. Every step that needs a GitHub Actions run, a Kind cluster or ArgoCD is manual. Nothing in this file records a real result. The result fields are filled only after a real run, in the evidence pack.

## Prerequisites

- Kind cluster `chronosml` with ArgoCD, Argo Rollouts and the observability stack deployed ([deploy.md](deploy.md), [kind-cluster.md](kind-cluster.md)).
- The release flow is known: [gitops-release.md](gitops-release.md) lists the 9 jobs of `.github/workflows/ci.yml` and their order.
- Tools: `kubectl`, `argocd`, the Argo Rollouts kubectl plugin, `curl`, `git`, and access to the GitHub Actions run of the repository.
- Inspection commands are described in [inspect.md](inspect.md).

## Steps

### Precondition: healthy model serving, active version recorded

1. Check that the inference API is ready and record the active model version. `/ready` answers 200 only when the model is loaded (CONTRACT section 2):

   ```bash
   kubectl port-forward -n chronosml-app svc/inference-api 8000:8000
   curl -s -w '\nHTTP %{http_code}\n' http://127.0.0.1:8000/ready
   ```

   Write down the `model_version` field of the body. Call it `V_before`.

2. Record the same version from the metric `chronosml_model_info` (label `model_version`). With VictoriaMetrics port-forwarded (`kubectl -n chronosml-obs port-forward svc/victoriametrics 8428:8428`):

   ```bash
   curl -s "http://127.0.0.1:8428/api/v1/query" --data-urlencode 'query=chronosml_model_info'
   ```

   The label `model_version` must equal `V_before`.

3. Record the state that must stay unchanged: the ArgoCD revision, the rollout revision and the image tags in the GitOps values.

   ```bash
   argocd app get chronosml-inference-api
   argocd app history chronosml-inference-api
   kubectl argo rollouts get rollout inference-api -n chronosml-app
   git rev-parse HEAD
   git log -1 --format=%H -- gitops/envs/local
   ```

4. Pick a test ID `SC1-YYYYMMDD-nn` (`docs/evidence/README.md`), for example `SC1-20261206-01`, and note the start time in UTC.

### Trigger: poisoned dataset (E2 and E3 deliverable)

Engineer 2 and Engineer 3 provide the poisoned dataset and the way to submit it (a pull request, or a push on `main`, that changes the data, model or MLOps folders, or a manual workflow run with the `retraining` input set to true). Use exactly the procedure they document. This runbook does not define it and the repository must not contain a poisoned dataset created by Engineer 1.

Then open the GitHub Actions run of `ChronosML CI` for that commit.

### Expected platform behaviour

The data check (`cleanlab`) or the model check (`modelscan`) fails. Because each job has `needs` on the previous one, the rest of the chain does not proceed:

| Job | Expected state |
|---|---|
| `test`, `semgrep`, `build`, `trivy` | success |
| `cleanlab` or `modelscan` | failure (the gate that detects the poisoning) |
| `cosign-sign` | does not run (skipped) |
| `verify` | does not run (skipped) |
| `deploy` | does not run (skipped). Nothing is pushed to `gitops/` |

As a consequence:

1. No signature is created and no verification runs for the new artifact.
2. `deploy` does not run, so `gitops/envs/local/values-*.yaml` is unchanged: no `deploy: <short sha>` commit appears.
3. ArgoCD sees no new commit and keeps the current revision. The Argo Rollout does not start a canary.
4. The model keeps serving: `model_version` is still `V_before` (the `champion` alias is not moved, CONTRACT section 7).
5. Alert or notification: the failed CI run is the notification (red run, report artifact `report-cleanlab` or `report-modelscan`). In addition, any vmalert alert that fires during the window is recorded (see below). No page is sent: notifications are dropped in this demo (ADR-0012), so the operator must look.

## Verification

Run each check and compare with the values recorded in the precondition.

| # | Point | Command | Expected |
|---|---|---|---|
| 1 | The gate failed | `gh run view <run-id> --json jobs` or the GitHub Actions UI | `cleanlab` or `modelscan` is failed, report artifact present |
| 2 | `cosign-sign` and `verify` did not run | same view | both are skipped, with no signature log |
| 3 | `deploy` does not run | same view | `deploy` is skipped |
| 4 | gitops values unchanged | `git fetch origin && git log origin/main -- gitops/envs/local` | no new commit after the one recorded in step 3 of the precondition |
| 5 | ArgoCD keeps the revision | `argocd app history chronosml-inference-api` and `argocd app get chronosml-inference-api` | same revision list as before, status `Synced` and `Healthy` |
| 6 | No new rollout | `kubectl argo rollouts get rollout inference-api -n chronosml-app` | same stable revision, status `Healthy`, no canary pods |
| 7 | model_version unchanged | `curl -s http://127.0.0.1:8000/ready` and the `chronosml_model_info` query | `model_version` equals `V_before` |
| 8 | Alerts | `curl -s http://127.0.0.1:8880/api/v1/alerts` (vmalert port-forwarded, [inspect.md](inspect.md)) | list any firing alert, for example `ModelInfoMissing` or `InferenceHighErrorRate` if the service was affected. An empty list is a valid result |

The `kubectl` and `curl` checks are live checks on the cluster. The CI checks are visible only in the GitHub Actions run. If an item cannot be observed, record "not observed" and do not infer it.

## Abort or rollback

The blocked release changes no deployed state, so there is nothing to roll back on the cluster. To clean up after the demonstration:

1. Close the pull request or revert the commit that introduced the poisoned data (`git revert <sha>`, reviewed through a pull request).
2. Make sure no `deploy:` commit referenced the poisoned artifact. If one did, the gate did not block: stop, keep the evidence and follow [upgrade-rollback.md](upgrade-rollback.md) to return to the previous revision.
3. Re-run `/ready` and confirm `model_version` is `V_before`.

For a full reset of the demonstration environment use [demo.md](demo.md) or [recover.md](recover.md).

## Evidence

Create `docs/evidence/runs/<test-id>/` and copy the template [scenario-1-poisoned-data.md](../evidence/scenario-1-poisoned-data.md) into it. The items of its evidence list map to this runbook as follows:

| Evidence item (template) | Owner | Source in this runbook | File in runs/<test-id>/ |
|---|---|---|---|
| pipeline log | E3 | log of the failed `cleanlab` or `modelscan` job and of the skipped jobs (Verification 1 to 3) | logs/pipeline.log |
| check result | E3 | report artifact `report-cleanlab` or `report-modelscan` | logs/check-result.txt |
| deployment status | E1 | Verification 4 to 6 (git log, ArgoCD history, rollout status) | logs/deployment-status.txt |
| active model version | E2 | Precondition steps 1 and 2 and Verification 7 | logs/active-model-version.txt |
| alert emitted | E1 | failed CI run screenshot and Verification 8 | screenshots/alert.png |

Rules for the evidence pack:

- Fill the template only with what a real run produced. Items not observed stay `NOT RUN` and `TODO(measure)` stays where nothing was measured.
- Set the verdict to PASS only when every point of the Verification table was observed as expected, otherwise FAIL or NOT RUN.
- Never paste real digests, signatures or tokens into the repository files other than the evidence pack.

Results of the run (fill after a real run only):

| Field | Value |
|---|---|
| Test ID | `<TEST_ID>` |
| `V_before` | `<MODEL_VERSION_BEFORE>` |
| `model_version` after | `<MODEL_VERSION_AFTER>` |
| Failed job | `<FAILED_JOB>` |
| CI run URL | `<CI_RUN_URL>` |
| Verdict | NOT RUN |
