# chronosml-service chart

Generic chart for the ChronosML services (see `values.yaml` and docs/CONTRACT.md).

## KEDA predictive scaling (T-034)

With `keda.enabled: true` (set for inference-api in `gitops/envs/local/values-inference-api.yaml`) the chart renders a `keda.sh/v1alpha1` ScaledObject. Its `scaleTargetRef` is the Rollout (`argoproj.io/v1alpha1`) when `rollout.enabled`, otherwise the Deployment. The Rollout or Deployment then omits `spec.replicas`, so KEDA owns the replica count.

| Value | Default | Meaning |
|---|---|---|
| `keda.minReplicas` / `keda.maxReplicas` | 1 / 4 | Scaling bounds (CONTRACT section 4). |
| `keda.pollingInterval` | 15 | Seconds between trigger evaluations. |
| `keda.cooldownPeriod` | 120 | Assumption, not fixed by the contract. Seconds before scaling to the minimum. |
| `keda.serverAddress` | VictoriaMetrics in `chronosml-obs` | Prometheus-compatible query endpoint. |
| `keda.forecast.enabled` | true | `false` renders only the lag trigger (reactive-only comparison run). |
| `keda.forecast.targetPerReplica` | 100 | Events per second per replica. |
| `keda.forecast.staleAfterSeconds` | 120 | Maximum age of the forecast. |
| `keda.lag.threshold` | 100 | Assumption: consumer lag per replica. To be tuned after measurement. |

Triggers (KEDA uses the maximum of the per-trigger replica counts):

1. `forecast`: `max(chronosml_forecast_requests_per_second{horizon="5m"} >= 0) and on() ((time() - max(chronosml_forecast_timestamp_seconds)) <= 120)`. The result is empty when the forecast is stale (older than 120 s), missing, negative or NaN. With `ignoreNullValues: "true"` an empty result counts as 0 for this trigger.
2. `lag`: `max(chronosml_consumer_lag{topic="transactions",group="inference-api"})`. This reactive signal drives scaling whenever the forecast is stale or invalid.

Live scaling behaviour needs a cluster with KEDA and is verified manually (scenario-3 runbook and evidence in `docs/evidence/scenario-3-predictive-scaling.md`). The chart tests only check the rendered manifests.

## Dataset volume (producer)

With `datasetInit.enabled: true` (set in `gitops/envs/local/values-producer.yaml`) an init container copies `datasetInit.object` from MinIO to an `emptyDir` mounted at the directory of `DATASET_PATH`. The service container mounts it read-only. The dataset (about 30 MB synthetic, 150 MB for the public one) is far above the 1 MiB limit of a ConfigMap, and it must not be in Git or in the image.

Upload the object once per cluster, after the `chronosml-data` application is healthy:

```powershell
.\infrastructure\scripts\upload-dataset.ps1 -KubeContext kind-chronosml
```

Until the object exists the init container fails and Kubernetes retries it, so the producer pod stays in `Init` and starts by itself after the upload.
