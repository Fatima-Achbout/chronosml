# Producer (`producer`, port 8001)

Owner: Engineer 2. Contract: [docs/CONTRACT.md](../../docs/CONTRACT.md) sections 1, 3, 4, 5 and 8.

The producer reads the dataset CSV and publishes schema v1 transaction events to Redpanda at a fixed rate. The data is **synthetic** (`data/generate_dataset.py`); nothing here is real banking data and no result is a real-world claim.

## Layout

| Path | Content |
|---|---|
| `chronos_producer/schemas.py` | Byte-identical copy of `application/schemas/chronosml_schemas.py` (vendoring rule in `application/schemas/README.md`). Edit the original, then copy it. |
| `chronos_producer/config.py` | Environment variables, fail fast naming every missing variable, never printing values. |
| `chronos_producer/dataset.py` | Streams CSV rows with the `csv` module, checks the header, loops at end of file. |
| `chronos_producer/events.py` | Row to `TransactionEventV1` dict; every event is validated. |
| `chronos_producer/rate.py` | Token bucket with an injectable clock, plus the rate schedule (`RateSchedule`, `ScheduledBucket`). |
| `chronos_producer/profiles.py` | Traffic profiles `normal` and `drift-injection` (vendored seasonal transform). |
| `chronos_producer/metrics.py` | Prometheus text exposition (standard library). |
| `chronos_producer/publisher.py` | `Publisher` interface and the Kafka implementation (client imported lazily). |
| `chronos_producer/stream.py` | Rate-limited stream loop, JSONL replay, worker with reconnect. |
| `chronos_producer/app.py` | FastAPI app: `/health`, `/ready`, `/metrics`. |
| `Dockerfile`, `requirements.txt`, `.dockerignore` | Image `chronosml/producer` (build context: this folder). |

## Environment variables

| Variable | Example | Notes |
|---|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | `redpanda:9092` | Required. Comma separated list allowed. |
| `TOPIC_TRANSACTIONS` | `transactions` | Required. |
| `PRODUCER_RATE_EPS` | `50` | Required. Events per second, greater than 0, fractional allowed (`0.5` = one event every 2 s). |
| `DATASET_PATH` | `/data/creditcard.csv` | Required. CSV with header `Time,V1..V28,Amount,Class`. |
| `LOG_LEVEL` | `INFO` | Optional. Logs go to stdout, one line each. |
| `PRODUCER_PROFILE` | `normal` | Optional (ADR-0017, not in CONTRACT section 3). `normal` or `drift-injection`. Any other value stops the process with exit code 2. |
| `PRODUCER_RATE_SCHEDULE` | `/schedule.csv` | Optional (ADR-0017). Path of a CSV `offset_seconds,rate`. Unset: constant `PRODUCER_RATE_EPS`. |

A missing or blank variable stops the process with exit code 2 and a log line that names all of them, for example `missing required environment variable(s): PRODUCER_RATE_EPS, DATASET_PATH`. Values are never logged. With `--from-jsonl` only the first two are required.

## Run

Docker (build context is this folder):

```bash
docker build -t chronosml/producer:dev application/producer
docker compose up -d --wait producer          # uses docker-compose.yml, needs data/creditcard.csv
```

Without Docker, from `application/producer/` with `pip install -r requirements.txt`:

```bash
python -m chronos_producer
```

One-shot replay of a JSONL file (used by tests): each non-blank line is published **verbatim** once, key = its `transaction_id` (empty key if the line has none), then the process exits with code 0, or 1 if a delivery failed. Invalid lines are published as they are, so the dead-letter path can be exercised.

```bash
docker run --rm --network <net> -v "$PWD/tests/fixtures/events/sample.jsonl:/in/sample.jsonl:ro" \
  -e KAFKA_BOOTSTRAP_SERVERS=redpanda:9092 -e TOPIC_TRANSACTIONS=transactions \
  chronosml/producer:dev --from-jsonl /in/sample.jsonl
```

The container works with `--read-only --tmpfs /tmp`, runs as UID 10001 and contains no secrets.

## HTTP endpoints (port 8001)

| Endpoint | Behaviour |
|---|---|
| `GET /health` | `200 {"status":"ok"}`. Liveness only, no dependency checks. |
| `GET /ready` | `200 {"status":"ready","checks":{"dataset":"ok","redpanda":"ok"}}` when the dataset file is readable (header and at least one row) and a broker address accepts a TCP connection. Otherwise `503 {"status":"not_ready","checks":{...}}` with `"fail"` on the failing check. |
| `GET /metrics` | Prometheus text format. |

## Metrics

| Metric | Type | Labels |
|---|---|---|
| `chronosml_events_published_total` | counter | `topic` |
| `chronosml_errors_total` | counter | `service="producer"`, `type` (`validation`, `model`, `db`, `kafka`, `internal`) |

All five error types are always exposed (value 0 until they happen). `events_published_total` counts events **acknowledged by the broker** (`acks=all`).

## Behaviour

- Rows are read in file order and the file starts over at the end. A Class 1 row is a fraud event (label 1) and a Class 0 row is a normal event (label 0). The fraud share of the stream is therefore the fraud share of the file, which is set when the dataset is generated: `python data/generate_dataset.py --fraud-rate 0.0017` (default; see `data/README.md`).
- Event: fresh UUID v4 `event_id` and `transaction_id` (from an injectable random generator), `event_timestamp` in UTC with milliseconds and `Z`, `amount`, the 29 features `Time`, `V1`..`V28`, `label_available` true, `label` from `Class`, `source` `dataset`.
- Every event is validated with `TransactionEventV1` before it is sent. An invalid row (non-numeric value, `Class` not 0 or 1, wrong number of columns) is logged, skipped, and counted in `chronosml_errors_total{service="producer",type="validation"}`.
- Rate limit: token bucket of capacity one token, so events leave evenly spaced at `PRODUCER_RATE_EPS`. Invalid rows do not use tokens.
- Kafka client: `kafka-python` (pinned), key `transaction_id`, JSON UTF-8 value, `acks=all`. A failed delivery increments `type="kafka"`.

## Assumptions where the contract is silent

- `/ready` for the producer reports the checks `dataset` and `redpanda` (the contract defines the check names only for `inference-api`). The broker check is a TCP connection, not a metadata request.
- The service starts and answers `/health` even when the broker is down. It retries the connection every 2 s and counts each failure as `type="kafka"`. A bad dataset is retried every 5 s and counted as `type="internal"`, with `/ready` at 503.
- The producer does not create the topic. Partitions (3) and the DLQ topic come from the platform (`redpanda` setup).
- If the dataset file has no data rows the producer does not loop; it reports the error and stays not ready.

## Traffic profiles (ADR-0017)

`PRODUCER_PROFILE` and `PRODUCER_RATE_SCHEDULE` are proposed in [docs/decisions/0017-producer-traffic-profile.md](../../docs/decisions/0017-producer-traffic-profile.md) (Proposed; a contract PR is needed to add them to CONTRACT section 3). The defaults keep the behaviour described above.

- `normal`: events have `source` `dataset` and the values of the CSV.
- `drift-injection` (scenario 2): events have `source` `drift-injection`. The producer applies on the fly the same transform as `data/generate_dataset.py --profile seasonal` to legit rows (Class 0): `Amount` x 1.8, `Time` + 10800, `V2` +1.2, `V5` -1.0, `V7` +1.5, `V9` -1.2. Fraud rows and labels are unchanged. The transform is a vendored copy in `chronos_producer/profiles.py`; `tests/ml/test_t070_profiles.py` checks the constants and the output against the generator (within 3e-6 per cell). The input file stays the normal dataset, so no second CSV is needed.
- `poisoned-test` (a schema `source` value) is not produced by this service: poisoned data is a training-data matter (`data/generate_dataset.py --profile poisoned`).

Rate schedule: a step function. Header `offset_seconds,rate`, offsets strictly increasing and at least 0, rates finite and greater than 0, for example `0,20` / `120,200` / `300,20` for baseline, spike, baseline. The rate of a row holds until the next offset and the last rate holds afterwards. The clock starts when the stream starts (after each broker reconnect it starts again), and before the first offset `PRODUCER_RATE_EPS` applies. The schedule applies to the Kafka path only (the producer does not touch the HTTP load tests). A missing or invalid file stops the process with exit code 2.

Limits: the schedule is not looped, the rate is an upper bound (the producer cannot exceed what the broker acknowledges quickly enough), and no measurement of achieved throughput is recorded here (`TODO(measure)`, see `docs/runbooks/load-tests.md`).

## Tests

`python -m pytest tests/app/test_t054_producer.py tests/ml/test_t070_profiles.py` (host tests use fakes for the publisher and the clock; the `live` tests need Docker and start the pinned Redpanda image).
