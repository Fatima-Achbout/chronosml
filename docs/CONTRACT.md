# ChronosML Interface Contract

**Contract v1.0 - proposed by Engineer 1 - to be approved by Engineer 2 and Engineer 3**

Status: PROPOSED. Engineers 2 and 3 follow this document unless they raise an objection and it is revised.

**Change rule:** any change to this document requires a pull request approved by all three engineers (E1 Platform/DevOps, E2 ML/MLOps/AIOps, E3 DevSecOps/SecMLOps). Bump the version and add a changelog line in the same PR.

## Changelog

| Version | Date | Author | Change |
|---|---|---|---|
| v1.0 | 2026-12-06 | Engineer 1 | Initial proposal |

---

## 1. Services and ports

Service names are used everywhere: Compose service name, Kubernetes Service name, DNS host, `app` label, Docker image name (`chronosml/<name>`).

| Service name | Port | Purpose | Owner |
|---|---|---|---|
| `producer` | 8001 (metrics/health) | Reads the public dataset, publishes simulated transactions to Redpanda | E2 |
| `inference-api` | 8000 | FastAPI: consumes transactions, scores with XGBoost, writes decisions, serves HTTP API and metrics | E2 |
| `forecaster` | 8002 | Publishes the 5-minute-ahead load forecast as a metric | E2 |
| `redpanda` | 9092 (Kafka), 9644 (admin/metrics) | Streaming broker (single node) | E1 |
| `postgres` | 5432 | Decision/audit store | E1 (runtime), E2 (schema) |
| `minio` | 9000 (S3 API), 9001 (console) | Object store: datasets, models, MLflow artifacts | E1 (runtime), E2 (content) |
| `mlflow` | 5000 | Experiment tracking and model registry | E2 (config), E1 (runtime) |
| `prefect` | 4200 | Orchestration of retraining flows | E2 (flows), E1 (runtime) |
| `victoriametrics` | 8428 | Metrics storage; scrapes all `/metrics` endpoints | E1 |
| `grafana` | 3000 | Dashboards | E1 |

Rules:
- Inside Compose/Kubernetes, services talk by name and the port above (e.g. `redpanda:9092`).
- Every custom service exposes `/metrics` and a health endpoint on its own port.
- Heavy UIs (MinIO console, Prefect, MLflow, Grafana) may be disabled outside demos (Compose profile `ui`).

---

## 2. Inference API (`inference-api`, port 8000)

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | `/health` | Liveness: process is up. No dependency checks. | 200 |
| GET | `/ready` | Readiness: model loaded, PostgreSQL reachable, Redpanda reachable | 200, else 503 |
| POST | `/predict` | Score one transaction synchronously | 200 |
| GET | `/metrics` | Prometheus text format (section 4) | 200 |

`GET /health` -> `{"status":"ok"}`

`GET /ready` -> 200:
```json
{"status":"ready","model_version":"3","model_name":"chronosml-fraud","checks":{"model":"ok","postgres":"ok","redpanda":"ok"}}
```
503 example: `{"status":"not_ready","checks":{"model":"ok","postgres":"fail","redpanda":"ok"}}`

`POST /predict` request (same fields as the event `features` and `amount`, see section 5):
```json
{
  "transaction_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "features": {"Time": 406.0, "V1": -2.31, "V2": 1.95, "...": 0.0, "V28": 0.02},
  "amount": 149.62
}
```
Response 200:
```json
{
  "transaction_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "fraud_score": 0.9132,
  "decision": "fraud",
  "threshold": 0.5,
  "model_version": "3",
  "scored_at": "2026-12-06T10:15:30.123Z"
}
```
`decision` is `fraud` if `fraud_score >= threshold`, else `legit`. Default threshold `0.5` (env `FRAUD_THRESHOLD`).

**Error format** (all non-2xx on JSON endpoints):
```json
{"error":{"code":"invalid_request","message":"features.V3 is missing","request_id":"b1f0c2e4"}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Malformed JSON or missing/invalid field |
| 422 | `validation_error` | Schema validation failed (FastAPI default must be mapped to this format) |
| 500 | `internal_error` | Unexpected failure |
| 503 | `not_ready` | Model not loaded or dependency down |

Each response carries header `X-Model-Version`. Target p99 latency for `/predict` is below 20 ms in the demo load scenario (objective, to be measured, not guaranteed).

---

## 3. Environment variables

Rules: configuration only through environment variables. Secrets are never committed in clear text. Local dev uses an untracked `.env` copied from `.env.example` (dev-only placeholder values). Kubernetes uses Sealed Secrets (proposed default, see section 11).

| Variable | Example | Read by | Provided by |
|---|---|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | `redpanda:9092` | producer, inference-api | E1 |
| `TOPIC_TRANSACTIONS` | `transactions` | producer, inference-api | E1 (name fixed by contract) |
| `TOPIC_TRANSACTIONS_DLQ` | `transactions.dlq` | inference-api | E1 |
| `KAFKA_CONSUMER_GROUP` | `inference-api` | inference-api | E1 |
| `POSTGRES_HOST` | `postgres` | inference-api, mlflow, prefect | E1 |
| `POSTGRES_PORT` | `5432` | same | E1 |
| `POSTGRES_USER` | `chronos` | same | E1 (secret) |
| `POSTGRES_PASSWORD` | `change-me-dev-only` | same | E1 (secret) |
| `POSTGRES_DB` | `chronosml` | inference-api | E1 |
| `MODEL_URI` | `models:/chronosml-fraud@champion` | inference-api | E2 |
| `MODEL_PATH` | `/models/model.json` (fallback if `MODEL_URI` empty) | inference-api | E1 (volume), E2 (file) |
| `FRAUD_THRESHOLD` | `0.5` | inference-api | E2 |
| `MLFLOW_TRACKING_URI` | `http://mlflow:5000` | inference-api, prefect flows | E1 |
| `MLFLOW_S3_ENDPOINT_URL` | `http://minio:9000` | mlflow, inference-api | E1 |
| `AWS_ACCESS_KEY_ID` | `chronos-minio` | mlflow, inference-api (MinIO creds) | E1 (secret) |
| `AWS_SECRET_ACCESS_KEY` | `change-me-dev-only` | same | E1 (secret) |
| `PRODUCER_RATE_EPS` | `50` (events per second) | producer | E2 |
| `DATASET_PATH` | `/data/creditcard.csv` | producer | E2 |
| `FORECAST_REFRESH_SECONDS` | `30` | forecaster | E2 |
| `VM_URL` | `http://victoriametrics:8428` | forecaster | E1 |
| `PREFECT_API_URL` | `http://prefect:4200/api` | flows | E1 |
| `GRAFANA_ADMIN_PASSWORD` | `change-me-dev-only` | grafana | E1 (secret) |
| `LOG_LEVEL` | `INFO` | all custom services | E1 (default), anyone may override |

`.env.example` (committed; `.env` is in `.gitignore`):
```dotenv
# ChronosML - Contract v1.0. Copy to .env. Dev-only placeholder values.
KAFKA_BOOTSTRAP_SERVERS=redpanda:9092
TOPIC_TRANSACTIONS=transactions
TOPIC_TRANSACTIONS_DLQ=transactions.dlq
KAFKA_CONSUMER_GROUP=inference-api
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_USER=chronos
POSTGRES_PASSWORD=change-me-dev-only
POSTGRES_DB=chronosml
MODEL_URI=
MODEL_PATH=/models/model.json
FRAUD_THRESHOLD=0.5
MLFLOW_TRACKING_URI=http://mlflow:5000
MLFLOW_S3_ENDPOINT_URL=http://minio:9000
AWS_ACCESS_KEY_ID=chronos-minio
AWS_SECRET_ACCESS_KEY=change-me-dev-only
PRODUCER_RATE_EPS=50
DATASET_PATH=/data/creditcard.csv
FORECAST_REFRESH_SECONDS=30
VM_URL=http://victoriametrics:8428
PREFECT_API_URL=http://prefect:4200/api
GRAFANA_ADMIN_PASSWORD=change-me-dev-only
LOG_LEVEL=INFO
```
Services must fail fast with a clear log message when a required variable is missing. Logs must never print secret values.

---

## 4. Metrics

Prometheus text format on `GET /metrics`. Prefix `chronosml_`. Units in the name (`_seconds`, `_total`). Scraped by `victoriametrics` every 15 s.

| Metric | Type | Labels | Exposed by |
|---|---|---|---|
| `chronosml_http_requests_total` | counter | `method`, `path`, `status` | inference-api |
| `chronosml_http_request_duration_seconds` | histogram | `method`, `path` | inference-api |
| `chronosml_errors_total` | counter | `service`, `type` (`validation`, `model`, `db`, `kafka`, `internal`) | all custom services |
| `chronosml_events_consumed_total` | counter | `topic` | inference-api |
| `chronosml_events_published_total` | counter | `topic` | producer |
| `chronosml_consumer_lag` | gauge | `topic`, `group` | inference-api |
| `chronosml_inference_duration_seconds` | histogram | `model_version` | inference-api |
| `chronosml_predictions_total` | counter | `decision` (`fraud`, `legit`), `model_version` | inference-api |
| `chronosml_model_info` | gauge (always 1) | `model_name`, `model_version`, `model_sha256` | inference-api |
| `chronosml_db_write_duration_seconds` | histogram | none | inference-api |
| `chronosml_forecast_requests_per_second` | gauge | `horizon="5m"` | forecaster |
| `chronosml_forecast_timestamp_seconds` | gauge | none | forecaster |

Histogram buckets for latency (seconds): `0.001, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1`.

Forecast signal (for KEDA):

| Item | Value |
|---|---|
| Metric | `chronosml_forecast_requests_per_second{horizon="5m"}` |
| Unit | events (transactions) per second, predicted for the moment now + 5 minutes |
| Horizon | 5 minutes |
| Refresh | every 30 s; `chronosml_forecast_timestamp_seconds` is updated each time |
| Stale rule | if `time() - chronosml_forecast_timestamp_seconds > 120`, or value missing, negative or NaN, E1 ignores the forecast |
| Fallback | KEDA scales on `chronosml_consumer_lag` (reactive) |
| Target per replica | 100 events/s (to be tuned after measurement) |
| Bounds | min 1, max 4 replicas |

---

## 5. Transaction event schema

| Item | Value |
|---|---|
| Topic | `transactions` (dead-letter topic: `transactions.dlq`) |
| Partitions / replication | 3 / 1 (single-node dev) |
| Key | `transaction_id` |
| Encoding | JSON, UTF-8 |
| Schema version | `1` (`schema_version` field; breaking changes bump it and use topic `transactions.v2`) |

| Field | Type | Required | Description |
|---|---|---|---|
| `schema_version` | integer | yes | Always `1` |
| `event_id` | string (UUID) | yes | Unique per message (changes on resend) |
| `transaction_id` | string (UUID) | yes | Business ID; idempotency key for PostgreSQL |
| `event_timestamp` | string (ISO 8601 UTC, ms) | yes | When the producer created the event |
| `amount` | number | yes | Transaction amount (dataset `Amount`) |
| `features` | object (`Time`, `V1`..`V28`: number) | yes | Model input features |
| `label_available` | boolean | yes | `true` if `label` is set |
| `label` | integer (0 or 1) or null | yes | Ground truth (1 = fraud). Null when not available |
| `source` | string | no | `dataset`, `drift-injection`, `poisoned-test` |

Example:
```json
{
  "schema_version": 1,
  "event_id": "0f8fad5b-d9cb-469f-a165-70867728950e",
  "transaction_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "event_timestamp": "2026-12-06T10:15:30.100Z",
  "amount": 149.62,
  "features": {"Time": 406.0, "V1": -2.31, "V2": 1.95, "V3": -1.6, "V28": 0.02},
  "label_available": true,
  "label": 1,
  "source": "dataset"
}
```
(`V4`..`V27` omitted in the example only; real messages contain all 30 features.) Invalid messages go to `transactions.dlq` with headers `error` and `original_topic`, and increment `chronosml_errors_total{type="validation"}`.

---

## 6. PostgreSQL decision table

Database `chronosml`, schema `public`. Owner of the DDL: E2 (file `application/db/init.sql`). E1 mounts it at database initialization.

```sql
CREATE TABLE IF NOT EXISTS decisions (
    transaction_id  UUID PRIMARY KEY,
    event_id        UUID             NOT NULL,
    features_ref    TEXT             NOT NULL,  -- e.g. 'kafka:transactions:2:18453' (topic:partition:offset)
    fraud_score     DOUBLE PRECISION NOT NULL CHECK (fraud_score BETWEEN 0 AND 1),
    decision        TEXT             NOT NULL CHECK (decision IN ('fraud','legit')),
    model_version   TEXT             NOT NULL,
    label           SMALLINT         CHECK (label IN (0,1)),  -- NULL if unavailable
    event_timestamp TIMESTAMPTZ      NOT NULL,
    created_at      TIMESTAMPTZ      NOT NULL DEFAULT now()   -- decision timestamp
);
CREATE INDEX IF NOT EXISTS idx_decisions_created_at ON decisions (created_at);
CREATE INDEX IF NOT EXISTS idx_decisions_model_version ON decisions (model_version);
```
Writes use `INSERT ... ON CONFLICT (transaction_id) DO NOTHING` so redelivered events do not create duplicates.

**Retention policy: OPEN** (see section 11). Until decided, nothing is deleted. Volume `postgres-data` is persistent.

---

## 7. Model artifact

| Item | Value |
|---|---|
| Format | XGBoost native JSON (`model.json`) saved with `Booster.save_model`. Pickle/joblib are forbidden (ModelScan and security). |
| MLflow registered model name | `chronosml-fraud` |
| Version | MLflow integer version (`1`, `2`, ...). Active version has alias `champion`. |
| File naming | `model.json` inside the MLflow artifact; exported files: `chronosml-fraud-v<version>.json` |
| Companion files | `model.json.sha256` and `metadata.json` (`model_name`, `version`, `train_date`, `metrics`, `feature_names`, `data_version`) |
| Storage | MinIO bucket `mlflow` (MLflow artifact store); bucket `data` for DVC datasets |
| Signature | Cosign signs the artifact (E3). Signature stored next to it as `model.json.sig`. |
| Loading (Kubernetes, default) | `MODEL_URI=models:/chronosml-fraud@champion`, loaded at startup via MLflow |
| Loading (Compose MVP, fallback) | `MODEL_PATH=/models/model.json` read-only volume `models` |
| Verification | Before promotion, E3 checks ModelScan and the Cosign signature. The deploy job verifies the signature (section 9). |
| Active version exposure | `/ready` field `model_version`, header `X-Model-Version`, `/predict` field `model_version`, metric `chronosml_model_info`, column `decisions.model_version` |
| Failure rule | If a new model fails any check, `champion` is not changed and the previous model keeps serving. |

---

## 8. Docker and Kubernetes rules

1. Each service has `Dockerfile` in its own folder (e.g. `application/inference-api/Dockerfile`), built with the repo root as or the service folder as context, documented in the folder README.
2. Run as non-root (`USER 10001`); no `--privileged`; read-only root filesystem where possible.
3. Slim base image with pinned tag (no `latest`); `.dockerignore` present; no secrets in image layers.
4. Every service has health probes: liveness `/health`, readiness `/ready` (custom services). Compose uses `healthcheck`, Kubernetes uses `livenessProbe`, `readinessProbe`.
5. Every service sets CPU and memory requests and limits. Whole stack target: under 16 GB RAM.
6. Logs go to stdout, one line each, level from `LOG_LEVEL`.
7. Images are tagged with the Git short SHA and a semantic version on release, never only `latest`.
8. Kubernetes namespaces: `chronosml-app`, `chronosml-data`, `chronosml-mlops`, `chronosml-obs`.

Proposed resource budget (Compose and Kubernetes limits):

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
| **Total (4 inference replicas)** | | **about 8.6 GiB** (leaves room for Kubernetes, ArgoCD, KEDA, Chaos Mesh) |

---

## 9. CI/CD and security slots

Workflow `.github/workflows/ci.yml` (structure owned by E1). Jobs run in this order; a failure in any job stops the later ones, so the previous approved version keeps running.

| # | Job | What it does | Who supplies content |
|---|---|---|---|
| 1 | `test` | Unit and integration tests, lint | E1 (runner), E2 (tests) |
| 2 | `semgrep` | Static code scan; fails on ERROR severity | E3 (rules, severity policy) |
| 3 | `build` | Build images, tag with Git SHA, push to registry (`ghcr.io`) | E1 (job), each owner (Dockerfile) |
| 4 | `trivy` | Image scan; fails on CRITICAL/HIGH fixed vulnerabilities | E3 (policy, `.trivyignore`) |
| 5 | `cleanlab` | Training data quality check; fails over threshold | E3 (script `security/cleanlab_check.py`, threshold), E2 (dataset access) |
| 6 | `modelscan` | Scan model files for unsafe content | E3 (command, policy) |
| 7 | `cosign-sign` | Sign images and model artifact | E3 (key/keyless setup, what is signed), E1 (job wiring) |
| 8 | `verify` | `cosign verify` of image and model signatures | E3 (verify command and policy), E1 (job) |
| 9 | `deploy` | Update image tag in `gitops/`, ArgoCD syncs, Argo Rollouts canary | E1 |

Interface: E3 delivers each check as a command that returns exit code 0 on pass and non-zero on block, with a human-readable report uploaded as CI artifact. Jobs 5-6 run only when data/model files change or in the retraining pipeline.

---

## 10. Responsibilities

| Folder / file | Owner | Notes |
|---|---|---|
| `infrastructure/`, `gitops/`, `observability/`, `docker-compose.yml`, `README.md`, `.github/workflows/` (structure) | E1 | |
| `application/` (producer, inference-api, forecaster, `db/init.sql`), `mlops/`, `data/`, `models/` | E2 | |
| `security/` | E3 | Semgrep, Trivy, Cleanlab, ModelScan, Cosign configs |
| `tests/`, `docs/` | Shared | Pull requests, review by owner of the affected area |

Deliveries to Engineer 1 (needed for deployment):

| From | Deliverable | Needed by |
|---|---|---|
| E2 | `Dockerfile` per service, listening on the ports in section 1 | Sprint 2 |
| E2 | `/health`, `/ready`, `/metrics` implemented as in sections 2 and 4 | Sprint 2 |
| E2 | `application/db/init.sql` matching section 6 | Sprint 2 |
| E2 | Sample model `model.json` and sample event files in `tests/fixtures/` | Sprint 2 |
| E2 | Forecaster exposing the metric in section 4 | Sprint 5 |
| E2 | Prefect flows, MLflow config, DVC remote settings (MinIO) | Sprint 4 |
| E3 | Semgrep, Trivy, Cleanlab, ModelScan, Cosign commands and policy as in section 9 | Sprint 3 |
| E3 | Secrets decision and list of secrets to seal | Sprint 3 |
| E1 | Compose, Helm charts, CI skeleton, VictoriaMetrics scrape config, Grafana dashboards, KEDA ScaledObject | per sprint |

---

## 11. Open questions

| # | Question | Proposed default | Decider |
|---|---|---|---|
| 1 | Local cluster: Kind or K3s | Kind (simple on laptops, runs in Docker) | E1 |
| 2 | Secrets: Sealed Secrets or Vault | Sealed Secrets (lighter on RAM) | E1 + E3 |
| 3 | ML orchestration: Prefect or Argo Workflows | Prefect | E2 |
| 4 | Forecast model: Prophet or ARIMA | Prophet | E2 |
| 5 | Load generator: Locust or k6 | k6 for spike tests (low RAM), keep Locust optional | E1 |
| 6 | Decision table retention | Keep everything during the project; revisit in Sprint 6 | All |
| 7 | Fraud threshold and drift thresholds | `0.5` threshold; drift thresholds set by E2 after the first model | E2 |
| 8 | Image registry | `ghcr.io/<owner>/chronosml-<service>` | E1 |
| 9 | Target environment beyond local (remote cluster) | Local only | All |
| 10 | Cosign mode: keyless (GitHub OIDC) or key pair | Keyless in CI | E3 |
