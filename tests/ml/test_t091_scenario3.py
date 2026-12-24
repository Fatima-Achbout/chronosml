"""T-091: scenario 3 demo script, forecast lead time ahead of a traffic spike (mlops/demo/scenario3_forecast.py).

Pure logic is tested on the host. The live test runs the real script with a short profile: the replay runs
inside the forecaster image, a pinned VictoriaMetrics is backfilled and the real forecaster is read. The data
is SYNTHETIC; the values asserted are recomputed from the stored series and forecasts, they are not performance
claims.
"""
import importlib.util
import json
import math
import re
import sys

import pytest

from tests._lib.images import build_image
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

DEMO = REPO_ROOT / "mlops" / "demo"
SCRIPT = DEMO / "scenario3_forecast.py"
DRIVER = DEMO / "replay_in_image.py"
EXPECTED = DEMO / "expected" / "scenario3.expected.json"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "scenario-3-predictive-scaling.md"
FORECASTER = REPO_ROOT / "application" / "forecaster"
SHORT = ["--warmup-seconds", "300", "--base-seconds", "60", "--ramp-seconds", "30", "--hold-seconds", "60",
         "--down-seconds", "30", "--step-seconds", "30"]
THRESHOLDS = [100.0, 200.0, 300.0, 400.0]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


s3 = _load("scenario3_forecast", SCRIPT)
driver = _load("replay_in_image", DRIVER)


def _expected():
    return json.loads(EXPECTED.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- pure logic

def test_profile_follows_the_k6_spike_shape():
    p = s3.build_profile(noise_pct=0.0)
    assert p["step_seconds"] == 30 and p["base_rps"] == 50.0 and p["peak_rps"] == 500.0
    ph = p["phases"]
    assert ph["ramp_end"] - ph["ramp_start"] == 30 and ph["hold_end"] - ph["ramp_end"] == 180
    assert ph["end"] - ph["hold_end"] == 60 and ph["ramp_start"] == 1800 + 120
    by = dict(zip(p["offsets"], p["values"]))
    assert by[0.0] == 50.0 and by[ph["ramp_start"]] == 50.0
    assert by[ph["ramp_end"]] == 500.0 and by[ph["hold_end"]] == 500.0 and by[ph["end"]] == 50.0
    assert p["offsets"] == sorted(p["offsets"]) and p["offsets"][1] - p["offsets"][0] == 30
    noisy = s3.build_profile()
    assert noisy == s3.build_profile() and noisy["values"] != p["values"]
    assert min(noisy["values"]) >= 0
    k6 = (REPO_ROOT / "tests" / "load" / "k6" / "spike.js").read_text(encoding="utf-8")
    for stage in ("'2m'", "'30s'", "'3m'", "'1m'", "BASE_RPS * 10"):
        assert stage in k6
    with pytest.raises(s3.DemoError):
        s3.build_profile(base_rps=0)
    with pytest.raises(s3.DemoError):
        s3.build_profile(hold_seconds=-1)


def test_thresholds_and_expected_file_agree():
    levels = [t["events_per_second"] for t in s3.thresholds()]
    assert levels == THRESHOLDS
    exp = _expected()
    assert exp["lead_times"]["thresholds_events_per_second"] == THRESHOLDS
    assert exp["forecast_metric"]["name"] == "chronosml_forecast_requests_per_second"
    assert exp["forecast_metric"]["horizon_label"] == "5m" and exp["timestamp_metric"]["max_age_seconds"] == 120
    assert exp["synthetic_data"] is True
    text = (REPO_ROOT / "docs" / "CONTRACT.md").read_text(encoding="utf-8")
    assert "chronosml_forecast_requests_per_second" in text and "chronosml_forecast_timestamp_seconds" in text


def test_lead_time_arithmetic_and_statuses():
    offsets = [0.0, 30.0, 60.0, 90.0, 120.0]
    actual = [50.0, 50.0, 150.0, 350.0, 500.0]
    f_off = [30.0, 60.0, 90.0]
    f_val = [50.0, 450.0, 500.0]
    levels = [{"replicas_before": k, "replicas_after": k + 1, "events_per_second": 100.0 * k} for k in (1, 3, 5, 6)]
    out = s3.compute_lead_times(offsets, actual, f_off, f_val, levels)
    by = {t["events_per_second"]: t for t in out}
    assert by[100.0]["lead_time_seconds"] == 60.0 - 60.0 + 0.0 and by[100.0]["status"] == "computed"  # actual 60, fc 60
    assert by[300.0]["actual_cross_offset_seconds"] == 90.0 and by[300.0]["forecast_cross_offset_seconds"] == 60.0
    assert by[300.0]["lead_time_seconds"] == 30.0
    assert by[500.0]["lead_time_seconds"] == 120.0 - 90.0
    assert by[600.0]["status"] == "neither_crossed" and by[600.0]["lead_time_seconds"] is None
    late = s3.compute_lead_times(offsets, actual, [90.0, 120.0], [50.0, 500.0], levels[:1])
    assert late[0]["lead_time_seconds"] == 60.0 - 120.0 and late[0]["status"] == "computed"
    never = s3.compute_lead_times(offsets, actual, [30.0], [10.0], levels[:1])
    assert never[0]["status"] == "forecast_never_crossed"
    only_forecast = s3.compute_lead_times(offsets, [1.0] * 5, [30.0], [900.0], levels[:1])
    assert only_forecast[0]["status"] == "actual_never_crossed"


def _good_result(age=3.0, value=250.0, label="5m"):
    leads = [{"events_per_second": level, "status": "computed", "lead_time_seconds": 30.0} for level in THRESHOLDS]
    return {"synthetic_data": True, "lead_times": leads,
            "live": {"present": True, "value": value, "horizon_label": label, "timestamp": 1.0, "age_seconds": age}}


def test_expected_check_accepts_a_good_result_and_rejects_each_violation():
    exp = _expected()
    assert all(c["ok"] for c in s3.check_expected(_good_result(), exp, live_required=True))

    def failed(result, live=True):
        return {c["name"] for c in s3.check_expected(result, exp, live_required=live) if not c["ok"]}

    assert failed(_good_result(age=121.0)) == {"live_timestamp_fresh"}
    assert failed(_good_result(label="1m")) == {"live_horizon_label"}
    assert failed(_good_result(value=-1.0)) == {"live_forecast_non_negative"}
    assert "live_forecast_finite" in failed(_good_result(value=math.inf))
    assert "live_forecast_finite" in failed(_good_result(value=None))
    missing = _good_result()
    missing["live"] = {"present": False}
    assert "live_forecast_present" in failed(missing)
    short = _good_result()
    short["lead_times"] = short["lead_times"][:-1]
    assert failed(short) == {"lead_time_400"}
    uncomputed = _good_result()
    uncomputed["lead_times"][0].update(status="forecast_never_crossed", lead_time_seconds=None)
    assert failed(uncomputed) == {"lead_time_100"}
    nan = _good_result()
    nan["lead_times"][1]["lead_time_seconds"] = math.nan
    assert failed(nan) == {"lead_time_200"}
    assert failed({**_good_result(), "synthetic_data": False}) == {"synthetic_data_flag"}
    # without --live the live metric is not evaluated, the lead times still are
    assert not failed(_good_result(age=9999.0), live=False)


def test_parse_live_metrics():
    text = ('# TYPE x gauge\n%s{horizon="5m"} 12.5\n%s 1767225600.25\n'
            % (s3.FORECAST_METRIC, s3.TIMESTAMP_METRIC))
    live = s3.parse_live_metrics(text)
    assert live["present"] and live["value"] == 12.5 and live["horizon_label"] == "5m" and live["timestamp"] == 1767225600.25
    assert s3.parse_live_metrics("chronosml_errors_total 0\n")["present"] is False
    nan = s3.parse_live_metrics('%s{horizon="5m"} NaN\n' % s3.FORECAST_METRIC)
    assert nan["present"] and nan["value"] is None


def test_backfill_counter_rate_matches_the_profile():
    p = s3.build_profile(noise_pct=0.0, **{k: v for k, v in dict(warmup_seconds=60, base_seconds=30, ramp_seconds=30,
                                                                  hold_seconds=30, down_seconds=30).items()})
    lines = s3.backfill_lines(p, now=1_800_000_000)
    pairs = [(int(m.group(2)), float(m.group(1))) for m in
             (re.search(r"\} ([0-9.]+) ([0-9]+)$", ln) for ln in lines)]
    assert len(pairs) == int(p["offsets"][-1] // s3.SAMPLE_SECONDS) + 1
    assert pairs[-1][0] == (1_800_000_000 - 5) * 1000
    assert pairs[0][1] == pytest.approx(50.0 * s3.SAMPLE_SECONDS)
    assert all(b[1] >= a[1] for a, b in zip(pairs, pairs[1:]))
    rate = (pairs[1][1] - pairs[0][1]) / ((pairs[1][0] - pairs[0][0]) / 1000.0)
    assert rate == pytest.approx(50.0)


def test_pinned_victoriametrics_image_is_read_from_tools():
    assert s3.pinned_image("victoriametrics") == PINNED_IMAGES["victoriametrics"]
    assert ":latest" not in s3.pinned_image("victoriametrics")


def test_driver_replay_cuts_the_window_at_each_origin():
    seen = []

    class Res:
        def __init__(self, value):
            self.value, self.model, self.reason = value, "fake", "why"

    def fake(window, step_seconds, horizon_seconds):
        seen.append((list(window), step_seconds, horizon_seconds))
        if len(window) == 4:
            raise RuntimeError("no fit")
        return Res(sum(window))

    out = driver.replay([1.0, 2.0, 3.0, 4.0, 5.0], 30, 300, [1, 3, 4], fake)
    assert [s[0] for s in seen] == [[1.0, 2.0], [1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0, 5.0]]
    assert seen[0][1:] == (30, 300)
    assert out[0] == {"index": 1, "value": 3.0, "model": "fake", "reason": "why", "error": None}
    assert out[1]["value"] is None and "RuntimeError" in out[1]["error"]
    assert out[2]["value"] == 15.0
    with pytest.raises(ValueError):
        driver.replay([1.0], 30, 300, [3], fake)


class FakeDocker:
    def __init__(self, module_file="/app/chronos_forecaster/__init__.py"):
        self.calls, self.module_file = [], module_file

    def run(self, args, input=None, timeout=600):
        import subprocess
        self.calls.append((list(args), input))
        out = ""
        if args[0] == "run":
            req = json.loads(input)
            out = json.dumps({"forecasts": [{"index": i, "value": 1.0, "model": "baseline", "reason": "", "error": None}
                                            for i in req["origin_indices"]],
                              "runtime": {"module_file": self.module_file, "python": "3.12", "statsmodels": "0.14.4"}})
        return subprocess.CompletedProcess(args, 0, stdout=out + "\n", stderr="")


def test_replay_runs_in_the_image_without_network_and_refuses_host_code():
    docker = FakeDocker()
    profile = s3.build_profile(warmup_seconds=60, base_seconds=30, ramp_seconds=30, hold_seconds=30, down_seconds=30)
    forecasts, runtime = s3.replay_in_image(docker, "img:1", profile, [3, 4])
    args, stdin = docker.calls[0]
    assert "img:1" in args and "--network" in args and args[args.index("--network") + 1] == "none"
    assert "--read-only" in args and any(a.endswith(":/demo:ro") for a in args)
    assert args[args.index("--entrypoint") + 1] == "python" and args[-1] == "/demo/replay_in_image.py"
    assert json.loads(stdin)["origin_indices"] == [3, 4] and len(forecasts) == 2
    assert runtime["module_file"].startswith("/app/")
    with pytest.raises(s3.DemoError):
        s3.replay_in_image(FakeDocker(module_file=str(FORECASTER / "chronos_forecaster" / "__init__.py")),
                           "img:1", profile, [3])


def test_scenario_id_counter(tmp_path):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert s3.next_scenario_id(tmp_path, now) == "SC3-20261219-01"
    (tmp_path / "SC3-20261219-04").mkdir()
    (tmp_path / "SC3-20261218-09").mkdir()
    assert s3.next_scenario_id(tmp_path, now) == "SC3-20261219-05"
    assert s3.SCENARIO_ID_RE.match("SC3-20261219-05") and not s3.SCENARIO_ID_RE.match("SC3-2026-5")


def test_output_under_docs_and_bad_id_are_refused(capsys):
    assert s3.main(["--output-dir", str(REPO_ROOT / "docs" / "evidence" / "runs")]) == 2
    assert "docs/" in capsys.readouterr().err
    assert s3.main(["--id", "bad"]) == 2


def test_script_has_no_hard_coded_results():
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"lead_time_seconds['\"]?\s*[:=]\s*-?[0-9]", text)
    assert "forecast-lead.json" in text and "forecast-lead.md" in text and "SYNTHETIC" in text
    assert ":latest" not in text
    # host side imports only the standard library
    imports = set(re.findall(r"^(?:import|from) ([a-z_]+)", text, re.M))
    assert not imports & {"numpy", "pandas", "httpx", "requests", "statsmodels", "pytest"}


def test_runbook_covers_the_script_and_keeps_its_headings():
    text = RUNBOOK.read_text(encoding="utf-8")
    for needle in ("mlops/demo/scenario3_forecast.py", "forecast-lead.json", "scenario3.expected.json",
                   "capture_scaling_evidence.py", "SC3-YYYYMMDD-NN", "TODO(measure)", "--live"):
        assert needle in text, needle
    headings = [h.strip() for h in re.findall(r"^#{2,3} (.+)$", text, re.M)]
    for required in ("Precondition", "Run A", "Run B", "Capture", "Compare", "Evidence"):
        assert any(h.startswith(required) for h in headings), required
    assert (REPO_ROOT / "mlops" / "demo" / "README.md").is_file()


# ---------------------------------------------------------------- live

def _recompute_first(offsets, values, level):
    for t, v in zip(offsets, values):
        if v >= level:
            return t
    return None


@pytest.mark.live
def test_live_short_profile_writes_lead_times_checked_against_a_recomputation(tmp_path):
    require_docker()
    image = build_image(FORECASTER, "forecaster")
    out_root = tmp_path / "scenarios"
    code = s3.main(["--live", "--image", image, "--output-dir", str(out_root), "--live-timeout", "150"] + SHORT)
    dirs = list(out_root.iterdir())
    assert len(dirs) == 1 and re.fullmatch(r"SC3-[0-9]{8}-01", dirs[0].name), dirs
    doc = json.loads((dirs[0] / "forecast-lead.json").read_text(encoding="utf-8"))
    md = (dirs[0] / "forecast-lead.md").read_text(encoding="utf-8")
    assert doc["id"] == dirs[0].name and "SYNTHETIC" in md and "Lead times" in md
    assert code == 0, doc["checks"]

    # lead times exist for every threshold
    leads = doc["lead_times"]
    assert [t["events_per_second"] for t in leads] == THRESHOLDS
    assert all(t["status"] == "computed" and isinstance(t["lead_time_seconds"], (int, float)) for t in leads)

    # the values equal a recomputation from the stored series and forecasts
    offsets = doc["series"]["offsets_seconds"]
    values = doc["series"]["values_events_per_second"]
    f_off = [f["origin_offset_seconds"] for f in doc["forecasts"]]
    f_val = [f["value"] for f in doc["forecasts"]]
    assert len(f_off) == len(offsets) - doc["replay"]["min_history_points"] + 1
    for entry in leads:
        actual = _recompute_first(offsets, values, entry["events_per_second"])
        forecast = _recompute_first(f_off, f_val, entry["events_per_second"])
        assert entry["actual_cross_offset_seconds"] == actual
        assert entry["forecast_cross_offset_seconds"] == forecast
        assert entry["lead_time_seconds"] == pytest.approx(actual - forecast)

    # the forecasts themselves are the forecaster core's: baseline on a short series, recomputed on the host
    sys.path.insert(0, str(FORECASTER))
    from chronos_forecaster import models
    base = models.BaselineForecaster()
    for f in doc["forecasts"]:
        assert f["model"] == "baseline", f
        history, step = values[: f["index"] + 1], doc["profile"]["step_seconds"]
        # ADR-0004: raised to a rising trend, and never below the current rate
        expected = max(base.forecast(history, step), models.rising_trend(history, step) or 0.0, history[-1])
        assert f["value"] == pytest.approx(expected, rel=1e-9, abs=1e-9)

    # the forecaster image path is used, not host code
    runtime = doc["replay"]["runtime"]
    assert doc["replay"]["image"] == image
    assert runtime["module_file"] == "/app/chronos_forecaster/__init__.py" and runtime["uid"] == 10001
    assert str(REPO_ROOT) not in runtime["module_file"]

    # the live forecaster metric
    live = doc["live"]
    assert live["image"] == image and live["victoriametrics_image"] == PINNED_IMAGES["victoriametrics"]
    assert live["present"] and live["horizon_label"] == "5m"
    assert math.isfinite(live["value"]) and live["value"] >= 0
    assert 0 <= live["age_seconds"] <= 120 and live["model"] == "baseline"

    # the expected-output check passes and was evaluated on the stored document
    checks = s3.check_expected(doc, _expected(), live_required=True)
    assert checks and all(c["ok"] for c in checks) and doc["check_passed"] is True

    # containers and networks of the script are gone
    for kind in (["ps", "-a"], ["network", "ls"]):
        res = run(["docker"] + kind + ["--filter", "label=" + s3.LABEL, "-q"], timeout=60)
        assert res.returncode == 0 and res.stdout.strip() == "", (kind, res.stdout)
