# Runbook: inspect

## Purpose

Check that ChronosML is healthy and find out what it is doing: health and readiness, logs, Grafana dashboards, alerts, ArgoCD and Argo Rollouts status, the PostgreSQL decisions and the active model version. It supports NF-05 (traceability) and the inspection part of the final handover.

## Prerequisites

- A running stack, from [deploy.md](deploy.md) (Compose or Kind).
- Compose: Docker Compose v2, `.env` present. Grafana needs `--profile ui`.
- Kind: `kubectl`, `argocd` CLI, the `kubectl argo rollouts` plugin, and port-forwards for the UIs you want to open (below).
- The inference API, the producer and the forecaster are built from `application/`. The E1 stubs (`infrastructure/stubs/`) answer the same endpoints for platform tests. The decisions table comes from `application/db/init.sql` (the fixture `tests/fixtures/db/init.sql` is used by the stub stack).

## Steps

### 0. Web console

The [web console](../../application/console/README.md) shows the state of the services, the current alerts with the action to take, and every decision. Compose: `docker compose --profile ui up -d`, then open http://localhost:8080. Kind: `kubectl port-forward -n chronosml-app svc/console 8080:8080`. The next steps give the same information, and more, on the command line.

### 1. Health and readiness

`/health` answers when the process is alive. `/ready` answers 200 only when the model is loaded and PostgreSQL and Redpanda are reachable, otherwise 503 (CONTRACT section 2).

Compose:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
curl -fsS http://127.0.0.1:8001/health
curl -fsS http://127.0.0.1:8002/health
curl -fsS http://127.0.0.1:8428/health
```

Kind:

```bash
kubectl get pods -A
kubectl port-forward -n chronosml-app svc/inference-api 8000:8000
curl -fsS http://127.0.0.1:8000/ready
```

### 2. Logs

Compose:

```bash
docker compose logs --tail 200 inference-api
docker compose logs -f producer
```

Kind (each service has its own namespace, see [kind-cluster.md](kind-cluster.md)):

```bash
kubectl logs -n chronosml-app deploy/producer --tail 200
kubectl logs -n chronosml-data statefulset/redpanda --tail 200
kubectl logs -n chronosml-data statefulset/postgres --tail 200
```

The inference API runs as an Argo Rollout, so select its pods by label: `kubectl logs -n chronosml-app -l app=inference-api --tail 200`.

### 3. Grafana dashboards

Compose: `docker compose --profile ui up -d`, then open http://localhost:3000 (admin password `GRAFANA_ADMIN_PASSWORD` from `.env`). Kind: `kubectl port-forward -n chronosml-obs svc/grafana 3000:3000`.

The four provisioned dashboards (`observability/grafana/dashboards/`), opened by uid at `http://localhost:3000/d/<uid>`:

| Dashboard | Grafana uid | Shows |
|---|---|---|
| Platform | uid `chronosml-platform` | service health, transaction volume, prediction distribution, latency |
| ML lifecycle | uid `chronosml-ml-lifecycle` | model version and ML lifecycle signals |
| Predictive autoscaling | uid `chronosml-autoscaling` | forecast, forecast age, consumer lag, ready pods, latency percentiles |
| Container resources | uid `chronosml-resources` | CPU and memory per pod and namespace (Kind only; use `docker stats` on Compose) |

Set the time range explicitly and keep the UTC range visible when taking a screenshot.

### 4. Alerts (vmalert)

`vmalert` evaluates `observability/alerts/chronosml-rules.yml` every 15 s and stores `ALERTS` series in VictoriaMetrics (ADR-0012). Notifications are dropped, so nobody is paged: you must look.

Compose: vmalert listens on http://localhost:8880. Kind: `kubectl port-forward -n chronosml-obs svc/vmalert 8880:8880`.

```bash
curl -s http://localhost:8880/api/v1/alerts
curl -s http://localhost:8880/api/v1/rules
```

Firing alerts as a query (Grafana Explore or `http://localhost:8428/vmui`): `ALERTS{alertstate="firing"}`.

| Alert | First check |
|---|---|
| `ChronosmlTargetDown` | `docker compose ps`, then the logs of the service in the `service` label |
| `ModelInfoMissing` | `/ready` and the inference-api logs; see section 7 |
| `InferenceHighErrorRate` | inference-api logs, `chronosml_errors_total` by `type` |
| `InferenceLatencyP99AboveObjective` | CPU use, dashboard uid `chronosml-platform`; an objective, not an outage |
| `ConsumerLagHigh` | the consumer lag backlog procedure in [recover.md](recover.md) |
| `DeadLetterEventsIncreasing` | DLQ inspection in [recover.md](recover.md) |
| `ForecastStale` | forecaster logs; scaling falls back to lag ([scale.md](scale.md)) |
| `ForecastInvalid` | forecaster logs; the value is ignored by KEDA |
| `DriftDetected` | last drift report of `mlops/drift`; a retraining candidate, see [../observability/alerts.md](../observability/alerts.md) |
| `DataQualityAlert` | last drift report; broken input must not trigger retraining, see [../observability/alerts.md](../observability/alerts.md) |
| `ModelPerformanceDegraded` | summary of `mlops/monitoring/performance.py` for the `model_version` label; see [../observability/alerts.md](../observability/alerts.md) |
| `DriftMonitorStale` | the drift run is not scheduled or failing (Prefect); see [../observability/alerts.md](../observability/alerts.md) |
| `PromotionBlocked` | which `gate` label fired, then the pipeline log of the blocked run (`reports/scenarios/SC1-*/pipeline.log` in the scenario 1 demo); the champion must be unchanged, see [scenario-1-blocked-release.md](scenario-1-blocked-release.md) and [../observability/alerts.md](../observability/alerts.md) |

To inspect `PromotionBlocked`, look at the vmalert rule and its firing state, then read the counter by gate:

```bash
curl -s http://localhost:8880/api/v1/rules
curl -s http://localhost:8428/api/v1/query --data-urlencode 'query=ALERTS{alertname="PromotionBlocked",alertstate="firing"}'
curl -s http://localhost:8428/api/v1/query --data-urlencode 'query=chronosml_promotion_blocked_total'
```

The alert resolves by itself about one hour after the last block (thresholds and tuning: [../observability/alerts.md](../observability/alerts.md)).

Each rule has a section in [../observability/alerts.md](../observability/alerts.md) with thresholds and tuning. Every threshold there is an initial assumption.

### 5. ArgoCD and Argo Rollouts (Kind only)

```bash
argocd app list
argocd app get chronosml-inference-api
argocd app history chronosml-inference-api
kubectl argo rollouts get rollout inference-api -n chronosml-app
```

Expected after a good release: every application `Synced` and `Healthy`, rollout `Healthy` at 100 percent. `Degraded` after an aborted canary is described in [upgrade-rollback.md](upgrade-rollback.md). The KEDA object: `kubectl get scaledobject inference-api -n chronosml-app`.

### 6. PostgreSQL decisions

Every decision is stored with the model version that produced it (CONTRACT section 6). Count decisions per model version:

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select model_version, count(*) from decisions group by 1"'
```

Kind:

```bash
kubectl exec -n chronosml-data postgres-0 -- sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select model_version, count(*) from decisions group by 1"'
```

During a model rollout you expect two versions with growing counts, then only the new one. The table `decisions` is created by `application/db/init.sql` (CONTRACT section 6). Retention is open: nothing is deleted.

### 7. Active model version

Three independent sources must agree:

- The `model_version` field of `/ready` (and the `X-Model-Version` response header):

  ```bash
  curl -fsS http://127.0.0.1:8000/ready
  ```

- The gauge `chronosml_model_info` (always 1, labels `model_name`, `model_version`, `model_sha256`). Query it in VictoriaMetrics:

  ```bash
  curl -s http://127.0.0.1:8428/api/v1/query --data-urlencode 'query=chronosml_model_info'
  ```

- The decisions table (section 6): the version with the newest `created_at`.

A mismatch means a pod still serves the old model (rollout in progress) or the scrape is stale. The MLflow alias `champion` is owned by E2 and is not changed by this runbook ([upgrade-rollback.md](upgrade-rollback.md), section "Model rollback").

### 8. Metrics endpoints directly

```bash
curl -s http://127.0.0.1:8000/metrics
curl -s http://127.0.0.1:8428/targets
```

## Verification

The stack is healthy when all of these hold:

- `docker compose ps` shows every service `healthy`, or `argocd app list` shows `Synced` and `Healthy`.
- `/ready` answers 200 with a `model_version`.
- `ALERTS{alertstate="firing"}` returns no series, or you know why each one fires.
- The decisions count grows between two runs of the query in section 6 while the producer runs.
- `model_version` agrees across `/ready`, `chronosml_model_info` and the decisions table.

## Abort or rollback

Inspection is read-only. Port-forwards end with Ctrl+C. Do not run `kubectl delete` or `docker compose down -v` while investigating: the data and the logs are the evidence. If an inspection reveals a failure, continue with [recover.md](recover.md), or with [upgrade-rollback.md](upgrade-rollback.md) for a bad release.

## Evidence

Fill after a real inspection (see `docs/evidence/README.md`). Do not paste estimated values.

| Item | Value |
|---|---|
| Operator and time (UTC) | `<OPERATOR>`, `<TIMESTAMPS_UTC>` |
| `/ready` output | `<READY_OUTPUT>` |
| Decisions per model version | `<DECISIONS_QUERY_OUTPUT>` |
| Firing alerts at the time | `<ALERTS_OUTPUT>` |
| Grafana screenshots (UTC range visible) | `<SCREENSHOT_REFERENCES>` |
| ArgoCD and rollout output | `<ARGOCD_OUTPUT_REFERENCE>` |
