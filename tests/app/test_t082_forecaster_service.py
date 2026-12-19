"""T-082: forecaster service (application/forecaster): HTTP side, refresh loop and Docker image.

All traffic is SYNTHETIC. The values asserted here are finite and non-negative, nothing more: this
test proves the wiring (publication, timestamp, fallback behaviour), not forecast accuracy. The memory
figure is a sanity bound, not a performance claim.
"""
import contextlib
import json
import math
import random
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest
from fastapi.testclient import TestClient

from tests._lib import dockerfile_policy
from tests._lib.images import TEST_LABEL, build_image, container, free_port, network
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

FORECASTER = REPO_ROOT / "application" / "forecaster"
MEMORY_LIMIT_MIB = 512  # CONTRACT section 8 limit for the forecaster
MIB = {"B": 1 / 1048576, "KIB": 1 / 1024, "KB": 1 / 1024, "MIB": 1.0, "MB": 1.0, "GIB": 1024.0, "GB": 1024.0}
REFRESH_SECONDS = 2
FORECAST = "chronosml_forecast_requests_per_second"
TIMESTAMP = "chronosml_forecast_timestamp_seconds"

sys.path.insert(0, str(FORECASTER))
from chronos_forecaster import config as fconfig  # noqa: E402
from chronos_forecaster import metrics as fmetrics  # noqa: E402
from chronos_forecaster import service as fservice  # noqa: E402
from chronos_forecaster.app import create_app  # noqa: E402
from chronos_forecaster.models import ForecastError, ForecastResult  # noqa: E402
from chronos_forecaster.series import SeriesError  # noqa: E402


# ---------------------------------------------------------------- host tests (pure logic, fakes)

class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def _refresher(fetch, forecast, clock=None, max_age=300.0):
    state = fmetrics.ForecastState()
    clock = clock or Clock()
    return state, clock, fservice.Refresher(state, fetch, max_age, forecast=forecast, clock=clock)


def _ok_forecast(values, step_seconds=30):
    return ForecastResult(12.5, "arima")


def _raise(exc):
    def fn(*_args, **_kwargs):
        raise exc
    return fn


def test_dockerfile_follows_the_policy():
    assert dockerfile_policy.check(FORECASTER / "Dockerfile") == []
    text = (FORECASTER / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm" in text and "EXPOSE 8002" in text
    assert text.count("ENTRYPOINT") == 1 and "--workers" not in text


def test_requirements_are_pinned():
    lines = [x.strip() for x in (FORECASTER / "requirements.txt").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert all("==" in line for line in lines)
    names = {line.split("==")[0].lower() for line in lines}
    assert {"statsmodels", "numpy", "scipy", "pandas", "fastapi", "uvicorn", "httpx"} <= names


def test_dockerignore_excludes_secrets_and_vcs():
    lines = (FORECASTER / ".dockerignore").read_text(encoding="utf-8").split()
    assert ".env" in lines and ".git" in lines


def test_config_defaults_and_validation():
    cfg = fconfig.load_config({})
    assert cfg.vm_url == "http://victoriametrics:8428" and cfg.refresh_seconds == 30.0
    cfg = fconfig.load_config({"VM_URL": "http://vm:8428/", "FORECAST_REFRESH_SECONDS": "5"})
    assert cfg.vm_url == "http://vm:8428" and cfg.refresh_seconds == 5.0
    for bad in ("0", "-3", "abc", "nan", "inf"):
        with pytest.raises(fconfig.ConfigError):
            fconfig.load_config({"FORECAST_REFRESH_SECONDS": bad})
    with pytest.raises(fconfig.ConfigError):
        fconfig.load_config({"LOG_LEVEL": "LOUD"})


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://vm:8428", "gopher://vm", "vm:8428", "victoriametrics", "http://", "https:///x",
    "http://user:pw@vm:8428", "http://user@vm:8428", "http://vm:8428?x=1", "http://vm:8428#f", "http://vm:99999",
])
def test_vm_url_accepts_only_plain_http_and_https(url):
    with pytest.raises(fconfig.ConfigError):
        fconfig.load_config({"VM_URL": url})


def test_vm_url_accepts_http_and_https():
    assert fconfig.load_config({"VM_URL": "https://vm.example:8428/"}).vm_url == "https://vm.example:8428"
    assert fconfig.load_config({"VM_URL": "http://10.0.0.1:8428"}).vm_url == "http://10.0.0.1:8428"
    assert fconfig.load_config({}).vm_timeout_seconds == 10.0
    assert fconfig.load_config({"FORECAST_VM_TIMEOUT_SECONDS": "2"}).vm_timeout_seconds == 2.0
    with pytest.raises(fconfig.ConfigError):
        fconfig.load_config({"FORECAST_VM_TIMEOUT_SECONDS": "0"})


def test_newest_sample_in_the_future_is_not_published():
    state, clock, refresher = _refresher(lambda: ([1.0] * 80, clock.now + 3600), _ok_forecast)
    assert refresher.run_once() is False
    assert state.timestamp is None and state.errors("internal") == 1


def test_gauge_is_absent_before_the_first_success():
    state = fmetrics.ForecastState()
    text = state.render()
    assert FORECAST not in text and TIMESTAMP not in text
    for error_type in fmetrics.ERROR_TYPES:
        assert 'chronosml_errors_total{service="forecaster",type="%s"} 0' % error_type in text
    client = TestClient(create_app(state))
    assert client.get("/health").status_code == 200
    res = client.get("/ready")
    assert res.status_code == 503
    assert res.json()["checks"] == {"victoriametrics": "fail", "forecast": "fail"}
    assert FORECAST not in client.get("/metrics").text


def test_success_publishes_value_and_advances_the_timestamp():
    state, clock, refresher = _refresher(lambda: ([1.0] * 80, clock.now - 5), _ok_forecast)
    assert refresher.run_once() is True
    assert state.value == 12.5 and state.timestamp == clock.now and state.model == "arima"
    text = state.render()
    assert 'chronosml_forecast_requests_per_second{horizon="5m"} 12.5' in text
    assert re.search(r"^chronosml_forecast_timestamp_seconds 1000000\.0$", text, re.M)
    client = TestClient(create_app(state))
    res = client.get("/ready")
    assert res.status_code == 200 and res.json()["checks"] == {"victoriametrics": "ok", "forecast": "ok"}
    clock.now += 30
    assert refresher.run_once() is True
    assert state.timestamp == clock.now


@pytest.mark.parametrize("failure,error_type", [
    ("fetch", "internal"), ("crash", "internal"), ("stale", "internal"),
    ("nofit", "model"), ("crashfit", "model"), ("nan", "model"), ("negative", "model"), ("inf", "model"),
])
def test_failure_keeps_value_and_timestamp_and_counts_the_error(failure, error_type):
    mode = {"current": None}

    def fetch():
        if mode["current"] == "fetch":
            raise SeriesError("VictoriaMetrics request failed")
        if mode["current"] == "crash":
            raise RuntimeError("boom")
        if mode["current"] == "stale":
            return [1.0] * 80, clock.now - 1000
        return [1.0] * 80, clock.now - 5

    def forecast(values, step_seconds=30):
        mode_now = mode["current"]
        if mode_now == "nofit":
            raise ForecastError("no usable data point")
        if mode_now == "crashfit":
            raise RuntimeError("boom")
        if mode_now in ("nan", "negative", "inf"):
            return ForecastResult({"nan": math.nan, "negative": -1.0, "inf": math.inf}[mode_now], "arima")
        return ForecastResult(7.0, "baseline", "series too short")

    state, clock, refresher = _refresher(fetch, forecast)
    assert refresher.run_once() is True
    first_ts, first_value = state.timestamp, state.value
    assert first_value == 7.0
    clock.now += 60
    mode["current"] = failure
    assert refresher.run_once() is False
    assert state.timestamp == first_ts and state.value == first_value
    assert state.errors(error_type) == 1
    assert sum(state.errors(t) for t in fmetrics.ERROR_TYPES) == 1


def test_nothing_is_published_when_the_first_refresh_fails():
    state, _, refresher = _refresher(_raise(SeriesError("down")), _ok_forecast)
    assert refresher.run_once() is False
    assert state.value is None and state.timestamp is None
    assert FORECAST not in state.render()
    assert state.errors("internal") == 1
    assert TestClient(create_app(state)).get("/ready").status_code == 503


def test_logs_name_the_model(caplog):
    _, _, refresher = _refresher(lambda: ([1.0] * 80, 999_990.0), _ok_forecast)
    with caplog.at_level("INFO", logger="forecaster"):
        refresher.run_once()
    assert any("model=arima" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- live helpers

def _mib(text):
    match = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    assert match, "cannot parse memory usage: %r" % text
    return float(match.group(1)) * MIB[match.group(2).upper()]


def _get(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _post(url, data, timeout=60):
    req = urllib.request.Request(url, data=data.encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def _sample(text, name):
    match = re.search(r"^%s(?:\{[^}]*\})?\s+(\S+)$" % re.escape(name), text, re.M)
    return float(match.group(1)) if match else None


def _errors(text):
    total = 0.0
    for match in re.finditer(r'^chronosml_errors_total\{service="forecaster",type="[a-z]+"\}\s+(\S+)$', text, re.M):
        total += float(match.group(1))
    return total


def _wait(fn, timeout, what, interval=1.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
        except (urllib.error.URLError, OSError, AssertionError) as exc:
            last = exc
        else:
            if last:
                return last
        time.sleep(interval)
    raise AssertionError("timed out after %d s waiting for %s (last: %r)" % (timeout, what, last))


def _synthetic_counter(seconds, step=15, seed=82):
    """chronosml_events_published_total lines for the last `seconds` (SYNTHETIC rate around 50 events/s)."""
    rng = random.Random(seed)
    end = int(time.time()) - 5
    total, lines = 0.0, []
    for t in range(end - seconds, end + 1, step):
        rate = max(1.0, 50.0 + 10.0 * math.sin(2 * math.pi * t / 1800.0) + rng.gauss(0.0, 1.0))
        total += rate * step
        lines.append('chronosml_events_published_total{topic="transactions"} %.3f %d' % (total, t * 1000))
    return lines


class Stack:
    def __init__(self, vm_name, vm_port, forecaster):
        self.vm_name, self.vm_port, self.forecaster = vm_name, vm_port, forecaster
        self.base = None

    def metrics(self):
        status, body = _get(self.base + "/metrics")
        assert status == 200, body
        return body

    def logs(self):
        return self.forecaster.logs()


@contextlib.contextmanager
def stack(image, series_seconds):
    """VictoriaMetrics (pinned image) filled with a synthetic series + the forecaster image, on a unique network."""
    vm_name = "chronosml-test-vm-%s" % uuid.uuid4().hex[:10]
    vm_port = free_port()
    with network() as net:
        vm_args = ["-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"]
        with container(PINNED_IMAGES["victoriametrics"], args=vm_args, network=net, name=vm_name,
                       ports={8428: vm_port}):
            _wait(lambda: _get("http://127.0.0.1:%d/health" % vm_port, timeout=3)[0] == 200, 120, "VictoriaMetrics")
            assert _post("http://127.0.0.1:%d/api/v1/import/prometheus" % vm_port,
                         "\n".join(_synthetic_counter(series_seconds)) + "\n") in (200, 204)
            _post("http://127.0.0.1:%d/internal/force_flush" % vm_port, "")

            name = "chronosml-test-%s" % uuid.uuid4().hex[:12]
            port = free_port()
            cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--network", net,
                   "--read-only", "--tmpfs", "/tmp", "-p", "127.0.0.1:%d:8002" % port,
                   "-e", "VM_URL=http://%s:8428" % vm_name,
                   "-e", "FORECAST_REFRESH_SECONDS=%d" % REFRESH_SECONDS,
                   image]
            try:
                res = run(cmd, timeout=300)
                assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
                handle = _Handle(name)
                result = Stack(vm_name, vm_port, handle)
                result.base = "http://127.0.0.1:%d" % port
                result.name = name
                try:
                    _wait(lambda: _get(result.base + "/health", timeout=3)[0] == 200, 90, "forecaster /health")
                    yield result
                except BaseException:
                    print(handle.logs()[-4000:])
                    raise
            finally:
                run(["docker", "rm", "-f", "-v", name], timeout=120)


class _Handle:
    def __init__(self, name):
        self.name = name

    def logs(self):
        res = run(["docker", "logs", self.name], timeout=120)
        return (res.stdout or "") + (res.stderr or "")


@pytest.fixture(scope="module")
def image():
    require_docker()
    return build_image(FORECASTER, "forecaster")


def _published(st):
    text = st.metrics()
    value, ts = _sample(text, FORECAST), _sample(text, TIMESTAMP)
    return (value, ts) if value is not None and ts is not None else None


# ---------------------------------------------------------------- live tests

@pytest.mark.live
def test_image_publishes_arima_forecast_then_keeps_it_when_victoriametrics_stops(image):
    with stack(image, 7200) as st:
        # before the first success /ready is 503 or already 200; once published it must be 200
        value, ts = _wait(lambda: _published(st), 180, "the first forecast")
        assert math.isfinite(value) and value >= 0.0, value
        assert abs(time.time() - ts) < 120, "timestamp is not fresh: %s" % ts
        assert 'chronosml_forecast_requests_per_second{horizon="5m"}' in st.metrics()
        status, body = _get(st.base + "/ready")
        assert status == 200, body
        assert json.loads(body)["checks"] == {"victoriametrics": "ok", "forecast": "ok"}
        assert re.search(r'^chronosml_errors_total\{service="forecaster",type="model"\} ', st.metrics(), re.M)

        logs = st.logs()
        assert "model=arima" in logs, logs[-2000:]
        assert "model=baseline" not in logs, logs[-2000:]

        # the timestamp advances while VictoriaMetrics answers
        _wait(lambda: (_sample(st.metrics(), TIMESTAMP) or 0) > ts, 60, "the timestamp to advance")

        # process identity and read-only root
        res = run(["docker", "exec", st.name, "id", "-u"], timeout=60)
        assert res.stdout.strip() == "10001"
        res = run(["docker", "exec", st.name, "python", "-c", "open('/app/x','w')"], timeout=60)
        assert res.returncode != 0

        # memory sample (after at least one ARIMA fit)
        res = run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", st.name], timeout=120)
        assert res.returncode == 0, res.stderr
        used = _mib(res.stdout.split("/")[0])
        print("docker stats --no-stream: memory %s (%.1f MiB, limit %d MiB)" % (res.stdout.strip(), used, MEMORY_LIMIT_MIB))
        assert 0 < used < MEMORY_LIMIT_MIB

        # VictoriaMetrics stops: the timestamp freezes, the value is kept, errors increase
        errors_before = _errors(st.metrics())
        res = run(["docker", "stop", "-t", "5", st.vm_name], timeout=120)
        assert res.returncode == 0, res.stderr
        _wait(lambda: _errors(st.metrics()) >= errors_before + 2, 90, "chronosml_errors_total to increase", interval=1)
        frozen = _published(st)
        assert frozen is not None, "the previous value must stay exposed"
        time.sleep(REFRESH_SECONDS * 3 + 2)
        after = _published(st)
        assert after == frozen, (frozen, after)
        assert _errors(st.metrics()) >= errors_before + 2
        assert _get(st.base + "/health")[0] == 200
        assert "forecast not published" in st.logs()


@pytest.mark.live
def test_image_uses_the_baseline_on_a_short_series(image):
    with stack(image, 600) as st:
        value, ts = _wait(lambda: _published(st), 120, "the first forecast")
        assert math.isfinite(value) and value >= 0.0, value
        assert abs(time.time() - ts) < 120
        logs = st.logs()
        assert "model=baseline" in logs, logs[-2000:]
        assert "model=arima" not in logs, logs[-2000:]
        assert "series too short" in logs
