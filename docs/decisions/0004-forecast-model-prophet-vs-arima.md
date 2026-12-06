# ADR 0004: Forecast model: Prophet vs ARIMA

## Status

Proposed

## Decider

E2

## Contract reference

CONTRACT.md section 11 #4; section 4

## Context

project.txt section 9 leaves the forecast model and target metric to Engineer 2. E1 integrates the forecast into KEDA.

## Options considered

- Prophet.
- ARIMA.

## Decision

Proposed default: Prophet (CONTRACT section 11). The decider is E2. E1 does not choose the model and only consumes the metric fixed in CONTRACT section 4: chronosml_forecast_requests_per_second{horizon="5m"}, refreshed every 30 s, with chronosml_forecast_timestamp_seconds, stale after 120 s, fallback to chronosml_consumer_lag, bounds 1 to 4 replicas, 100 events/s per replica (to be tuned after measurement).

## Consequences

The model choice does not change E1 work as long as the metric contract holds. The forecaster budget stays 0.5 CPU / 512 MiB unless revised.

## How to change

E2 updates this ADR. A change of metric name, unit or horizon requires a contract PR approved by all three engineers.
