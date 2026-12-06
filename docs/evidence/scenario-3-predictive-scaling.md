# Scenario 3: overload forecast and proactive autoscaling

- Test ID: TODO(fill from real run, format SC3-YYYYMMDD-nn)
- Start (UTC, ISO 8601): TODO(fill from real run)
- End (UTC, ISO 8601): TODO(fill from real run)
- Executed by: TODO(fill from real run)

## Precondition

The service runs on Kubernetes and metrics are collected.

## Trigger

A sudden traffic increase and network latency are simulated.

## Expected result

The forecast service publishes a 5-minute-ahead load estimate. KEDA uses it. The pod count rises before the expected saturation. The latency target below 20 ms is a demonstration objective in test conditions, reported honestly.

## Hardware and tools

- CPU: TODO(measure)
- RAM: TODO(measure)
- OS: TODO(measure)
- Docker / Kind resources: TODO(measure)
- Load tool and version: TODO(measure)

## Evidence list

| Item | Owner | File in runs/<test-id>/ | Present |
|---|---|---|---|
| Grafana curves | E1 | screenshots/grafana.png | NOT RUN |
| predicted metric | E2 | csv/predicted-metric.csv | NOT RUN |
| KEDA events | E1 | logs/keda-events.txt | NOT RUN |
| pod count | E1 | csv/pod-count.csv | NOT RUN |
| latency measurements | E1 | csv/latency.csv | NOT RUN |

## Latency results

- p50: TODO(measure)
- p95: TODO(measure)
- p99: TODO(measure)
- Duration: TODO(measure)
- Throughput: TODO(measure)
- Error rate: TODO(measure)

## Pass criteria

Pod count rises before saturation, and latency meets the target below 20 ms in test conditions. Both are objectives to be confirmed by measurement.

## Reproduction commands

```bash
# TODO(fill from real run): exact commands, in order, from a clean checkout
```

## Observed result

TODO(measure)

## Verdict

NOT RUN
