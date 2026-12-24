# Chaos experiment: network delay

- Test ID: CHAOS-20261224-01
- Start (UTC): 2026-12-24T14:21:36Z
- End (UTC): 2026-12-24T14:29:33Z
- Environment: Kind cluster, namespace `chronosml-test`, 2 replicas of the inference API, Chaos Mesh installed by Terraform

## Fault and load profile

- 50 ms of delay, with 10 ms of jitter, on one pod of two, for 5 minutes (`infrastructure/chaos/network-delay.yaml`)
- k6, 20 requests per second on `/predict`

## Hypothesis, written before the run

Both pods stay ready, fewer than 1 percent of the requests fail, and the latency comes back below 20 ms after the fault.

## Observed result

| Phase | Requests | Failed | p50 | p95 | p99 |
|---|---|---|---|---|---|
| Before | 1201 | 0 | 2.99 ms | 4.43 ms | 5.99 ms |
| During the fault | 4800 | 0 | 50.48 ms | 62.06 ms | 63.02 ms |
| After | 1200 | 0 | 2.55 ms | 3.65 ms | 5.51 ms |

Both pods stayed ready. The fault ended by itself and the latency recovered at once. During the fault about half of the requests exceeded 20 ms: the Service sends traffic to a slow pod as long as its readiness probe answers.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| state of the pods during the fault | logs/timeline.txt | present |
| load before, during and after the fault | logs/k6.log | present |
| experiment as recorded by Chaos Mesh | logs/networkchaos.yaml | present |

## Reproduction commands

```bash
cd infrastructure/terraform && terraform apply -var enable_chaos_mesh=true && cd -
helm upgrade --install inference-api infrastructure/helm/chronosml-service -n chronosml-test -f gitops/envs/test/values-inference-api.yaml
kubectl apply -f infrastructure/chaos/network-delay.yaml
```

The load and the checks are described in `docs/runbooks/chaos.md`.

## Verdict

PASS
