# Forecast fail-safe (T-086)

Owner: Engineer 3. Scope: the forecast-to-KEDA signal of CONTRACT section 4 when it is missing, stale, invalid or hostile. All data in the tests is SYNTHETIC. The tests prove query and service semantics on single containers. They are not KEDA scaling measurements and no figure here is a measurement.

## Rules under test

- The forecaster publishes `chronosml_forecast_requests_per_second{horizon="5m"}` and `chronosml_forecast_timestamp_seconds` only after a successful, valid refresh. On any failure both keep their previous values, so the timestamp stops advancing.
- The KEDA forecast trigger (rendered from `infrastructure/helm/chronosml-service` with `gitops/envs/local/values-inference-api.yaml`) returns a value only when the forecast is present, `>= 0` and its timestamp is at most 120 s old. Otherwise the result is empty, `ignoreNullValues` makes it contribute 0, and the `chronosml_consumer_lag` trigger decides.
- Desired replicas follow `ceil(value / 100)` bounded by `minReplicaCount` 1 and `maxReplicaCount` 4 (100 events/s per replica).

## Cases

| Case | Where | Expected behaviour |
|---|---|---|
| Empty series, all-NaN series, only samples in the future, only samples older than `FORECAST_MAX_DATA_AGE_SECONDS` | forecaster | Nothing is published, `chronosml_errors_total` increases, `/ready` is 503. |
| Negative values, 1e9 values, mixed +-1e9, NaN spikes, future samples next to fresh history | forecaster | Never a negative or NaN value. A finite, clipped value may be published. Future samples are not used. |
| VictoriaMetrics unreachable, silent (accepts TCP, never answers), paused or stopped | forecaster | Request times out after `FORECAST_VM_TIMEOUT_SECONDS` (default 10). Nothing is published before the first success. After a success the value and timestamp freeze and errors increase. `/health` stays 200. |
| Newest sample more than 60 s in the future | forecaster | Refused like a stale sample (`internal` error). |
| `VM_URL` with another scheme (`file:`, `ftp:`), no scheme, user information, query or fragment | forecaster | Exit code 2 with a readable message. Only `http` and `https` are accepted. |
| Forecast series missing, timestamp missing, stale (300 s), NaN value, NaN timestamp, negative value | KEDA query | Empty result. The lag trigger still answers. |
| Huge forecast (1e9, 1e300) | KEDA query | Value is returned, desired replicas are capped at 4. |

The forecaster sends no credentials: no authorization header, no proxy or netrc lookup (`trust_env=False`), no secret in its environment, Compose service or Helm values.

## Evidence commands

```bash
python -m pytest tests/security/test_t086_forecast_failsafe.py tests/e2e/test_t035_forecast_fallback.py tests/static/test_t034_keda.py tests/app/test_t081_forecast_core.py tests/app/test_t082_forecaster_service.py
python -m pytest tests/security/test_t086_forecast_failsafe.py -m "not live"   # URL and credential checks only
```

Live tests need Docker (pinned VictoriaMetrics and Python images, the forecaster image built from `application/forecaster/`). They remove their containers and networks. Results: TODO(measure) when an operator runs them; no run output is committed.

## Residual risks

- Trust in the metrics API: anyone who can write to VictoriaMetrics can forge the forecast and its timestamp. A forged future timestamp is read as fresh by the stale rule (`time() - timestamp` is negative), so a forged value can pin the forecast trigger. Mitigations: VictoriaMetrics is reachable only inside the cluster or on 127.0.0.1, and the replica count is bounded.
- Scale-out cost: a hostile or wrong forecast can hold the inference API at `maxReplicaCount` (4 replicas). The cost is bounded by that setting. The lag trigger and the minimum of 1 replica are unaffected.
- A forged low forecast cannot lower scaling below what the lag trigger asks for: KEDA takes the maximum of the triggers.
- The forecaster refuses an obviously future newest sample, but a plausible forged series is still forecast.
- Forecast quality is not covered here (TODO(measure) in `application/forecaster/README.md`).
