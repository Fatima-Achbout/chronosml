# k6 load tests for `POST /predict`

Scripts in `k6/` (tool choice: [ADR-0005](../../docs/decisions/0005-load-generator-k6-vs-locust.md)):

| File | Purpose |
|---|---|
| `k6/lib.js` | Payload (`tests/fixtures/api/predict_request.json`, fresh `transaction_id` per request), checks, summary output. |
| `k6/baseline.js` | `constant-arrival-rate` at `BASE_RPS` for `DURATION`. |
| `k6/spike.js` | `ramping-arrival-rate`: `BASE_RPS` for 2m, ramp to 10x within 30s, hold 3m, ramp down 1m. |

Checks per request: status 200, body has `fraud_score`, `decision`, `model_version`, header `X-Model-Version` present.
Thresholds: `http_req_failed` rate < 0.01 and `http_req_duration` p(99) < 20 ms, with `abortOnFail: false`. 20 ms is an experimental objective, not a guarantee.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `TARGET_URL` | `http://inference-api:8000` | Base URL of the inference API. |
| `BASE_RPS` | `50` | Baseline requests per second (spike peak is 10x). |
| `DURATION` | `5m` | Baseline duration (`baseline.js` only). |
| `PRE_ALLOCATED_VUS`, `MAX_VUS` | 20/200 baseline, 50/1000 spike | VU pool. Raise `MAX_VUS` if k6 reports dropped iterations. |
| `TEST_ID` | `LOAD-UNSET` | Tag `test_id` on every metric. Use `LOAD-YYYYMMDD-nn`. |
| `K6_SUMMARY_PATH` | unset | Where `handleSummary` writes the full JSON summary. |
| `LATENCY_P99_MS` | `20` | p99 threshold. Change it only for smoke runs. |

Run commands, Kind port-forward and the evidence procedure are in [docs/runbooks/load-tests.md](../../docs/runbooks/load-tests.md).
Vary the producer load with `PRODUCER_RATE_EPS`. Record real runs in `docs/evidence/load-test-report.md`. Real runs are manual: results must not be fabricated. For Kind use `kubectl port-forward` (see the runbook).

## Tests

`python -m pytest tests/static/test_t036_k6.py` runs `k6 inspect` (pinned `grafana/k6` image) and a live smoke run against the inference-api stub. The smoke latency is not evidence.
