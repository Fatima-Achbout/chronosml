# Runbook: k6 load tests (baseline and spike)

## Purpose

Run the k6 baseline and spike tests against `POST /predict` (ADR-0005, project.txt sections 8 and 11). The scripts are in `tests/load/k6/`; parameters are listed in `tests/load/README.md`.

The targets "< 20 ms" and "x10 traffic peak" are demonstration objectives, not guarantees. Real runs are manual. Results must not be fabricated or copied from smoke runs: write only numbers that a real run printed.

## Prerequisites

- Docker. The tool runs from the pinned image `grafana/k6:0.54.0` (same pin as `tests/_lib/tools.py`).
- A running target: the Compose stack (real services or the E1 stubs) or the Kind cluster.
- Run commands from the repository root. Pick a test ID `LOAD-YYYYMMDD-nn`.

## Run against Docker Compose

1. Start the stack (stubs shown; drop the second `-f` file when the real services exist):

   ```bash
   docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
   ```

2. Run the baseline on the Compose network `chronosml`. `docker-compose.yml` sets the network name explicitly (`networks: chronosml: name: chronosml`), so Docker does not add a project prefix; confirm with `docker network ls`. `TARGET_URL` defaults to `http://inference-api:8000`, which resolves inside that network.

   ```bash
   mkdir -p out
   docker run --rm --network chronosml \
     -v "$PWD":/repo:ro -v "$PWD/out":/out \
     -e TEST_ID=LOAD-20261206-01 -e BASE_RPS=50 -e DURATION=5m \
     -e K6_SUMMARY_PATH=/out/LOAD-20261206-01.json \
     grafana/k6:0.54.0 run /repo/tests/load/k6/baseline.js
   ```

3. Run the spike (base rate 2m, 10x within 30s, hold 3m, ramp down 1m; total 6m30s):

   ```bash
   docker run --rm --network chronosml \
     -v "$PWD":/repo:ro -v "$PWD/out":/out \
     -e TEST_ID=LOAD-20261206-02 -e BASE_RPS=50 \
     -e K6_SUMMARY_PATH=/out/LOAD-20261206-02.json \
     grafana/k6:0.54.0 run /repo/tests/load/k6/spike.js
   ```

   PowerShell: replace `"$PWD"` by `${PWD}` and the line continuation `\` by a backtick. Write `out/` outside version control (it is not tracked).

## Run against Kind (port-forward)

1. Port-forward the inference API Service (namespace `chronosml-app`, or `chronosml-test` for chaos runs; check with `kubectl get svc -A`):

   ```bash
   kubectl --context kind-chronosml -n chronosml-app port-forward svc/inference-api 8000:8000
   ```

2. In a second terminal, run k6. On Docker Desktop (Windows, macOS) the container reaches the host through `host.docker.internal`:

   ```bash
   docker run --rm \
     -v "$PWD":/repo:ro -v "$PWD/out":/out \
     -e TARGET_URL=http://host.docker.internal:8000 -e TEST_ID=LOAD-20261206-03 \
     -e K6_SUMMARY_PATH=/out/LOAD-20261206-03.json \
     grafana/k6:0.54.0 run /repo/tests/load/k6/spike.js
   ```

   On Linux, `kubectl port-forward` listens only on 127.0.0.1 of the host, which a bridged container cannot reach. Run k6 with the host network instead:

   ```bash
   docker run --rm --network host \
     -v "$PWD":/repo:ro -v "$PWD/out":/out \
     -e TARGET_URL=http://127.0.0.1:8000 -e TEST_ID=LOAD-20261206-03 \
     -e K6_SUMMARY_PATH=/out/LOAD-20261206-03.json \
     grafana/k6:0.54.0 run /repo/tests/load/k6/spike.js
   ```

A `port-forward` tunnels through one pod and adds latency, so it is unsuitable for the 20 ms objective and does not exercise the Service load balancing. For the scaling demonstration run k6 inside the cluster (Job or pod in `chronosml-test`) with `TARGET_URL=http://inference-api.chronosml-app.svc.cluster.local:8000`, and state which mode was used in the report.

## Vary producer load

The producer publishes at `PRODUCER_RATE_EPS` events per second (default 50, CONTRACT section 11). Change it in `.env` and recreate the producer to load the Redpanda path alongside the HTTP path:

```bash
# .env: PRODUCER_RATE_EPS=200
docker compose up -d --force-recreate producer
```

Record the value used. `BASE_RPS` (HTTP) and `PRODUCER_RATE_EPS` (stream) are independent.

## Python measurement script (client-side and server-side percentiles)

`demo.ps1 -Target compose -Action perf` runs both Python measurements below with their default baseline parameters (add `-DryRun` to print the commands).

`application/perf/measure_inference.py` complements k6. It sends open-loop load to `POST /predict`, records latency and status of every request, scrapes `/metrics` before and after, and captures the environment. It needs Python 3.12 and `httpx` (`pip install -r tests/requirements-app.txt`). The payloads are SYNTHETIC.

1. Start the real Compose stack (the stubs also work but their numbers say nothing about the real model). The inference API listens on `127.0.0.1:8000`:

   ```bash
   docker compose up -d --wait
   ```

2. Run a profile from the repository root. `--container` names the container whose limits are recorded (check with `docker ps`):

   ```bash
   python application/perf/measure_inference.py --profile baseline --rate 50 --duration 5m --container inference-api
   python application/perf/measure_inference.py --profile spike --rate 50 --peak-factor 10 --container inference-api
   ```

   Defaults match ADR-0005 and `tests/load/k6`: 50 req/s, spike x10 over 6m30s. Rates and durations are options; see `application/perf/README.md`.

3. Read the output in `reports/perf/LOAD-YYYYMMDD-NN/result.md` and `result.json`. The folder is gitignored and the script refuses to write into `docs/evidence`. The id is the next free `LOAD-YYYYMMDD-NN` of the UTC day.

The report ends with `objective met` or `objective not met` for the experimental objective (client-side p99 below 20 ms and error rate below 0.01). Either is a result to report. The server-side percentiles are estimates interpolated from histogram buckets. A large generator send lag in the report means the load generator was the limit, so the numbers say nothing about the target. Run the script on the same host as the target, or state otherwise in the report.

### Copy the numbers into the evidence report by hand

The committed `docs/evidence/load-test-report.md` keeps `TODO(measure)` and `Verdict NOT RUN`. Do not edit it in place. Copy it to `docs/evidence/runs/<test-id>/summary.md` (see [docs/evidence/README.md](../evidence/README.md)) and replace each `TODO(measure)` with the matching value of `result.md`, typed by hand: test id, UTC start and end, CPU, RAM, OS, Docker resources (container limits), tool (`measure_inference.py` and the git SHA), profile, rate, peak factor, duration, throughput, p50, p95, p99, error rate. Copy `result.json` and `result.md` into the `logs/` folder of the run. Write the pass criteria before the run and set the verdict from the observed result. Never edit numbers and never copy numbers from a smoke run.

## End-to-end measurement on the Kafka path

`application/perf/measure_e2e.py` measures producer -> Redpanda -> inference API consumer -> PostgreSQL. It needs only Python 3.12 and the Docker CLI on the host (rpk and psql run inside the stack). The data is SYNTHETIC and the numbers describe one run on one machine, not real-world performance.

1. Start the real Compose stack (the producer must be able to read a dataset, see `docs/runbooks/local-compose.md`):

   ```bash
   docker compose up -d --wait
   ```

2. Run a profile from the repository root:

   ```bash
   python application/perf/measure_e2e.py --profile baseline --rate 50 --duration 60s
   python application/perf/measure_e2e.py --profile spike --rate 50 --peak-factor 10
   ```

   The script stops the stack producer, waits until the consumer is idle, then starts a one-off producer container (`docker compose run`) with `PRODUCER_RATE_EPS` for the baseline, or with `PRODUCER_RATE_SCHEDULE` (a CSV `offset_seconds,rate` of ADR-0017) for the spike (same shape as `tests/load/k6/spike.js`: base rate, ramp up in steps, hold, ramp down). It stops after the expected number of events, waits for the last decision (`--drain-timeout`), and removes its container. Use `--events N` to stop after N events, and `--project`, `--compose-file`, `--env-file` for a non-default stack. To replay generated events instead, run the producer image with `--from-jsonl` (see `application/producer/README.md`); `event_timestamp` is then the generation time of the file, so the latency includes the age of the file and the script does not use that mode.

3. Read `reports/perf/E2E-YYYYMMDD-NN/result.md` and `result.json` (gitignored; the script refuses to write into `docs/evidence`).

What is computed, all from the run:

- Latency per decision: `decisions.created_at - decisions.event_timestamp` in ms, from one parameterised SQL query over the run window (psql variables, no string concatenation). Percentiles p50, p95, p99, max, per phase of the profile.
- Decision throughput per second: mean over the span of the decisions and the maximum in one second, with the per-second series.
- Events published (Redpanda offsets of `transactions`), the DLQ count (offsets of `transactions.dlq`) and the expected number of decisions (events minus DLQ). `complete` is true only when the decisions in the window equal that number and none is duplicated; otherwise the exit code is 3 and the report says so.
- Maximum consumer lag: a VictoriaMetrics query (`max_over_time` of `chronosml_consumer_lag`) when it answers, else the maximum of the `/metrics` samples taken during the run. Both values are in the report. VictoriaMetrics scrapes every 15 s, so a short peak may only appear in the scrape samples.
- The environment: OS, CPU, RAM, Docker version, container limits, Compose project and files, git SHA, UTC start and end.

Clock caveat: `event_timestamp` is stamped by the producer container and `created_at` by PostgreSQL `now()` (the start of the INSERT transaction). Under Docker Compose both use the clock of one host kernel, so there is no clock skew. `event_timestamp` has millisecond precision (truncated). On several hosts (multi-node Kind, remote) the difference would include the clock offset between nodes, so do not use this method there without synchronised clocks. The latency also includes producer batching, Redpanda and the consumer poll.

Copy numbers into the evidence report by hand, as for the HTTP measurement above (copy `docs/evidence/load-test-report.md` to `docs/evidence/runs/<test-id>/summary.md`, replace each `TODO(measure)` from `result.md`, keep `result.json` in `logs/`). Never copy numbers from a smoke run.

## What to record

Copy into `docs/evidence/load-test-report.md` (replace every TODO from real values only):

- Test ID, start and end in UTC, evidence owner.
- Hardware: CPU, RAM, OS, Docker/Kind resources.
- Versions: k6 image and digest (`docker image inspect grafana/k6:0.54.0 --format '{{.Id}}'`), service image tags, `model_version` from the response.
- Profile: baseline or spike, `BASE_RPS`, peak factor, `DURATION`, `PRODUCER_RATE_EPS`, target mode (Compose, Kind port-forward, in-cluster), replica count.
- Results from the summary printed by `handleSummary` and the JSON file: request count, throughput, p50, p95, p99, error rate, checks rate, dropped iterations (`dropped_iterations` in the JSON, raise `MAX_VUS` if present).
- Pass criteria written before the run, for example: error rate < 0.01, p99 < 20 ms (experimental objective).
- Verdict: PASS, FAIL or NOT RUN, with the observed result as it is.

k6 exits with code 99 when a threshold is crossed. That is a result to report, not a reason to change the thresholds.

## Troubleshooting

- `dial: connection refused` or `no such host`: wrong network or `TARGET_URL`; check `docker network ls` and `docker compose ps`.
- Many `dropped_iterations`: the VU pool is too small; raise `MAX_VUS` and `PRE_ALLOCATED_VUS`, or the target cannot sustain the rate (a result).
- `GoError: open ... no such file`: mount the repository root at `/repo` and pass the script as `/repo/tests/load/k6/<script>.js`.
- Summary file not written: the `/out` mount must be writable by the container user (`chmod 777 out` on Linux).
