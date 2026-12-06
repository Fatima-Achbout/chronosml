# chronosml-mlops chart

MLOps runtime for namespace `chronosml-mlops` (CONTRACT sections 1, 3, 7, 8). Owner: Engineer 1 (runtime). MLflow and Prefect content (experiments, flows, DVC remote) belongs to Engineer 2.

| Object | Port | Probe | Limits (CONTRACT section 8) |
|---|---|---|---|
| Deployment and Service `mlflow` | 5000 | `GET /health` | 0.5 CPU / 768 MiB |
| Deployment and Service `prefect` | 4200 | `GET /api/health` | 0.5 CPU / 1 GiB |

## Images

- `mlflow`: built from `infrastructure/images/mlflow`, `ghcr.io/CHANGE_ME_OWNER/chronosml-mlflow`. `mlflow.image.tag` is required (empty fails the render, `latest` is refused). The CI deploy job writes the Git short SHA.
- `prefect`: `prefecthq/prefect:3.1.5-python3.12`, the same image as `docker-compose.yml`.

## Credentials

No Secret is rendered and no password is in the chart. Both pods read existing Secrets (Sealed Secrets in Git): `chronosml-postgres` (`POSTGRES_USER`, `POSTGRES_PASSWORD`) and `chronosml-minio` (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`). Names are configurable with `postgres.existingSecret` and `minio.existingSecret`. A password with URL-reserved characters must be percent-encoded in the Secret, because it is placed in a connection URL.

## Runtime-only settings (not CONTRACT variables)

- MLflow container arguments `--backend-store-uri=postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@$(POSTGRES_HOST):$(POSTGRES_PORT)/mlflow` and `--artifacts-destination=s3://mlflow`. Kubernetes expands `$(VAR)` from the pod env, so the password stays in the Secret.
- Prefect `PREFECT_API_DATABASE_CONNECTION_URL`, built the same way for database `prefect`.
- Prefect `HOME`, `PREFECT_HOME`, `PREFECT_UI_STATIC_DIRECTORY`: point to `/tmp` because the root filesystem is read-only (same as Compose).

## Security context and exceptions

Both pods run non-root (uid 10001), with a read-only root filesystem, all capabilities dropped, `RuntimeDefault` seccomp, no privilege escalation and no ServiceAccount token. Writable space is an `emptyDir` on `/tmp`. No exception is needed. The Prefect image runs as root by default; the chart forces uid 10001 like Compose does, and the `HOME`/`PREFECT_*` paths above make that work.

## Disabling heavy UIs

`mlflow.enabled=false` or `prefect.enabled=false` removes every object of that component (Service and Deployment). With ArgoCD auto-prune the objects are deleted at the next sync.

## Manual verification (needs a cluster)

Not verified by the static tests: pod start, `/health` and `/api/health` answers in the cluster, and an MLflow run reaching MinIO. After ArgoCD syncs `chronosml-mlops`, check `kubectl -n chronosml-mlops get pods` (both Ready), `kubectl -n chronosml-mlops port-forward svc/mlflow 5000:5000` then `GET /health`, and the same for `svc/prefect 4200:4200` with `GET /api/health`. Evidence: `<TO FILL: kubectl -n chronosml-mlops get pods output, date, operator>`.
