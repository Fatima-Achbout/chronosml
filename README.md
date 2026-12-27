# ChronosML

**Conception et déploiement d’une plateforme de détection de fraude bancaire en temps réel basée sur une architecture microservices intégrant DevSecOps, MLOps et AIOps**

## Overview

ChronosML is a demonstration platform that combines DevOps, MLOps, DevSecOps/SecMLOps and AIOps around one use case: real-time bank card fraud detection on **simulated** transactions. It receives simulated transactions, estimates their fraud risk with an ML model, traces every decision and model version, manages the model lifecycle, and manages infrastructure capacity (including predictive scaling).

This is a demo only. CI, tests and scenarios 1 and 2 use a synthetic dataset; the model parameters were chosen on the public Kaggle credit-card dataset ([data/KAGGLE.md](data/KAGGLE.md)). It involves no real banking systems, payments or personal data, and it is not a production or certified system.

The platform runs locally with Docker Compose and on a local Kind cluster delivered by ArgoCD (GitOps). The Engineer 2 and Engineer 3 deliverables are in the repository (see [Components of the real stack](#components-of-the-real-stack)); the Engineer 1 stubs stay for platform tests (see [Stub status](#stub-status)). The measurements of the recorded runs are in `docs/evidence/runs/`.

## Architecture summary

![Global architecture: real-time detection at the centre, DevSecOps above, MLOps on the left, AIOps below](docs/images/architecture-globale.png)

Main data flow: transaction dataset -> producer -> Redpanda -> inference API (XGBoost model) -> PostgreSQL -> metrics (VictoriaMetrics) -> Grafana. MLflow, MinIO and Prefect support the model lifecycle. The forecaster publishes a 5-minute-ahead load estimate that KEDA uses to scale the inference API. Delivery flow: Git commit -> GitHub Actions -> security gates -> image build and signing -> manifest update -> ArgoCD sync -> Argo Rollouts canary.

- [docs/architecture/deployment-view.md](docs/architecture/deployment-view.md): deployment view and minimum MVP infrastructure.
- [docs/architecture/resource-review.md](docs/architecture/resource-review.md): resource requests and limits review.
- [docs/decisions/README.md](docs/decisions/README.md): architecture decision records (ADRs; all Proposed except ADR-0002, ADR-0008 and ADR-0010).
- [docs/runbooks/README.md](docs/runbooks/README.md): runbook index (deploy, inspect, scale, rollback, recover and more).
- [docs/evidence/README.md](docs/evidence/README.md): evidence pack conventions, templates and the recorded runs of scenarios 1 to 3, load tests and chaos.
- [docs/handover.md](docs/handover.md): handover checklist, sprint exit milestones S1 to S6 and open items.

### Web console

The [console](application/console/README.md) is the entry point of a demonstration. Its menu follows the platform: overview, fraud detection, machine learning, infrastructure, a demonstration center that replays three recorded tests, and the external tools. It is in French and English, and it only reads ([ADR-0021](docs/decisions/0021-web-console.md)).

![Overview of the web console: frauds flagged, state of the platform and latest decisions](docs/images/console-overview.png)

![Traffic spike in the Demonstration Center: the same peak with and without the forecast](docs/images/console-demo.png)

### Dashboards

Grafana dashboards are provisioned from `observability/`:

- [Platform](observability/grafana/dashboards/chronosml-platform.json): service health, throughput, errors, latency.
- [ML lifecycle](observability/grafana/dashboards/chronosml-ml-lifecycle.json): predictions by decision and model signals.
- [Predictive autoscaling](observability/grafana/dashboards/chronosml-autoscaling.json): forecast versus actual rate, consumer lag, ready pods, latency percentiles, KEDA scaler.

- [Container resources](observability/grafana/dashboards/chronosml-resources.json): CPU and memory per pod and per namespace (Kubernetes only).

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

2. Prepare the real stack once (the data is SYNTHETIC). `init` generates `data/creditcard.csv` when it is missing and seeds a model artifact into the Docker volume `chronosml_models`. Add `-DryRun` to print the commands only:

   ```powershell
   .\infrastructure\scripts\compose.ps1 -Action init
   ```

   The seeded model learned from 200 rows only: it starts the stack, but its decisions are poor. For a demonstration, train a real one on `data/creditcard.csv` (about one minute after the image build):

   ```powershell
   .\infrastructure\scripts\compose.ps1 -Action train
   ```

   Then start the services and wait until they are healthy:

   ```bash
   docker compose up -d --wait
   ```

   PowerShell helper for the same start: `.\infrastructure\scripts\compose.ps1 -Action up`. Without `init`, `inference-api` fails fast because it has no model and the producer has no dataset. Details: [docs/runbooks/local-compose.md](docs/runbooks/local-compose.md).

3. Check the status:

   ```bash
   docker compose ps
   ```

4. Optional: start the web console and the other UIs (Grafana, MLflow, Prefect) for demos:

   ```bash
   docker compose --profile ui up -d
   ```

The web console is then available at http://localhost:8080 (no login). Grafana is at http://localhost:3000 (the admin password is `GRAFANA_ADMIN_PASSWORD` from `.env`). All ports are bound to 127.0.0.1.

### Quick start with stubs

To test the platform alone (no dataset, no model artifact), run the stack with the Engineer 1 stubs of `infrastructure/stubs/` instead of the real services. No `init` is needed:

```bash
docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
```

PowerShell helper (add `-Ui` for Grafana):

```powershell
.\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
```

Without the stubs, `docker compose up -d --wait` starts the real services and needs `init` first (step 2 above). Details: [docs/runbooks/local-compose.md](docs/runbooks/local-compose.md).

## Kind and GitOps quick start

Needs `kind`, `kubectl`, Terraform and the `argocd` CLI. The automated tests only validate these files statically. The recorded Kind runs are in `docs/evidence/runs/`.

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
| `application/` | Engineer 2 | Producer, inference API, forecaster, web console, schemas, database schema, performance scripts |
| `data/` | Engineer 2 | Synthetic dataset generator, preparation, data versioning |
| `models/` | Engineer 2 | Training, artifact format, export, evaluation report |
| `mlops/` | Engineer 2 | MLflow, drift, retraining flows, promotion, scenario 2 and 3 demo scripts |
| `security/` | Engineer 3 | Security policies, gates, signing, scenario 1 and final audit |

The Engineer 2 and 3 folders have their own README (links in the next section).

## Contracts and decisions

- [docs/CONTRACT.md](docs/CONTRACT.md): services, ports, API, environment variables, metrics, schemas, rules.
- [docs/decisions/README.md](docs/decisions/README.md): index of architecture decision records.
- [docs/runbooks/local-compose.md](docs/runbooks/local-compose.md): local Compose runbook (start, status, reset, troubleshooting) and the helper script `infrastructure/scripts/compose.ps1`.
- [docs/architecture/deployment-view.md](docs/architecture/deployment-view.md): deployment view and minimum MVP infrastructure.

## Components of the real stack

The Engineer 2 and Engineer 3 deliverables are in the repository. Each folder has a README with its usage. All data is SYNTHETIC and every number is computed by code during a real run (nothing is committed as a result).

- [application/README.md](application/README.md): producer, inference API (XGBoost), forecaster, schemas, `init.sql`, performance scripts in `application/perf/`.
- [data/README.md](data/README.md): synthetic dataset generator, preparation and versioning ([DATASET.md](data/DATASET.md)).
- [models/README.md](models/README.md): training, artifact format, export and the evaluation report in `models/evaluation/`.
- [mlops/README.md](mlops/README.md): MLflow, DVC, drift detection, Prefect retraining flows, promotion criteria and the demo scripts in `mlops/demo/` (scenarios 2 and 3).
- [security/README.md](security/README.md): threat model, Semgrep, Trivy, Cleanlab, ModelScan, Cosign, promotion policy, the scenario 1 script in `security/scenarios/` and the final audit in `security/audit/`.

## Stub status

The real producer, inference API and forecaster are delivered and built by `docker-compose.yml` from `application/`. The Engineer 1 stubs in `infrastructure/stubs/` stay in the repository for the platform tests only (stub stack, Kubernetes and CI checks, forecast fallback tests). They contain no real ML or security logic ([infrastructure/stubs/README.md](infrastructure/stubs/README.md)).

| Deliverable | Owner | State in this repository |
|---|---|---|
| Producer (`application/producer`) | Engineer 2 | Delivered. The stub `infrastructure/stubs/producer/` is kept for platform tests |
| Inference API with XGBoost model (`application/inference-api`) | Engineer 2 | Delivered. The stub `infrastructure/stubs/inference-api/` (fixed logistic model, version `stub-0`) is kept for platform tests |
| Forecaster (`application/forecaster`) | Engineer 2 | Delivered (ARIMA with baseline fallback). The stub `infrastructure/stubs/forecaster/` is kept because only it can publish stale, NaN, negative or missing signals on demand |
| Database schema, dataset, model artifacts (`application/db/init.sql`, `data/`, `models/`) | Engineer 2 | Delivered (the dataset and model artifact are generated locally by `compose.ps1 -Action init`, not committed) |
| Drift detection, retraining, MLflow and Prefect flows (`mlops/`) | Engineer 2 | Delivered, with the scenario 2 and 3 scripts in `mlops/demo/` |
| Security gates, data and model checks, signing policy (`security/`) | Engineer 3 | Delivered, with the scenario 1 script in `security/scenarios/` and the final audit in `security/audit/` (CI gate entrypoint convention: ADR-0013) |

Delivered means the code exists and its automated tests pass. A real run on Kind, GitHub Actions, load and scaling is still a manual step. The full status is in [docs/handover.md](docs/handover.md).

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
