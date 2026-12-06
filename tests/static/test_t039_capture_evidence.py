"""T-039: scaling evidence capture script and Scenario 3 runbook.

The VictoriaMetrics API is replaced by an in-process stdlib mock that serves SYNTHETIC canned
responses from tests/fixtures/vm/*.json (not measurements). Real runs are manual, see
docs/runbooks/scenario-3-predictive-scaling.md.
"""
import csv
import http.server
import importlib.util
import json
import re
import socket
import subprocess
import sys
import threading
import urllib.parse

import pytest

from tests._lib.paths import REPO_ROOT

SCRIPT = REPO_ROOT / "infrastructure" / "scripts" / "capture_scaling_evidence.py"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "scenario-3-predictive-scaling.md"
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "vm"
DASHBOARD = REPO_ROOT / "observability" / "grafana" / "dashboards" / "chronosml-autoscaling.json"
START, END = "2026-12-06T15:00:00Z", "2026-12-06T15:01:45Z"
TEST_ID = "SC3-20261206-01"
SERIES = ["forecast", "forecast_age", "consumed_rate", "consumer_lag", "ready_pods",
          "latency_p50", "latency_p95", "latency_p99", "error_ratio_5xx"]


def _load_module():
    spec = importlib.util.spec_from_file_location("capture_scaling_evidence", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOD = _load_module()


class _Handler(http.server.BaseHTTPRequestHandler):
    by_query = {}
    requests = []

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        type(self).requests.append((parsed.path, params))
        fixture = self.by_query.get(params.get("query", [""])[0])
        if parsed.path != "/api/v1/query_range" or fixture is None:
            body = json.dumps({"status": "error", "errorType": "bad_data", "error": "unknown query"})
        else:
            body = fixture
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture()
def vm_mock():
    handler = type("Handler", (_Handler,), {"requests": []})
    handler.by_query = {MOD.QUERIES[name]: (FIXTURES / (name + ".json")).read_text(encoding="utf-8")
                        for name in SERIES}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1], handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _run(url, out_dir, test_id=TEST_ID, extra=()):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--vm-url", url, "--start", START, "--end", END,
         "--test-id", test_id, "--out-dir", str(out_dir), *extra],
        capture_output=True, text=True, timeout=120)


def test_queries_cover_series_and_match_dashboard():
    assert list(MOD.QUERIES) == SERIES
    dash = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    exprs = {t["expr"] for p in dash["panels"] for t in p.get("targets", [])}
    for name in ("forecast", "forecast_age", "consumed_rate", "consumer_lag", "ready_pods"):
        assert MOD.QUERIES[name] in exprs, name
    for name, q in (("latency_p50", "0.5"), ("latency_p95", "0.95"), ("latency_p99", "0.99")):
        dash_expr = next(e for e in exprs if e.startswith("histogram_quantile(%s," % q))
        assert dash_expr.replace("$__rate_interval", "1m") == MOD.QUERIES[name], name


def test_fixtures_are_labelled_synthetic():
    for name in SERIES:
        doc = json.loads((FIXTURES / (name + ".json")).read_text(encoding="utf-8"))
        assert doc["synthetic"] is True
        assert "SYNTHETIC" in doc["comment"]


def test_capture_writes_csvs_and_summary(vm_mock, tmp_path):
    url, handler = vm_mock
    out = tmp_path / "out"
    res = _run(url, out)
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(handler.requests) == len(SERIES)
    for path, params in handler.requests:
        assert path == "/api/v1/query_range"
        assert params["step"] == ["15s"]
        assert params["start"] == ["1796569200"]
    for name in SERIES:
        with open(out / (name + ".csv"), newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        assert rows[0] == ["timestamp", "labels", "value"]
        assert len(rows) == 1 + 8, name
        assert rows[1][0] == "2026-12-06T15:00:00Z"
        assert rows[-1][0] == "2026-12-06T15:01:45Z"
    with open(out / "ready_pods.csv", newline="", encoding="utf-8") as fh:
        assert [float(r[2]) for r in list(csv.reader(fh))[1:]] == [1, 1, 1, 2, 2, 3, 3, 2]
    with open(out / "consumer_lag.csv", newline="", encoding="utf-8") as fh:
        assert list(csv.reader(fh))[1][1] == "group=inference-api,topic=transactions"
    assert not (out / "kubectl-events.json").exists()

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "- Test ID: " + TEST_ID in summary
    assert "- Computed max replicas: 3" in summary
    assert "- Computed min replicas: 1" in summary
    assert "- Time of first replica increase: 2026-12-06T15:00:45Z" in summary
    assert "- Time lag first exceeded its threshold: 2026-12-06T15:00:30Z" in summary
    assert "- Time p99 first exceeded 20 ms: 2026-12-06T15:00:30Z" in summary
    assert "- p99: max 31.000 ms" in summary
    assert "- p50: max 9.000 ms" in summary
    assert "- Source URL: " + url in summary
    assert "- Start (UTC, ISO 8601): " + START in summary
    assert "- End (UTC, ISO 8601): " + END in summary
    assert re.search(r"- Captured at \(UTC\): \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", summary)
    assert "- CPU: TODO(measure)" in summary
    assert "- Load profile: TODO(measure)" in summary


def test_lag_threshold_is_configurable(vm_mock, tmp_path):
    url, _ = vm_mock
    res = _run(url, tmp_path / "out", extra=["--lag-threshold", "300"])
    assert res.returncode == 0, res.stdout + res.stderr
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "- Time lag first exceeded its threshold: 2026-12-06T15:00:45Z" in summary


def test_unreachable_vm_exits_non_zero(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    res = _run("http://127.0.0.1:%d" % port, tmp_path / "out")
    assert res.returncode != 0
    assert "unreachable" in res.stderr
    assert not (tmp_path / "out" / "summary.md").exists()


def test_query_error_exits_non_zero(vm_mock, tmp_path):
    url, handler = vm_mock
    handler.by_query = {k: v for k, v in handler.by_query.items() if k != MOD.QUERIES["ready_pods"]}
    res = _run(url, tmp_path / "out")
    assert res.returncode != 0
    assert "query failed" in res.stderr
    assert not (tmp_path / "out" / "summary.md").exists()


@pytest.mark.parametrize("bad", ["", "SC3-2026-01", "SC9-20261206-01", "sc3-20261206-01", "SC3-20261206-1"])
def test_invalid_test_id_exits_non_zero(vm_mock, tmp_path, bad):
    url, handler = vm_mock
    res = _run(url, tmp_path / "out", test_id=bad)
    assert res.returncode != 0
    assert handler.requests == []
    assert not (tmp_path / "out").exists()


def test_end_before_start_exits_non_zero(vm_mock, tmp_path):
    url, _ = vm_mock
    res = subprocess.run(
        [sys.executable, str(SCRIPT), "--vm-url", url, "--start", END, "--end", START,
         "--test-id", TEST_ID, "--out-dir", str(tmp_path / "out")],
        capture_output=True, text=True, timeout=60)
    assert res.returncode != 0


def test_kubectl_command_is_the_documented_one():
    assert MOD.KUBECTL_EVENTS_CMD == [
        "kubectl", "get", "events", "-n", "chronosml-app", "--field-selector",
        "involvedObject.kind=ScaledObject", "-o", "json"]


def test_kubectl_events_stored_raw(vm_mock, tmp_path, monkeypatch):
    url, _ = vm_mock
    raw = '{"items": [], "kind": "List"}\n'
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=raw, stderr="")

    monkeypatch.setattr(MOD.subprocess, "run", fake_run)
    out = tmp_path / "out"
    code = MOD.main(["--vm-url", url, "--start", START, "--end", END, "--test-id", TEST_ID,
                     "--out-dir", str(out), "--kubectl-events"])
    assert code == 0
    assert calls == [MOD.KUBECTL_EVENTS_CMD]
    assert (out / "kubectl-events.json").read_text(encoding="utf-8") == raw
    assert "kubectl-events.json" in (out / "summary.md").read_text(encoding="utf-8")


def test_kubectl_failure_exits_non_zero(vm_mock, tmp_path, monkeypatch):
    url, _ = vm_mock
    monkeypatch.setattr(MOD.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "boom"))
    code = MOD.main(["--vm-url", url, "--start", START, "--end", END, "--test-id", TEST_ID,
                     "--out-dir", str(tmp_path / "out"), "--kubectl-events"])
    assert code == 1


def test_runbook_headings_and_content():
    text = RUNBOOK.read_text(encoding="utf-8")
    headings = [h.strip() for h in re.findall(r"^#{2,3} (.+)$", text, re.M)]
    for required in ("Precondition", "Run A", "Run B", "Capture", "Compare", "Evidence"):
        assert any(h.startswith(required) for h in headings), required
    for needle in ("keda.forecast.enabled=false", "keda.forecast.enabled=true",
                   "capture_scaling_evidence.py", "spike.js", "--kubectl-events",
                   "STUB_FORECAST_MODE=schedule", "TODO(measure)"):
        assert needle in text, needle
    assert ":latest" not in text
