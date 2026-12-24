# Scenario 3: scaling with the first forecaster

- Test ID: SC3-20261224-04
- Start (UTC): 2026-12-24T12:58:51Z
- End (UTC): 2026-12-24T13:08:55Z
- Environment: Kind cluster, SYNTHETIC traffic

## Precondition

One replica of the inference API, 50 events per second. KEDA trigger: `forecast` (100 events per second per replica) and `lag`. The model and the configuration are the same in the compared runs.

## Trigger

The producer goes from 50 to 250 events per second in about 4 minutes, stays at 250 until the offset 480 s, then returns to 50. k6 sends a constant 20 requests per second to `/predict`, to measure the latency.

## Expected result

The forecast crosses a scaling threshold before the demand does, the queue stays short and the latency stays below 20 ms.

## Observed result

- The forecast followed the demand instead of announcing it: at 13:02:39 it published 111 events per second while the demand was already above 135.
- First scale-up 265 s after the start, later than the reactive run SC3-20261224-03 (231 s).
- Highest lag: 304 messages. `/predict`: 12001 requests, 0 failed, p99 4.21 ms.

The forecast gave no lead time, so the objective is missed. The causes and the correction are in ADR-0004.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| replicas and KEDA metrics every 8 s | logs/timeline.txt | present |
| traffic schedule of the producer | logs/schedule.csv | present |
| forecast published every 30 s | logs/forecaster.log | present |
| latency seen by the client on `/predict` | logs/k6.log | present |
| KEDA configuration of the run | logs/scaledobject.yaml | present |
| Kubernetes events, scaling decisions | logs/events.txt | present |
| consumed rate | csv/consumed-rate.csv | present |
| consumer lag | csv/consumer-lag.csv | present |
| ready pods | csv/ready-pods.csv | present |
| forecast | csv/forecast.csv | present |
| p99 latency measured by the service | csv/latency-p99.csv | present |
| autoscaling dashboard | screenshots/grafana-autoscaling.png | present |

## Reproduction commands

```bash
kubectl create configmap producer-schedule -n chronosml-app --from-file=schedule.csv --dry-run=client -o yaml | kubectl apply -f -
kubectl delete pod -n chronosml-app -l app=producer
python infrastructure/scripts/capture_scaling_evidence.py --vm-url http://127.0.0.1:8428 --start <start> --end <end> --step 15s --test-id SC3-20261224-04 --out-dir reports/SC3-20261224-04
```

The producer reads the schedule with `PRODUCER_RATE_SCHEDULE`, see `docs/runbooks/scenario-3-predictive-scaling.md`. The trigger is chosen in Git with `keda.forecast.enabled`.

## Verdict

FAIL
