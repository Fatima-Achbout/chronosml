# Scenario 3: scaling with the forecast, corrected platform

- Test ID: SC3-20261224-08
- Start (UTC): 2026-12-24T14:01:48Z
- End (UTC): 2026-12-24T14:11:55Z
- Environment: Kind cluster, SYNTHETIC traffic

## Precondition

One replica of the inference API, 50 events per second. KEDA trigger: `forecast` (100 events per second per replica) and `lag`. The model and the configuration are the same in the compared runs.

## Trigger

The producer goes from 50 to 250 events per second in about 4 minutes, stays at 250 until the offset 480 s, then returns to 50. k6 sends a constant 20 requests per second to `/predict`, to measure the latency.

## Expected result

The forecast crosses a scaling threshold before the demand does, the queue stays short and the latency stays below 20 ms.

## Observed result

| Measure | Reactive (SC3-20261224-06) | With the forecast (this run) |
|---|---|---|
| First scale-up after the start | 269 s | 158 s |
| Highest lag | 7972 messages | 462 messages |
| Samples with a lag above 100 | 5 of 41 | 3 of 41 |
| `/predict` p99, client side | 4.05 ms | 3.73 ms |
| Failed requests | 0 of 12001 | 0 of 12001 |

- The forecast crossed 200 events per second 174 s after the start. The producer schedule reaches this rate at 255 s: the lead is about 80 s.
- The first scale-up (1 to 3 replicas) had two causes at the same time: a forecast of 123 events per second and a lag of 281 messages. The second one (3 to 4 replicas, 241 s) came from the forecast alone, with a lag of 0.
- The forecast went up to 452 events per second for a real peak of 250. This excess is accepted: the maximum of 4 replicas bounds it.

Limits: each configuration was measured once on this version, and the lead is far from the 5 minutes of the forecast horizon, because the model only extends a rise that has started.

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
python infrastructure/scripts/capture_scaling_evidence.py --vm-url http://127.0.0.1:8428 --start <start> --end <end> --step 15s --test-id SC3-20261224-08 --out-dir reports/SC3-20261224-08
```

The producer reads the schedule with `PRODUCER_RATE_SCHEDULE`, see `docs/runbooks/scenario-3-predictive-scaling.md`. The trigger is chosen in Git with `keda.forecast.enabled`.

## Verdict

PASS
