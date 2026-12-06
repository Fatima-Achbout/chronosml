# Engineer 1 stubs

STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10).

These stand-ins let the platform (Compose, Kubernetes, CI) be integrated before Engineers 2 and 3 deliver the real components. They honour `docs/CONTRACT.md` but contain **no real ML** and no production logic. **Each stub must be removed when its real counterpart is delivered.**

| Stub | Folder | Stands in for | Implements | Does NOT implement | Remove when |
|---|---|---|---|---|---|
| Producer | `producer/` | `application/producer` (E2) | Reads the `DATASET_PATH` CSV (`Time,V1..V28,Amount,Class`), builds CONTRACT section 5 events (schema_version 1, uuid4 ids, UTC ms timestamp, `label_available=true`, `source=dataset`), publishes to `TOPIC_TRANSACTIONS` keyed by `transaction_id` at `PRODUCER_RATE_EPS` events/s, loops the file. `--from-jsonl <file>` publishes the lines verbatim once and exits. HTTP 8001: `/health`, `/ready` (503 when the broker is unreachable), `/metrics` (`chronosml_events_published_total{topic}`, `chronosml_errors_total{service,type}`). Fails fast naming any missing variable. | Drift/poison injection sources, scenario-specific traffic profiles, schema validation of dataset values beyond numeric parsing, delivery guarantees beyond `acks=1`. | E2 delivers `application/producer` with its Dockerfile (CONTRACT section 10, Sprint 2). |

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
