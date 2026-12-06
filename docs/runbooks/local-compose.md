# Runbook: local Docker Compose

## Purpose

Start, inspect, reset and troubleshoot the ChronosML local stack (Redpanda, PostgreSQL, MinIO, VictoriaMetrics, the application services and, with the `ui` profile, Grafana, MLflow and Prefect). All ports are bound to 127.0.0.1.

The helper script `infrastructure/scripts/compose.ps1` (Windows PowerShell 5.1) wraps the commands below. Add `-DryRun` to print the exact `docker` command lines without running them.

## Prerequisites

- Docker with Compose v2: `docker compose version`
- A `.env` file created from the placeholder example. PowerShell: `Copy-Item .env.example .env`. bash: `cp .env.example .env`
- 16 GB RAM recommended. In Docker Desktop, give Docker at least 8 GB (Settings > Resources).
- Run every command from the repository root.

## Start

Plain Compose:

```bash
docker compose up -d --wait
```

With the UIs (Grafana, MLflow, Prefect):

```bash
docker compose --profile ui up -d --wait
```

Without the Engineer 2 application code, use the E1 stubs:

```bash
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
```

Same with the helper script:

```powershell
.\infrastructure\scripts\compose.ps1 -Action up
.\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
.\infrastructure\scripts\compose.ps1 -Action up -Service postgres
```

## Status and health

List containers and their health:

```bash
docker compose ps
```

Read the logs of one service, or follow them:

```bash
docker compose logs --tail 200 inference-api
docker compose logs -f producer
```

HTTP checks (the `/health` endpoint answers when the process is alive, `/ready` when its dependencies are reachable):

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
curl -fsS http://127.0.0.1:8001/health
curl -fsS http://127.0.0.1:8428/health
```

Helper script:

```powershell
.\infrastructure\scripts\compose.ps1 -Action status
.\infrastructure\scripts\compose.ps1 -Action logs -Service inference-api
```

## Reset

**Warning: a reset permanently deletes all data volumes (PostgreSQL, Redpanda, MinIO, VictoriaMetrics, Grafana, models). It cannot be undone.**

Stop and keep the data:

```bash
docker compose down
```

Stop and delete the data, then start again:

```bash
docker compose down -v --remove-orphans
docker compose up -d --wait
```

Helper script (refuses to run without `-Force`):

```powershell
.\infrastructure\scripts\compose.ps1 -Action down
.\infrastructure\scripts\compose.ps1 -Action reset -Force
```

## Troubleshooting

### Port already in use

Symptom: `Bind for 127.0.0.1:5432 failed: port is already allocated`. Find the process that holds the port, then stop it or stop the other container.

```powershell
netstat -ano | findstr :5432
```

```bash
docker ps --format "{{.Names}} {{.Ports}}"
```

### Missing variable error

Symptom: `required variable POSTGRES_USER is missing a value: POSTGRES_USER is required, copy .env.example to .env`. The `${VAR:?}` guards in `docker-compose.yml` stop Compose when `.env` is absent or incomplete.

```powershell
Copy-Item .env.example .env
```

```bash
docker compose config --quiet
```

### Container unhealthy

Symptom: `docker compose up --wait` ends with `container ... is unhealthy`. Inspect the state and the last health probe outputs, then read the logs.

```bash
docker compose ps
docker inspect --format "{{json .State.Health}}" chronosml-postgres-1
docker compose logs --tail 200 postgres
```

If the PostgreSQL init scripts changed, the data volume must be recreated (see Reset).

### Out of memory / Docker Desktop memory setting

Symptom: containers exit with code 137, or the machine becomes slow. Check usage, then raise the Docker Desktop memory (Settings > Resources > Memory, at least 8 GB) or start fewer services (skip `--profile ui`).

```bash
docker stats --no-stream
```

```bash
docker compose up -d --wait postgres redpanda
```

### E2 images not yet delivered

Symptom: `build path .../application/inference-api does not exist` or a missing `application/db/init.sql` or `data/creditcard.csv`. The Engineer 2 deliverables are not in the repository yet. Use the stubs override (`-Stubs` in the script):

```bash
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
```

```powershell
.\infrastructure\scripts\compose.ps1 -Action up -Stubs
```
