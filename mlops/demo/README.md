# mlops/demo/

Owner: Engineer 2. Demo scripts and expected outputs. All data is SYNTHETIC; every number is computed by code at run time and written to `reports/` (gitignored). Nothing here is a measurement.

## Scenario 3: forecast lead time

`scenario3_forecast.py` builds the demo traffic profile (baseline, ramp, spike x10; the shape of `tests/load/k6/spike.js`, ADR-0005), replays it with a rolling origin through the forecaster core inside the forecaster image, and computes for each replica threshold (100 events/s per replica, CONTRACT section 4) when the forecast first crosses it versus when the actual load does. Lead time is in seconds, actual minus forecast, negative when the forecast is late.

```bash
python mlops/demo/scenario3_forecast.py                # replay only
python mlops/demo/scenario3_forecast.py --live         # also: pinned VictoriaMetrics backfill + the real forecaster
python mlops/demo/scenario3_forecast.py --image <tag>  # reuse a built forecaster image
```

- Host needs Python 3 (standard library) and Docker. The forecast code runs only in the image (`replay_in_image.py` is mounted read-only; the container has no network and a read-only root). The result records the module path inside the image.
- `--live` backfills `PINNED_IMAGES['victoriametrics']` (from `tests/_lib/tools.py`) with the profile, starts the forecaster image and reads `chronosml_forecast_requests_per_second{horizon="5m"}` and `chronosml_forecast_timestamp_seconds`.
- Output: `reports/scenarios/SC3-YYYYMMDD-NN/forecast-lead.json` (series, every forecast, lead times, check) and `forecast-lead.md`.
- `expected/scenario3.expected.json` lists what a run must show: forecast present, finite, non-negative, label `5m`, timestamp at most 120 s old (live), and a computed lead time for every threshold. Exit code 0: check passed; 1: failed; 2: tooling error.
- Lead times resolve to one grid step (default 30 s). With the profile ramp of 30 s a lead of 0 is a possible and honest result.

Runbook: [docs/runbooks/scenario-3-predictive-scaling.md](../../docs/runbooks/scenario-3-predictive-scaling.md). Test: `tests/ml/test_t091_scenario3.py`.
