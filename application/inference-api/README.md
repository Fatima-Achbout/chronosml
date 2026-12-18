# inference-api (HTTP layer)

Owner: Engineer 2. FastAPI service on port 8000 (CONTRACT sections 1, 2, 3, 4, 7). It scores **synthetic** card transactions with the XGBoost artifact. It is a demo, not a banking system, and nothing here is a measurement of real-world performance.

This folder holds the HTTP layer (`/health`, `/ready`, `/predict`, `/metrics`, model loading from `MODEL_PATH`, error format, metrics) and the Kafka consumer that scores events and writes decisions to PostgreSQL (see [Consumer](#consumer)). The Engineer 1 stub in `infrastructure/stubs/inference-api/` still runs the full MVP path.

## Layout

| File | Content |
|---|---|
| `chronos_inference/api.py` | `create_app(config, backend, probes, start_consumer=False, consumer_factory=None)` |
| `chronos_inference/consumer.py` | Kafka loop, DLQ routing, lag, `/ready` Redpanda probe (client imported lazily) |
| `chronos_inference/db.py` | repository layer: parameterised idempotent insert, `/ready` PostgreSQL probe |
| `chronos_inference/config.py` | environment variables (fail fast, no values in messages) |
| `chronos_inference/model.py` | `ModelBackend` protocol, `FileModel` |
| `chronos_inference/metrics.py` | stdlib Prometheus registry |
| `chronos_inference/probes.py` | injectable `/ready` probes (`service_probes` in the service, `tcp_probes` as a plain alternative) |
| `chronos_inference/schemas.py` | byte-identical copy of `application/schemas/chronosml_schemas.py` |
| `chronos_inference/artifact.py` | byte-identical copy of `models/artifact/chronosml_artifact.py` |

Update the two vendored copies by copying the source file over them. A test fails when they differ.

## Run

Build context is this folder:

```bash
docker build -t chronosml/inference-api:dev application/inference-api
```

Environment: the variables of CONTRACT section 3 (`.env.example`). Missing variables stop the process with exit code 2 and a log line that names them. Values are never logged, `POSTGRES_PASSWORD` included.

## Consumer

`__main__` starts the consumer in a background thread from the app lifespan (`start_consumer=True`, only when a model is loaded). Group `KAFKA_CONSUMER_GROUP`, topic `TOPIC_TRANSACTIONS`, manual commits, `auto_offset_reset=earliest`. Clients: `kafka-python` and `psycopg[binary]`, both pinned in `requirements.txt` and imported lazily. Connections open on first use, so a broker or database that is down at start only delays the loop. All data is SYNTHETIC.

For each message:

1. Decode and validate with `TransactionEventV1`. Not JSON, not UTF-8, schema failure or `schema_version != 1`: the original bytes (and key) go to `TOPIC_TRANSACTIONS_DLQ` with headers `error=<message>` and `original_topic=<topic>`, and `chronosml_errors_total{type="validation"}` increases.
2. Valid: score with the model (same feature order and threshold rule as `/predict`) and run `INSERT INTO decisions (...) VALUES (%(name)s, ...) ON CONFLICT (transaction_id) DO NOTHING` (psycopg parameters, no string formatting). `features_ref` is `kafka:<topic>:<partition>:<offset>`. The write is timed by `chronosml_db_write_duration_seconds`.
3. Offsets are committed after the whole poll batch has been handled, never before the write: at-least-once delivery. A redelivered message hits the `ON CONFLICT` clause and adds no row.
4. Database failure (connection, server): `chronosml_errors_total{type="db"}`, no commit, retry with exponential backoff (0.5 s doubling, capped at 10 s) until it succeeds or the app stops. Kafka failures (poll, commit, DLQ delivery) count as `type="kafka"`; the DLQ send is retried the same way.
5. `chronosml_events_consumed_total{topic}` counts every handled message (stored, duplicate or dead-lettered). `chronosml_consumer_lag{topic,group}` is the sum over assigned partitions of end offset minus position, refreshed every 5 s.

`GET /ready` checks PostgreSQL with `SELECT 1` on a short-lived connection (2 s timeout) and Redpanda with a cluster metadata request (2 s timeout, result cached for 5 s).

Assumptions (CONTRACT is silent):

- A **permanent** database error (constraint or data error, which a retry cannot fix) is counted as `type="db"`, the message is sent to the DLQ with `error=database rejected the decision: ...`, and its offset is then committed, so one poison message cannot block the partition. Without this the loop would retry forever.
- A scoring failure (model error or score outside [0, 1]) is handled the same way and counted as `type="model"`.
- If no model is loaded the consumer is not started (nothing is consumed or lost) and `/ready` reports `model: fail`.
- Backoff and lag interval are constants in `consumer.py`, not environment variables, because CONTRACT section 3 defines none for them.
- `create_app(start_consumer=True)` without a `consumer_factory` raises `ConsumerNotConfigured` (a `NotImplementedError` subclass, as before). The factory is called as `consumer_factory(metrics, backend)`; `__main__` passes `lambda metrics, model: build_consumer(cfg, model, metrics)`.

## Model loading

`MODEL_PATH` points to `model.json` inside an artifact directory (`model.json`, `model.json.sha256`, `metadata.json`, optional signature files). `FileModel`:

1. refuses pickle/joblib and other forbidden extensions and any name other than `model.json`;
2. runs `artifact.verify_artifact` on the directory (sha256, metadata, `feature_names`, unexpected files) before anything is parsed;
3. re-hashes the bytes it reads and parses exactly those bytes with xgboost (imported lazily);
4. takes the version from `metadata.json`.

Any failure is logged, the service still starts, `/ready` reports `"model": "fail"` and `/predict` answers 503 `not_ready`.

## Assumptions (where CONTRACT is silent; aligned with the stub unless noted)

- `MODEL_URI` (`models:/chronosml-fraud@<alias>` or `models:/chronosml-fraud/<version>`), when non-empty, is resolved through the MLflow REST API at `MLFLOW_TRACKING_URI` (default `http://mlflow:5000`): alias or version lookup, artifact listing, then download through the tracking server artifact proxy (`/get-artifact`) with httpx. The `mlflow` package is not in the image, and no MinIO credentials are needed. Files go to a fresh directory under `/tmp` (the root filesystem is read-only), are verified (sha256, metadata, allowed files) and the directory is removed. `model_version` is the registered version. An unreachable MLflow, a missing alias or a failed verification keeps `/ready` at 503 `not_ready`, retried with backoff (1 s doubling, 30 s cap); an unverified model is never served. A malformed `MODEL_URI` or tracking URI exits with code 2. When `MODEL_URI` is empty, `MODEL_PATH` is used. If both are empty, startup fails.
- `FRAUD_THRESHOLD` defaults to `0.5` when empty and must be within [0, 1].
- Feature order for the model is `MODEL_FEATURES`: `Time`, `V1`..`V28`, `Amount`. The request `amount` becomes `Amount`.
- `decision` is `fraud` when `fraud_score >= threshold` (the boundary is fraud). The score is not rounded before the comparison.
- `scored_at` is UTC with milliseconds and `Z`.
- Error codes: malformed JSON gives 400 `invalid_request`. Schema failures (missing field, wrong type, extra feature, body that is not an object) give 422 `validation_error`, as in the stub. Unknown path gives 404 and wrong method 405, both `invalid_request`. A failing model gives 500 `internal_error` without a stack trace. No model gives 503 `not_ready`. Malformed JSON is detected before the model check, so it answers 400 even when no model is loaded; any well-formed body answers 503 in that case.
- `request_id` is 8 hex characters, generated per request.
- `X-Model-Version` is on every response, errors included. Its value is the loaded model version, or `none` when no model is loaded (the stub uses `stub-0`).
- `/ready` 503 body is `{"status":"not_ready","checks":{...}}` exactly as in CONTRACT section 2. The default PostgreSQL and Redpanda probes are TCP connects with a 2 s timeout.
- `chronosml_http_requests_total` and the request duration histogram use the `path` label only for the four known routes; every other path is `other`.
- `chronosml_errors_total{service="inference-api",type}` types: `validation` (400, 422), `model` (no model, scoring failure, model load failure at startup), `internal` (unexpected failure). `db` and `kafka` are raised by the consumer.
- `chronosml_model_info` is only present while a model is loaded.
- Latency histogram buckets are those of CONTRACT section 4. The 20 ms p99 value is an objective, not a result (`TODO(measure)`).

## Tests

```bash
python -m pytest tests/app/test_t055_inference_api.py tests/app/test_t056_inference_consumer.py
```

The HTTP tests use the FastAPI TestClient with a fake backend. The consumer tests drive the real loop with a fake Kafka source, dead-letter sink and database. One live test starts the pinned PostgreSQL image with `application/db/init.sql` and runs the real `db.py` against it (Docker required). xgboost and the Kafka client are not needed on the host.
