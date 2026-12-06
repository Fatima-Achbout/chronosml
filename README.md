# ChronosML

## Overview

ChronosML is a demonstration platform that combines DevOps, MLOps, DevSecOps/SecMLOps and AIOps around one use case: real-time bank card fraud detection on **simulated** transactions. It receives simulated transactions, estimates their fraud risk with an ML model, traces every decision and model version, manages the model lifecycle, and manages infrastructure capacity (including predictive scaling).

This is a demo only. It uses a public credit-card dataset and simulated data. It involves no real banking systems, payments or personal data, and it is not a production or certified system.

The platform runs locally with Docker Compose and on a local Kind cluster delivered by ArgoCD (GitOps). Several Engineer 2 and Engineer 3 deliverables are not in the repository yet and are replaced by Engineer 1 stubs (see [Stub status](#stub-status)). Nothing in this repository records a real measurement: evidence stays a placeholder until an operator runs the demo.

## Architecture summary

Main data flow: transaction dataset -> producer -> Redpanda -> inference API (XGBoost model) -> PostgreSQL -> metrics (VictoriaMetrics) -> Grafana. MLflow, MinIO and Prefect support the model lifecycle. The forecaster publishes a 5-minute-ahead load estimate that KEDA uses to scale the inference API. Delivery flow: Git commit -> GitHub Actions -> security gates -> image build and signing -> manifest update -> ArgoCD sync -> Argo Rollouts canary.

- [docs/architecture/deployment-view.md](docs/architecture/deployment-view.md): deployment view and minimum MVP infrastructure.
- [docs/architecture/resource-review.md](docs/architecture/resource-review.md): resource requests and limits review.
- [docs/decisions/README.md](docs/decisions/README.md): architecture decision records (ADRs, all still Proposed).
- [docs/runbooks/README.md](docs/runbooks/README.md): runbook index (deploy, inspect, scale, rollback, recover and more).
- [docs/evidence/README.md](docs/evidence/README.md): evidence pack conventions and empty templates for scenarios 1 to 3, load test and chaos.
- [docs/handover.md](docs/handover.md): handover checklist, sprint exit milestones S1 to S6 and open items.

### Dashboards

Grafana dashboards are provisioned from `observability/`:

- [Platform](observability/grafana/dashboards/chronosml-platform.json): service health, throughput, errors, latency.
- [ML lifecycle](observability/grafana/dashboards/chronosml-ml-lifecycle.json): predictions by decision and model signals.
- [Predictive autoscaling](observability/grafana/dashboards/chronosml-autoscaling.json): forecast versus actual rate, consumer lag, ready pods, latency percentiles, KEDA scaler.

Alerts are described in [docs/observability/alerts.md](docs/observability/alerts.md).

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

### Quick start with stubs

The Engineer 2 code (`application/`, `data/`) is not in the repository yet. Run the stack with the Engineer 1 stubs of `infrastructure/stubs/` instead:

```bash
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
```

PowerShell helper (add `-Ui` for Grafana):

```powershell
.\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
```

Without the stubs, `docker compose up -d --wait` needs the Engineer 2 deliverables (see the stub table below). Details: [docs/runbooks/local-compose.md](docs/runbooks/local-compose.md).

## Kind and GitOps quick start

Needs `kind`, `kubectl`, Terraform and the `argocd` CLI. Nothing here has been run by the automated tests (they only validate the files statically). Follow the runbooks and fill in the evidence templates from a real run.

```powershell
.\infrastructure\scripts\kind.ps1 -Action create
.\infrastructure\scripts\demo.ps1 -Target kind -Action reset -Force -UseTerraform
```

- [docs/runbooks/kind-cluster.md](docs/runbooks/kind-cluster.md): create, verify and delete the cluster.
- [docs/runbooks/deploy.md](docs/runbooks/deploy.md): deploy with Terraform and ArgoCD.
- [docs/runbooks/gitops-release.md](docs/runbooks/gitops-release.md): release flow and signatures.
- [docs/runbooks/upgrade-rollback.md](docs/runbooks/upgrade-rollback.md): upgrade and rollback.
- [docs/runbooks/demo.md](docs/runbooks/demo.md): resettable demonstration and scenario order.
- [gitops/README.md](gitops/README.md): ArgoCD applications and environment values.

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

## Stub status

These Engineer 1 stubs stand in for Engineer 2 and 3 deliverables. They contain no real ML or security logic. Each is replaced when the real component is delivered ([infrastructure/stubs/README.md](infrastructure/stubs/README.md)).

| Deliverable | Owner | State in this repository |
|---|---|---|
| Producer (`application/producer`) | Engineer 2 | Stubbed by `infrastructure/stubs/producer/` |
| Inference API with XGBoost model (`application/inference-api`) | Engineer 2 | Stubbed by `infrastructure/stubs/inference-api/` (fixed logistic model, version `stub-0`) |
| Forecaster (`mlops/` forecast service) | Engineer 2 | Stubbed by `infrastructure/stubs/forecaster/` |
| Database schema, dataset, model artifacts (`application/db/init.sql`, `data/`, `models/`) | Engineer 2 | Missing |
| Drift detection, retraining, MLflow and Prefect flows (`mlops/`) | Engineer 2 | Missing (platform side only: MLflow and Prefect Helm chart) |
| Security gates, data and model checks, signing policy (`security/`) | Engineer 3 | Missing (CI gate entrypoint convention: ADR-0013) |

The full status is in [docs/handover.md](docs/handover.md).

## Running tests

Install the test dependencies once:

```bash
pip install -r tests/requirements-dev.txt
```

Full suite (the acceptance command). It includes the live tests, so Docker must be running:

```bash
python -m pytest tests
```

Static tests only (lint, template, schema and documentation checks). The external tools still run in pinned Docker images, so Docker must be running:

```bash
python -m pytest tests -m "not live"
```

Live tests only (they start containers; they are spread over `tests/stubs`, `tests/e2e` and also `tests/static`, so select them by marker and not by folder):

```bash
python -m pytest tests -m live
```

Rules (no skips, no writes inside the repository): [tests/README.md](tests/README.md).
