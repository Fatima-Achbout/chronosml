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
