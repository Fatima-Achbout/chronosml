"""T-010: inference-api STUB (infrastructure/stubs/inference-api) honours CONTRACT sections 2, 3, 4, 5, 6, 8."""
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest

from tests._lib import contract, tools
from tests._lib.event_schema import validate_error, validate_predict_response, validate_ready_503
from tests._lib.paths import REPO_ROOT

STUB_DIR = REPO_ROOT / "infrastructure" / "stubs" / "inference-api"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
IMAGE = "chronosml/inference-api-stub:test"

sys.path.insert(0, str(STUB_DIR))
import inference_core as core  # noqa: E402

ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:9",
    "TOPIC_TRANSACTIONS": "transactions",
    "TOPIC_TRANSACTIONS_DLQ": "transactions.dlq",
    "KAFKA_CONSUMER_GROUP": "inference-api",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "9",
    "POSTGRES_USER": "chronos",
    "POSTGRES_PASSWORD": "change-me-dev-only",
    "POSTGRES_DB": "chronosml",
}


# CONTRACT section 4, "Exposed by" column: these are not exposed by inference-api.
NOT_INFERENCE_API = (
    "chronosml_events_published_total",
    "chronosml_forecast_requests_per_second",
    "chronosml_forecast_timestamp_seconds",
)


def _inference_metrics():
    return {n: s for n, s in contract.metrics().items() if n not in NOT_INFERENCE_API}


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_stub_files_are_labelled_and_present():
    for name in ("inference_core.py", "app.py", "Dockerfile"):
        first = (STUB_DIR / name).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)"), name
    assert (STUB_DIR / ".dockerignore").is_file()
    readme = (REPO_ROOT / "infrastructure" / "stubs" / "README.md").read_text(encoding="utf-8")
    assert "inference-api" in readme and "XGBoost" in readme


def test_requirements_are_pinned_and_include_clients():
    lines = [l.strip() for l in (STUB_DIR / "requirements.txt").read_text().splitlines() if l.strip()]
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][A-Za-z0-9.\-]*", line), line
    names = {l.split("==")[0].lower() for l in lines}
    assert "kafka-python" in names and any(n.startswith("psycopg") for n in names)


def test_dockerfile_rules():
    text = (STUB_DIR / "Dockerfile").read_text()
    base = [l for l in text.splitlines() if l.startswith("FROM ")]
    assert base and ":latest" not in base[0] and ":" in base[0]
    assert "USER 10001" in text and "EXPOSE 8000" in text


@pytest.mark.parametrize("path", sorted((FIXTURES / "events" / "valid").glob("*.json")), ids=lambda p: p.name)
def test_valid_fixture_events_pass_and_score(path):
    event = _load(path)
    assert core.validate_event(event) == []
    kind, params = core.process_event(json.dumps(event).encode(), "transactions", 2, 18453, 0.5)
    assert kind == "ok"
    assert params[0] == event["transaction_id"] and params[1] == event["event_id"]
    assert params[2] == "kafka:transactions:2:18453"
    assert 0 <= params[3] <= 1 and params[4] in ("fraud", "legit")
    assert params[5] == "stub-0" and params[6] == event["label"] and params[7] == event["event_timestamp"]


@pytest.mark.parametrize(
    "name,expected", sorted(_load(FIXTURES / "events" / "invalid" / "expected.json").items())
)
def test_invalid_fixture_events_are_rejected(name, expected):
    event = _load(FIXTURES / "events" / "invalid" / name)
    errors = core.validate_event(event)
    assert any(expected in e for e in errors), errors
    kind, text = core.process_event(json.dumps(event).encode(), "transactions", 0, 0, 0.5)
    assert kind == "invalid" and text


def test_malformed_event_bytes_are_invalid():
    assert core.process_event(b"{not json", "transactions", 0, 0, 0.5)[0] == "invalid"
    assert core.process_event(b"\xff\xfe", "transactions", 0, 0, 0.5)[0] == "invalid"
    assert core.process_event(b"[1]", "transactions", 0, 0, 0.5)[0] == "invalid"


def test_score_is_deterministic_and_bounded():
    req = _load(FIXTURES / "api" / "predict_request.json")
    a = core.score_transaction(req["features"], req["amount"])
    assert a == core.score_transaction(req["features"], req["amount"])
    assert 0 <= a <= 1
    huge = dict(req["features"], V14=-1e9)
    assert core.score_transaction(huge, 1e9) == 1.0


def test_model_identity():
    assert core.MODEL_NAME == "chronosml-fraud" and core.MODEL_VERSION == "stub-0"
    import hashlib

    expected = hashlib.sha256(json.dumps(core.COEFFICIENTS, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert core.MODEL_SHA256 == expected and len(expected) == 64


def test_decision_threshold_boundary():
    assert core.decide(0.5, 0.5) == "fraud"
    assert core.decide(0.4999, 0.5) == "legit"
    assert core.decide(0.5001, 0.5) == "fraud"
    assert core.decide(0.0, 0.0) == "fraud"


def test_predict_response_valid_and_threshold_applied():
    raw = (FIXTURES / "api" / "predict_request.json").read_bytes()
    status, body, decision = core.predict(raw, 0.5, "abcd1234")
    assert status == 200 and validate_predict_response(body) == []
    assert body["decision"] == decision and body["threshold"] == 0.5 and body["model_version"] == "stub-0"
    status, body, _ = core.predict(raw, 0.0, "abcd1234")
    assert body["decision"] == "fraud"
    status, body, _ = core.predict(raw, 1.0, "abcd1234")
    assert body["decision"] == ("fraud" if body["fraud_score"] >= 1.0 else "legit")


def test_error_body_shapes():
    req = _load(FIXTURES / "api" / "predict_request.json")
    del req["features"]["V3"]
    status, body, _ = core.predict(json.dumps(req).encode(), 0.5, "rid12345")
    assert status == 422 and validate_error(body, 422) == []
    assert "features.V3 is missing" in body["error"]["message"] and body["error"]["request_id"] == "rid12345"
    status, body, _ = core.predict(b"{oops", 0.5, "rid12345")
    assert status == 400 and validate_error(body, 400) == []
    status, body, _ = core.predict(b"[]", 0.5, "rid12345")
    assert status == 422 and validate_error(body, 422) == []
    status, body, _ = core.predict(b"{}", 0.5, "rid12345", model_loaded=False)
    assert status == 503 and validate_error(body, 503) == []
    assert validate_error(core.error_body("internal_error", "boom", "r1"), 500) == []


def test_ready_body_shapes():
    ok = {"model": "ok", "postgres": "ok", "redpanda": "ok"}
    status, body = core.ready_body(ok)
    assert status == 200 and body == _load(FIXTURES / "api" / "ready_200.json") | {"model_version": "stub-0"}
    status, body = core.ready_body(dict(ok, postgres="fail"))
    assert status == 503 and validate_ready_503(body) == [] and "model_version" not in body


def _sample_metrics():
    m = core.Metrics("transactions", "inference-api")
    m.observe_http("POST", "/predict", 200, 0.004)
    m.observe_http("GET", "/nope", 404, 0.0001)
    m.inc_error("validation")
    m.inc_consumed()
    m.set_lag(7)
    m.observe_inference(0.002, "fraud")
    m.observe_db_write(0.03)
    return m.render()


def test_metrics_contain_every_inference_api_metric_with_type():
    text = _sample_metrics()
    expected = _inference_metrics()
    assert len(expected) == 9
    for name, spec in expected.items():
        assert "# TYPE %s %s" % (name, spec["type"]) in text, name
    for name in NOT_INFERENCE_API:
        assert name not in text


def test_metrics_labels_and_values():
    text = _sample_metrics()
    assert 'chronosml_model_info{model_name="chronosml-fraud",model_version="stub-0",model_sha256="%s"} 1' % core.MODEL_SHA256 in text
    assert 'chronosml_consumer_lag{topic="transactions",group="inference-api"} 7' in text
    assert 'chronosml_errors_total{service="inference-api",type="validation"} 1' in text
    for etype in ("model", "db", "kafka", "internal"):
        assert 'chronosml_errors_total{service="inference-api",type="%s"} 0' % etype in text
    assert 'chronosml_events_consumed_total{topic="transactions"} 1' in text
    assert 'chronosml_predictions_total{decision="fraud",model_version="stub-0"} 1' in text
    assert 'chronosml_http_requests_total{method="POST",path="/predict",status="200"} 1' in text
    assert 'path="other",status="404"' in text
    assert "chronosml_db_write_duration_seconds_count 1" in text
    assert text.endswith("\n")


@pytest.mark.parametrize(
    "metric,label", [
        ("chronosml_http_request_duration_seconds", 'method="POST",path="/predict",'),
        ("chronosml_inference_duration_seconds", 'model_version="stub-0",'),
        ("chronosml_db_write_duration_seconds", ""),
    ],
)
def test_histogram_buckets_exact(metric, label):
    text = _sample_metrics()
    les = re.findall(r'^%s_bucket\{%sle="([^"]+)"\}' % (metric, re.escape(label)), text, re.M)
    assert les[-1] == "+Inf"
    assert [float(x) for x in les[:-1]] == contract.latency_buckets()
    assert len(les) == len(contract.latency_buckets()) + 1


def test_histogram_counts_are_cumulative():
    text = _sample_metrics()
    assert 'chronosml_inference_duration_seconds_bucket{model_version="stub-0",le="0.001"} 0' in text
    assert 'chronosml_inference_duration_seconds_bucket{model_version="stub-0",le="0.0025"} 1' in text
    assert 'chronosml_inference_duration_seconds_bucket{model_version="stub-0",le="+Inf"} 1' in text


def test_sql_is_idempotent_insert():
    assert "ON CONFLICT (transaction_id) DO NOTHING" in core.INSERT_SQL
    for col in ("transaction_id", "event_id", "features_ref", "fraud_score", "decision", "model_version", "label", "event_timestamp"):
        assert col in core.INSERT_SQL
    assert core.INSERT_SQL.count("%s") == 8


@pytest.mark.parametrize("name", sorted(core.REQUIRED_ENV))
def test_missing_env_var_is_named(name):
    env = {k: v for k, v in ENV.items() if k != name}
    with pytest.raises(core.ConfigError) as exc:
        core.load_env(env)
    assert name in str(exc.value)


def test_env_defaults_and_validation():
    assert core.load_env(ENV)["threshold"] == 0.5
    assert core.load_env(dict(ENV, FRAUD_THRESHOLD="0.8"))["threshold"] == 0.8
    for bad in ("abc", "1.5", "-0.1"):
        with pytest.raises(core.ConfigError, match="FRAUD_THRESHOLD"):
            core.load_env(dict(ENV, FRAUD_THRESHOLD=bad))
    with pytest.raises(core.ConfigError, match="POSTGRES_PORT"):
        core.load_env(dict(ENV, POSTGRES_PORT="x"))


# ------------------------------------------------------------------- live
@pytest.fixture(scope="module")
def image():
    tools.require_docker()
    res = tools.run(["docker", "build", "-t", IMAGE, str(STUB_DIR)], timeout=900)
    try:
        assert res.returncode == 0, res.stdout + res.stderr
        yield IMAGE
    finally:
        tools.run(["docker", "rmi", "-f", IMAGE], timeout=120)


@pytest.fixture(scope="module")
def running(image):
    name = "t010-inference-" + uuid.uuid4().hex[:8]
    args = ["docker", "run", "-d", "--name", name, "--read-only", "--tmpfs", "/tmp", "-p", "127.0.0.1::8000"]
    for k, v in ENV.items():
        args += ["-e", f"{k}={v}"]
    try:
        res = tools.run(args + [image])
        assert res.returncode == 0, res.stdout + res.stderr
        port_out = tools.run(["docker", "port", name, "8000/tcp"]).stdout.strip().splitlines()
        assert port_out, "no published port"
        port = int(port_out[0].rsplit(":", 1)[1])
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(base + "/health", timeout=3):
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(0.5)
        else:
            pytest.fail("container did not become healthy:\n" + tools.run(["docker", "logs", name]).stdout)
        yield name, base
    finally:
        tools.run(["docker", "rm", "-f", name], timeout=120)


def _http(method, url, data=None):
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers, resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read().decode()


@pytest.mark.live
def test_live_uid_is_10001(running):
    name, _ = running
    res = tools.run(["docker", "exec", name, "python", "-c", "import os;print(os.getuid())"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "10001"


@pytest.mark.live
def test_live_health_and_ready(running):
    _, base = running
    status, headers, body = _http("GET", base + "/health")
    assert status == 200 and json.loads(body) == {"status": "ok"}
    assert headers["X-Model-Version"] == "stub-0"
    status, headers, body = _http("GET", base + "/ready")
    data = json.loads(body)
    assert status == 503 and validate_ready_503(data) == []
    assert data["checks"]["postgres"] == "fail" and data["checks"]["model"] == "ok"
    assert headers["X-Model-Version"] == "stub-0"


@pytest.mark.live
def test_live_predict_ok(running):
    _, base = running
    raw = (FIXTURES / "api" / "predict_request.json").read_bytes()
    status, headers, body = _http("POST", base + "/predict", raw)
    assert status == 200, body
    assert validate_predict_response(json.loads(body)) == []
    assert headers["X-Model-Version"] == "stub-0"


@pytest.mark.live
def test_live_predict_missing_feature_is_422(running):
    _, base = running
    req = _load(FIXTURES / "api" / "predict_request.json")
    del req["features"]["V3"]
    status, headers, body = _http("POST", base + "/predict", json.dumps(req).encode())
    assert status == 422 and validate_error(json.loads(body), 422) == []
    assert headers["X-Model-Version"] == "stub-0"


@pytest.mark.live
def test_live_predict_invalid_json_is_400(running):
    _, base = running
    status, headers, body = _http("POST", base + "/predict", b"{not json")
    assert status == 400 and validate_error(json.loads(body), 400) == []
    assert headers["X-Model-Version"] == "stub-0"


@pytest.mark.live
def test_live_metrics_endpoint(running):
    _, base = running
    status, headers, body = _http("GET", base + "/metrics")
    assert status == 200 and headers["X-Model-Version"] == "stub-0"
    assert "chronosml_model_info{" in body and "chronosml_consumer_lag{" in body
    assert 'chronosml_http_requests_total{method="POST",path="/predict",status="422"}' in body or "chronosml_http_requests_total" in body
    for name, spec in _inference_metrics().items():
        assert "# TYPE %s %s" % (name, spec["type"]) in body, name
