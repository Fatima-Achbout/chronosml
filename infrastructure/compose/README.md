# infrastructure/compose

Helper files for the root `docker-compose.yml` (owner: Engineer 1).

| Path | Purpose |
|---|---|
| `postgres-init/00-create-databases.sql` | Creates the `mlflow` and `prefect` databases, owned by `POSTGRES_USER`. Mounted read-only as `/docker-entrypoint-initdb.d/00-create-databases.sql`. |

PostgreSQL runs the init scripts once, in name order, only when the `postgres-data` volume is empty:

1. `00-create-databases.sql` (this folder, E1 runtime).
2. `01-init.sql`, the decision-table DDL mounted from `application/db/init.sql` (E2 deliverable, CONTRACT section 7). Until it exists, the stub override (later task) mounts `tests/fixtures/db/init.sql` instead. The mount uses `create_host_path: false`, so starting `postgres` without that file fails with a "bind source path does not exist" error instead of creating an empty directory under `application/`.

To re-run the init scripts, reset the volume: `docker compose down -v`.

## One-shot init services

These services run once and exit (`restart: "no"`). They have small limits (0.1 CPU, 64-128 MiB) and are **outside the CONTRACT section 8 resource budget** because they do not run alongside the stack.

| Service | Waits for | Does |
|---|---|---|
| `redpanda-init` | `redpanda` healthy | `rpk topic create transactions -p 3 -r 1` and `transactions.dlq -p 3 -r 1`. "already exists" is not an error. |
| `minio-init` | `minio` healthy | `mc mb --ignore-existing` for buckets `mlflow` and `data`. |

Both are idempotent: re-running them against existing topics and buckets exits 0.

Check them:

```bash
docker compose ps -a redpanda-init minio-init     # expect "Exited (0)"
docker compose logs redpanda-init minio-init
docker compose exec redpanda rpk topic list
```

## MinIO images

The upstream `minio/minio` and `minio/mc` repositories were removed from Docker Hub, so pinned tags can no longer be pulled. The stack uses pinned `pgsty/minio` and `pgsty/mc` community rebuilds instead. They keep the upstream layout: data in `/data`, the S3 API on 9000, `curl` for the healthcheck, and the `mc` CLI. If MinIO publishes images again, switch back by changing only the `image:` lines.
