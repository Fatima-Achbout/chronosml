"""T-086: fail-safe tests for missing, stale, invalid or hostile forecast signals (sprint 5, SecMLOps).

Part A runs the real forecaster image against the pinned VictoriaMetrics image fed with hostile
series (empty, NaN, negative, 1e9, samples in the future, stale) and against an unreachable, paused
or silent VictoriaMetrics: the forecaster never exposes a negative or NaN value and, on failure, its
timestamp stops advancing.
Part B evaluates the KEDA forecast trigger query, rendered from the Helm chart with the local values,
in VictoriaMetrics: a missing, stale, NaN or negative forecast yields no value (the lag trigger takes
over) and a huge forecast is capped at maxReplicaCount.
Part C checks that VM_URL accepts only http/https and that the forecaster uses no credentials.

All data is SYNTHETIC. These tests prove query and service semantics on single containers. They are
not KEDA scaling measurements and not performance claims. Evidence commands: security/FAILSAFE.md.
"""
import contextlib
import math
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from functools import lru_cache

import pytest
import yaml

from tests._lib import helm, vm
from tests._lib.images import TEST_LABEL, build_image, free_port, network
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

FORECASTER = REPO_ROOT / "application" / "forecaster"
CHART = "infrastructure/helm/chronosml-service"
VALUES = "gitops/envs/local/values-inference-api.yaml"
FORECAST = "chronosml_forecast_requests_per_second"
TIMESTAMP = "chronosml_forecast_timestamp_seconds"
LAG = "chronosml_consumer_lag"
HOSTILE = "chronosml_t086_hostile_series"
FORECAST_LABELS = '{horizon="5m"}'
LAG_LABELS = '{topic="transactions",group="inference-api"}'
REFRESH = 2
VM_TIMEOUT = 2
STALE_SECONDS = 120

sys.path.insert(0, str(FORECASTER))
from chronos_forecaster import config as fconfig  # noqa: E402
from chronos_forecaster import series as fseries  # noqa: E402


# ============================================================ Part C (host): VM_URL and credentials

@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://vm:8428", "gopher://vm", "javascript:alert(1)", "vm:8428", "victoriametrics",
    "http://", "https:///x", "http://user:pw@vm:8428", "http://user@vm:8428", "http://vm:8428?x=1",
    "http://vm:8428#f", "http://vm:99999",
])
def test_vm_url_rejects_other_schemes_credentials_and_garbage(url):
    with pytest.raises(fconfig.ConfigError):
        fconfig.load_config({"VM_URL": url})
    with pytest.raises(fseries.SeriesError):
        fseries.validate_vm_url(url)


@pytest.mark.parametrize("url, expected", [
    ("http://victoriametrics:8428", "http://victoriametrics:8428"),
    ("http://vm.example:8428/", "http://vm.example:8428"),
    ("https://vm.example/", "https://vm.example"),
    ("http://victoriametrics.chronosml-obs.svc.cluster.local:8428", "http://victoriametrics.chronosml-obs.svc.cluster.local:8428"),
])
def test_vm_url_accepts_http_and_https(url, expected):
    assert fconfig.load_config({"VM_URL": url}).vm_url == expected


def test_fetch_series_refuses_a_bad_url_before_any_request():
    class Client:
        def get(self, *args, **kwargs):
            raise AssertionError("no request may be sent")

    for url in ("file:///etc/passwd", "http://user:pw@vm:8428"):
        with pytest.raises(fseries.SeriesError):
            fseries.fetch_series(url, "m", client=Client())


def test_forecaster_request_carries_no_credentials():
    seen = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"status": "success", "data": {"resultType": "matrix",
                    "result": [{"metric": {}, "values": [[1000 + 30 * i, "1"] for i in range(5)]}]}}

    class Client:
        def get(self, url, **kwargs):
            seen["url"], seen["kwargs"] = url, kwargs
            return Response()

    fseries.fetch_series("http://vm:8428", "m", client=Client(), now=1200.0)
    assert seen["url"] == "http://vm:8428/api/v1/query_range"
    assert set(seen["kwargs"]) <= {"params", "timeout"}, seen["kwargs"]


def test_forecaster_sources_and_deployment_hold_no_credentials():
    pattern = re.compile(r"authorization|bearer|\bauth\s*=|headers\s*=|basicauth|api[_-]?key|secret|passwd", re.I)
    for path in (FORECASTER / "chronos_forecaster").glob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not pattern.search(line), "%s:%d: %s" % (path.name, number, line)
    values = yaml.safe_load((REPO_ROOT / "gitops/envs/local/values-forecaster.yaml").read_text(encoding="utf-8"))
    assert values.get("envFromSecrets") == []
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env = compose["services"]["forecaster"].get("environment") or {}
    keys = list(env) if isinstance(env, dict) else [str(item).split("=", 1)[0] for item in env]
    for key in list(keys) + list(values.get("env") or {}):
        assert not re.search(r"PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL|USER", key), key


# ============================================================ Part A (live): the real forecaster image

def _get(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _post(url, data="", timeout=60):
    req = urllib.request.Request(url, data=data.encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def _wait(fn, timeout, what, interval=1.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
        except (urllib.error.URLError, OSError) as exc:
            last = exc
        else:
            if last:
                return last
        time.sleep(interval)
    raise AssertionError("timed out after %d s waiting for %s (last: %r)" % (timeout, what, last))


def _sample(text, name):
    match = re.search(r"^%s(?:\{[^}]*\})?\s+(\S+)$" % re.escape(name), text, re.M)
    return float(match.group(1)) if match else None


def _errors(text):
    return sum(float(m.group(1)) for m in re.finditer(
        r'^chronosml_errors_total\{service="forecaster",type="[a-z]+"\}\s+(\S+)$', text, re.M))


def _history(value_at, seconds=1200, step=15, offset=5, start_shift=0):
    """Gauge samples of the hostile series, one every `step` s, `value_at(i)` as the value text."""
    end = int(time.time()) - offset - start_shift
    return ["%s %s %d" % (HOSTILE, value_at(i), (end - seconds + i * step) * 1000)
            for i in range(seconds // step + 1)]


class Stack:
    def __init__(self, base, name, vm_name=None, vm_port=None):
        self.base, self.name, self.vm_name, self.vm_port = base, name, vm_name, vm_port

    def text(self):
        status, body = _get(self.base + "/metrics")
        assert status == 200, body
        return body

    def published(self):
        text = self.text()
        value, ts = _sample(text, FORECAST), _sample(text, TIMESTAMP)
        assert (value is None) == (ts is None), "value and timestamp must appear together"
        return None if value is None else (value, ts)

    def logs(self):
        res = run(["docker", "logs", self.name], timeout=120)
        return (res.stdout or "") + (res.stderr or "")

    def check_invariant(self):
        """No negative or NaN value is ever exposed, and the timestamp is never in the future."""
        pub = self.published()
        if pub is not None:
            value, ts = pub
            assert math.isfinite(value) and value >= 0.0, "unsafe forecast exposed: %r" % (value,)
            assert math.isfinite(ts) and ts <= time.time() + 5, "timestamp in the future: %r" % (ts,)
        return pub

    def observe(self, seconds):
        deadline = time.monotonic() + seconds
        seen = []
        while time.monotonic() < deadline:
            seen.append(self.check_invariant())
            time.sleep(0.5)
        return seen


def _docker_run(cmd):
    res = run(cmd, timeout=300)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")


@contextlib.contextmanager
def forecaster_stack(image, vm_lines=None, vm_kind="real", extra_env=None):
    """Forecaster image on a private network. vm_kind: 'real' (pinned VictoriaMetrics filled with
    `vm_lines`), 'silent' (accepts TCP and never answers) or 'absent' (name that does not resolve)."""
    with network() as net, contextlib.ExitStack() as stop:
        vm_name = "chronosml-test-vm-%s" % uuid.uuid4().hex[:10]
        vm_port = None
        if vm_kind == "real":
            vm_port = free_port()
            _docker_run(["docker", "run", "-d", "--label", TEST_LABEL, "--name", vm_name, "--network", net,
                         "-p", "127.0.0.1:%d:8428" % vm_port, PINNED_IMAGES["victoriametrics"],
                         "-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"])
            stop.callback(run, ["docker", "rm", "-f", "-v", vm_name], timeout=120)
            _wait(lambda: _get("http://127.0.0.1:%d/health" % vm_port, timeout=3)[0] == 200, 120, "VictoriaMetrics")
            if vm_lines:
                assert _post("http://127.0.0.1:%d/api/v1/import/prometheus" % vm_port,
                             "\n".join(vm_lines) + "\n") in (200, 204)
                _post("http://127.0.0.1:%d/internal/force_flush" % vm_port)
        elif vm_kind == "silent":
            code = ("import socket\ns=socket.socket()\ns.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)\n"
                    "s.bind(('0.0.0.0',8428))\ns.listen(16)\nkeep=[]\n"
                    "while True:\n    keep.append(s.accept()[0])\n")
            _docker_run(["docker", "run", "-d", "--label", TEST_LABEL, "--name", vm_name, "--network", net,
                         PINNED_IMAGES["python"], "python", "-c", code])
            stop.callback(run, ["docker", "rm", "-f", "-v", vm_name], timeout=120)
        name = "chronosml-test-%s" % uuid.uuid4().hex[:12]
        port = free_port()
        env = {"VM_URL": "http://%s:8428" % vm_name, "FORECAST_REFRESH_SECONDS": str(REFRESH),
               "FORECAST_VM_TIMEOUT_SECONDS": str(VM_TIMEOUT), "FORECAST_QUERY": HOSTILE}
        env.update(extra_env or {})
        cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--network", net,
               "--read-only", "--tmpfs", "/tmp", "-p", "127.0.0.1:%d:8002" % port]
        for key, value in env.items():
            cmd += ["-e", "%s=%s" % (key, value)]
        _docker_run(cmd + [image])
        stop.callback(run, ["docker", "rm", "-f", "-v", name], timeout=120)
        stack = Stack("http://127.0.0.1:%d" % port, name, vm_name, vm_port)
        _wait(lambda: _get(stack.base + "/health", timeout=3)[0] == 200, 90, "forecaster /health")
        try:
            yield stack
        except BaseException:
            print(stack.logs()[-3000:])
            raise


@pytest.fixture(scope="module")
def image():
    require_docker()
    return build_image(FORECASTER, "forecaster")


def _const(value):
    return lambda i: value


def _noisy(i):
    return "%.3f" % (50.0 + (i % 5))


HOSTILE_NOTHING_PUBLISHED = {
    "empty": lambda: [],
    "nan": lambda: _history(_const("NaN")),
    "future_only": lambda: _history(_const("50"), seconds=3000, offset=-600, start_shift=-3000),
    "stale_history": lambda: _history(_const("50"), seconds=600, start_shift=3600),
}


@pytest.mark.live
@pytest.mark.parametrize("case", sorted(HOSTILE_NOTHING_PUBLISHED))
def test_hostile_series_that_cannot_be_forecast_publish_nothing(image, case):
    with forecaster_stack(image, HOSTILE_NOTHING_PUBLISHED[case]()) as st:
        _wait(lambda: _errors(st.text()) >= 2, 60, "chronosml_errors_total to increase")
        seen = st.observe(REFRESH * 3)
        assert all(item is None for item in seen), seen
        assert st.published() is None
        assert _get(st.base + "/ready")[0] == 503
        assert _get(st.base + "/health")[0] == 200


HOSTILE_ANY_SAFE = {
    "negative": lambda: _history(_const("-50")),
    "huge_1e9": lambda: _history(_const("1e9")),
    "negative_and_huge_mix": lambda: _history(lambda i: "-1e9" if i % 2 else "1e9"),
    "future_samples_with_fresh_history": lambda: _history(_noisy) + _history(
        _const("1e9"), seconds=3000, offset=-600, start_shift=-3000),
    "nan_spikes_in_history": lambda: _history(lambda i: "NaN" if i % 7 == 0 else _noisy(i)),
}


@pytest.mark.live
@pytest.mark.parametrize("case", sorted(HOSTILE_ANY_SAFE))
def test_hostile_series_never_expose_a_negative_or_nan_value(image, case):
    with forecaster_stack(image, HOSTILE_ANY_SAFE[case]()) as st:
        # The forecaster may publish a clipped, finite value or refuse the series. Either is safe;
        # an unsafe value is not. Wait for several refresh cycles and check each scrape.
        time.sleep(REFRESH * 4)
        seen = st.observe(REFRESH * 4)
        published = [item for item in seen if item is not None]
        if case == "future_samples_with_fresh_history":
            assert published, "the fresh history must still be forecast"
            assert all(value < 1e6 for value, _ in published), published


@pytest.mark.live
def test_unreachable_victoriametrics_never_publishes(image):
    with forecaster_stack(image, vm_kind="absent") as st:
        _wait(lambda: _errors(st.text()) >= 2, 90, "chronosml_errors_total to increase")
        assert all(item is None for item in st.observe(REFRESH * 2))
        assert _get(st.base + "/ready")[0] == 503
        assert "forecast not published" in st.logs()


@pytest.mark.live
def test_silent_victoriametrics_times_out_and_publishes_nothing(image):
    with forecaster_stack(image, vm_kind="silent") as st:
        _wait(lambda: _errors(st.text()) >= 2, 90, "timeouts to be counted")
        assert all(item is None for item in st.observe(REFRESH * 2))
        # the HTTP side keeps answering although every refresh hangs until the timeout
        assert _get(st.base + "/health", timeout=5)[0] == 200
        assert "forecast not published" in st.logs()


def _publish_then_break(image, break_fn):
    with forecaster_stack(image, _history(_noisy)) as st:
        first = _wait(st.published, 120, "the first forecast")
        value, ts = first
        assert math.isfinite(value) and value >= 0.0 and abs(time.time() - ts) < 120
        _wait(lambda: (st.published() or (0, 0))[1] > ts, 60, "the timestamp to advance")
        break_fn(st)
        before = _errors(st.text())
        _wait(lambda: _errors(st.text()) >= before + 2, 90, "failures to be counted")
        frozen = st.published()
        assert frozen is not None, "the previous value must stay exposed"
        assert all(item == frozen for item in st.observe(REFRESH * 3 + VM_TIMEOUT)), "timestamp advanced on failure"
        assert _get(st.base + "/health")[0] == 200


@pytest.mark.live
def test_timestamp_stops_advancing_when_victoriametrics_stops(image):
    _publish_then_break(image, lambda st: _docker_run(["docker", "stop", "-t", "5", st.vm_name]))


@pytest.mark.live
def test_timestamp_stops_advancing_when_victoriametrics_is_frozen(image):
    """A paused container accepts TCP connections and never answers: the request timeout applies."""
    _publish_then_break(image, lambda st: _docker_run(["docker", "pause", st.vm_name]))


@pytest.mark.live
@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://vm:8428", "http://user:pw@vm:8428", "vm:8428"])
def test_image_refuses_a_bad_vm_url(image, url):
    require_docker()
    res = run(["docker", "run", "--rm", "--label", TEST_LABEL, "--read-only", "--tmpfs", "/tmp",
               "-e", "VM_URL=" + url, image], timeout=120)
    assert res.returncode == 2, (res.stdout or "") + (res.stderr or "")
    assert "VM_URL" in (res.stdout or "") + (res.stderr or "")


# ============================================================ Part B (live): the KEDA forecast trigger

@lru_cache(maxsize=None)
def scaled_object():
    rendered = helm.template(CHART, "inference-api", "chronosml-app", [VALUES])
    found = [d for d in yaml.safe_load_all(rendered) if d and d["kind"] == "ScaledObject"]
    assert len(found) == 1
    return found[0]["spec"]


def trigger(name):
    return next(t for t in scaled_object()["triggers"] if t["name"] == name)["metadata"]


def desired_replicas(value, target, min_r, max_r):
    """KEDA/HPA AverageValue arithmetic: ceil(value / threshold) bounded by min and max replicas.
    An empty query result counts as 0 (ignoreNullValues)."""
    if value is None:
        value = 0.0
    if math.isinf(value):
        return max_r
    return max(min_r, min(max_r, math.ceil(value / target)))


def _now_ms():
    return int(time.time() * 1000)


def _forecast_lines(value, ts_value, sample_ms):
    return ["%s%s %s %d" % (FORECAST, FORECAST_LABELS, value, sample_ms),
            "%s %s %d" % (TIMESTAMP, ts_value, sample_ms)]


def _evaluate(lines, query, wait_for):
    with vm.running() as server:
        if lines:
            server.import_lines(lines)
            for expr in wait_for:
                server.wait_for(expr)
        return server.query(query)


def test_rendered_bounds_and_stale_rule_match_the_contract():
    spec = scaled_object()
    assert (spec["minReplicaCount"], spec["maxReplicaCount"]) == (1, 4)
    assert float(trigger("forecast")["threshold"]) == 100.0
    assert trigger("forecast")["ignoreNullValues"] == "true"
    assert trigger("lag")["ignoreNullValues"] == "true"
    query = trigger("forecast")["query"]
    assert "<= %d" % STALE_SECONDS in query and ">= 0" in query and "time()" in query


@pytest.mark.live
@pytest.mark.parametrize("case", ["missing_series", "stale_300s", "stale_huge_value", "nan_value", "negative_value",
                                  "nan_timestamp", "missing_timestamp"])
def test_forecast_trigger_yields_no_value_so_the_lag_fallback_applies(case):
    now = _now_ms()
    sec = now // 1000
    lines_by_case = {
        "missing_series": ["%s %d %d" % (TIMESTAMP, sec, now)],
        "stale_300s": _forecast_lines(250, sec - 300, now),
        "stale_huge_value": _forecast_lines("1e9", sec - 3600, now),
        "nan_value": _forecast_lines("NaN", sec, now),
        "negative_value": _forecast_lines(-5, sec, now),
        "nan_timestamp": _forecast_lines(250, "NaN", now),
        "missing_timestamp": ["%s%s 250 %d" % (FORECAST, FORECAST_LABELS, now)],
    }
    lines = lines_by_case[case] + ["%s%s 1500 %d" % (LAG, LAG_LABELS, now)]
    with vm.running() as server:
        server.import_lines(lines)
        server.wait_for(LAG)
        assert server.query(trigger("forecast")["query"]) == [], case
        # the lag trigger still answers, so KEDA scales on it
        lag = server.query(trigger("lag")["query"])
        assert len(lag) == 1 and float(lag[0]["value"][1]) == 1500
    spec = scaled_object()
    assert desired_replicas(None, 100.0, spec["minReplicaCount"], spec["maxReplicaCount"]) == spec["minReplicaCount"]
    lag_target = float(trigger("lag")["threshold"])
    lag_desired = desired_replicas(1500.0, lag_target, spec["minReplicaCount"], spec["maxReplicaCount"])
    assert spec["minReplicaCount"] <= lag_desired <= spec["maxReplicaCount"]


@pytest.mark.live
@pytest.mark.parametrize("huge", ["1e9", "1e300", "99999999999"])
def test_huge_forecast_is_capped_at_four_replicas(huge):
    spec = scaled_object()
    target = float(trigger("forecast")["threshold"])
    now = _now_ms()
    result = _evaluate(_forecast_lines(huge, now // 1000, now), trigger("forecast")["query"], [FORECAST])
    assert len(result) == 1, result
    value = float(result[0]["value"][1])
    assert value == float(huge)
    assert math.ceil(value / target) > spec["maxReplicaCount"]
    assert desired_replicas(value, target, spec["minReplicaCount"], spec["maxReplicaCount"]) == 4


@pytest.mark.live
def test_forecast_timestamp_in_the_future_is_accepted_by_the_query_but_still_capped():
    """Residual risk (security/FAILSAFE.md): the stale rule cannot tell a forged future timestamp from a
    fresh one. Whoever can write the metrics API can pin the forecast; the replica count stays bounded."""
    spec = scaled_object()
    target = float(trigger("forecast")["threshold"])
    now = _now_ms()
    lines = _forecast_lines("1e9", now // 1000 + 10 ** 6, now)
    result = _evaluate(lines, trigger("forecast")["query"], [FORECAST])
    assert len(result) == 1 and float(result[0]["value"][1]) == 1e9
    assert desired_replicas(1e9, target, spec["minReplicaCount"], spec["maxReplicaCount"]) <= 4
