# ChronosML Contract v1.0 - Summary

Proposed by Engineer 1. Please approve or object. Full text: `docs/CONTRACT.md`.

## The 10 most important rules

1. **Service names and ports are fixed:** `producer` 8001, `inference-api` 8000, `forecaster` 8002, `redpanda` 9092, `postgres` 5432, `minio` 9000, `mlflow` 5000, `prefect` 4200, `victoriametrics` 8428, `grafana` 3000.
2. **Inference API endpoints:** `GET /health`, `GET /ready`, `POST /predict`, `GET /metrics`. Errors use `{"error":{"code","message","request_id"}}`.
3. **All configuration comes from environment variables** listed in the contract and in `.env.example`. Fail fast if one is missing.
4. **No secrets in Git.** Only dev placeholders in `.env.example`. Kubernetes uses Sealed Secrets (proposed).
5. **Events:** topic `transactions`, JSON, `schema_version: 1`, key `transaction_id`, with `event_id`, `event_timestamp`, `features`, `label_available`, `label`. Bad messages go to `transactions.dlq`.
6. **Metrics** start with `chronosml_`. Required: request count, latency histogram, errors, consumer lag, predictions by decision, `chronosml_model_info`.
7. **Forecast metric:** `chronosml_forecast_requests_per_second{horizon="5m"}`, events per second, refreshed every 30 s. Older than 120 s means stale, and KEDA falls back to consumer lag. Replicas 1 to 4.
8. **PostgreSQL:** table `decisions` (DDL in the contract), idempotent insert on `transaction_id`. Retention is still open.
9. **Model:** XGBoost native JSON (no pickle), MLflow model `chronosml-fraud`, alias `champion`, stored in MinIO. Active version is visible in `/ready`, `X-Model-Version`, and `chronosml_model_info`.
10. **Containers:** own Dockerfile per service folder, non-root user, health probes, CPU/memory limits (whole stack under 16 GB). CI job order: test, semgrep, build, trivy, cleanlab, modelscan, cosign-sign, verify, deploy.

Any change to the contract needs a pull request approved by all three engineers.

## Checklist: plug your service into the platform

**Engineer 2**
- [ ] Dockerfile in your service folder, non-root user, listens on the contract port.
- [ ] `/health`, `/ready`, `/metrics` implemented with the contract metric names.
- [ ] Reads only the contract environment variables.
- [ ] Producer sends events matching the schema; example files in `tests/fixtures/`.
- [ ] `application/db/init.sql` matches the `decisions` table.
- [ ] Sample `model.json` (XGBoost JSON) available for the first Compose run.
- [ ] Forecaster publishes the forecast metric and its timestamp (Sprint 5).
- [ ] Prefect flows, MLflow and DVC settings for MinIO (Sprint 4).

**Engineer 3**
- [ ] Semgrep, Trivy, Cleanlab, ModelScan, Cosign: one command each, exit 0 = pass, non-zero = block.
- [ ] Severity thresholds and ignore files documented.
- [ ] List of what is signed and how to verify it.
- [ ] Decision on secrets (Sealed Secrets or Vault) and the list of secrets.

**Everyone**
- [ ] Review `docs/CONTRACT.md` and approve it, or raise objections as PR comments.
- [ ] Open a PR for every change outside your own folders.
- [ ] Never break `docker compose up` from a clean checkout.
