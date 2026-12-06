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

Every rule has the labels `severity` and `service` and the annotations `summary`, `description` and `runbook_url`. All metrics are CONTRACT section 4 metrics, except `up`, which VictoriaMetrics generates for every scrape target.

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

The platform side of "alert emitted" is: a rule evaluates a contract metric, `vmalert` stores the firing state as `ALERTS{alertstate="firing"}`, and the inspection procedure above finds it. The CONTRACT defines no metric for a failed data check or a blocked artifact, so no rule covers the pipeline failure itself. `DeadLetterEventsIncreasing` covers invalid events and `ModelInfoMissing` covers a lost model. A dedicated pipeline-failure metric is an open item for E2 and E3 (contract PR).

## Notification routing (open item)

There is no Alertmanager or other notification component in the CONTRACT, so `vmalert` runs with `-notifier.blackhole`: alerts are evaluated and stored, but nobody is notified. Alerts are found by the inspection procedure above. Open questions for the three engineers: who receives which severity (`critical`, `warning`, `info`), through which channel, and whether to add Alertmanager (a contract change with a resource budget). Until then, `-notifier.blackhole` is the only supported mode; replace it with `-notifier.url` once a notifier exists.
