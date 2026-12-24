# Chaos experiment: loss of a pod

- Test ID: CHAOS-20261224-02
- Start (UTC): 2026-12-24T14:29:33Z
- End (UTC): 2026-12-24T14:31:39Z
- Environment: Kind cluster, namespace `chronosml-test`, 2 replicas of the inference API, Chaos Mesh installed by Terraform

## Fault and load profile

- One pod of two is killed without warning (`infrastructure/chaos/pod-kill.yaml`)
- k6, 20 requests per second on `/predict` for 2 minutes

## Hypothesis, written before the run

The second pod keeps serving, fewer than 1 percent of the requests fail, and two pods are ready again within 60 seconds.

## Observed result

- A new pod was ready 12 seconds after the kill.
- 2400 requests, 1 failed (0.04 percent): it was sent to the killed pod. p50 2.70 ms, p95 3.89 ms, p99 4.90 ms.

A client that retries once would not see this failure.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| state of the pods every 2 s | logs/timeline.txt | present |
| load during the experiment | logs/k6.log | present |
| experiment as recorded by Chaos Mesh | logs/podchaos.yaml | present |

## Reproduction commands

```bash
kubectl apply -f infrastructure/chaos/pod-kill.yaml
kubectl get pods -n chronosml-test -l app=inference-api -w
```

## Verdict

PASS
