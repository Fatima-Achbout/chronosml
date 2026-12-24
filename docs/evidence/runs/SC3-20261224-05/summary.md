# Scenario 3: scaling with the corrected model, before the correction of the metrics store

- Test ID: SC3-20261224-05
- Start (UTC): 2026-12-24T13:18:19Z
- End (UTC): 2026-12-24T13:28:27Z
- Environment: Kind cluster, SYNTHETIC traffic

## Precondition

One replica of the inference API, 50 events per second. KEDA trigger: `forecast` (100 events per second per replica) and `lag`. The model and the configuration are the same in the compared runs.

## Trigger

The producer goes from 50 to 250 events per second in about 4 minutes, stays at 250 until the offset 480 s, then returns to 50. k6 sends a constant 20 requests per second to `/predict`, to measure the latency.

## Expected result

The forecast crosses a scaling threshold before the demand does, the queue stays short and the latency stays below 20 ms.

## Observed result

- The new model still published the current rate. The cause was found during this run: VictoriaMetrics hides the newest 30 seconds and repeats the last value, so each forecast started from a flat step.
- The scale-up was triggered by the lag, 150 s after the start.
- Highest lag: 587 messages. `/predict`: 12001 requests, 0 failed, p99 3.96 ms.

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

## Reproduction commands

```bash
kubectl create configmap producer-schedule -n chronosml-app --from-file=schedule.csv --dry-run=client -o yaml | kubectl apply -f -
kubectl delete pod -n chronosml-app -l app=producer
python infrastructure/scripts/capture_scaling_evidence.py --vm-url http://127.0.0.1:8428 --start <start> --end <end> --step 15s --test-id SC3-20261224-05 --out-dir reports/SC3-20261224-05
```

The producer reads the schedule with `PRODUCER_RATE_SCHEDULE`, see `docs/runbooks/scenario-3-predictive-scaling.md`. The trigger is chosen in Git with `keda.forecast.enabled`.

## Verdict

FAIL
