# Runbook: Scenario 2, progressive model rollout (zero downtime)

## Purpose

Show, from the platform side, that a new model version is rolled out progressively with no planned interruption (project.txt section 5 scenario 2, NF-02, section 11). This is the Engineer 1 part: image or model version through the CI `deploy` job, Argo Rollouts canary, canary analysis, the view of predictions by `model_version` on the ML lifecycle dashboard, and the availability check (zero 5xx during the change). Engineer 2 owns drift detection, the Prefect run, training, evaluation and the MLflow registration. Engineer 3 owns the signing policy.

Dependencies on other engineers:

- E2 deliverable: drift injection (a new legitimate profile in the stream), EvidentlyAI drift report, Prefect run (data, checks, training, evaluation), MLflow model version, new image or model artifact. This runbook references them and does not create them.
- E3 deliverable: `cleanlab`, `modelscan`, `cosign-sign` and `verify` gates for the new artifact (see [gitops-release.md](gitops-release.md)).

This is a demonstration on simulated data. Every step that needs a live cluster, a GitHub Actions run, ArgoCD or a Prefect run is manual. The result fields are filled only after a real run.

## Prerequisites

- Kind cluster `chronosml` with ArgoCD, Argo Rollouts, VictoriaMetrics and Grafana ([deploy.md](deploy.md), [kind-cluster.md](kind-cluster.md)).
- The `inference-api` runs as a Rollout (`rollout.enabled=true`) in `chronosml-app`. The Helm chart `infrastructure/helm/chronosml-service` creates the `Rollout` and the `AnalysisTemplate` named `chronosml-canary-health` (value `rollout.analysis.templateName`).
- Grafana reachable (`kubectl port-forward -n chronosml-obs svc/grafana 3000:3000`), dashboard uid `chronosml-ml-lifecycle` (panel "Predictions by model_version (canary transitions)").
- The producer sends a continuous stream during the whole run, so that the traffic exists before, during and after the change.
- Tools: `kubectl`, the Argo Rollouts kubectl plugin, `argocd`, `curl`, `git`.
- Canary rules: [gitops-release.md](gitops-release.md) and ADR-0015 (25, 50 then 100 percent, pauses of 60 s, abort when the 5xx ratio is not below 1 percent, p99 reported only).

## Steps

### Precondition: initial model processes the stream

1. Record the active model version (`V_old`) and check readiness:

   ```bash
   kubectl port-forward -n chronosml-app svc/inference-api 8000:8000
   curl -s -w '\nHTTP %{http_code}\n' http://127.0.0.1:8000/ready
   kubectl argo rollouts get rollout inference-api -n chronosml-app
   argocd app history chronosml-inference-api
   ```

2. Open the dashboard uid `chronosml-ml-lifecycle` with an explicit time range and keep the UTC range visible. Check that predictions by `model_version` show only `V_old`.
3. Pick a test ID `SC2-YYYYMMDD-nn` (`docs/evidence/README.md`), for example `SC2-20261206-01`, and note the start time in UTC.
4. Start the availability probe in a separate terminal. It sends one request per second to `/ready` and writes one line per request (time, HTTP code). Keep it running until the rollout is `Healthy`, then stop it with Ctrl+C:

   ```bash
   while true; do
     printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
       "$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:8000/ready)"
     sleep 1
   done | tee availability.log
   ```

   A port-forward targets one pod and can break while pods are replaced. Prefer running the probe inside the cluster, or accept that the Prometheus-style 5xx check below is the authoritative one.

### Trigger: drift injection and Prefect run (E2 deliverable)

Engineer 2 injects the new legitimate profile into the stream and runs the Prefect flow that detects drift, checks the data, trains, evaluates and registers a new model version. Use exactly the procedure E2 documents. The result handed to the platform is a new image tag or model version committed to `gitops/`.

### Expected platform behaviour

The new version reaches 100 percent through the canary steps, the analysis `chronosml-canary-health` succeeds, predictions move from `V_old` to the new `model_version` on the dashboard, and no 5xx response is counted during the change. The platform steps below produce and check this.

### Platform steps

1. New image or model version through CI: the new commit passes the 9 jobs of `.github/workflows/ci.yml` (`test`, `semgrep`, `build`, `trivy`, `cleanlab`, `modelscan`, `cosign-sign`, `verify`, `deploy`). On success the `deploy` job writes the new tag in `gitops/envs/local/values-inference-api.yaml` and pushes the commit `deploy: <short sha>`. If `verify` fails the scenario is the blocked release of [scenario-1-blocked-release.md](scenario-1-blocked-release.md).
2. ArgoCD detects the commit and syncs. Watch it:

   ```bash
   argocd app get chronosml-inference-api
   argocd app history chronosml-inference-api
   ```

3. Argo Rollouts runs the canary. Watch the steps (25 percent, pause, analysis, 50 percent, pause, 100 percent):

   ```bash
   kubectl argo rollouts get rollout inference-api -n chronosml-app --watch
   ```

4. The analysis uses the `AnalysisTemplate` `chronosml-canary-health`. Check its result:

   ```bash
   kubectl get analysisrun -n chronosml-app
   kubectl describe analysisrun -n chronosml-app <analysisrun-name>
   ```

   The metric `error-ratio` decides (failure aborts the canary and keeps the stable revision). The metric `p99-latency` is recorded only.
5. Watch the predictions by `model_version` on the dashboard uid `chronosml-ml-lifecycle`: the series of `V_old` decreases and the series of the new version appears and grows, following the canary steps. `chronosml_model_info` shows the new `model_version` after the rollout.
6. Availability check, zero 5xx during the change: query the 5xx count over the whole window with VictoriaMetrics port-forwarded (`kubectl -n chronosml-obs port-forward svc/victoriametrics 8428:8428`). Replace the times with the start and end recorded in UTC:

   ```bash
   curl -s "http://127.0.0.1:8428/api/v1/query" \
     --data-urlencode 'query=sum(increase(chronosml_http_requests_total{app="inference-api",status=~"5.."}[15m]))' \
     --data-urlencode 'time=<END_TIME_UTC>'
   ```

   Set the range (`15m` above) to cover the window from the start to the end of the rollout. An empty result means no 5xx series exists in the window. Together with `availability.log` (no code other than 200 while ready) this is the evidence for "zero 5xx".

## Verification

| # | Point | Command or view | Expected |
|---|---|---|---|
| 1 | CI chain complete | GitHub Actions run | `cleanlab`, `modelscan`, `cosign-sign`, `verify` and `deploy` succeeded |
| 2 | Deployment history | `argocd app history chronosml-inference-api` | a new revision after the `deploy: <short sha>` commit |
| 3 | Canary completed | `kubectl argo rollouts get rollout inference-api -n chronosml-app` | status `Healthy`, new revision stable at 100 percent |
| 4 | Analysis passed | `kubectl get analysisrun -n chronosml-app` | phase `Successful` for the AnalysisTemplate `chronosml-canary-health` |
| 5 | Version change visible | dashboard uid `chronosml-ml-lifecycle`, `/ready` | `model_version` moved from `V_old` to the new version |
| 6 | Zero 5xx | query of step 6 and `availability.log` | 5xx count is 0 or no data, no non-200 line while rollout runs |

If the analysis fails, the canary is aborted and the stable revision keeps serving. Report that as the result and follow "Abort or rollback".

## Abort or rollback

- Abort a canary in progress: `kubectl argo rollouts abort inference-api -n chronosml-app`. The stable revision keeps serving.
- Return to a previous version through GitOps: follow [upgrade-rollback.md](upgrade-rollback.md) (`infrastructure/scripts/gitops_rollback.py`), never edit the cluster by hand because ArgoCD self-heal reverts it.
- Full reset of the demonstration environment: [demo.md](demo.md) and [recover.md](recover.md).

## Evidence

Create `docs/evidence/runs/<test-id>/` and copy the template [scenario-2-drift-retraining.md](../evidence/scenario-2-drift-retraining.md) into it. The items map to this runbook as follows:

| Evidence item (template) | Owner | Source in this runbook | File in runs/<test-id>/ |
|---|---|---|---|
| drift report | E2 | EvidentlyAI report (Trigger, E2 deliverable) | logs/drift-report.html |
| Prefect run | E2 | Prefect run view (Trigger, E2 deliverable) | screenshots/prefect-run.png |
| metric comparison | E2 | old versus new model metrics (E2 deliverable) | csv/metric-comparison.csv |
| MLflow version | E2 | MLflow registry view (E2 deliverable) | screenshots/mlflow-version.png |
| deployment history | E1 | Verification 2 to 4 (ArgoCD history, rollout status, AnalysisRun), dashboard screenshot of predictions by `model_version`, 5xx query and `availability.log` | logs/deployment-history.txt |
| artifact signature verification | E3 | log of the `verify` job (E3 deliverable) | logs/cosign-verify.txt |

Rules for the evidence pack:

- Fill the template only with what a real run produced. Items not observed stay `NOT RUN` and `TODO(measure)` stays where nothing was measured.
- "Zero downtime" is a claim to support with the 5xx query and the probe log. Report their real output, with the hardware and the stream rate noted.
- Set the verdict to PASS only when every point of the Verification table was observed as expected, otherwise FAIL or NOT RUN.

Results of the run (fill after a real run only):

| Field | Value |
|---|---|
| Test ID | `<TEST_ID>` |
| `V_old` and new `model_version` | `<MODEL_VERSIONS>` |
| AnalysisRun phase | `<ANALYSIS_PHASE>` |
| 5xx count over the window | `<FIVE_XX_COUNT>` |
| CI run URL | `<CI_RUN_URL>` |
| Verdict | NOT RUN |
