# Forecaster (forecast core)

Owner: Engineer 2. Decision: [ADR-0004](../../docs/decisions/0004-forecast-model-prophet-vs-arima.md) (ARIMA with a baseline fallback). Data and traffic are SYNTHETIC demo data.

This folder holds the forecast core only: reading the demand series, the models and a backtest. The HTTP service, the metric publication (`chronosml_forecast_requests_per_second{horizon="5m"}`, CONTRACT section 4) and the image arrive in later tasks. The Engineer 1 stub in `infrastructure/stubs/forecaster/` keeps serving the metric until then.

## Modules

| File | Content |
|---|---|
| `chronos_forecaster/series.py` | `fetch_series` queries VictoriaMetrics `/api/v1/query_range` at `VM_URL` with httpx; `parse_matrix` drops NaN/Inf and sorts; `to_grid` fills gaps by linear interpolation. |
| `chronos_forecaster/models.py` | `BaselineForecaster` (numpy: last value plus linear trend over the last 20 points, clipped at 0), `ArimaForecaster` (statsmodels imported lazily, order `(2,1,1)` by default), `select()`. |
| `backtest.py` | Rolling-origin backtest, MAE and MAPE, baseline versus ARIMA. |

## Series and horizon

- Default query: `sum(rate(chronosml_events_published_total[1m]))` (upstream demand). Override with the `FORECAST_QUERY` environment variable or the `query` argument.
- Lookback 2 h (7200 s), step 30 s. Horizon 5 minutes = 10 steps; the result is the point forecast at now + 5 min.

## Selection policy

`select()` uses ARIMA when the series has at least `min_points` (default 60) points, the fit converges and the result is finite. Otherwise (short series, statsmodels missing, fit failure) it uses the baseline and reports the reason. The value is never negative or NaN. If even the baseline has no data, `ForecastError` is raised and the caller must not publish.

## Backtest

```bash
python application/forecaster/backtest.py --csv series.csv --step 30
python application/forecaster/backtest.py --vm-url http://127.0.0.1:8428
```

The CSV needs a `value` column (or a single numeric column). The report is written to `reports/forecast-backtest/<timestamp>.json` (gitignored) only when the script runs. The ARIMA part needs statsmodels, which is available in the forecaster image only; without it the report says `unavailable`.

## Accuracy

TODO(measure): MAE and MAPE of baseline and ARIMA on a real run of the demo traffic. No figure is committed.

## Tests

`tests/app/test_t081_forecast_core.py` runs on the host with the baseline only. The ARIMA path is tested in the image (T-082).
