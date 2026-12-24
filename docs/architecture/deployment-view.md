# Deployment view

Sources: project.txt sections 3, 4 and 11; CONTRACT.md sections 1 and 8; ADR-0001 (Kind), ADR-0011 (chronosml-test), ADR-0012 (vmalert). Constants used by tests are in `tests/_lib/platform.py`.

## 1. Docker Compose MVP view

The first increment runs locally with Docker Compose on one bridge network named `chronosml`. Services reach each other by name and contract port (for example `redpanda:9092`).

Minimum MVP path (project.txt section 4): `producer` -> `redpanda` -> `inference-api` -> `postgres`, with `victoriametrics` scraping `/metrics` of the custom services.

```text
producer:8001 --> redpanda:9092 --> inference-api:8000 --> postgres:5432
                                          |
              victoriametrics:8428 <-- scrapes /metrics
```

Services and ports (CONTRACT section 1): producer 8001, inference-api 8000, forecaster 8002, redpanda 9092 and 9644, postgres 5432, minio 9000 and 9001, mlflow 5000, prefect 4200, victoriametrics 8428, grafana 3000.

Named volumes:

| Volume | Used by |
|---|---|
| postgres-data | postgres |
| redpanda-data | redpanda |
| minio-data | minio |
| vm-data | victoriametrics |
| grafana-data | grafana |
| models | inference-api (read-only, `MODEL_PATH=/models/model.json`) |

Compose profile `ui`: the UIs `console`, `mlflow`, `prefect` and `grafana` start only with `docker compose --profile ui up` (CONTRACT section 1 rules). The default profile runs the MVP path without them.

## 2. Kubernetes view on Kind

The cluster is a local Kind cluster (ADR-0001). Components are separated by namespace (CONTRACT section 8 rule 8).

| Service | Namespace | Kind | Exposed port |
|---|---|---|---|
| producer | chronosml-app | Deployment | 8001 |
| inference-api | chronosml-app | Deployment | 8000 |
| forecaster | chronosml-app | Deployment | 8002 |
| redpanda | chronosml-data | StatefulSet | 9092, 9644 |
| postgres | chronosml-data | StatefulSet | 5432 |
| minio | chronosml-data | StatefulSet | 9000, 9001 |
| mlflow | chronosml-mlops | Deployment | 5000 |
| prefect | chronosml-mlops | Deployment | 4200 |
| victoriametrics | chronosml-obs | StatefulSet | 8428 |
| grafana | chronosml-obs | Deployment | 3000 |
| vmalert | chronosml-obs | Deployment | 8880 |
| console | chronosml-app | Deployment | 8080 |

`vmalert` is an E1 proposal (ADR-0012, not yet in CONTRACT section 1). Its port 8880 is the vmalert default, an assumption that stays configurable. `console` is the web interface, also a proposal (ADR-0021, 0.25 CPU / 256 MiB).

Add-ons and their namespaces:

| Add-on | Namespace |
|---|---|
| argocd | argocd |
| argo-rollouts | argo-rollouts |
| keda | keda |
| sealed-secrets | kube-system |
| chaos-mesh | chaos-mesh |

Chaos test namespace: `chronosml-test` (ADR-0011, proposed, not in CONTRACT section 8.8 yet). Chaos Mesh experiments are limited to this namespace and never target the four contract namespaces.

## 3. Delivery flow

Source: project.txt section 4 (delivery / security flow).

```mermaid
flowchart LR
    A[Git commit] --> B[GitHub Actions]
    B --> C[Semgrep scan]
    C --> D[Image build]
    D --> E[Trivy scan]
    E --> F[ML checks: Cleanlab, ModelScan]
    F --> G[Cosign signing]
    G --> H[Manifest update]
    H --> I[ArgoCD sync]
    I --> J[Argo Rollouts canary]
```

A failed check stops the later steps, so the last validated version keeps running.

## 4. Resource budget

Copied from CONTRACT section 8 (limits for Compose and Kubernetes).

| Service | CPU limit | Memory limit |
|---|---|---|
| producer | 0.25 | 256 MiB |
| inference-api (per replica, max 4) | 1.0 | 768 MiB |
| forecaster | 0.5 | 512 MiB |
| redpanda | 1.0 | 1 GiB |
| postgres | 0.5 | 512 MiB |
| minio | 0.5 | 512 MiB |
| mlflow | 0.5 | 768 MiB |
| prefect | 0.5 | 1 GiB |
| victoriametrics | 0.5 | 512 MiB |
| grafana | 0.5 | 512 MiB |

Total with 4 inference replicas: about 8.6 GiB (the contract figure; the table rows sum to 8704 MiB). The target machine is a 16 GB laptop, so the remainder is left for Kubernetes, ArgoCD, KEDA and Chaos Mesh.

Notes:
- `vmalert` adds 0.1 CPU / 128 MiB if ADR-0012 is accepted. It is not included in the contract total.
- Budgets for the add-ons (ArgoCD, Argo Rollouts, KEDA, Sealed Secrets, Chaos Mesh) are set in Sprint 3.

## 5. Progressive deployment order

To fit a 16 GB laptop (project.txt section 11), components are deployed in stages and unused ones are stopped:

1. data: redpanda, postgres, minio
2. app: producer, inference-api, forecaster
3. obs: victoriametrics, vmalert, grafana
4. mlops: mlflow, prefect
5. add-ons: argocd, argo-rollouts, keda, sealed-secrets, chaos-mesh

Each stage starts only after the previous one is healthy. Heavy UIs stay disabled outside demos.
