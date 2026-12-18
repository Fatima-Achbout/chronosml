# inference-api (HTTP layer)

Owner: Engineer 2. FastAPI service on port 8000 (CONTRACT sections 1, 2, 3, 4, 7). It scores **synthetic** card transactions with the XGBoost artifact. It is a demo, not a banking system, and nothing here is a measurement of real-world performance.

This folder holds the HTTP layer only: `/health`, `/ready`, `/predict`, `/metrics`, model loading from `MODEL_PATH`, error format and metrics. The Kafka consumer and the PostgreSQL decision writer are a later task (`create_app(..., start_consumer=True)` raises `NotImplementedError`). Until then the consumer-side metrics (`chronosml_events_consumed_total`, `chronosml_consumer_lag`, `chronosml_db_write_duration_seconds`) are exposed at zero. The Engineer 1 stub in `infrastructure/stubs/inference-api/` still runs the full MVP path.

## Layout

| File | Content |
|---|---|
| `chronos_inference/api.py` | `create_app(config, backend, probes, start_consumer=False)` |
| `chronos_inference/config.py` | environment variables (fail fast, no values in messages) |
| `chronos_inference/model.py` | `ModelBackend` protocol, `FileModel` |
| `chronos_inference/metrics.py` | stdlib Prometheus registry |
| `chronos_inference/probes.py` | injectable `/ready` probes (TCP connect by default) |
| `chronos_inference/schemas.py` | byte-identical copy of `application/schemas/chronosml_schemas.py` |
| `chronos_inference/artifact.py` | byte-identical copy of `models/artifact/chronosml_artifact.py` |

Update the two vendored copies by copying the source file over them. A test fails when they differ.

## Run

Build context is this folder:

```bash
docker build -t chronosml/inference-api:dev application/inference-api
```

Environment: the variables of CONTRACT section 3 (`.env.example`). Missing variables stop the process with exit code 2 and a log line that names them. Values are never logged, `POSTGRES_PASSWORD` included.

## Model loading

`MODEL_PATH` points to `model.json` inside an artifact directory (`model.json`, `model.json.sha256`, `metadata.json`, optional signature files). `FileModel`:

1. refuses pickle/joblib and other forbidden extensions and any name other than `model.json`;
2. runs `artifact.verify_artifact` on the directory (sha256, metadata, `feature_names`, unexpected files) before anything is parsed;
3. re-hashes the bytes it reads and parses exactly those bytes with xgboost (imported lazily);
4. takes the version from `metadata.json`.

Any failure is logged, the service still starts, `/ready` reports `"model": "fail"` and `/predict` answers 503 `not_ready`.

## Assumptions (where CONTRACT is silent; aligned with the stub unless noted)

- `MODEL_URI` is accepted but MLflow loading is not part of this task. When it is set, a warning is logged and `MODEL_PATH` is used. If both are empty, startup fails.
- `FRAUD_THRESHOLD` defaults to `0.5` when empty and must be within [0, 1].
- Feature order for the model is `MODEL_FEATURES`: `Time`, `V1`..`V28`, `Amount`. The request `amount` becomes `Amount`.
- `decision` is `fraud` when `fraud_score >= threshold` (the boundary is fraud). The score is not rounded before the comparison.
- `scored_at` is UTC with milliseconds and `Z`.
- Error codes: malformed JSON gives 400 `invalid_request`. Schema failures (missing field, wrong type, extra feature, body that is not an object) give 422 `validation_error`, as in the stub. Unknown path gives 404 and wrong method 405, both `invalid_request`. A failing model gives 500 `internal_error` without a stack trace. No model gives 503 `not_ready`. Malformed JSON is detected before the model check, so it answers 400 even when no model is loaded; any well-formed body answers 503 in that case.
- `request_id` is 8 hex characters, generated per request.
- `X-Model-Version` is on every response, errors included. Its value is the loaded model version, or `none` when no model is loaded (the stub uses `stub-0`).
- `/ready` 503 body is `{"status":"not_ready","checks":{...}}` exactly as in CONTRACT section 2. The default PostgreSQL and Redpanda probes are TCP connects with a 2 s timeout.
- `chronosml_http_requests_total` and the request duration histogram use the `path` label only for the four known routes; every other path is `other`.
- `chronosml_errors_total{service="inference-api",type}` types: `validation` (400, 422), `model` (no model, scoring failure, model load failure at startup), `internal` (unexpected failure). `db` and `kafka` stay at zero in this layer.
- `chronosml_model_info` is only present while a model is loaded.
- Latency histogram buckets are those of CONTRACT section 4. The 20 ms p99 value is an objective, not a result (`TODO(measure)`).

## Tests

```bash
python -m pytest tests/app/test_t055_inference_api.py
```

The tests use the FastAPI TestClient with a fake backend. xgboost is not needed on the host.
