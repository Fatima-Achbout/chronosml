"""T-081: forecast core (application/forecaster): series parsing, baseline, select() fallback."""
import json
import math
import sys

import numpy as np
import pytest

from tests._lib.paths import REPO_ROOT

FORECASTER_DIR = REPO_ROOT / "application" / "forecaster"
VM_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "vm"

sys.path.insert(0, str(FORECASTER_DIR))
import backtest  # noqa: E402
from chronos_forecaster import models, series  # noqa: E402


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload


class _Client:
    def __init__(self, payload, status=200):
        self.payload, self.status, self.calls = payload, status, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return _Resp(self.payload, self.status)


def _matrix(values, start=1000, step=30):
    return {"status": "success", "data": {"resultType": "matrix", "result": [
        {"metric": {}, "values": [[start + i * step, str(v)] for i, v in values]}]}}


def test_horizon_arithmetic():
    assert models.horizon_steps(300, 30) == 10
    assert models.horizon_steps(300, 15) == 20
    assert models.horizon_steps(300, 40) == 8
    with pytest.raises(ValueError):
        models.horizon_steps(300, 0)


def test_baseline_constant():
    assert models.BaselineForecaster().forecast([5.0] * 40) == pytest.approx(5.0)


def test_baseline_linear_extrapolates_ten_steps():
    values = [2.0 + 0.5 * i for i in range(40)]
    expected = values[-1] + 0.5 * 10
    assert models.BaselineForecaster().forecast(values, 30, 300) == pytest.approx(expected)


def test_baseline_clipped_at_zero():
    values = [100.0 - 4.0 * i for i in range(25)]
    assert models.BaselineForecaster().forecast(values) == 0.0


def test_baseline_spike_is_finite_non_negative():
    values = [10.0] * 39 + [500.0]
    out = models.BaselineForecaster().forecast(values)
    assert math.isfinite(out) and out >= 0.0
    assert out > 10.0


def test_baseline_single_point_and_empty():
    assert models.BaselineForecaster().forecast([7.0]) == 7.0
    with pytest.raises(models.ForecastError):
        models.BaselineForecaster().forecast([])
    with pytest.raises(models.ForecastError):
        models.BaselineForecaster().forecast([float("nan")] * 3)


def test_nan_values_are_interpolated():
    values = [1.0, 2.0, float("nan"), 4.0, 5.0, float("nan"), 7.0]
    cleaned = series.clean_values(values)
    assert cleaned.tolist() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    out = models.BaselineForecaster().forecast(values)
    assert out == pytest.approx(7.0 + 1.0 * 10)


def test_parse_drops_nan_inf_sorts_and_sums_series():
    payload = {"status": "success", "data": {"resultType": "matrix", "result": [
        {"metric": {"a": "1"}, "values": [[90, "3"], [60, "NaN"], [30, "1"], [120, "+Inf"]]},
        {"metric": {"a": "2"}, "values": [[30, "2"], [90, "bad"]]}]}}
    assert series.parse_matrix(payload) == [(30.0, 3.0), (90.0, 3.0)]


def test_parse_rejects_error_and_non_matrix():
    with pytest.raises(series.SeriesError):
        series.parse_matrix({"status": "error", "error": "boom"})
    with pytest.raises(series.SeriesError):
        series.parse_matrix({"status": "success", "data": {"resultType": "vector", "result": []}})


@pytest.mark.parametrize("name", sorted(p.name for p in VM_FIXTURES.glob("*.json")))
def test_parse_fixtures(name):
    payload = json.loads((VM_FIXTURES / name).read_text(encoding="utf-8"))
    points = series.parse_matrix(payload)
    assert points
    assert [t for t, _ in points] == sorted(t for t, _ in points)
    assert all(math.isfinite(v) for _, v in points)


def test_fixture_grid_and_forecast():
    payload = json.loads((VM_FIXTURES / "forecast.json").read_text(encoding="utf-8"))
    grid = series.to_grid(series.parse_matrix(payload), 15)
    assert grid.size == 8
    out = models.BaselineForecaster().forecast(grid, 15, 300)
    assert math.isfinite(out) and out >= 0.0


def test_gap_is_filled_on_regular_grid():
    points = [(0, 0.0), (30, 3.0), (120, 12.0)]  # steps at 60 and 90 are missing
    grid = series.to_grid(points, 30)
    assert grid.tolist() == pytest.approx([0.0, 3.0, 6.0, 9.0, 12.0])
    assert series.to_grid([], 30).size == 0


def test_fetch_series_builds_range_query():
    client = _Client(_matrix([(0, 1), (1, 2), (3, 4)]))
    values, last = series.fetch_series("http://vm:8428/", None, 7200, 30, now=10000.0, client=client)
    url, params = client.calls[0]
    assert url == "http://vm:8428/api/v1/query_range"
    assert params["query"] == "sum(rate(chronosml_events_published_total[1m]))"
    assert params["step"] == "30s"
    assert float(params["end"]) - float(params["start"]) == 7200
    assert values.tolist() == [1.0, 2.0, 3.0, 4.0]
    assert last == 1090.0


def test_fetch_series_query_from_env(monkeypatch):
    monkeypatch.setenv("FORECAST_QUERY", "sum(up)")
    client = _Client(_matrix([(0, 1)]))
    series.fetch_series("http://vm", None, now=5000.0, client=client)
    assert client.calls[0][1]["query"] == "sum(up)"


def test_fetch_series_errors():
    with pytest.raises(series.SeriesError):
        series.fetch_series("http://vm", client=_Client({}, status=500))
    with pytest.raises(series.SeriesError):
        series.fetch_series("http://vm", client=_Client(_matrix([])))


def test_select_short_series_uses_baseline():
    class Boom:
        name = "arima"

        def forecast(self, *a, **k):
            raise AssertionError("must not be called")

    res = models.select([5.0] * 10, min_points=60, arima=Boom())
    assert res.model == "baseline" and "too short" in res.reason
    assert res.value == pytest.approx(5.0)


def test_select_falls_back_when_statsmodels_import_fails(monkeypatch):
    # A None entry in sys.modules makes `import` raise ImportError.
    monkeypatch.setitem(sys.modules, "statsmodels", None)
    monkeypatch.setitem(sys.modules, "statsmodels.tsa", None)
    monkeypatch.setitem(sys.modules, "statsmodels.tsa.arima", None)
    monkeypatch.setitem(sys.modules, "statsmodels.tsa.arima.model", None)
    values = [10.0 + 0.1 * i for i in range(100)]
    res = models.select(values, min_points=60)
    assert res.model == "baseline"
    assert "statsmodels" in res.reason
    assert math.isfinite(res.value) and res.value >= 0.0


def test_select_uses_arima_when_it_works_and_falls_back_otherwise():
    class Good:
        name = "arima"

        def forecast(self, *a, **k):
            return 42.0

    class Bad:
        name = "arima"

        def forecast(self, *a, **k):
            raise models.ForecastError("did not converge")

    values = [3.0] * 80
    assert models.select(values, arima=Good()).model == "arima"
    res = models.select(values, arima=Bad())
    assert res.model == "baseline" and "converge" in res.reason


def test_select_clips_negative_arima_via_finalize():
    class Fake:
        order = (1, 0, 0)

    # _finalize is the shared guard: negative -> 0, NaN -> error.
    assert models._finalize(-3.0) == 0.0
    with pytest.raises(models.ForecastError):
        models._finalize(float("nan"))
    with pytest.raises(models.ForecastError):
        models.select([])


class _Flat:
    name = "arima"

    def forecast(self, values, *a, **k):
        return float(values[-1])


def test_rising_demand_is_projected_to_the_horizon():
    values = [50.0] * 80 + [65.0, 85.0, 105.0]
    res = models.select(values, arima=_Flat())
    assert res.model == "arima" and "rising trend" in res.reason
    assert res.value == pytest.approx(105.0 + 10 * (105.0 - 50.0) / 3)


@pytest.mark.parametrize("tail", [
    [50.0, 50.0, 100.0],     # one isolated jump
    [65.0, 85.0, 84.0],      # the rise has stopped
    [50.5, 51.0, 51.5],      # increases too small to matter
    [40.0, 30.0, 20.0],      # falling
])
def test_no_projection_without_a_clear_rise(tail):
    values = [50.0] * 80 + tail
    assert models.rising_trend(values) is None
    assert models.select(values, arima=_Flat()).value == tail[-1]


def test_projection_never_lowers_the_model_forecast():
    class High(_Flat):
        def forecast(self, *a, **k):
            return 900.0

    res = models.select([50.0] * 80 + [65.0, 85.0, 105.0], arima=High())
    assert res.value == 900.0 and res.reason == ""


def test_a_predicted_fall_waits_for_the_real_fall():
    class Low(_Flat):
        def forecast(self, *a, **k):
            return 0.0

    res = models.select([240.0] * 80 + [120.0, 60.0], arima=Low())
    assert res.value == 60.0 and "current rate" in res.reason


def test_default_order_follows_a_trend():
    # d=1 without a constant returns to the current rate: no early warning (ADR-0004).
    assert models.ArimaForecaster().order[1] == 2


def test_arima_config_validation():
    assert models.ArimaForecaster((1, 1, 0)).order == (1, 1, 0)
    with pytest.raises(ValueError):
        models.ArimaForecaster((1, 1))


def test_backtest_baseline_metrics_and_report(tmp_path):
    values = [10.0 + 0.5 * i for i in range(120)]

    class NoArima:
        name = "arima"

        def forecast(self, *a, **k):
            raise ImportError("no statsmodels")

    report = backtest.backtest(values, 30, 300, min_train=60, stride=5, arima=NoArima())
    assert report["baseline"]["n"] > 0
    assert report["baseline"]["mae"] == pytest.approx(0.0, abs=1e-9)
    assert report["baseline"]["mape"] == pytest.approx(0.0, abs=1e-9)
    assert report["arima"]["n"] == 0 and "statsmodels" in report["arima"]["unavailable"]
    target = backtest.write_report(report, tmp_path / "reports" / "forecast-backtest")
    assert target.suffix == ".json"
    assert json.loads(target.read_text(encoding="utf-8"))["horizon_steps"] == 10


def test_backtest_cli_csv(tmp_path):
    csv_path = tmp_path / "s.csv"
    csv_path.write_text("timestamp,value\n" + "\n".join("%d,%s" % (i * 30, 5 + i % 3) for i in range(100)),
                        encoding="utf-8")
    out = tmp_path / "out"
    assert backtest.main(["--csv", str(csv_path), "--out-dir", str(out)]) == 0
    files = list(out.glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8"))["baseline"]["n"] > 0
    assert backtest.main(["--csv", str(tmp_path / "missing.csv"), "--out-dir", str(out)]) == 1


def test_numpy_only_imports_at_module_level():
    for mod in (models, series):
        text = open(mod.__file__, encoding="utf-8").read()
        top = [l for l in text.splitlines() if l.startswith(("import ", "from "))]
        assert not any("statsmodels" in l or "pandas" in l or "httpx" in l for l in top)
    assert np is not None
