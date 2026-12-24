# Load test report: baseline

- Test ID: LOAD-20261224-01
- Start (UTC): 2026-12-24T11:39:42Z
- End (UTC): 2026-12-24T11:40:42Z
- Environment: Docker Compose, one inference-api container (limit 1 CPU, 768 MiB)

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine

## Tool

- `application/perf/measure_inference.py`, open loop HTTP client on the host

## Load profile

- Baseline, 50 requests per second for 60 s on `/predict`

## Results

- Throughput: 49.87 requests per second (2998 requests)
- p50: 6.003 ms
- p95: 7.864 ms
- p99: 11.360 ms
- Maximum: 148.044 ms
- Error rate: 0

## Pass criteria

Client side p99 below 20 ms and error rate below 1 percent. This is a demonstration objective, not a guarantee.

## Observed result

The objective is met at this load, with one replica. The script could not read the container limits because of the container name; they come from the Compose file.

## Evidence list

| Item | File | Present |
|---|---|---|
| report of the measurement script | logs/result.md | present |
| raw result | logs/result.json | present |

## Reproduction commands

```powershell
python application/perf/measure_inference.py --profile baseline --container chronosml-inference-api-1
```

## Verdict

PASS
