# chronosml-mlops chart

MLOps runtime for namespace `chronosml-mlops` (CONTRACT sections 1, 3, 7, 8). Owner: Engineer 1 (runtime). MLflow and Prefect content (experiments, flows, DVC remote) belongs to Engineer 2.

| Object | Port | Probe | Limits (CONTRACT section 8) |
|---|---|---|---|
| Deployment and Service `mlflow` | 5000 | `GET /health` | 0.5 CPU / 768 MiB |
| Deployment and Service `prefect` | 4200 | `GET /api/health` | 0.5 CPU / 1 GiB |

## Images

- `mlflow`: built from `infrastructure/images/mlflow`, `ghcr.io/CHANGE_ME_OWNER/chronosml-mlflow`. `mlflow.image.tag` is required (empty fails the render, `latest` is refused). The CI deploy job writes the Git short SHA.
- `prefect`: `prefecthq/prefect:3.6.25-python3.12`, the same image as `docker-compose.yml`.

## Upgrading existing databases

Before switching from MLflow 2 to 3, stop registry writes and back up the
`mlflow` and `prefect` PostgreSQL databases. Keep the previous images and
test the restore in a separate PostgreSQL instance. Use the new MLflow image
to run `mlflow db upgrade "$MLFLOW_BACKEND_STORE_URI"` against the restored
MLflow database. Prefect migrates its own database on server startup.
Verify both probes and the registered champion version before switching
clients. For rollback, use the previous images with the pre-upgrade databases.
Preserve the MinIO artifact bucket across both versions.

MLflow uses one worker to stay within 768 MiB. The probes send the service
Host header so that MLflow can validate it even when the kubelet connects
to the pod IP. Add any additional trusted service DNS names explicitly.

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
