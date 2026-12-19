# Alerts: rules, thresholds and inspection procedure

Owner: Engineer 1 (Platform / DevOps). Related: [ADR-0012](../decisions/0012-alert-evaluation-vmalert.md), [CONTRACT section 4](../CONTRACT.md) (metrics and forecast stale rule), [observability/README.md](../../observability/README.md), [local Compose runbook](../runbooks/local-compose.md).

## Scope

- Alert rules live in `observability/alerts/chronosml-rules.yml` (Prometheus rule-group format).
- `vmalert` (Compose service `vmalert`, port 8880 on 127.0.0.1) evaluates them against `victoriametrics` every 15 s and writes the `ALERTS` and `ALERTS_FOR_STATE` series back. Firing alerts are therefore visible in VictoriaMetrics and Grafana.
- `vmalert` is an E1 proposal (ADR-0012, status Proposed). It is not in CONTRACT section 1, so it needs a contract PR approved by all three engineers before it is part of the agreed stack. Budget: 0.1 CPU and 128 MiB.
- Notifications are dropped (`-notifier.blackhole`). See [Notification routing](#notification-routing-open-item).
- The `runbook_url` annotation of each rule is a repository-relative path to the matching section below.

## Rules

| Alert | Expression (summary) | For | Severity | Service label |
|---|---|---|---|---|
| `ChronosmlTargetDown` | `up{job!="grafana"} == 0` | 2m | critical | scraped service (`{{ $labels.service }}`) |
| `InferenceHighErrorRate` | ratio of 5xx to all `chronosml_http_requests_total` over 5m, `> 0.05` | 5m | warning | inference-api |
| `InferenceLatencyP99AboveObjective` | p99 of `chronosml_http_request_duration_seconds{path="/predict"}` over 5m, `> 0.02` s | 5m | info | inference-api |
| `ConsumerLagHigh` | `chronosml_consumer_lag > 1000` | 5m | warning | inference-api |
| `DeadLetterEventsIncreasing` | `increase(chronosml_errors_total{type="validation"}[5m]) > 0` | none | info | service that reports the error |
| `ForecastStale` | `time() - chronosml_forecast_timestamp_seconds > 120` | 1m | warning | forecaster |
| `ForecastInvalid` | `chronosml_forecast_requests_per_second < 0`, or NaN | none | warning | forecaster |
| `ModelInfoMissing` | `absent(chronosml_model_info)` | 5m | critical | inference-api |
| `DriftDetected` | `last_over_time(chronosml_drift_detected[1d]) == 1` and no data-quality alert | none | warning | drift-monitor |
| `DataQualityAlert` | `last_over_time(chronosml_data_quality_alerts[1d]) > 0` | none | warning | drift-monitor |
| `ModelPerformanceDegraded` | `last_over_time(chronosml_model_performance_alert[1d]) == 1` per `model_version` | none | warning | performance-monitor |
| `DriftMonitorStale` | `time() - last_over_time(chronosml_drift_last_run_timestamp_seconds[1d]) > 3600` | none | warning | drift-monitor |
| `PromotionBlocked` | `last_over_time(chronosml_promotion_blocked_total[1d])` above its value one hour earlier (or 0), per `gate` | none | warning | promotion-pipeline |

Every rule has the labels `severity` and `service` and the annotations `summary`, `description` and `runbook_url`. All metrics are CONTRACT section 4 metrics, except `up`, which VictoriaMetrics generates for every scrape target, and the five ML lifecycle rules, which use the metrics of the table of [ADR-0018](../decisions/0018-ml-lifecycle-metrics.md) (status Proposed, not yet in CONTRACT section 4). Nothing else is allowed (`tests/static/test_t029_alerts.py`).

The drift monitor and the performance monitor push one sample per run (batch jobs, not scraped), so the four monitor rules read the last sample of the last day with `last_over_time`. A plain selector would disappear 5 minutes after the run and the alert would resolve by itself. An alert resolves when a later run pushes a value that no longer matches, or one day after the last run. `PromotionBlocked` reads a counter that the retraining pipeline pushes once per blocked candidate: it compares the last value with the value one hour earlier, so it fires for one hour after each block and then resolves. All values describe SYNTHETIC data.

Deviation from the plain `up == 0`: the `grafana` target is excluded because Grafana runs only with the Compose profile `ui`, so its target is down by design otherwise and the alert would fire permanently.

## Thresholds

All numeric values below are initial assumptions. None is measured. Tune them after measurement as described in the last column, and change rule file, unit tests and this table in the same pull request.

| Alert | Threshold | Owner | Rationale | How to tune after measurement |
|---|---|---|---|---|
| `ChronosmlTargetDown` | `up == 0` for 2m | E1 | Scrape interval is 15 s (CONTRACT section 4); 2 minutes is about 8 missed scrapes and rides out a container restart. | Measure restart time of each service with `docker compose restart`; set `for` above the slowest healthy restart. |
| `InferenceHighErrorRate` | 5xx ratio > 0.05 for 5m | E1, reviewed by E2 | Assumed tolerable error budget for a demo; 5 minutes avoids alerting on a single failed batch. | Record the 5xx ratio during the baseline load test and set the threshold above the observed baseline with margin. |
| `InferenceLatencyP99AboveObjective` | p99 of `/predict` > 20 ms for 5m | E1 | Demonstration objective NF-01 (project.txt section 6), not a guarantee. Severity is `info` because it is an objective, not an outage. | Compare with the p50/p95/p99 measured in the load test ([load-test-report.md](../evidence/load-test-report.md)) on the stated hardware; adjust the objective only with measured evidence. |
| `ConsumerLagHigh` | `chronosml_consumer_lag` > 1000 for 5m | E1, reviewed by E2 | Assumed backlog that the single consumer should clear within minutes at the default producer rate. | Measure lag under the baseline and spike profiles; keep it consistent with the KEDA lag fallback trigger. |
| `DeadLetterEventsIncreasing` | any increase of validation errors over 5m | E1, reviewed by E3 | Any invalid event sent to `transactions.dlq` is worth a look, and it is the platform-side signal for poisoned input. | If the normal stream contains a known share of invalid events, replace `> 0` by a rate threshold. |
| `ForecastStale` | `time() - timestamp` > 120 s for 1m | E1, with E2 | CONTRACT section 4 stale rule (refresh every 30 s, stale after 120 s). The 1 minute `for` avoids flapping. | Change only together with the CONTRACT refresh and stale values. |
| `ForecastInvalid` | value < 0 or NaN | E1, with E2 | CONTRACT section 4 invalid rule. | Not a tunable threshold. |
| `ModelInfoMissing` | metric absent for 5m | E1, with E2 | No model information means no model is loaded or the service is not scraped. 5 minutes covers a restart. | Set `for` above the measured model load time of `inference-api`. |
| `DriftDetected` | last run: `chronosml_drift_detected` = 1 and `chronosml_data_quality_alerts` = 0 | E2, with E1 | Dataset drift is decided by the drift monitor (share of drifted columns at least 0.3, [ADR-0007](../decisions/0007-fraud-and-drift-thresholds.md)); a data-quality alert blocks the retraining candidate, so it is reported by `DataQualityAlert` instead. | Tune `drift.dataset_share` in `mlops/drift/thresholds.yaml` after clean-versus-clean and seasonal runs; this rule has no threshold of its own. |
| `DataQualityAlert` | last run: `chronosml_data_quality_alerts` > 0 | E2, with E1 | Any broken input (missing or non-finite values, negative amount, absent column, label share out of range) must be seen and must not trigger retraining. | Tune the `quality` section of `mlops/drift/thresholds.yaml` after real runs. |
| `ModelPerformanceDegraded` | last run: `chronosml_model_performance_alert` = 1 (absolute drop of recall or precision above 0.10 against the champion baseline, at least 30 labelled positives) | E2, with E1 | Performance degradation measured on labelled decisions is a separate signal from drift and data quality. Below 30 labelled positives the status is `insufficient_labels` and the gauge is 0. | Change `baseline.max_recall_drop`, `baseline.max_precision_drop` and `labels.min_positives` in `mlops/monitoring/thresholds.yaml` after measuring the noise of the metrics on a real labelled window. |
| `DriftMonitorStale` | last drift run older than 3600 s | E1, with E2 | The drift monitor is a batch job whose schedule is not fixed yet; one hour is an assumed upper bound. A stale monitor means every drift and data-quality value is out of date. | Set the threshold to a few times the real schedule of the drift run once the Prefect schedule exists. |
| `PromotionBlocked` | `chronosml_promotion_blocked_total` of a `gate` increased in the last hour | E3, with E1 and E2 | Any candidate stopped by a gate (poisoned data, unsafe artifact, bad signature, denied approval, failed criteria) must be seen, even though the trusted champion keeps serving. There is no threshold above 1: every block counts. | Change the one hour window (`offset 1h`) to the real review rhythm of the operators; keep the rule file, the unit tests and this table in step. |

## Alert reference

Each section is the target of the `runbook_url` annotation of one rule. For all of them, first run the [inspection procedure](#inspection-procedure).

### ChronosmlTargetDown

A scrape target has been unreachable for 2 minutes. Check `docker compose ps` for the service named in the alert and `docker compose logs --tail 100 <service>`. Open `http://localhost:8428/targets` to see the scrape error. See the [local Compose runbook](../runbooks/local-compose.md), section "Container unhealthy". If the E2 images are not delivered, the application targets are expected to be down (section "E2 images not yet delivered").

### InferenceHighErrorRate

More than 5% of HTTP answers of `inference-api` are 5xx. Check `docker compose logs --tail 200 inference-api`. Then check the dependencies: `chronosml_errors_total` by `type` (`db`, `model`, `kafka`, `internal`) shows which one fails; `docker compose ps postgres redpanda` shows their health.

### InferenceLatencyP99AboveObjective

The p99 latency of `POST /predict` is above the 20 ms demonstration objective. This is an objective, not an outage. Check CPU use of the container (`docker stats --no-stream inference-api`, limit 1.0 CPU) and the `chronosml_db_write_duration_seconds` and `chronosml_inference_duration_seconds` panels in the platform dashboard. A real assessment needs a load test with documented hardware and load (project.txt section 11).

### ConsumerLagHigh

`inference-api` falls behind the `transactions` topic. Check that the consumer runs (`docker compose logs inference-api`), that PostgreSQL answers (`docker compose ps postgres`) and compare `PRODUCER_RATE_EPS` with the measured throughput. On Kubernetes, KEDA falls back to this metric when the forecast is ignored.

### DeadLetterEventsIncreasing

Invalid events were rejected and routed to `transactions.dlq`. Inspect them with `docker compose exec redpanda rpk topic consume transactions.dlq -n 5`. Check the `source` field of the events (`poisoned-test` and `drift-injection` are expected during the demonstration scenarios). Events that fail validation in normal operation point to a producer or schema problem owned by E2.

### ForecastStale

The `forecaster` has not refreshed `chronosml_forecast_timestamp_seconds` for more than 120 s. The forecast is ignored and scaling uses `chronosml_consumer_lag`. Check `docker compose logs forecaster` and `docker compose ps forecaster`. The forecaster needs VictoriaMetrics history; check `http://localhost:8428/targets`. In the Compose stub setup the forecaster is disabled (profile `forecaster-stub`), and this alert is not meaningful: a missing series does not trigger it.

### ForecastInvalid

The forecast value is negative or NaN and is ignored. Check `docker compose logs forecaster` for model errors and report the input window to E2. Limit: MetricsQL (VictoriaMetrics) can drop NaN samples when a query runs. In that case a NaN forecast is not seen by this alert, and `ForecastStale` is the fallback signal if the forecaster stops updating the timestamp.

### ModelInfoMissing

`chronosml_model_info` is absent: no model is loaded, or `inference-api` is not scraped. Check `ChronosmlTargetDown` first. Then check `docker compose logs inference-api` for model loading errors and the active model with `GET /ready` (CONTRACT section 2). During the poisoned-data scenario the previous approved model must keep serving, so this alert must not fire there.

### DriftDetected

The last run of the drift monitor (`mlops/drift/drift.py --push`) reported dataset drift and no data-quality alert: the monitored window is a retraining candidate. Open the ML lifecycle dashboard (`chronosml-ml-lifecycle`) and the `summary.json` and `report.html` written by that run (`drifted_columns`, `share_drifted_columns`). Drift alone does not mean the model got worse: compare `ModelPerformanceDegraded` and the window precision and recall panels. All data is SYNTHETIC. Retraining is a decision of the Prefect workflow owned by E2.

### DataQualityAlert

The last drift run found broken input (`data_quality_alerts` in `summary.json` lists the rule, the column and the value). The run must not trigger retraining even when drift is also reported, which is why `DriftDetected` stays silent in that case. Fix the producer or the data source first (E2), then run the monitor again.

### ModelPerformanceDegraded

For the `model_version` named in the alert, recall or precision on labelled decisions is lower than the champion baseline of `metadata.json` by more than the limit, with at least `labels.min_positives` labelled positives. Run `python mlops/monitoring/performance.py --metadata <metadata.json> --out summary.json` against the database to see the numbers (`versions[].reasons`, `tp`, `fp`, `fn`). This is a separate signal from drift and data quality. Labels arrive late and are rare on SYNTHETIC data, so check `chronosml_model_window_labelled` before drawing a conclusion. A model version with too few labelled positives has the status `insufficient_labels` and never raises this alert.

### DriftMonitorStale

The drift monitor has not pushed for more than one hour, so drift and data-quality values are out of date. The monitor is a batch job: check whether the Prefect flow or the manual command ran (`docker compose logs prefect`, or the exit code of `drift.py`, which is 2 on error). If the monitor is not scheduled yet, this alert is expected to fire after the first manual run. It does not fire when no run has ever been pushed, because the series is absent.

### PromotionBlocked

A gate blocked a candidate model in the last hour, and the label `gate` says which one: `cleanlab` (suspicious training data), `modelscan` (unsafe artifact), `cosign-sign` or `verify` (signature), `approval` (`security/policy/approve.py` denied or could not decide, including the incident freeze of ADR-0019) or `evaluation` (the promotion criteria said no). The trusted champion stays active: check it with `GET /ready` (`model_version`) and with the alias `champion` in MLflow, which must be unchanged. Then read the gate report: `reports/<gate>/report.txt` and, for `cleanlab` and `modelscan`, `summary.json`, and the `lineage.json` of the pipeline run (`reasons`, `steps`). The series is a counter pushed by the retraining pipeline: `chronosml_promotion_blocked_total{gate="cleanlab"}` in Grafana Explore shows the running total. The scripted demonstration is [the scenario 1 runbook](../runbooks/scenario-1-blocked-release.md) (`security/scenarios/scenario1.ps1`). The rule is silent when the pipeline ran without `VM_URL`. All data is SYNTHETIC.

## Inspection procedure

1. List the active alerts in `vmalert`: open http://localhost:8880/ (UI, tab Alerts) or call the API:

   ```bash
   curl -s http://localhost:8880/api/v1/alerts
   ```

   PowerShell: `Invoke-RestMethod http://localhost:8880/api/v1/alerts`. The rule state (inactive, pending, firing) and rule errors are at `http://localhost:8880/api/v1/rules`.

2. Query the stored alert series. In Grafana (profile `ui`, http://localhost:3000) open Explore, select the VictoriaMetrics data source and run:

   ```promql
   ALERTS{alertstate="firing"}
   ```

   The same query works against VictoriaMetrics directly: `http://localhost:8428/vmui`. Use `ALERTS{alertstate="pending"}` for alerts that wait for their `for` duration.

3. Check the logs of `vmalert` and of the service named in the `service` label:

   ```bash
   docker compose logs --tail 100 vmalert
   docker compose logs --tail 100 <service>
   ```

4. Open the section of this document named by the `runbook_url` annotation (see [Alert reference](#alert-reference)) and follow it. Open the platform dashboard in Grafana for the time of the alert.
5. Record the evidence (below): alert name, firing time, label values, the commands run and their output, the action taken and the time of resolution.
6. After the fix, confirm that the alert returns to inactive: `ALERTS{alertstate="firing", alertname="<name>"}` returns no series.

If `vmalert` shows rule errors, check the rule file offline:

```bash
docker run --rm -v "$PWD/observability/alerts:/a:ro" --entrypoint promtool prom/prometheus:v2.54.1 check rules /a/chronosml-rules.yml
docker run --rm -v "$PWD/observability/alerts:/a:ro" --entrypoint promtool prom/prometheus:v2.54.1 test rules /a/tests/chronosml-rules.test.yml
docker run --rm -v "$PWD/observability/alerts:/a:ro" victoriametrics/vmalert:v1.102.1 -dryRun -rule=/a/chronosml-rules.yml
```

The unit tests use synthetic series. They prove the rule logic around each threshold, not the behaviour of the running platform.

### Evidence to record

Fill one row per inspected alert during a real run (for example Scenario 1, see [scenario-1-poisoned-data.md](../evidence/scenario-1-poisoned-data.md)). Leave the cells empty until the run has happened.

| Alert | Firing time (UTC) | Labels | Commands and output | Action taken | Resolved at (UTC) | Evidence owner |
|---|---|---|---|---|---|---|
| | | | | | | |

## Scenario 1: alert emitted (platform side)

The platform side of "alert emitted" is: a rule evaluates a metric, `vmalert` stores the firing state as `ALERTS{alertstate="firing"}`, and the inspection procedure above finds it. The retraining pipeline pushes `chronosml_promotion_blocked_total{gate}` (ADR-0018) when a gate blocks a candidate, and the rule `PromotionBlocked` fires for one hour after each block. `DeadLetterEventsIncreasing` covers invalid events and `ModelInfoMissing` covers a lost model. The scripted scenario (`security/scenarios/scenario1.ps1`, [runbook](../runbooks/scenario-1-blocked-release.md)) records the pushed counter in its evidence bundle. In stack mode it also records whether `ALERTS{alertname="PromotionBlocked"}` fires in the running `vmalert`. The promtool unit tests prove the rule logic on synthetic series only.

## Notification routing (open item)

There is no Alertmanager or other notification component in the CONTRACT, so `vmalert` runs with `-notifier.blackhole`: alerts are evaluated and stored, but nobody is notified. Alerts are found by the inspection procedure above. Open questions for the three engineers: who receives which severity (`critical`, `warning`, `info`), through which channel, and whether to add Alertmanager (a contract change with a resource budget). Until then, `-notifier.blackhole` is the only supported mode; replace it with `-notifier.url` once a notifier exists.
