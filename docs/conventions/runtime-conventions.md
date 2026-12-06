# Runtime conventions

Owner: Engineer 1. Source of truth: `docs/CONTRACT.md` sections 1, 2, 3, 4 and 8. This page only restates them for Compose and Kubernetes; if they disagree, the contract wins.

## Services, ports and health checks

Liveness answers "is the process up" (no dependency checks). Readiness answers "can it serve traffic". Compose uses `healthcheck`, Kubernetes uses `livenessProbe` and `readinessProbe` with the same commands.

| Service | Port(s) | Liveness | Readiness |
|---|---|---|---|
| `producer` | 8001 | GET `/health` | GET `/ready` |
| `inference-api` | 8000 | GET `/health` | GET `/ready` (200 only when model loaded, PostgreSQL and Redpanda reachable, else 503) |
| `forecaster` | 8002 | GET `/health` | GET `/ready` |
| `redpanda` | 9092, 9644 | exec `rpk cluster health` (E1 assumption) | exec `rpk cluster health` (E1 assumption) |
| `postgres` | 5432 | exec `pg_isready` (E1 assumption) | exec `pg_isready` (E1 assumption) |
| `minio` | 9000, 9001 | GET `/minio/health/live` on 9000 (E1 assumption) | GET `/minio/health/ready` on 9000 (E1 assumption) |
| `victoriametrics` | 8428 | GET `/health` (E1 assumption) | GET `/health` (E1 assumption) |
| `grafana` | 3000 | GET `/api/health` (E1 assumption) | GET `/api/health` (E1 assumption) |
| `mlflow` | 5000 | GET `/health` (E1 assumption) | GET `/health` (E1 assumption) |
| `prefect` | 4200 | GET `/api/health` (E1 assumption) | GET `/api/health` (E1 assumption) |

Custom services (`producer`, `inference-api`, `forecaster`) expose `/health`, `/ready` and `/metrics` on their own port (CONTRACT section 2 and 8.4).

### E1 assumptions

The health checks for infrastructure images (`redpanda`, `postgres`, `minio`, `victoriametrics`, `grafana`, `mlflow`, `prefect`) are assumption E1: they come from the usual behavior of these products and are not yet verified against pinned images. Confirm each command and path when the image tags are pinned (Sprint 2), and update this table in the same change. Some images (for example the MinIO and MLflow ones) may not ship `curl`; the final Compose and Kubernetes definitions may need an exec probe or an httpGet probe instead.

## Environment variables

- Configuration is read only from environment variables. The full list, with dev placeholders, is in `.env.example` (CONTRACT section 3).
- `.env` is untracked (listed in `.gitignore`); developers copy `.env.example` to `.env`.
- Services must fail fast: a service exits, with a clear log message naming the variable, when a required variable is missing.
- Compose interpolation form: `${VAR:?message}`.
- Secrets (`POSTGRES_PASSWORD`, `AWS_SECRET_ACCESS_KEY`, `GRAFANA_ADMIN_PASSWORD`) are never logged and never committed with real values. The committed placeholder is `change-me-dev-only`.
- Compose interpolates required variables with `${VAR:?message}`, so `docker compose` stops with the message if the variable is unset. Example: `${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required, copy .env.example to .env}`.
- Kubernetes provides secrets through Sealed Secrets (proposed default, CONTRACT section 11).

## Kubernetes DNS

- Inside one namespace use the short service name (`redpanda:9092`).
- Across namespaces use `<service>.<namespace>.svc.cluster.local`, for example `postgres.chronosml-data.svc.cluster.local`.
- Namespaces: `chronosml-app`, `chronosml-data`, `chronosml-mlops`, `chronosml-obs` (CONTRACT section 8 rule 8). Because the env defaults in `.env.example` use short names, Kubernetes manifests override the hosts that cross a namespace boundary.

## Logs

- Write to stdout, one line per log entry.
- Level comes from `LOG_LEVEL` (default `INFO`).
- Never print secret values.
