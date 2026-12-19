# Engineer 1 stubs

STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10).

**Status (T-058):** the real `application/producer` and `application/inference-api` now exist and are built by `docker-compose.yml`. Their stubs are **kept** for platform tests (`compose.stubs.yml`, `tests/e2e/test_t013_compose_mvp.py`, Kubernetes and CI checks that need no model or dataset). The real path is covered by `tests/e2e/test_t058_real_mvp.py` (`tests/e2e/compose.real.yml`). **Status (T-082):** the real forecaster `application/forecaster` now exists (ARIMA with a baseline fallback, built by `docker-compose.yml`) and `tests/e2e/compose.real.yml` no longer overrides it. The **forecaster stub stays** for the platform fallback tests (`tests/e2e/test_t035_forecast_fallback.py`, `tests/stubs/test_t033_forecaster_stub.py`), because only the stub can publish stale, NaN, negative or missing signals on demand.

These stand-ins let the platform (Compose, Kubernetes, CI) be integrated before Engineers 2 and 3 deliver the real components. They honour `docs/CONTRACT.md` but contain **no real ML** and no production logic. **Each stub must be removed when its real counterpart is delivered.**

| Stub | Folder | Stands in for | Implements | Does NOT implement | Remove when |
|---|---|---|---|---|---|
| Producer | `producer/` | `application/producer` (E2) | Reads the `DATASET_PATH` CSV (`Time,V1..V28,Amount,Class`), builds CONTRACT section 5 events (schema_version 1, uuid4 ids, UTC ms timestamp, `label_available=true`, `source=dataset`), publishes to `TOPIC_TRANSACTIONS` keyed by `transaction_id` at `PRODUCER_RATE_EPS` events/s, loops the file. `--from-jsonl <file>` publishes the lines verbatim once and exits. HTTP 8001: `/health`, `/ready` (503 when the broker is unreachable), `/metrics` (`chronosml_events_published_total{topic}`, `chronosml_errors_total{service,type}`). Fails fast naming any missing variable. | Drift/poison injection sources, scenario-specific traffic profiles, schema validation of dataset values beyond numeric parsing, delivery guarantees beyond `acks=1`. | E2 delivers `application/producer` with its Dockerfile (CONTRACT section 10, Sprint 2). |
| Inference API | `inference-api/` | `application/inference-api` (E2) | CONTRACT sections 2, 4, 5, 6 on port 8000: `/health`, `/ready` (checks `model`, `postgres`, `redpanda`; 503 body per contract), `POST /predict` (header `X-Model-Version` on every response, contract error format with `request_id`), `/metrics` (all inference-api metrics, buckets 0.001..1, `chronosml_model_info=1`, `chronosml_consumer_lag`). A background thread consumes `TOPIC_TRANSACTIONS` (group `KAFKA_CONSUMER_GROUP`), sends invalid events to `TOPIC_TRANSACTIONS_DLQ` (headers `error`, `original_topic`, `chronosml_errors_total{type="validation"}`), and inserts valid decisions with `ON CONFLICT (transaction_id) DO NOTHING` and `features_ref` `kafka:<topic>:<partition>:<offset>`. Model: fixed logistic of a linear combination of `amount` and a few features, `model_name` `chronosml-fraud`, `model_version` `stub-0`, `model_sha256` = SHA-256 of the coefficient JSON. Fails fast naming any missing variable. | XGBoost, MLflow/`MODEL_URI`/`MODEL_PATH` loading, real scoring quality, schema creation (the `decisions` table must exist, see `application/db/init.sql`), delivery guarantees beyond at-least-once. | E2 delivers `application/inference-api` with its Dockerfile (CONTRACT section 10, Sprint 2). |

## Forecaster stub usage

```bash
docker build -t chronosml/forecaster-stub:test infrastructure/stubs/forecaster
docker run --rm --read-only --tmpfs /tmp -p 127.0.0.1:8002:8002 \
  -e STUB_FORECAST_MODE=constant -e STUB_FORECAST_VALUE=50 -e FORECAST_REFRESH_SECONDS=30 \
  chronosml/forecaster-stub:test
```

`STUB_FORECAST_MODE` (default `constant`) selects the signal published on `/metrics` (port 8002, with `/health` and `/ready`):

| Mode | `chronosml_forecast_requests_per_second{horizon="5m"}` | `chronosml_forecast_timestamp_seconds` |
|---|---|---|
| `constant` | `STUB_FORECAST_VALUE` (default 50) | refreshed every `FORECAST_REFRESH_SECONDS` |
| `schedule` | value of the last row of the CSV `STUB_FORECAST_SCHEDULE` (`offset_seconds,value`, offset counted from process start) whose offset has passed | refreshed every `FORECAST_REFRESH_SECONDS` |
| `stale` | `STUB_FORECAST_VALUE` | frozen at process start minus 600 s |
| `nan` | `NaN` | refreshed |
| `negative` | `-1.0` | refreshed |
| `missing` | gauge not exposed | refreshed |

`chronosml_errors_total{service="forecaster"}` is always exposed. Compose: `infrastructure/stubs/compose.stubs.yml` runs the stub by default; set `STUB_FORECAST_MODE` in the shell to change the mode. Compose does not mount a schedule file; for `schedule` mount the CSV and set `STUB_FORECAST_SCHEDULE` to its container path.

Assumptions (CONTRACT silent): `STUB_FORECAST_*` variables exist only for the stub. `missing` omits only the forecast gauge, the timestamp and error counter stay. Before the first schedule offset the first row's value applies. The schedule is read once at start. The image has no model and no VictoriaMetrics access (`VM_URL` is ignored).

Tests: `python -m pytest tests/stubs/test_t033_forecaster_stub.py` (the live part needs Docker).

## Inference API stub usage


```bash
docker build -t chronosml/inference-api-stub:test infrastructure/stubs/inference-api
docker run --rm --read-only --tmpfs /tmp -p 127.0.0.1:8000:8000 \
  -e KAFKA_BOOTSTRAP_SERVERS=redpanda:9092 -e TOPIC_TRANSACTIONS=transactions \
  -e TOPIC_TRANSACTIONS_DLQ=transactions.dlq -e KAFKA_CONSUMER_GROUP=inference-api \
  -e POSTGRES_HOST=postgres -e POSTGRES_PORT=5432 -e POSTGRES_USER=chronos \
  -e POSTGRES_PASSWORD=change-me-dev-only -e POSTGRES_DB=chronosml \
  chronosml/inference-api-stub:test
```

Assumptions (CONTRACT silent): `MODEL_URI`, `MODEL_PATH` and `FRAUD_THRESHOLD` are optional (default threshold `0.5`, must be in 0..1). `/predict` only needs the model, so it works while PostgreSQL or Redpanda are down; `/ready` reports them. A JSON body that is not an object, or that fails the schema, returns 422; unparsable JSON returns 400. Unknown paths return 404 and wrong methods 405, both with code `invalid_request`. The HTTP server is the Python standard library (no FastAPI). Metric label `path` is limited to the four known paths, other paths are counted as `other`. Consumer lag is the sum over assigned partitions of end offset minus position. Offsets are committed after each polled batch (at-least-once).

Tests: `python -m pytest tests/stubs/test_t010_inference_stub.py` (the live part needs Docker).

## Producer stub usage

```bash
docker build -t chronosml/producer-stub:test infrastructure/stubs/producer
docker run --rm --read-only --tmpfs /tmp \
  -e KAFKA_BOOTSTRAP_SERVERS=redpanda:9092 -e TOPIC_TRANSACTIONS=transactions \
  -e DATASET_PATH=/data/creditcard.csv -e PRODUCER_RATE_EPS=50 \
  -v ./data:/data:ro chronosml/producer-stub:test
```

Replay events once: add `--from-jsonl /events/sample.jsonl` (mount the file) after the image name.

Assumption (CONTRACT silent): in `--from-jsonl` mode only `KAFKA_BOOTSTRAP_SERVERS` and `TOPIC_TRANSACTIONS` are required. `/ready` checks a TCP connection to a bootstrap server. The Kafka client is the pure-Python `kafka-python`, pinned in `requirements.txt`.

Tests: `python -m pytest tests/stubs/test_t009_producer_stub.py` (the live part needs Docker).
