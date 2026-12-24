# Runbook: chaos experiments (Chaos Mesh, test namespace)

Experiments are bounded and recoverable, and run only in `chronosml-test` (ADR-0011, project.txt section 11). Real runs are manual. Never fill the evidence report with values that were not measured.

## Prerequisites

- Kind cluster running ([kind-cluster.md](kind-cluster.md)) with namespaces applied. `chronosml-test` must carry the annotation `chaos-mesh.org/inject=enabled`:

  ```bash
  kubectl get namespace chronosml-test -o jsonpath='{.metadata.annotations}'
  ```

- Chaos Mesh installed: apply Terraform with `enable_chaos_mesh=true` (`terraform apply -var enable_chaos_mesh=true` in `infrastructure/terraform`).
- Test release of inference-api deployed in `chronosml-test` from `gitops/envs/test/values-inference-api.yaml` (2 replicas, Rollout and KEDA disabled), with its Secrets and the data services reachable. It uses its own Kafka topic and consumer group, so the experiments do not disturb the application:

  ```bash
  kubectl exec -n chronosml-data redpanda-0 -- rpk topic create transactions.test -p 1 -r 1
  helm upgrade --install inference-api infrastructure/helm/chronosml-service \
    --namespace chronosml-test -f gitops/envs/test/values-inference-api.yaml
  ```

## Steady-state checks

Before each experiment, confirm:

```bash
kubectl get pods -n chronosml-test -l app=inference-api
kubectl get deployment inference-api -n chronosml-test
```

Both pods are `Running` and `READY 1/1`. In Grafana (`docker compose --profile ui` or the chronosml-obs Grafana), note the platform dashboard values for request rate, error rate and latency p50/p95/p99. Record the start time (UTC).

## Run

```bash
kubectl apply -f infrastructure/chaos/network-delay.yaml
# or
kubectl apply -f infrastructure/chaos/pod-kill.yaml
```

Run one experiment at a time.

## Observe

```bash
kubectl get networkchaos -n chronosml-test
kubectl get podchaos -n chronosml-test
kubectl get pods -n chronosml-test -l app=inference-api -w
```

Watch the Grafana dashboards (chronosml-platform: latency, errors, request rate). The network delay ends by itself after 5 minutes.

## Abort

```bash
kubectl delete -f infrastructure/chaos/network-delay.yaml
kubectl delete -f infrastructure/chaos/pod-kill.yaml
```

Deleting the object removes the injected fault immediately.

## Recovery verification

- `kubectl get networkchaos,podchaos -n chronosml-test` shows no active experiment (or only completed ones).
- `kubectl get pods -n chronosml-test -l app=inference-api` shows 2 pods `Running` and ready.
- Grafana latency and error rate are back to the steady-state values. Record the recovery time (UTC).

## Evidence capture

Copy the template sections of [docs/evidence/chaos-experiment-report.md](../evidence/chaos-experiment-report.md) and fill them from the real run: test ID, start and end times, hardware, Chaos Mesh version, manifest used, observed latency percentiles, error rate, pass criteria defined before the run, recovery time, commands, verdict. Add Grafana screenshots and `kubectl` output. Leave `NOT RUN` as the verdict if no real run took place.
