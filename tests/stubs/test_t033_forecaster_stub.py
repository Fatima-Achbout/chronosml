"""T-033: forecaster STUB (infrastructure/stubs/forecaster) with fresh, stale, invalid and missing signal modes."""
import math
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

STUB_DIR = REPO_ROOT / "infrastructure" / "stubs" / "forecaster"
IMAGE = "chronosml/forecaster-stub:test"

sys.path.insert(0, str(STUB_DIR))
import forecaster_core as core  # noqa: E402

FORECAST_LINE = 'chronosml_forecast_requests_per_second{horizon="5m"}'


def _cfg(mode, **extra):
    env = {"STUB_FORECAST_MODE": mode, "STUB_FORECAST_VALUE": "42", "FORECAST_REFRESH_SECONDS": "30"}
    env.update(extra)
    return core.load_env(env)


def _lines(text):
    return [l for l in text.splitlines() if l and not l.startswith("#")]


def _sample(text, name_prefix):
    for line in _lines(text):
        if line.startswith(name_prefix):
            return line.rsplit(" ", 1)[1]
    return None


def test_stub_files_are_labelled_and_present():
    for name in ("forecaster_core.py", "app.py", "Dockerfile"):
        first = (STUB_DIR / name).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)"), name
    assert (STUB_DIR / ".dockerignore").is_file()
    readme = (REPO_ROOT / "infrastructure" / "stubs" / "README.md").read_text(encoding="utf-8")
    assert "forecaster" in readme and "STUB_FORECAST_MODE" in readme


def test_dockerfile_pinned_base_and_non_root():
    lines = [l.strip() for l in (STUB_DIR / "Dockerfile").read_text().splitlines()]
    froms = [l for l in lines if l.startswith("FROM ")]
    assert len(froms) == 1 and ":" in froms[0] and ":latest" not in froms[0]
    assert [l for l in lines if l.startswith("USER ")][-1] == "USER 10001"
    assert "EXPOSE 8002" in lines


def test_constant_mode_renders_contract_metrics():
    now = time.time()
    text = core.render_metrics(42.0, now, 0)
    assert "# TYPE chronosml_forecast_requests_per_second gauge" in text
    assert "# TYPE chronosml_forecast_timestamp_seconds gauge" in text
    assert "# TYPE chronosml_errors_total counter" in text
    assert FORECAST_LINE + " 42.0" in text
    assert _sample(text, "chronosml_forecast_timestamp_seconds") == repr(float(now))
    assert 'chronosml_errors_total{service="forecaster"} 0' in text
    assert text.endswith("\n")


def test_constant_signal_uses_value_and_last_refresh():
    cfg = _cfg("constant")
    value, ts = core.signal(cfg, start=1000.0, now=1500.0, last_refresh=1490.0)
    assert (value, ts) == (42.0, 1490.0)


def test_state_refresh_advances_timestamp():
    clock = [1000.0]
    state = core.State(_cfg("constant"), clock=lambda: clock[0])
    assert _sample(state.metrics_text(), "chronosml_forecast_timestamp_seconds") == "1000.0"
    clock[0] = 1030.0
    state.refresh()
    assert _sample(state.metrics_text(), "chronosml_forecast_timestamp_seconds") == "1030.0"


def test_schedule_mode_follows_csv(tmp_path):
    csv_path = tmp_path / "spike.csv"
    csv_path.write_text("offset_seconds,value\n0,10\n60,200\n120,20\n", encoding="utf-8")
    cfg = _cfg("schedule", STUB_FORECAST_SCHEDULE=str(csv_path))
    assert cfg["schedule"] == [(0.0, 10.0), (60.0, 200.0), (120.0, 20.0)]
    for elapsed, expected in [(0, 10.0), (59.9, 10.0), (60, 200.0), (119, 200.0), (500, 20.0)]:
        value, _ = core.signal(cfg, 1000.0, 1000.0 + elapsed, 1000.0)
        assert value == expected, elapsed
    text = core.render_metrics(200.0, 1000.0)
    assert FORECAST_LINE + " 200.0" in text


def test_schedule_mode_requires_valid_file(tmp_path):
    with pytest.raises(core.ConfigError, match="STUB_FORECAST_SCHEDULE"):
        _cfg("schedule")
    with pytest.raises(core.ConfigError):
        _cfg("schedule", STUB_FORECAST_SCHEDULE=str(tmp_path / "absent.csv"))
    bad = tmp_path / "bad.csv"
    bad.write_text("0,abc\n", encoding="utf-8")
    with pytest.raises(core.ConfigError):
        _cfg("schedule", STUB_FORECAST_SCHEDULE=str(bad))
    empty = tmp_path / "empty.csv"
    empty.write_text("offset_seconds,value\n", encoding="utf-8")
    with pytest.raises(core.ConfigError, match="no data rows"):
        _cfg("schedule", STUB_FORECAST_SCHEDULE=str(empty))


def test_stale_mode_timestamp_is_old():
    cfg = _cfg("stale")
    start = time.time()
    value, ts = core.signal(cfg, start, start + 5, start + 5)
    assert value == 42.0
    assert ts == start - 600
    assert ts < time.time() - 120
    text = core.render_metrics(value, ts)
    assert FORECAST_LINE + " 42.0" in text
    assert float(_sample(text, "chronosml_forecast_timestamp_seconds")) < time.time() - 120


def test_stale_mode_ignores_refresh():
    state = core.State(_cfg("stale"))
    before = _sample(state.metrics_text(), "chronosml_forecast_timestamp_seconds")
    state.refresh()
    assert _sample(state.metrics_text(), "chronosml_forecast_timestamp_seconds") == before


def test_nan_mode_renders_NaN():
    value, ts = core.signal(_cfg("nan"), 0.0, 1.0, 1.0)
    assert math.isnan(value)
    text = core.render_metrics(value, ts)
    assert FORECAST_LINE + " NaN" in text.splitlines()
    assert "nan" not in text.replace("NaN", "")


def test_negative_mode_renders_negative_value():
    value, ts = core.signal(_cfg("negative"), 0.0, 1.0, 1.0)
    assert value < 0
    assert FORECAST_LINE + " -1.0" in core.render_metrics(value, ts)


def test_missing_mode_omits_forecast_gauge():
    value, ts = core.signal(_cfg("missing"), 0.0, 1.0, 1.0)
    assert value is None
    text = core.render_metrics(value, ts)
    assert "chronosml_forecast_requests_per_second" not in text
    assert "chronosml_errors_total" in text


def test_errors_counter_is_rendered():
    state = core.State(_cfg("constant"))
    state.count_error()
    assert 'chronosml_errors_total{service="forecaster"} 1' in state.metrics_text()


@pytest.mark.parametrize("env,match", [
    ({"STUB_FORECAST_MODE": "bogus"}, "STUB_FORECAST_MODE"),
    ({"STUB_FORECAST_VALUE": "abc"}, "STUB_FORECAST_VALUE"),
    ({"STUB_FORECAST_VALUE": "-3"}, "STUB_FORECAST_VALUE"),
    ({"STUB_FORECAST_VALUE": "nan"}, "STUB_FORECAST_VALUE"),
    ({"FORECAST_REFRESH_SECONDS": "0"}, "FORECAST_REFRESH_SECONDS"),
    ({"FORECAST_REFRESH_SECONDS": "x"}, "FORECAST_REFRESH_SECONDS"),
])
def test_invalid_configuration_rejected(env, match):
    with pytest.raises(core.ConfigError, match=match):
        core.load_env(env)


def test_defaults_to_constant_mode():
    cfg = core.load_env({})
    assert cfg["mode"] == "constant" and cfg["value"] == 50.0 and cfg["refresh"] == 30.0


@pytest.fixture(scope="module")
def image():
    tools.require_docker()
    res = tools.run(["docker", "build", "-t", IMAGE, str(STUB_DIR)], timeout=900)
    try:
        assert res.returncode == 0, res.stdout + res.stderr
        yield IMAGE
    finally:
        tools.run(["docker", "rmi", "-f", IMAGE], timeout=120)


def _get(url):
    with urllib.request.urlopen(url, timeout=3) as resp:
        return resp.status, resp.read().decode("utf-8")


def _run_container(image, mode, extra_env=()):
    name = "t033-forecaster-%s-%s" % (mode, uuid.uuid4().hex[:8])
    args = ["docker", "run", "-d", "--name", name, "--read-only", "--tmpfs", "/tmp",
            "-p", "127.0.0.1::8002", "-e", "STUB_FORECAST_MODE=" + mode,
            "-e", "STUB_FORECAST_VALUE=42", "-e", "FORECAST_REFRESH_SECONDS=30"]
    for item in extra_env:
        args += ["-e", item]
    res = tools.run(args + [image])
    assert res.returncode == 0, res.stderr
    return name


def _wait_metrics(name):
    port_out = ""
    deadline = time.time() + 40
    last = None
    while time.time() < deadline:
        if not port_out.strip():
            port_out = tools.run(["docker", "port", name, "8002/tcp"]).stdout
        m = re.search(r":(\d+)\s*$", port_out.strip().splitlines()[0]) if port_out.strip() else None
        if m:
            try:
                return _get("http://127.0.0.1:%s/metrics" % m.group(1))[1], m.group(1)
            except (urllib.error.URLError, OSError, ConnectionError) as exc:
                last = exc
        time.sleep(0.5)
    logs = tools.run(["docker", "logs", name])
    pytest.fail("no /metrics from %s: %s\n%s%s" % (name, last, logs.stdout, logs.stderr))


@pytest.mark.live
@pytest.mark.parametrize("mode", ["constant", "stale", "nan", "missing"])
def test_live_mode_metrics(image, mode):
    name = _run_container(image, mode)
    try:
        text, port = _wait_metrics(name)
        assert _get("http://127.0.0.1:%s/health" % port)[0] == 200
        assert _get("http://127.0.0.1:%s/ready" % port)[0] == 200
        assert 'chronosml_errors_total{service="forecaster"} 0' in text.splitlines()
        ts = float(_sample(text, "chronosml_forecast_timestamp_seconds"))
        if mode == "constant":
            assert FORECAST_LINE + " 42.0" in text.splitlines()
            assert ts > time.time() - 120
        elif mode == "stale":
            assert FORECAST_LINE + " 42.0" in text.splitlines()
            assert ts < time.time() - 120
        elif mode == "nan":
            assert FORECAST_LINE + " NaN" in text.splitlines()
        else:
            assert "chronosml_forecast_requests_per_second" not in text
    finally:
        tools.run(["docker", "rm", "-f", name], timeout=120)


@pytest.mark.live
def test_live_uid_10001(image):
    res = tools.run(["docker", "run", "--rm", "--entrypoint", "python", image, "-c",
                     "import os;print(os.getuid())"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "10001"


@pytest.mark.live
def test_live_invalid_mode_fails_fast(image):
    res = tools.run(["docker", "run", "--rm", "--read-only", "--tmpfs", "/tmp",
                     "-e", "STUB_FORECAST_MODE=bogus", image])
    assert res.returncode != 0
    assert "STUB_FORECAST_MODE" in res.stdout + res.stderr
