# Runbook: Scenario 3, reactive vs forecast-assisted scaling

## Purpose

Run the same controlled traffic spike twice and compare the scaling behaviour (project.txt section 8, Sprint 5 checkpoint):

- Run A, reactive: KEDA scales on consumer lag only (`keda.forecast.enabled=false`).
- Run B, forecast-assisted: KEDA scales on the maximum of the forecast trigger and the lag trigger (`keda.forecast.enabled=true`, CONTRACT section 4).

"5 minutes ahead", "< 20 ms" and "x10 traffic peak" are demonstration objectives, not guarantees. Real runs are manual. Report only what the runs measured. Never estimate, round or copy numbers from the fixtures in `tests/fixtures/vm/` (they are synthetic and exist only for the unit test). A value that was not measured stays `TODO(measure)`.

## Precondition

1. Kind cluster `chronosml` is running (`docs/runbooks/kind-cluster.md`) and Terraform add-ons are applied, including KEDA (`kubectl get pods -n keda`).
2. The observability stack is deployed: VictoriaMetrics (`chronosml-obs`), Grafana with the dashboard `ChronosML - Predictive autoscaling`, and the scrape jobs (`observability/victoriametrics/scrape-k8s.yml`).
3. `inference-api` runs in `chronosml-app` with `keda.enabled=true`, and the producer and Redpanda are up (consumer lag is the fallback signal).
4. A forecaster publishes `chronosml_forecast_requests_per_second{horizon="5m"}` and `chronosml_forecast_timestamp_seconds`. State clearly in the evidence which one was used:
   - the real Engineer 2 forecaster (`application/forecaster`), or
   - the E1 stub `infrastructure/stubs/forecaster` in schedule mode: `STUB_FORECAST_MODE=schedule` with `STUB_FORECAST_SCHEDULE` pointing to a CSV (`offset_seconds,value`, offset counted from process start). Write the schedule so the value rises before the spike starts. A schedule is a scripted signal, not a prediction: with the stub, run B shows the KEDA mechanism, not forecast quality.
5. Check that the signal is live and fresh before each run (port-forward VictoriaMetrics first, see Capture):

   ```bash
   curl -s "http://127.0.0.1:8428/api/v1/query" --data-urlencode 'query=time() - chronosml_forecast_timestamp_seconds'
   ```

   The age must be below 120 s (`keda.forecast.staleAfterSeconds`).
6. Pick a test ID per run with the format `SC3-YYYYMMDD-nn` (docs/evidence/README.md), for example `SC3-20261206-01` for run A and `SC3-20261206-02` for run B. Note the hardware (CPU, RAM, OS, Docker/Kind resources).

## Run A: reactive

1. Disable the forecast trigger in `gitops/envs/local/values-inference-api.yaml` (`keda.forecast.enabled: false`), let ArgoCD sync, or for a local experiment set it with Helm directly:

   ```bash
   helm upgrade inference-api infrastructure/helm/chronosml-service -n chronosml-app \
     -f gitops/envs/local/values-inference-api.yaml --set keda.forecast.enabled=false
   ```

2. Confirm only the `lag` trigger exists: `kubectl get scaledobject inference-api -n chronosml-app -o jsonpath='{.spec.triggers[*].name}'` prints `lag`.
3. Wait until the replica count settles at `keda.minReplicas` (the cooldown is `keda.cooldownPeriod` seconds).
4. Record the start time in UTC (`date -u +%Y-%m-%dT%H:%M:%SZ`), then run the spike (below). Record the end time when k6 ends and the replica count has been observed after the peak.

## Run B: forecast-assisted

1. Enable the forecast trigger (`keda.forecast.enabled=true`, the default of the chart) and sync, or:

   ```bash
   helm upgrade inference-api infrastructure/helm/chronosml-service -n chronosml-app \
     -f gitops/envs/local/values-inference-api.yaml --set keda.forecast.enabled=true
   ```

2. Confirm the triggers are `forecast lag`. Confirm the forecast signal is fresh (Precondition step 5). If the stub runs in schedule mode, restart it just before the run so the schedule offsets start at zero, and note the restart time.
3. Wait until the replica count settles at `keda.minReplicas`.
4. Record the start time, run the same spike with the same parameters as run A, record the end time.

### Traffic on the Kafka path

The forecaster predicts `chronosml_events_published_total`, the rate of the producer. A k6 spike on `/predict` does not change that series: it raises the latency, not the forecast. To exercise the forecast trigger, let the producer follow a rate schedule (`PRODUCER_RATE_SCHEDULE`, ADR-0017) mounted from a ConfigMap, and restart the producer pod at the start of each run. Keep k6 at a constant low rate to measure the latency of `/predict`.

The model extrapolates a trend. It cannot see an abrupt spike that nothing announces: on a jump to 10x within 30 s, `scenario3_forecast.py` computes a lead time of 0 s or less. A ramp of several minutes gives a positive lead time.

The topic has 3 partitions (CONTRACT section 5), so a fourth replica consumes nothing from Kafka.

### Spike command

Use the same command and the same parameters in both runs (details in `docs/runbooks/load-tests.md`). Inside the cluster is preferred, because a port-forward adds latency and bypasses the Service load balancing. With a port-forward to `svc/inference-api` on port 8000 (Docker Desktop):

```bash
docker run --rm \
  -v "$PWD":/repo:ro -v "$PWD/out":/out \
  -e TARGET_URL=http://host.docker.internal:8000 -e TEST_ID=SC3-20261206-01 -e BASE_RPS=50 \
  -e K6_SUMMARY_PATH=/out/SC3-20261206-01-k6.json \
  grafana/k6:0.54.0 run /repo/tests/load/k6/spike.js
```

The profile is 2 min base rate, 10x within 30 s, hold 3 min, ramp down 1 min. Optionally apply the bounded Chaos Mesh latency experiment of `docs/runbooks/chaos.md` in the test environment during the hold phase and record that in the evidence. Note that k6 exits with code 99 when a threshold is crossed; that is a result to report.

## Capture

The script uses only the Python standard library. Port-forward VictoriaMetrics, then capture the window of each run (start and end in ISO 8601 UTC, add a minute of margin on both sides to see the replica count before and after):

```bash
kubectl -n chronosml-obs port-forward svc/victoriametrics 8428:8428

python infrastructure/scripts/capture_scaling_evidence.py \
  --vm-url http://127.0.0.1:8428 \
  --start 2026-12-06T15:00:00Z --end 2026-12-06T15:15:00Z --step 15s \
  --test-id SC3-20261206-01 --out-dir out/SC3-20261206-01 --kubectl-events
```

If the service name or namespace differs, check `kubectl get svc -A | grep victoria`. The script queries `/api/v1/query_range` with the same expressions as the dashboard (forecast, forecast age, consumed rate, consumer lag, ready pods, `/predict` p50/p95/p99 over a rolling 1 min window, 5xx ratio). It writes one CSV per series (`timestamp,labels,value`), `summary.md` and, with `--kubectl-events`, the raw output of `kubectl get events -n chronosml-app --field-selector involvedObject.kind=ScaledObject -o json` as `kubectl-events.json`. KEDA events are kept by Kubernetes for about one hour by default, so capture soon after the run.

It exits non-zero when VictoriaMetrics is unreachable or a query returns an error. `--lag-threshold` (default 100) is the lag value used for "time lag first exceeded its threshold"; set it to the value of `keda.lag.threshold` of the deployment. The latency lines of `summary.md` give the maximum and median of the rolling quantile series, not a quantile of the whole window. For exact whole-window percentiles use the k6 summary.

Fields the script cannot measure (hardware, load profile, forecaster used, executor, throughput) stay `TODO(measure)` in `summary.md`. Fill them by hand from the run notes. A series without data in the window is reported as "no data in window"; check the scrape targets before drawing conclusions.

## Forecast lead time (E2 script)

`capture_scaling_evidence.py` shows what the cluster did. `mlops/demo/scenario3_forecast.py` (Engineer 2) answers a different question on the same synthetic profile: how many seconds before the actual load crosses each replica threshold does the forecaster's 5-minute forecast cross it. The two outputs are combined in the comparison below. The profile follows `tests/load/k6/spike.js` (BASE_RPS 50, 2 min base, ramp to x10 within 30 s, 3 min hold, 1 min down; ADR-0005), preceded by a warm-up so the ARIMA model has enough points.

Run it from the repository root (Docker required, standard library only on the host):

```bash
python mlops/demo/scenario3_forecast.py --live
```

- It builds the forecaster image from `application/forecaster` (or uses `--image`), replays the series with a rolling origin inside that image (no network, read-only root, driver `mlops/demo/replay_in_image.py`), so the numbers come from the same `chronos_forecaster` code as the service.
- For each replica threshold (100 events/s per replica, max 4 replicas, CONTRACT section 4: 100, 200, 300, 400 events/s) it prints the time the actual load first reaches it, the time the forecast first reaches it, and the lead time in seconds (actual minus forecast; negative when the forecast is late). The resolution is one grid step (30 s).
- With `--live` it also backfills the pinned VictoriaMetrics image with the same profile, starts the real forecaster image against it and reads `chronosml_forecast_requests_per_second{horizon="5m"}` and `chronosml_forecast_timestamp_seconds`. Containers and network are removed at the end.
- It writes `reports/scenarios/SC3-YYYYMMDD-NN/forecast-lead.json` and `forecast-lead.md` (gitignored). The JSON keeps the series, every forecast and the lead times, so any value can be recomputed.
- It checks the result against `mlops/demo/expected/scenario3.expected.json`: forecast present, finite, non-negative, label `5m`, timestamp age at most 120 s, and a computed lead time for every threshold. Exit code 0 means the check passed, 1 that it failed (the files are still written), 2 a tooling problem.

The script does not touch the cluster. It tests the forecaster on a synthetic series, not on the traffic of Run A or B. To tie the two together:

1. Run the script before the runs and note its scenario id (`SC3-YYYYMMDD-NN`) in the run notes.
2. In Run B use the real forecaster (not the stub schedule) so that the signal KEDA reads comes from the model the script replayed. State the forecaster in the evidence.
3. Compare the lead times of the script with the cluster side of the capture: the time of first replica increase and the time lag first exceeded its threshold in `summary.md`. The lead time is a property of the forecast on the synthetic series. Replica changes also depend on KEDA polling, the cooldown and `keda.maxReplicas`, so the two numbers are not expected to match.

## Compare

Use the two `summary.md` files and the CSVs. Quote the numbers as captured:

- Time of first replica increase relative to the start of the spike (the spike start is in the k6 run notes), and relative to the time lag first exceeded its threshold. In run B the increase is expected earlier than the lag crossing; in run A it follows it. If this is not what the data shows, report what the data shows.
- Computed max and min replicas, and whether `keda.maxReplicas` was reached.
- p50, p95, p99 and the time p99 first exceeded 20 ms. Compare also with the k6 summary (p50, p95, p99, error rate, dropped iterations).
- Maximum 5xx ratio and the forecast age (stale periods mean the lag trigger took over).
- The lead times of `forecast-lead.md` per threshold next to the cluster timings above. A negative lead time means the forecast crossed the threshold after the actual load did; report it as it is.
- The `forecast` series against `consumed_rate`: only the real forecaster allows a statement about forecast quality. With the stub in schedule mode the comparison covers the scaling mechanism only; write that in the verdict.

One run per mode is a single sample. Do not generalise from it, and repeat the runs when the result is close.

## Evidence

Create `docs/evidence/runs/<test-id>/` (docs/evidence/README.md) for each run and copy `docs/evidence/scenario-3-predictive-scaling.md` into it. Put in the pack:

| Item | Source | File in runs/<test-id>/ |
|---|---|---|
| Grafana curves (UTC range visible) | dashboard `ChronosML - Predictive autoscaling` | screenshots/grafana.png |
| predicted metric | `forecast.csv` (and `forecast_age.csv`) | csv/predicted-metric.csv |
| KEDA events | `kubectl-events.json` | logs/keda-events.txt |
| pod count | `ready_pods.csv` | csv/pod-count.csv |
| latency measurements | `latency_p50.csv`, `latency_p95.csv`, `latency_p99.csv`, k6 JSON summary | csv/latency.csv |
| capture summary | `summary.md` | summary.md |
| forecast lead times | `forecast-lead.json`, `forecast-lead.md` of `reports/scenarios/SC3-YYYYMMDD-NN/` | forecast-lead.json, forecast-lead.md |
| reproduction commands | exact commands and Helm values used, forecaster used (real or stub schedule file) | in the template |

Replace every `TODO(measure)` of the template only with measured values; keep it where nothing was measured. Set the verdict to PASS or FAIL against the pass criteria written before the run, or leave NOT RUN. Never fabricate or adjust results.

## Troubleshooting

- Script exits 1 with "unreachable": the port-forward is not running, or the URL is wrong.
- `ready_pods` has no data: the `kubernetes-pods` scrape job does not see `service=inference-api` pods; check the scrape targets in VictoriaMetrics.
- Forecast age above 120 s: the signal is stale, KEDA ignores it and run B behaves like run A.
- Replica count never changes: check `kubectl describe scaledobject inference-api -n chronosml-app` and the KEDA operator logs.
