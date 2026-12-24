# Forecaster

Owner: Engineer 2. Decision: [ADR-0004](../../docs/decisions/0004-forecast-model-prophet-vs-arima.md) (ARIMA with a baseline fallback). Data and traffic are SYNTHETIC demo data.

The service publishes the load expected 5 minutes ahead as a Prometheus metric. Engineer 1 integrates it in KEDA (CONTRACT section 4). The Engineer 1 stub in `infrastructure/stubs/forecaster/` is kept for the platform fallback tests (`tests/e2e/test_t035_forecast_fallback.py`), which need stale, NaN, negative or missing signals on demand.

## Service

Port 8002 (FastAPI and uvicorn, one process). Started with `python -m chronos_forecaster`.

| Endpoint | Behaviour |
|---|---|
| `/health` | 200 while the process is up. |
| `/ready` | 200 once VictoriaMetrics answered and at least one forecast was published, else 503. Body: `{"status": "ready" or "not_ready", "checks": {"victoriametrics": "ok" or "fail", "forecast": "ok" or "fail"}}`. It stays 200 afterwards: staleness is signalled by the timestamp, not by readiness. |
| `/metrics` | `chronosml_forecast_requests_per_second{horizon="5m"}` (events per second predicted for now + 5 min), `chronosml_forecast_timestamp_seconds` (unix time of the last successful publication) and `chronosml_errors_total{service="forecaster",type}`. |

### Refresh loop

Every `FORECAST_REFRESH_SECONDS`: fetch the series from VictoriaMetrics, forecast, and publish only a valid value (finite, not negative).

- Success: the gauge and the timestamp are updated, and a log line names the model: `forecast published model=arima value=... points=...` (or `model=baseline`, with the reason, for example `series too short`).
- Any failure (VictoriaMetrics unreachable or error, no samples, newest sample older than `FORECAST_MAX_DATA_AGE_SECONDS`, no usable forecast, invalid value): the previous value stays, the timestamp does **not** advance, and `chronosml_errors_total{service="forecaster",type}` increases (`internal` for reading the series, `model` for forecasting). After 120 s without a publication the Engineer 1 stale rule switches KEDA to the consumer-lag fallback.
- Before the first success neither the forecast gauge nor the timestamp is exposed.

### Environment

| Variable | Default | Meaning |
|---|---|---|
| `VM_URL` | `http://victoriametrics:8428` | VictoriaMetrics base URL (CONTRACT section 3). |
| `FORECAST_REFRESH_SECONDS` | `30` | Refresh period (CONTRACT section 3). |
| `FORECAST_QUERY` | `sum(rate(chronosml_events_published_total[1m]))` | PromQL of the demand series (optional). |
| `FORECAST_MAX_DATA_AGE_SECONDS` | `300` | Newest sample older than this is not forecast (optional). |
| `FORECAST_VM_TIMEOUT_SECONDS` | `10` | HTTP timeout of one VictoriaMetrics request (optional). A slow or silent VictoriaMetrics counts as a failed refresh. |
| `LOG_LEVEL` | `INFO` | Log level. |

`VM_URL` accepts only `http` or `https` URLs with a host and no user information, query string or fragment. The forecaster sends no credentials (no auth header, no proxy or netrc lookup). A newest sample more than 60 s in the future is refused like a stale one. Fail-safe cases and evidence: [security/FAILSAFE.md](../../security/FAILSAFE.md).

An invalid value stops the process with exit code 2 and a readable message.

## Image

`python:3.12-slim-bookworm`, pinned `requirements.txt` (statsmodels, numpy, scipy, pandas, fastapi, uvicorn, httpx), `USER 10001`. Compose limits: 512 MiB, 0.5 CPU. It runs with a read-only root filesystem and a tmpfs on `/tmp`:

```bash
docker build -t chronosml/forecaster:dev application/forecaster
docker run --rm --read-only --tmpfs /tmp -p 127.0.0.1:8002:8002 \
  -e VM_URL=http://victoriametrics:8428 -e FORECAST_REFRESH_SECONDS=30 chronosml/forecaster:dev
```

## Modules

| File | Content |
|---|---|
| `chronos_forecaster/series.py` | `fetch_series` queries VictoriaMetrics `/api/v1/query_range` at `VM_URL` with httpx; `parse_matrix` drops NaN/Inf and sorts; `to_grid` fills gaps by linear interpolation. |
| `chronos_forecaster/models.py` | `BaselineForecaster` (numpy: last value plus linear trend over the last 20 points, clipped at 0), `ArimaForecaster` (statsmodels imported lazily, order `(0,2,1)` by default), `rising_trend()` (linear projection after three clear increases), `select()` (never below the current rate). |
| `chronos_forecaster/service.py` | `Refresher` (one refresh with injected fetch, forecast and clock) and `run_loop`. |
| `chronos_forecaster/metrics.py` | `ForecastState` and the text exposition. |
| `chronos_forecaster/app.py`, `__main__.py`, `config.py` | HTTP side, entry point, environment. |
| `backtest.py` | Rolling-origin backtest, MAE and MAPE, baseline versus ARIMA (not part of the image). |

## Series and horizon

- Lookback 2 h (7200 s), step 30 s. Horizon 5 minutes = 10 steps; the result is the point forecast at now + 5 min.

## Selection policy

`select()` uses ARIMA when the series has at least `min_points` (default 60) points, the fit converges and the result is finite. Otherwise (short series, statsmodels missing, fit failure) it uses the baseline and reports the reason. The value is never negative or NaN. If even the baseline has no data, `ForecastError` is raised and nothing is published.

## Backtest

```bash
python application/forecaster/backtest.py --csv series.csv --step 30
python application/forecaster/backtest.py --vm-url http://127.0.0.1:8428
```

The CSV needs a `value` column (or a single numeric column). The report is written to `reports/forecast-backtest/<timestamp>.json` (gitignored) only when the script runs. The ARIMA part needs statsmodels, which is available in the forecaster image only; without it the report says `unavailable`.

## Accuracy

TODO(measure): MAE and MAPE of baseline and ARIMA on a real run of the demo traffic. No figure is committed.

## Tests

- `tests/app/test_t081_forecast_core.py`: core on the host, baseline only.
- `tests/app/test_t082_forecaster_service.py`: service logic with fakes on the host; live tests build the image, fill the pinned VictoriaMetrics image with a synthetic counter and check the `arima` and `baseline` paths, the frozen timestamp and growing error counter when VictoriaMetrics stops, and one memory sample.
