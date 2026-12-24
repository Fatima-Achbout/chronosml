# End-to-end run: producer to PostgreSQL

- Test ID: E2E-20261224-01
- Start (UTC): 2026-12-24T11:40:43Z
- End (UTC): 2026-12-24T11:42:01Z
- Environment: Docker Compose

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine

## Load profile

- 50 events per second for 60 s through Redpanda

## Results

- Events published: 3076, decisions stored in PostgreSQL: 3076, dead-letter events: 0
- Delay between the event and its stored decision: p50 27.623 ms, p95 65.019 ms, p99 220.215 ms, maximum 325.283 ms
- Maximum consumer lag: 0

## Pass criteria

Every published event has one stored decision and none goes to the dead-letter topic. There is no latency objective for the whole path: the 20 ms objective is about the response of `/predict`.

## Observed result

No event was lost or duplicated.

## Evidence list

| Item | File | Present |
|---|---|---|
| report of the measurement script | logs/result.md | present |
| raw result | logs/result.json | present |

## Reproduction commands

```powershell
python application/perf/measure_e2e.py --profile baseline
docker compose up -d producer
```

The script stops the producer of the stack; the second command starts it again.

## Verdict

PASS
