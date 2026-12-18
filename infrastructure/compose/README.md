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

## Model volume seeding (real inference API)

`inference-api` reads the fallback model from the named volume `models` (`chronosml_models` in the default project), mounted read-only at `/models`; `MODEL_PATH` is `/models/model.json`. The directory must hold the three artifact files (`model.json`, `model.json.sha256`, `metadata.json`, see `models/artifact/ARTIFACT.md`), otherwise the service fails fast. Compose does not fill the volume. Seed it with:

```powershell
.\infrastructure\scripts\compose.ps1 -Action init                 # also generates data/creditcard.csv when missing
.\infrastructure\scripts\compose.ps1 -Action init -ModelDir models\out
```

`init` runs a pinned `python:3.12-slim-bookworm` container that copies the folder into the volume (`-DryRun` prints the commands). The live test `tests/e2e/test_t058_real_mvp.py` does the same with a `model-seed` one-shot service defined in `tests/e2e/compose.real.yml`, which also swaps the dataset for `tests/fixtures/data/creditcard_sample.csv` and builds the forecaster stub. `docker-compose.yml` is unchanged for this.

## Running without the E2 code (stub override)

`infrastructure/stubs/compose.stubs.yml` swaps the missing E2 deliverables for the E1 stubs:

```bash
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --build --wait
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml --profile ui up -d --build --wait   # adds Grafana, MLflow, Prefect
```

It builds `producer` and `inference-api` from `infrastructure/stubs/<service>` (images `chronosml/<service>-stub:dev`), mounts `tests/fixtures/data/creditcard_sample.csv` as `DATASET_PATH`, and mounts `tests/fixtures/db/init.sql` instead of `application/db/init.sql`. `forecaster` has no stub yet: the override moves it to the placeholder profile `forecaster-stub`, so it does not start. A later task replaces that profile. Check a decision reached PostgreSQL:

```bash
docker compose exec postgres psql -U chronos -d chronosml -c "select count(*) from decisions"
```

Host ports are published on 127.0.0.1 only. If a host port is reserved (for example 5432 on some Windows machines), add a third override file with `ports: !reset []` for that service.

## MinIO images

The upstream `minio/minio` and `minio/mc` repositories were removed from Docker Hub, so pinned tags can no longer be pulled. The stack uses pinned `pgsty/minio` and `pgsty/mc` community rebuilds instead. They keep the upstream layout: data in `/data`, the S3 API on 9000, `curl` for the healthcheck, and the `mc` CLI. If MinIO publishes images again, switch back by changing only the `image:` lines.
