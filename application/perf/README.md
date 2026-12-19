# application/perf

`measure_inference.py` measures the latency and throughput of `POST /predict` with open-loop load (requests are sent on schedule, whether or not earlier ones have finished). It needs only the Python standard library and `httpx`.

All payloads are SYNTHETIC. The script stores no result: every number in its report is computed from the run that produced it. The 20 ms p99 figure is an experimental objective, not a guarantee.

```bash
python application/perf/measure_inference.py --base-url http://127.0.0.1:8000 --profile baseline --rate 50 --duration 5m
python application/perf/measure_inference.py --base-url http://127.0.0.1:8000 --profile spike --rate 50 --peak-factor 10
```

| Option | Default | Meaning |
|---|---|---|
| `--profile` | `baseline` | `baseline`: constant rate. `spike`: base rate for 2/6.5 of the duration, ramp to the peak in 0.5/6.5, hold 3/6.5, ramp down 1/6.5 (same shape as `tests/load/k6/spike.js`). |
| `--rate` | 50 | Base arrival rate in req/s (ADR-0005, k6 `BASE_RPS`). |
| `--peak-factor` | 10 | Spike peak = rate x factor. |
| `--duration` | 5m baseline, 6m30s spike | `30s`, `5m`, `2m30s`. |
| `--payloads` | `tests/fixtures/events/sample.jsonl` | Fixture events (`.jsonl`) or generated dataset rows (`.csv` from `data/generate_dataset.py`). A fresh `transaction_id` is set per request. |
| `--container` | `inference-api` | Container whose memory and CPU limits are recorded (repeatable). |
| `--output-dir` | `reports/perf` | Root of the output (gitignored). Writing inside `docs/evidence` is refused. |
| `--id` | next free `LOAD-YYYYMMDD-NN` (UTC) | Evidence id. |

Output: `<output-dir>/<ID>/result.json` (aggregates, environment, objective evaluation and one record per request: send time, latency in ms, HTTP status) and `result.md`.

Reported values: client-side p50, p95, p99 and max, achieved throughput, error rate, generator send lag (a large lag means the load generator was the limit), server-side percentiles estimated from the `/metrics` histogram buckets before and after the run (labelled as estimates), and the environment (OS, CPU, RAM, Docker version, container limits, model version, git SHA, UTC start and end).

Verdict: `objective met` when the client-side p99 is below 20 ms and the error rate is below 0.01 (the k6 thresholds), otherwise `objective not met` with the reasons.

Exit codes: 0 report written, 2 invalid arguments, 3 report written but no request succeeded.

Runbook: [docs/runbooks/load-tests.md](../../docs/runbooks/load-tests.md). Test: `tests/app/test_t083_perf_measure.py`.
