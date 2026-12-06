# ChronosML

## Overview

ChronosML is a demonstration platform that combines DevOps, MLOps, DevSecOps/SecMLOps and AIOps around one use case: real-time bank card fraud detection on **simulated** transactions. It receives simulated transactions, estimates their fraud risk with an ML model, traces every decision and model version, manages the model lifecycle, and manages infrastructure capacity (including predictive scaling).

This is a demo only. It uses a public credit-card dataset and simulated data. It involves no real banking systems, payments or personal data, and it is not a production or certified system.

The first increment runs locally with Docker Compose. Kubernetes delivery follows in later sprints.

## Team and ownership

Each folder has one accountable owner (Engineer 1: Platform / DevOps, Engineer 2: ML / MLOps / AIOps, Engineer 3: DevSecOps / SecMLOps). Owners are declared in [docs/CODEOWNERS](docs/CODEOWNERS) and the responsibilities are described in section 10 of [docs/CONTRACT.md](docs/CONTRACT.md). Contribution rules are in [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md).

## Prerequisites

- Docker with Compose v2 (`docker compose version` must work).
- Python 3.12 or newer, only to run the tests.
- RAM: 16 GB recommended, 32 GB comfortable. Components are deployed progressively with resource limits, and heavy UIs are disabled outside demos.

## Quick start

1. Copy the example environment file. It only contains dev placeholder values.

   PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

   bash:

   ```bash
   cp .env.example .env
   ```

2. Start the infrastructure services and wait until they are healthy:

   ```bash
   docker compose up -d --wait
   ```

3. Check the status:

   ```bash
   docker compose ps
   ```

4. Optional: start the UIs (Grafana, profile `ui`) for demos:

   ```bash
   docker compose --profile ui up -d
   ```

Grafana is then available at http://localhost:3000 (the admin password is `GRAFANA_ADMIN_PASSWORD` from `.env`). All ports are bound to 127.0.0.1.

## Stop and reset

Stop the services and keep the data:

```bash
docker compose down
```

Stop the services and delete all data volumes:

```bash
docker compose down -v
```

**Warning:** `down -v` permanently deletes the named volumes (PostgreSQL, Redpanda, MinIO, VictoriaMetrics, Grafana data). Use it only when you want a clean reset.

## Repository layout

| Folder | Owner | Content |
|---|---|---|
| `infrastructure/` | Engineer 1 | Terraform, Kubernetes, Helm |
| `gitops/` | Engineer 1 | ArgoCD and rollout configuration |
| `observability/` | Engineer 1 | Metrics, dashboards, alerts |
| `.github/workflows/` | Engineer 1 (structure); Engineers 2 and 3 contribute jobs | GitHub Actions workflows |
| `docker-compose.yml` | Engineer 1 | Local runtime (repository root) |
| `README.md` | Engineer 1 | Setup instructions (repository root) |
| `tests/` | Shared | Automated tests |
| `docs/` | Shared | Contract, decisions, architecture, conventions |
| `application/` | Engineer 2 | Producer, inference API |
| `data/` | Engineer 2 | Datasets and data versioning |
| `models/` | Engineer 2 | Model artifacts |
| `mlops/` | Engineer 2 | MLflow, drift, retraining, forecast |
| `security/` | Engineer 3 | Security policies and checks |

Some folders appear in later sprints.

## Contracts and decisions

- [docs/CONTRACT.md](docs/CONTRACT.md): services, ports, API, environment variables, metrics, schemas, rules.
- [docs/decisions/README.md](docs/decisions/README.md): index of architecture decision records.
- [docs/runbooks/local-compose.md](docs/runbooks/local-compose.md): local Compose runbook (start, status, reset, troubleshooting) and the helper script `infrastructure/scripts/compose.ps1`.
- [docs/architecture/deployment-view.md](docs/architecture/deployment-view.md): deployment view and minimum MVP infrastructure.

## Running tests

Install the test dependencies and run the tests from the repository root:

```bash
pip install -r tests/requirements-dev.txt
python -m pytest tests
```
