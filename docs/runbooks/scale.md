# Runbook: scale

## Purpose

Understand and control the replica count of `inference-api` on Kubernetes: the KEDA bounds, the forecast and lag triggers, how to switch the forecast trigger through GitOps, and how to override the replica count by hand and revert it. For the measured comparison of reactive and forecast-assisted scaling, see [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md). Scaling is Kubernetes only: Compose runs one instance of each service.

## Prerequisites

- A Kind cluster with KEDA and the observability stack, deployed through [deploy.md](deploy.md) (`kubectl get pods -n keda`).
- `inference-api` deployed with `keda.enabled=true` (set in `gitops/envs/local/values-inference-api.yaml`).
- A forecast signal for the forecast trigger: the real forecaster (`application/forecaster`, E2 deliverable) or the E1 stub `infrastructure/stubs/forecaster`. A stub in schedule mode is a scripted signal, not a prediction.
- Rights to push to the GitOps branch, since the desired state lives in Git.

## Steps

### How scaling works

The chart `infrastructure/helm/chronosml-service` renders a KEDA ScaledObject (`infrastructure/helm/chronosml-service/templates/scaledobject.yaml`) that targets the Rollout `inference-api`. KEDA scales on the maximum of its triggers:

| Setting | Value | Where |
|---|---|---|
| Replica bounds | min 1, max 4 | `keda.minReplicas`, `keda.maxReplicas` in `infrastructure/helm/chronosml-service/values.yaml` |
| Polling interval | 15 s | `keda.pollingInterval` |
| Cooldown | 120 s (assumption, tune after measurement) | `keda.cooldownPeriod` |
| Trigger `forecast` | `chronosml_forecast_requests_per_second{horizon="5m"}`, 100 requests per second per replica, ignored when older than 120 s, negative or missing | `keda.forecast.*` |
| Trigger `lag` | `chronosml_consumer_lag{topic="transactions",group="inference-api"}`, 100 messages per replica (assumption) | `keda.lag.threshold` |

The maximum of 4 replicas matches the memory budget of CONTRACT section 8 and the Kind sizing in [kind-cluster.md](kind-cluster.md). Do not raise it without re-checking that budget. When the forecast is stale, missing or invalid, it contributes nothing and the lag trigger alone decides (reactive fallback).

Check the current state:

```bash
kubectl get scaledobject inference-api -n chronosml-app
kubectl get scaledobject inference-api -n chronosml-app -o jsonpath='{.spec.triggers[*].name}'
kubectl get pods -n chronosml-app -l app=inference-api
```

Two triggers (`forecast lag`) mean forecast-assisted mode. One (`lag`) means reactive mode. The dashboard with uid `chronosml-autoscaling` shows the forecast, its age, the lag and the ready pods.

### Toggle the forecast trigger through GitOps

1. Edit `gitops/envs/local/values-inference-api.yaml` and set `keda.forecast.enabled` to `false` (reactive) or `true` (forecast-assisted).
2. Commit with a message that states the reason, push through the normal review rules.
3. ArgoCD syncs `chronosml-inference-api`. Confirm:

   ```bash
   argocd app get chronosml-inference-api
   kubectl get scaledobject inference-api -n chronosml-app -o jsonpath='{.spec.triggers[*].name}'
   ```

4. Wait until the replica count settles at `keda.minReplicas`.

Do not use `helm upgrade` against the cluster for anything else than a throwaway experiment: ArgoCD would revert it, and Git must stay the source of truth. Tuning values (`keda.minReplicas`, `keda.maxReplicas`, `keda.forecast.targetPerReplica`, `keda.lag.threshold`) are changed the same way, in the same values file.

### E3 verification

Before a redeployment or a scale-out change (a values edit of `keda.*` or a new image tag), run the E3 deliverable `security/deploy/verify_release.py` from the repository root. It checks that the image signatures verify, that every pod template keeps one image per container role so adding replicas never changes the image, that the KEDA bounds stay min 1 / max 4, and that secret references are unchanged and hold no literal values. Exit 0 verified, 1 blocked, 2 error. Do not push on 1 or 2.

```bash
python security/deploy/verify_release.py --env local --service inference-api
```

After a rollback commit, run the same command again. More detail: [upgrade-rollback.md](upgrade-rollback.md).

### Manual override

KEDA owns the replica count. A plain `kubectl scale` is overwritten at the next polling interval, so use the KEDA pause annotation to freeze the count at a chosen value. This is an emergency or test tool, not a normal operation. It has not been rehearsed in this repository, so mark the result in the evidence.

1. Choose a count within the bounds (1 to 4). Never go above 4.
2. Record the current state (replicas, annotations) in the evidence table.
3. Pause autoscaling at that count:

   ```bash
   kubectl annotate scaledobject inference-api -n chronosml-app autoscaling.keda.sh/paused-replicas="3" --overwrite
   ```

4. Check that the Rollout runs the requested number of pods:

   ```bash
   kubectl argo rollouts get rollout inference-api -n chronosml-app
   ```

5. Check that ArgoCD does not report the application as `OutOfSync` because of the annotation (`argocd app get chronosml-inference-api`). If it does, stop and use the GitOps route (change `keda.minReplicas` and `keda.maxReplicas` in the values file) instead of the annotation.

### Revert the override

1. Remove the annotation, which gives control back to KEDA:

   ```bash
   kubectl annotate scaledobject inference-api -n chronosml-app autoscaling.keda.sh/paused-replicas-
   ```

2. Check that the annotation is gone and that the replica count follows the triggers again (it returns to `keda.minReplicas` after the cooldown when there is no load):

   ```bash
   kubectl get scaledobject inference-api -n chronosml-app -o jsonpath='{.metadata.annotations}'
   kubectl get pods -n chronosml-app -l app=inference-api
   ```

3. Never leave an override in place at the end of a session. A paused ScaledObject ignores both triggers, including the lag fallback.

## Verification

- `kubectl get scaledobject inference-api -n chronosml-app` shows `READY=True` and the expected `MIN` and `MAX` (1 and 4).
- The trigger names match the intended mode.
- The ready pod count stays between 1 and 4 on the dashboard with uid `chronosml-autoscaling`.
- After a revert, the annotation `autoscaling.keda.sh/paused-replicas` is absent.
- The alert `ForecastStale` is inactive in forecast-assisted mode, or you know that the lag trigger is in charge.

If the replica count never changes, run `kubectl describe scaledobject inference-api -n chronosml-app` and read the KEDA operator logs (`kubectl logs -n keda -l app.kubernetes.io/name=keda-operator`).

## Abort or rollback

- Toggle: revert the Git commit (`git revert <commit>`), push, let ArgoCD sync.
- Override: follow "Revert the override" above.
- Do not scale the Redpanda, PostgreSQL or MinIO StatefulSets: they are single-node by design.

## Evidence

Fill after a real run. Scaling claims need measured data (project.txt section 11); never estimate. For a measured comparison use [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md).

| Item | Value |
|---|---|
| Operator and time (UTC) | `<OPERATOR>`, `<TIMESTAMPS_UTC>` |
| Mode before and after (trigger names) | `<TRIGGERS_BEFORE_AFTER>` |
| Git commit of the toggle | `<GIT_COMMIT>` |
| Override value and reason | `<OVERRIDE_VALUE_AND_REASON>` |
| `kubectl get scaledobject` output before, during, after | `<SCALEDOBJECT_OUTPUT_REFERENCE>` |
| Ready pods graph (UTC range visible) | `<SCREENSHOT_REFERENCE>` |
