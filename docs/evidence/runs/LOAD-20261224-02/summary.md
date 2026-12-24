# Load test report: spike x10 without autoscaling

- Test ID: LOAD-20261224-02
- Start (UTC): 2026-12-24T11:52:37Z
- End (UTC): 2026-12-24T11:59:08Z
- Environment: Docker Compose, one inference-api container (limit 1 CPU, 768 MiB)

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine

## Tool

- k6 0.54.0, image digest sha256:1f40432b1cbe7234e977f96c362c9bc550a2d2b583d014dd8669fe40d3e9e755
- Script `tests/load/k6/spike.js`

## Load profile

- Base 50 requests per second for 2 min, ramp to 500 within 30 s, 3 min at the peak, 1 min down
- The producer kept sending its own 50 events per second

## Results

- Requests: 109722, 281.35 per second on average, about 430 per second at the plateau
- p50: 2184.03 ms
- p95: 2483.64 ms
- p99: 2683.02 ms
- Error rate: 0.0018 percent (2 connection resets)
- Consumer lag: up to about 7400 messages, absorbed after the spike

## Pass criteria

p99 below 20 ms and error rate below 1 percent.

## Observed result

The latency objective is not met. One replica saturates below 500 requests per second and requests queue. k6 also reached its limit of 1000 virtual users, so the peak was not fully sent. The service lost almost no request and recovered alone. This run is the reference without autoscaling: it shows why more replicas are needed.

## Evidence list

| Item | File | Present |
|---|---|---|
| k6 output | logs/k6.log | present |
| k6 summary | logs/k6-summary.json | present |
| platform dashboard | screenshots/grafana-platform.png | present |
| consumer lag and latency | screenshots/grafana-autoscaling.png | present |

## Reproduction commands

```bash
docker run --rm --network chronosml -v "$PWD":/repo:ro -e TARGET_URL=http://inference-api:8000 -e TEST_ID=LOAD-20261224-02 -e BASE_RPS=50 grafana/k6:0.54.0 run /repo/tests/load/k6/spike.js
```

## Verdict

FAIL
