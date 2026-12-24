"""T-083: inference latency and throughput measurement script (application/perf/measure_inference.py).

The load run targets an in-process FastAPI app with a fixed artificial delay. The numbers
asserted here describe that test app only: they are checks of the measuring tool, not
performance claims about the inference API. All data is SYNTHETIC.
"""
import asyncio
import hashlib
import importlib.util
import json
import re
import socket
import threading
import time

import numpy as np
import pytest

from tests._lib.paths import REPO_ROOT

SCRIPT = REPO_ROOT / "application" / "perf" / "measure_inference.py"
EVIDENCE = REPO_ROOT / "docs" / "evidence"
DELAY_S = 0.05
RATE = 50
DURATION = "3s"
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25)


def _load_module():
    spec = importlib.util.spec_from_file_location("measure_inference", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mi = _load_module()


def _evidence_digest():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(EVIDENCE.glob("*.md"))}


def _make_app():
    from fastapi import FastAPI, Request, Response
    from fastapi.responses import JSONResponse

    app = FastAPI()
    observed = []

    @app.post("/predict")
    async def predict(request: Request):
        body = await request.json()
        assert body["transaction_id"] and "features" in body and "amount" in body
        started = time.perf_counter()
        await asyncio.sleep(DELAY_S)
        observed.append(time.perf_counter() - started)
        return JSONResponse({"fraud_score": 0.1, "decision": "legit", "model_version": "test-0"},
                            headers={"X-Model-Version": "test-0"})

    @app.get("/metrics")
    async def metrics():
        lines = ["# TYPE chronosml_http_request_duration_seconds histogram"]
        label = 'method="POST",path="/predict"'
        for bound in BUCKETS:
            lines.append('chronosml_http_request_duration_seconds_bucket{%s,le="%g"} %d'
                         % (label, bound, sum(1 for v in observed if v <= bound)))
        lines.append('chronosml_http_request_duration_seconds_bucket{%s,le="+Inf"} %d' % (label, len(observed)))
        return Response("\n".join(lines) + "\n", media_type="text/plain")

    return app


@pytest.fixture()
def server():
    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(_make_app(), log_level="warning")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    assert srv.started, "uvicorn did not start"
    try:
        yield "http://127.0.0.1:%d" % port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)
        sock.close()


# ---------------------------------------------------------------- pure logic

def test_percentile_equals_numpy():
    samples = [3.2, 1.0, 9.9, 4.4, 4.4, 7.1, 0.5, 12.0, 6.6, 2.2, 8.8]
    for q in (0, 1, 25, 50, 75, 90, 95, 99, 99.9, 100):
        assert mi.percentile(samples, q) == pytest.approx(float(np.percentile(samples, q)), rel=1e-12, abs=1e-12)
    assert mi.percentile([5.0], 99) == 5.0
    with pytest.raises(ValueError):
        mi.percentile([], 50)


def test_parse_duration():
    assert mi.parse_duration("3s") == 3
    assert mi.parse_duration("5m") == 300
    assert mi.parse_duration("2m30s") == 150
    assert mi.parse_duration("45") == 45
    for bad in ("", "abc", "0s", "-3"):
        with pytest.raises(ValueError):
            mi.parse_duration(bad)


def test_schedules_match_k6_profiles():
    base = mi.build_schedule("baseline", 50, 300)
    assert base.expected_requests == pytest.approx(15000)
    spike = mi.build_schedule("spike", 50, 390)
    assert [round(s[0]) for s in spike.stages] == [120, 30, 180, 60]
    assert [s[1] for s in spike.stages] == [50, 50, 500, 500]
    assert [s[2] for s in spike.stages] == [50, 500, 500, 50]
    assert spike.expected_requests == pytest.approx(120 * 50 + 30 * 275 + 180 * 500 + 60 * 275)
    assert spike.time_of(1) < spike.time_of(2) < spike.total


def test_histogram_estimate_from_buckets():
    text = "\n".join([
        'h_bucket{path="/predict",le="0.01"} 0',
        'h_bucket{path="/predict",le="0.02"} 50',
        'h_bucket{path="/predict",le="0.05"} 100',
        'h_bucket{path="/predict",le="+Inf"} 100',
        'h_bucket{path="/other",le="+Inf"} 999',
    ])
    buckets = mi.parse_histogram(text, "h", {"path": "/predict"})
    assert buckets == {0.01: 0, 0.02: 50, 0.05: 100, float("inf"): 100}
    assert mi.histogram_quantile(0.5, buckets) == pytest.approx(0.02)
    assert mi.histogram_quantile(0.75, buckets) == pytest.approx(0.035)
    assert mi.histogram_quantile(0.25, buckets) == pytest.approx(0.015)
    before = {0.01: 0, 0.02: 50, 0.05: 100, float("inf"): 100}
    assert mi.histogram_delta(before, {0.01: 0, 0.02: 40, 0.05: 90, float("inf"): 90}) is None
    out = mi.server_side(text, text.replace("100", "200").replace("50", "150"))
    assert out["available"] and out["estimate"] is True
    assert "ESTIMATE" in out["note"]
    assert mi.server_side(None, None, "boom")["available"] is False


def test_objective_evaluation_wording():
    def summary(p99, err):
        return {"latency_ms": {"p99": p99}, "error_rate": err}

    assert mi.evaluate_objective(summary(19.99, 0.0))["result"] == "objective met"
    assert mi.evaluate_objective(summary(20.0, 0.0))["result"] == "objective not met"
    assert mi.evaluate_objective(summary(5.0, 0.5))["result"] == "objective not met"
    assert mi.evaluate_objective({"latency_ms": None, "error_rate": None})["result"] == "objective not met"


def test_evidence_id_counter(tmp_path):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert mi.next_evidence_id(tmp_path, now) == "LOAD-20261219-01"
    (tmp_path / "LOAD-20261219-01").mkdir()
    (tmp_path / "LOAD-20261219-04").mkdir()
    (tmp_path / "LOAD-20261218-09").mkdir()
    assert mi.next_evidence_id(tmp_path, now) == "LOAD-20261219-05"
    assert mi.EVIDENCE_ID_RE.match("LOAD-20261219-05")


def test_payload_sources(tmp_path):
    fixture = mi.load_payloads(REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl")
    assert fixture and set(fixture[0]) == {"features", "amount"}
    rows = mi.load_payloads(REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv")
    assert rows and set(rows[0]["features"]) == set(mi.FEATURE_NAMES)
    body = json.loads(mi.make_body(fixture[0], __import__("random").Random(1)))
    assert set(body) == {"transaction_id", "features", "amount"}


def test_refuses_to_write_into_docs_evidence(capsys):
    before = _evidence_digest()
    code = mi.main(["--output-dir", str(EVIDENCE / "runs"), "--duration", "1s"])
    assert code == 2
    assert "docs/evidence" in capsys.readouterr().err
    assert _evidence_digest() == before
    assert not (EVIDENCE / "runs").exists()


# ---------------------------------------------------------------- run against an in-process app

def test_run_against_delayed_app_writes_result(server, tmp_path):
    before = _evidence_digest()
    code = mi.main([
        "--base-url", server, "--profile", "baseline", "--rate", str(RATE), "--duration", DURATION,
        "--output-dir", str(tmp_path), "--container", "no-such-container-t083",
    ])
    assert code == 0
    runs = [p for p in tmp_path.iterdir()]
    assert len(runs) == 1 and re.fullmatch(r"LOAD-[0-9]{8}-01", runs[0].name)
    assert (runs[0] / "result.md").is_file()
    result = json.loads((runs[0] / "result.json").read_text(encoding="utf-8"))

    client = result["client"]
    assert client["requests"] == len(result["requests"])
    assert client["error_rate"] == 0 and client["failed"] == 0
    assert abs(client["achieved_throughput_rps"] - RATE) <= 0.2 * RATE
    lat = client["latency_ms"]
    assert lat["p50"] >= DELAY_S * 1000
    assert lat["p50"] <= lat["p95"] <= lat["p99"] <= lat["max"]
    latencies = [r[1] for r in result["requests"]]
    assert lat["p99"] == pytest.approx(float(np.percentile(latencies, 99)))
    assert all(r[2] == 200 for r in result["requests"])

    env = result["environment"]
    for field in ("os", "cpu_count", "cpu_model", "ram_bytes", "docker_version", "container_limits",
                  "model_version", "git_sha", "start_utc", "end_utc"):
        assert field in env and env[field] not in (None, "", {}), field
    assert env["model_version"] == "test-0"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", env["start_utc"])
    assert env["start_utc"] <= env["end_utc"]

    assert result["objective_evaluation"]["result"] == "objective not met"  # 50 ms delay > 20 ms
    srv = result["server_side"]
    assert srv["available"] and srv["estimate"] is True
    hist = srv["histograms"]["chronosml_http_request_duration_seconds"]
    assert hist["available"] and hist["observations"] == client["requests"]
    assert hist["p50_ms_estimate"] >= 0.025 * 1000  # DELAY_S falls in the (0.025, 0.1] buckets

    md = (runs[0] / "result.md").read_text(encoding="utf-8")
    assert result["evidence_id"] in md and "ESTIMATES" in md and "objective not met" in md and "SYNTHETIC" in md
    assert _evidence_digest() == before


def test_saturated_target_does_not_block_the_generator(server):
    """Two connections and a 50 ms answer serve about 40 req/s: at 400 req/s the rest is reported as failed."""
    schedule = mi.build_schedule("baseline", 400.0, 2.0)
    payloads = mi.load_payloads(REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl")
    out = asyncio.run(mi.run_load(server, schedule, payloads, timeout=1.0, max_connections=2))
    statuses = [r[2] for r in out["records"]]
    assert len(statuses) == out["sent"] and out["sent"] > 700
    assert statuses.count(200) > 10
    assert {r[3] for r in out["records"] if r[2] == 0} == {"PoolTimeout"}
    assert out["elapsed_s"] < 6


def test_unreachable_target_is_reported_not_hidden(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    code = mi.main(["--base-url", "http://127.0.0.1:%d" % port, "--rate", "10", "--duration", "1s",
                    "--output-dir", str(tmp_path), "--container", "no-such-container-t083", "--timeout", "2"])
    assert code == 3
    result = json.loads(next(tmp_path.iterdir()).joinpath("result.json").read_text(encoding="utf-8"))
    assert result["client"]["error_rate"] == 1.0
    assert result["objective_evaluation"]["result"] == "objective not met"
    assert result["server_side"]["available"] is False


# ---------------------------------------------------------------- static rules

def test_script_has_no_hard_coded_results():
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"""["']?p(50|95|99)["']?\s*[:=]\s*[0-9]""", text), "hard-coded percentile"
    assert not re.search(r"\bp(50|95|99)\b[^\n]{0,12}[0-9]+(\.[0-9]+)?\s*ms", text), "hard-coded latency"
    assert not re.search(r"achieved_throughput_rps[\"']?\s*[:=]\s*[0-9]", text)
    # the only latency figure is the objective itself, and the script never names docs/evidence as an output
    assert re.findall(r"^OBJECTIVE_P99_MS = (\S+)", text, re.M) == ["20.0"]
    assert "write_text" in text and "EVIDENCE_DIR" in text
    assert "import httpx" in text and "import numpy" not in text


def test_evidence_templates_unchanged():
    templates = sorted(p.name for p in EVIDENCE.glob("*.md"))
    assert templates == ["README.md", "chaos-experiment-report.md", "load-test-report.md",
                         "scenario-1-poisoned-data.md", "scenario-2-drift-retraining.md",
                         "scenario-3-predictive-scaling.md"]
    for name in templates[1:]:
        text = (EVIDENCE / name).read_text(encoding="utf-8")
        assert "TODO(" in text and text.rstrip().endswith("NOT RUN"), name
        assert "PASS" not in text.split("## Verdict")[-1], name
    assert "TODO(measure)" in (EVIDENCE / "load-test-report.md").read_text(encoding="utf-8")


def test_runbook_documents_script_and_manual_copy():
    text = (REPO_ROOT / "docs" / "runbooks" / "load-tests.md").read_text(encoding="utf-8")
    for needle in ("application/perf/measure_inference.py", "reports/perf", "result.json", "by hand",
                   "TODO(measure)", "NOT RUN", "objective not met", "estimates"):
        assert needle in text, needle
    assert (REPO_ROOT / "application" / "perf" / "README.md").is_file()
