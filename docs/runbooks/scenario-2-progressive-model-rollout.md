# Runbook: Scenario 2, progressive model rollout (zero downtime)

## Purpose

Show, from the platform side, that a new model version is rolled out progressively with no planned interruption (project.txt section 5 scenario 2, NF-02, section 11). This is the Engineer 1 part: image or model version through the CI `deploy` job, Argo Rollouts canary, canary analysis, the view of predictions by `model_version` on the ML lifecycle dashboard, and the availability check (zero 5xx during the change). Engineer 2 owns drift detection, the Prefect run, training, evaluation and the MLflow registration. Engineer 3 owns the signing policy.

Dependencies on other engineers:

- E2 deliverable: drift injection (a new legitimate profile), EvidentlyAI drift report, Prefect run (data, checks, training, evaluation), MLflow model version, new model artifact. The demo script `mlops/demo/scenario2.py` runs them and writes the evidence bundle (see Trigger). This runbook adds the platform side: the rollout of the new champion.
- E3 deliverable: `cleanlab`, `modelscan`, `cosign-sign` and `verify` gates for the new artifact (see [gitops-release.md](gitops-release.md)).

This is a demonstration on simulated data. Every step that needs a live cluster, a GitHub Actions run, ArgoCD or a Prefect run is manual. The result fields are filled only after a real run.

## Prerequisites

- Kind cluster `chronosml` with ArgoCD, Argo Rollouts, VictoriaMetrics and Grafana ([deploy.md](deploy.md), [kind-cluster.md](kind-cluster.md)).
- The `inference-api` runs as a Rollout (`rollout.enabled=true`) in `chronosml-app`. The Helm chart `infrastructure/helm/chronosml-service` creates the `Rollout` and the `AnalysisTemplate` named `chronosml-canary-health` (value `rollout.analysis.templateName`).
- Grafana reachable (`kubectl port-forward -n chronosml-obs svc/grafana 3000:3000`), dashboard uid `chronosml-ml-lifecycle` (panel "Predictions by model_version (canary transitions)").
- The producer sends a continuous stream during the whole run, so that the traffic exists before, during and after the change.
- Tools: `kubectl`, the Argo Rollouts kubectl plugin, `argocd`, `curl`, `git`. For the trigger: Docker and Python 3 (standard library only) on the machine that runs `mlops/demo/scenario2.py`.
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

Engineer 2 owns the drift detection and the retraining. The script `mlops/demo/scenario2.py` (wrapper `mlops/demo/scenario2.ps1`, Windows PowerShell 5.1 compatible) runs the whole E2 part from one command and writes the evidence bundle. All data is SYNTHETIC and every number is computed during the run.

What it does, in order:

1. Starts one runner container (image `mlops/runner/Dockerfile`).
2. Generates the reference dataset, a recent normal window, a seasonal window (the new legitimate profile, ADR-0017) and the retraining data (recent plus seasonal, disjoint from the reference).
3. Ensures a champion exists: when the registry has none, the retraining flow runs on the reference data (bootstrap run) and its candidate becomes the champion version.
4. Runs the drift flow `chronosml-drift-check` (EvidentlyAI report, reference versus the seasonal window). On drift without a data-quality alert it runs the retraining flow `chronosml-retrain`: the candidate and the champion are scored on the same test set, then data check, ModelScan, signing, verification and the approval run.
5. The alias `champion` moves only when the evaluation criteria (`mlops/promotion/criteria.yaml`) and the approval pass. Otherwise the previous champion keeps serving.
6. Writes the model evaluation report (`models/evaluation/report.py`, champion versus candidate) and checks the evidence with `mlops/demo/check_expected.py`.

Print the commands first (nothing runs):

```powershell
.\mlops\demo\scenario2.ps1 -Mode local -DryRun
```

Local mode (SQLite MLflow, ephemeral Prefect, a pinned VictoriaMetrics container whose URL is passed to the approval as `VM_URL`; Docker only, no stack needed):

```powershell
.\mlops\demo\scenario2.ps1 -Mode local
```

```bash
python mlops/demo/scenario2.py --mode local
```

Stack mode (MLflow, Prefect and VictoriaMetrics of the Compose stack, profile `ui`; the runner container joins the network `chronosml`):

```powershell
docker compose --profile ui up -d --wait mlflow prefect victoriametrics
.\mlops\demo\scenario2.ps1 -Mode stack
```

Options: `-Image <tag>` reuses a built runner image, `-Id SC2-YYYYMMDD-NN` sets the test ID, `-OutputDir` changes the output folder, `-Params repo` trains with `models/training/params.yaml` instead of the small demo parameters, `-KeepWork` keeps the temporary folder (it holds a throw-away signing key, never commit it). Exit code 0: the expected-output check passed. 1: it failed (the bundle is still written). 2: tooling or usage error. In stack mode the script only uses MLflow, Prefect and VictoriaMetrics, it starts and stops no other service.

The script reads its data from the files it generates. To show the new profile on the dashboards as well, run the producer with `PRODUCER_PROFILE=drift-injection` (ADR-0017, `application/producer/README.md`) while the platform steps below run.

The decision is `promoted` or `rejected_by_criteria`, both are valid outcomes. The evidence goes to `reports/scenarios/SC2-YYYYMMDD-NN/` (gitignored). Check a bundle again at any time:

```bash
python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN
```

The expected qualitative outcomes are in `mlops/demo/expected/scenario2.expected.json`. Details of the script: [mlops/demo/README.md](../../mlops/demo/README.md).

When the decision is `promoted`, the inference API must load the new champion. The file `rollout-command.txt` of the bundle repeats these commands:

- Compose: `docker compose up -d --force-recreate inference-api` (the service reads `MODEL_URI=models:/chronosml-fraud@champion` at start; set `MODEL_URI` in `.env` first).
- Kubernetes: the Platform steps below (Argo Rollouts canary).

### Expected platform behaviour

The new version reaches 100 percent through the canary steps, the analysis `chronosml-canary-health` succeeds, predictions move from `V_old` to the new `model_version` on the dashboard, and no 5xx response is counted during the change. The platform steps below produce and check this.

### Platform steps

1. New image or model version through CI: the new commit passes the 9 jobs of `.github/workflows/ci.yml` (`test`, `semgrep`, `build`, `trivy`, `cleanlab`, `modelscan`, `cosign-sign`, `verify`, `deploy`). On success the `deploy` job writes the new tag in `gitops/envs/local/values-inference-api.yaml` and pushes the commit `deploy: <short sha>`. If `verify` fails the scenario is the blocked release of [scenario-1-blocked-release.md](scenario-1-blocked-release.md).
   To release a new model with the same image, commit its version number: set `MODEL_URI: models:/chronosml-fraud/<version>` in the same file. With `models:/chronosml-fraud@champion` nothing changes in Git, so no canary starts, and every pod that restarts or is added by KEDA loads the new champion at once. A pinned version is also rolled back with a Git revert.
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
     --data-urlencode 'query=sum(increase(chronosml_http_requests_total{service="inference-api",status=~"5.."}[15m]))' \
     --data-urlencode 'time=<END_TIME_UTC>'
   ```

   Set the range (`15m` above) to cover the window from the start to the end of the rollout. An empty result means no 5xx series exists in the window. Check first that the same query without the `status` selector returns a value, otherwise the selector itself matches nothing. Together with `availability.log` (no code other than 200 while ready) this is the evidence for "zero 5xx".

## Verification

| # | Point | Command or view | Expected |
|---|---|---|---|
| 1 | CI chain complete | GitHub Actions run | `cleanlab`, `modelscan`, `cosign-sign`, `verify` and `deploy` succeeded |
| 2 | Deployment history | `argocd app history chronosml-inference-api` | a new revision after the `deploy: <short sha>` commit |
| 3 | Canary completed | `kubectl argo rollouts get rollout inference-api -n chronosml-app` | status `Healthy`, new revision stable at 100 percent |
| 4 | Analysis passed | `kubectl get analysisrun -n chronosml-app` | phase `Successful` for the AnalysisTemplate `chronosml-canary-health` |
| 5 | Version change visible | dashboard uid `chronosml-ml-lifecycle`, `/ready` | `model_version` moved from `V_old` to the new version |
| 6 | Zero 5xx | query of step 6 and `availability.log` | 5xx count is 0 or no data, no non-200 line while rollout runs |
| 7 | Drift, evaluation and promotion evidence | `python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN` | exit code 0: drift detected, no data-quality alert, decision `promoted` or `rejected_by_criteria` with reasons, alias moved only on `promoted` |

If the analysis fails, the canary is aborted and the stable revision keeps serving. Report that as the result and follow "Abort or rollback".

## Abort or rollback

- Abort a canary in progress: `kubectl argo rollouts abort inference-api -n chronosml-app`. The stable revision keeps serving.
- Return to a previous version through GitOps: follow [upgrade-rollback.md](upgrade-rollback.md) (`infrastructure/scripts/gitops_rollback.py`), never edit the cluster by hand because ArgoCD self-heal reverts it.
- Full reset of the demonstration environment: [demo.md](demo.md) and [recover.md](recover.md).

## Evidence

Create `docs/evidence/runs/<test-id>/` and copy the template [scenario-2-drift-retraining.md](../evidence/scenario-2-drift-retraining.md) into it. The items map to this runbook as follows:

| Evidence item (template) | Owner | Source in this runbook | File in runs/<test-id>/ |
|---|---|---|---|
| drift report | E2 | `drift/report.html` and `drift/summary.json` of the script bundle (Trigger, E2 deliverable) | logs/drift-report.html |
| Prefect run | E2 | `prefect.json` of the bundle (flow run ids and states), Prefect UI screenshot in stack mode | screenshots/prefect-run.png |
| metric comparison | E2 | `metric-comparison.csv` and `evaluation.json` of the bundle (candidate and champion on the same test set) | csv/metric-comparison.csv |
| MLflow version | E2 | `mlflow.json` of the bundle (alias and versions before and after), MLflow UI screenshot in stack mode | screenshots/mlflow-version.png |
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
