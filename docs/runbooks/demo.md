# Runbook: resettable demonstration environment

## Purpose

Bring the ChronosML demonstration environment back to a known clean state, then run the three demonstration scenarios in a documented order, so an evaluator can replay the demo without undocumented manual steps (project.txt section 6, evidence pack). The helper script `infrastructure/scripts/demo.ps1` does the reset for both targets: Docker Compose (`-Target compose`) and the local Kind cluster with ArgoCD (`-Target kind`). Everything runs on simulated data. This runbook records no measurement: every number stays `TODO(measure)` until a real run fills it in (see `docs/evidence/README.md`).

## Prerequisites

- Windows PowerShell 5.1 or PowerShell 7, started from any directory (the script changes to the repository root).
- Compose target: Docker with Compose v2 and a `.env` copied from `.env.example` (`Copy-Item .env.example .env`). For the real stack run `.\infrastructure\scripts\compose.ps1 -Action init` once (SYNTHETIC dataset `data/creditcard.csv` and a model artifact in the volume `chronosml_models`; see [local-compose.md](local-compose.md)). To test the platform alone add `-Stubs` to use the E1 stubs of `infrastructure/stubs/` (no `init` needed).
- Kind target: `kind`, `kubectl`, the `argocd` CLI, and Terraform when `-UseTerraform` is used. `infrastructure/scripts/kind.ps1` only creates the cluster and namespaces. ArgoCD, Argo Rollouts and KEDA come from Terraform (`-UseTerraform`), see [deploy.md](deploy.md) and [kind-cluster.md](kind-cluster.md).
- Kind target: the SealedSecrets under `gitops/secrets/` are committed and pushed ([secrets.md](secrets.md)), and the repository URL in `gitops/argocd/` is set (ADR-0008).
- Scenario prerequisites:
  - Scenario 1 needs Docker and Python 3 (standard library) for `security/scenarios/scenario1.ps1` (Engineer 3 code in `security/scenarios/`; the retraining flow of the Engineer 2 code in `mlops/` runs in the runner image `mlops/runner/Dockerfile`). Its stack mode needs the Compose services of the profile `ui` and a registry without a champion (reset first). The manual CI and GitOps variant needs the Kind target.
  - Scenario 2 needs Docker and Python 3 (standard library) for `mlops/demo/scenario2.ps1` (drift detection, retraining, gated promotion: Engineer 2 code in `mlops/`, runner image `mlops/runner/Dockerfile`). Its stack mode needs the Compose services of the profile `ui`. The progressive rollout of the new champion needs the Kind target.
  - Scenario 3 uses the tooling of this repository: KEDA, k6 and the capture script. It needs the Kind target.
- Resources: 16 GB RAM recommended. Run the Compose and the Kind targets one at a time.

## Steps

### 1. Reset

Every step prints a line `<ISO 8601 UTC timestamp> [demo] <message>`. Copy these lines into the evidence log of the run.

Compose (requires `-Force`, deletes all data volumes):

```powershell
.\infrastructure\scripts\demo.ps1 -Target compose -Action reset -Stubs -Force
```

The script calls `compose.ps1 -Action reset -Ui -Force` (stack down with volumes removed, then up with the `ui` profile), waits until all services are healthy, replays `tests/fixtures/events/sample.jsonl` through the producer when `-Stubs` is given, and prints the URLs.

Kind (requires `-Force`, deletes the cluster):

```powershell
.\infrastructure\scripts\demo.ps1 -Target kind -Action reset -Force -UseTerraform
```

The script deletes and creates the cluster (`kind.ps1`, or `terraform destroy` and `terraform apply` with `-UseTerraform`), applies `gitops/argocd/project.yaml` and `gitops/argocd/root.yaml`, waits until every ArgoCD Application is `Healthy` (timeout 900 seconds), and prints the port-forward commands.

Preview any command without running it by adding `-DryRun`. Without `-Force` a reset prints a warning and exits with code 1.

### 2. Seed, status, URLs

```powershell
.\infrastructure\scripts\demo.ps1 -Target compose -Action seed -Stubs
.\infrastructure\scripts\demo.ps1 -Target compose -Action status
.\infrastructure\scripts\demo.ps1 -Target compose -Action urls
.\infrastructure\scripts\demo.ps1 -Target kind -Action status
.\infrastructure\scripts\demo.ps1 -Target kind -Action urls
```

Compose URLs (bound to 127.0.0.1): web console http://127.0.0.1:8080, Grafana http://127.0.0.1:3000, MLflow http://127.0.0.1:5000, Prefect http://127.0.0.1:4200, MinIO console http://127.0.0.1:9001, vmalert http://127.0.0.1:8880. On Kind, run the printed `kubectl port-forward` commands, one terminal each. `status` runs `docker compose ps` (Compose) or `argocd app list` and `kubectl get rollout,scaledobject -A` (Kind).

### 2b. Scenario, audit and measurement actions

`demo.ps1` also calls the delivered Engineer 2 and 3 scripts, so one entry point covers the whole demo. These actions delete nothing and need no `-Force`. `-DryRun` prints the commands of the called script and runs nothing.

| Action | Calls | Notes |
|---|---|---|
| `scenario1` | `security/scenarios/scenario1.ps1 -Mode <ScenarioMode>` | `-ScenarioMode local` (default) or `stack` |
| `scenario2` | `mlops/demo/scenario2.ps1 -Mode <ScenarioMode>` | `-ScenarioMode local` (default) or `stack` |
| `scenario3` | `python mlops/demo/scenario3_forecast.py` | offline forecast lead-time replay in the forecaster image; the KEDA run is [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md) |
| `audit` | `security/audit/run_audit.ps1` (`-Quick` for the short set) | report in `reports/security-audit/` |
| `perf` | `application/perf/measure_inference.py` and `application/perf/measure_e2e.py` | needs the real Compose stack up, see [load-tests.md](load-tests.md); report in `reports/perf/` |

```powershell
.\infrastructure\scripts\demo.ps1 -Target compose -Action scenario1 -ScenarioMode local -DryRun
.\infrastructure\scripts\demo.ps1 -Target compose -Action scenario2 -ScenarioMode local -DryRun
.\infrastructure\scripts\demo.ps1 -Target compose -Action scenario3 -DryRun
.\infrastructure\scripts\demo.ps1 -Target compose -Action audit -Quick -DryRun
.\infrastructure\scripts\demo.ps1 -Target compose -Action perf -DryRun
```

The model evaluation report of the agreed test set is produced by `models/evaluation/report.py` (see [scenario-2-progressive-model-rollout.md](scenario-2-progressive-model-rollout.md)); its template is `models/evaluation/REPORT_TEMPLATE.md`. All output goes to `reports/` (gitignored). Every number is computed by the run, never committed.

### 3. Scenario run order

Reset before each scenario so the runs do not influence each other. For each run pick a test ID (`SC1-YYYYMMDD-nn`, `SC2-...`, `SC3-...`) and copy the evidence template into the run folder.

| Order | Scenario | Needs | Runbook | Evidence template |
|---|---|---|---|---|
| 1 | Scenario 1: block a model built from poisoned data | Docker (local mode) or the Compose stack with profile `ui` and a clean registry (stack mode); Kind target for the manual CI and GitOps variant | [scenario-1-blocked-release.md](scenario-1-blocked-release.md), script `security/scenarios/scenario1.ps1`; check the active model with [inspect.md](inspect.md) | [scenario-1-poisoned-data.md](../evidence/scenario-1-poisoned-data.md) |
| 2 | Scenario 2: drift detection and retraining | Docker (local mode) or the Compose stack with profile `ui` (stack mode); Kind target for the canary rollout | [scenario-2-progressive-model-rollout.md](scenario-2-progressive-model-rollout.md), script `mlops/demo/scenario2.ps1`; rollback with [upgrade-rollback.md](upgrade-rollback.md) | [scenario-2-drift-retraining.md](../evidence/scenario-2-drift-retraining.md) |
| 3 | Scenario 3: overload forecast and proactive autoscaling | Kind target, KEDA, forecaster, k6 | [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md), with [load-tests.md](load-tests.md) | [scenario-3-predictive-scaling.md](../evidence/scenario-3-predictive-scaling.md) |

Optional resilience run after scenario 3: [chaos.md](chaos.md), test namespace only. Final security audit after the three scenarios: `security/audit/run_audit.ps1` (see `security/audit/README.md`), report in `reports/security-audit/`.

Scenario 1 commands (SYNTHETIC data, every number computed during the run, evidence in `reports/scenarios/SC1-YYYYMMDD-NN/`):

```powershell
# print the commands, run nothing
.\security\scenarios\scenario1.ps1 -Mode local -DryRun
# local mode: SQLite MLflow served by 'mlflow server' in the runner image, ephemeral Prefect, a pinned VictoriaMetrics container (Docker only)
.\security\scenarios\scenario1.ps1 -Mode local
# stack mode: MLflow, Prefect, VictoriaMetrics, vmalert and inference-api of the Compose stack (profile ui), registry without a champion
docker compose --profile ui up -d --wait mlflow prefect victoriametrics
.\security\scenarios\scenario1.ps1 -Mode stack
# check the evidence of a run again
python security/scenarios/check_expected.py reports/scenarios/SC1-YYYYMMDD-NN
```

The exit code is 0 when the evidence matches `security/scenarios/expected/scenario1.expected.json`: the cleanlab gate blocked the poisoned data, the decision is `blocked`, the champion alias and the active model version are unchanged, the provenance of the active model verifies, and `chronosml_promotion_blocked_total{gate="cleanlab"}` reached VictoriaMetrics (alert `PromotionBlocked`, see [alerts.md](../observability/alerts.md#promotionblocked)). The manual CI and GitOps variant is described in [scenario-1-blocked-release.md](scenario-1-blocked-release.md).

Scenario 2 commands (SYNTHETIC data, every number computed during the run, evidence in `reports/scenarios/SC2-YYYYMMDD-NN/`):

```powershell
# print the commands, run nothing
.\mlops\demo\scenario2.ps1 -Mode local -DryRun
# local mode: SQLite MLflow, ephemeral Prefect, a pinned VictoriaMetrics container (Docker only)
.\mlops\demo\scenario2.ps1 -Mode local
# stack mode: MLflow, Prefect and VictoriaMetrics of the Compose stack (profile ui)
docker compose --profile ui up -d --wait mlflow prefect victoriametrics
.\mlops\demo\scenario2.ps1 -Mode stack
# check the evidence of a run again
python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN
```

The exit code is 0 when the evidence matches `mlops/demo/expected/scenario2.expected.json`. When the decision is `promoted`, roll the inference API onto the new champion with `docker compose up -d --force-recreate inference-api` (Compose) or the Argo Rollouts procedure of [scenario-2-progressive-model-rollout.md](scenario-2-progressive-model-rollout.md) (Kind).

### 4. Time budget

Measured on 2026-12-24 on one laptop (15.7 GiB of RAM, 7.6 GiB for Docker). The evidence is in [evidence/runs](../evidence/README.md).

| Phase | Duration |
|---|---|
| Reset, Compose | TODO(measure) |
| First Kind deployment, with the download of the images | 13 min from the ArgoCD bootstrap to 8 healthy applications |
| Scenario 1, Compose / Kind | 1 min 24 s / 1 min 9 s |
| Scenario 2, drift to promotion, Compose / Kind | 37 s / 47 s |
| Scenario 2, canary of the new model on Kind | 4 min |
| Scenario 3, one run on Kind | 10 min of traffic, after about 5 min to come back to one replica |

For a live demonstration, deploy Kind before the session and wait until every application is healthy. Run scenario 3 once before the session: the forecaster needs 30 minutes of history to use ARIMA.

## Verification

- Compose: `demo.ps1 -Target compose -Action status` shows all services `healthy`. Grafana lists the four dashboards ([inspect.md](inspect.md)).
- Kind: `demo.ps1 -Target kind -Action status` shows every Application `Synced` and `Healthy`, and the rollouts and scaled objects.
- `python -m pytest tests/repo/test_t043_demo.py` checks the script with `-DryRun` only. It does not start Docker or a cluster. `python -m pytest tests/repo/test_t095_docs_integration.py` checks that every script named in the runbooks exists, answers `--help` or `-DryRun`. A real reset is a manual step and its timestamped output is the evidence.

## Abort or rollback

- Stop a reset with Ctrl+C. The environment is then in an undefined state: run the reset again.
- A reset has no undo. Data of the previous run is gone, so export the evidence before resetting.
- Recover a single failed component without a full reset with [recover.md](recover.md). Roll back a release with [upgrade-rollback.md](upgrade-rollback.md).
- Stop the Compose stack and keep the data: `docker compose down`. Stop the Kind cluster: `.\infrastructure\scripts\kind.ps1 -Action delete`.

## Evidence

Save the timestamped `[demo]` lines of each reset next to the scenario evidence, with the test ID, the date in UTC and the hardware. Evidence of real runs goes to `docs/evidence/`. Fields not measured stay `TODO(measure)`.
