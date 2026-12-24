# ADR 0004: Forecast model: ARIMA with baseline fallback (Prophet vs ARIMA)

## Status

Proposed

## Decider

E2

## Contract reference

CONTRACT.md section 11 #4; section 4

## Context

project.txt section 9 leaves the forecast model and target metric to Engineer 2. E1 integrates the forecast into KEDA. The forecaster is limited to 0.5 CPU / 512 MiB and the demo targets a 16 GB laptop. Prophet pulls in a heavy dependency chain (cmdstan/pystan) that is large for that budget.

## Options considered

- Prophet: handles seasonality and holidays, but heavy for the 512 MiB limit and the image size.
- ARIMA (statsmodels): light, fits in a few milliseconds on 240 points, enough for a 5-minute horizon on a short series.
- Simple baseline (last value plus linear trend): no dependency beyond numpy, used when ARIMA cannot run.

## Decision

E2 choice, recorded here as Proposed until the deciders accept it: ARIMA (statsmodels, default order (0,2,1), configurable) with a numpy baseline fallback (last value plus a linear trend over the last 20 points, clipped at 0). Prophet stays an option and would replace the model class only. The forecaster reads `sum(rate(chronosml_events_published_total[1m]))` from VictoriaMetrics (configurable, 2 h lookback, 30 s step) and forecasts 10 steps ahead (now + 5 min). `select()` uses ARIMA when there are at least 60 points, the fit converges and the result is finite; otherwise it uses the baseline. A negative or NaN value is never published. When the last three steps all rise by more than 5 percent, the forecast is raised to their linear projection. A predicted fall is not published: the value stays at the current rate until the demand really falls, because removing pods too early costs more than keeping them for a few minutes.

The first default order was (2,1,1). In the live run SC3-20261224-04 it published the current rate instead of the rate in 5 minutes, for two reasons:

- With one differencing and no constant, ARIMA has no trend to extrapolate.
- By default VictoriaMetrics hides the newest 30 seconds of samples and repeats the last value, so every forecast started from a flat step (run SC3-20261224-05). The server now runs with `-search.latencyOffset=1s`.

Mean lead time on simulated ramps from 50 to 250 events/s (rolling origins, three seeds, 3 percent noise), before the threshold of 200 events/s is crossed:

| Ramp duration | (2,1,1) | (0,2,1) with the rising rule |
|---|---|---|
| 4 min | 90 s | 150 s |
| 6 min | 120 s | 240 s |
| 10 min | 100 s | 300 s |
| 20 min | 60 s | 330 s |

The cost is a higher forecast at the end of a ramp, so one or two extra pods for a few minutes, bounded by the maximum of 4 replicas. On flat demand with 10 percent noise, 0.5 percent of the forecasts asked for one extra pod. A sudden jump cannot be predicted by either order (lead 0 s).

E1 only consumes the metric fixed in CONTRACT section 4: chronosml_forecast_requests_per_second{horizon="5m"}, refreshed every 30 s, with chronosml_forecast_timestamp_seconds, stale after 120 s, fallback to chronosml_consumer_lag, bounds 1 to 4 replicas, 100 events/s per replica (to be tuned after measurement).

## Consequences

The model choice does not change E1 work as long as the metric contract holds. The forecaster budget stays 0.5 CPU / 512 MiB. CONTRACT section 11 #4 still lists Prophet as the default; this ADR records the deviation and the contract file is not edited. The forecaster image needs statsmodels (pinned in its requirements, tested in T-082).

## How to change

E2 updates this ADR. A change of metric name, unit or horizon requires a contract PR approved by all three engineers.
