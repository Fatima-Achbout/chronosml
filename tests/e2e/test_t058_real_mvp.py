"""T-058: live end-to-end test of the Compose MVP with the REAL producer and inference API.

Path under test: real producer -> Redpanda -> real inference API (fixture model) -> PostgreSQL
(project.txt section 8 Sprint 2 checkpoint, section 14 Sprint 2 done criteria).

Data is SYNTHETIC (tests/fixtures). The fixture model is a tiny model trained on synthetic data: this
test proves the wiring and the decision rule, not fraud-detection quality. The forecaster is the real
one (T-082); only its liveness and metric names are checked here.
"""
import json
import re
import subprocess
import time
import uuid

import pytest

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

pytestmark = pytest.mark.live

PROJECT = "chronosml-t058"
COMPOSE = [
    "docker", "compose", "-p", PROJECT,
    "-f", "docker-compose.yml",
    "-f", "tests/e2e/compose.e2e.yml",
    "-f", "tests/e2e/compose.real.yml",
    "--env-file", ".env.example",
]
UP_TIMEOUT = 1200
DB_POLL_TIMEOUT = 180
FIXTURES = REPO_ROOT / "tests" / "fixtures"
EVENTS = FIXTURES / "events"
THRESHOLD = 0.5
FEATURES_REF = re.compile(r"^kafka:transactions:[0-2]:[0-9]+$")
INFERENCE_METRICS = (
    "chronosml_http_requests_total", "chronosml_http_request_duration_seconds", "chronosml_errors_total",
    "chronosml_events_consumed_total", "chronosml_consumer_lag", "chronosml_inference_duration_seconds",
    "chronosml_predictions_total", "chronosml_model_info", "chronosml_db_write_duration_seconds",
)
PRODUCER_METRICS = ("chronosml_events_published_total", "chronosml_errors_total")


def _compose(args, timeout=120, input=None):
    return subprocess.run(
        COMPOSE + list(args), cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, input=input,
    )


def _ok(args, timeout=120, input=None):
    res = _compose(args, timeout, input)
    assert res.returncode == 0, "%s failed (exit %d):\n%s\n%s" % (
        " ".join(args), res.returncode, res.stdout[-3000:], res.stderr[-3000:])
    return res.stdout


def _psql(sql):
    return _ok(["exec", "-T", "postgres", "psql", "-U", "chronos", "-d", "chronosml", "-tAc", sql]).strip()


def _http_get(service, port, path):
    """GET http://127.0.0.1:<port><path> from inside the service container; returns (status, body)."""
    code = ("import urllib.request;r=urllib.request.urlopen('http://127.0.0.1:%d%s',timeout=5);"
            "print(r.status);print(r.read().decode())" % (port, path))
    out = _ok(["exec", "-T", service, "python", "-c", code])
    status, _, body = out.partition("\n")
    return int(status), body


def _poll(fn, timeout, what, interval=3):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
            if last:
                return last
        except (AssertionError, subprocess.TimeoutExpired) as exc:
            last = exc
        time.sleep(interval)
    raise AssertionError("timed out after %d s waiting for %s (last: %r)" % (timeout, what, last))


def _validation_errors():
    _, body = _http_get("inference-api", 8000, "/metrics")
    m = re.search(r'^chronosml_errors_total\{[^}]*type="validation"[^}]*\}\s+([0-9.]+)', body, re.M)
    assert m, "chronosml_errors_total{type=\"validation\"} not exposed"
    return float(m.group(1))


def _per_id_rows(in_list):
    return _psql("select transaction_id, count(*) from decisions where transaction_id in (%s) "
                 "group by transaction_id order by transaction_id" % in_list).splitlines()


def _scenario():
    expected_version = json.loads((FIXTURES / "model" / "metadata.json").read_text(encoding="utf-8"))["version"]

    # (1) /ready returns 200 with the fixture model version
    status, body = _poll(lambda: _http_get("inference-api", 8000, "/ready"), 120, "/ready 200", interval=2)
    ready = json.loads(body)
    assert status == 200, (status, body)
    assert ready["model_version"] == expected_version, ready
    assert ready["checks"] and all(v == "ok" for v in ready["checks"].values()), ready

    # (2) publish the sample events with the real producer
    ids = [json.loads(line)["transaction_id"] for line in
           (EVENTS / "sample.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(ids) == 3 and len(set(ids)) == 3, ids
    in_list = ",".join("'%s'" % i for i in ids)

    def publish():
        _ok(["run", "--rm", "--no-deps", "-T", "producer", "--from-jsonl", "/fixtures/events/sample.jsonl"],
            timeout=180)

    publish()

    # (3) exactly one decision row per valid transaction, with a consistent decision
    _poll(lambda: len(_per_id_rows(in_list)) == len(ids), DB_POLL_TIMEOUT, "one decisions row per sample event")
    rows = _psql("select transaction_id, model_version, features_ref, fraud_score, decision from decisions "
                 "where transaction_id in (%s) order by transaction_id" % in_list).splitlines()
    assert len(rows) == len(ids), rows
    for row in rows:
        tid, version, ref, score, decision = row.split("|")
        assert tid in ids, row
        assert version == expected_version, row
        assert FEATURES_REF.match(ref), row
        assert decision == ("fraud" if float(score) >= THRESHOLD else "legit"), row

    # (4) an invalid event ends up in the DLQ with error and original_topic headers
    errors_before = _validation_errors()
    invalid = json.loads((EVENTS / "invalid" / "missing_v3.json").read_text(encoding="utf-8"))
    invalid["transaction_id"] = str(uuid.uuid4())
    # Publish uncompressed: it is the most portable choice for any Kafka client library.
    _ok(["exec", "-T", "redpanda", "rpk", "topic", "produce", "transactions", "-z", "none",
         "-X", "brokers=redpanda:9092"],
        input=json.dumps(invalid, separators=(",", ":")) + "\n")

    def dlq_record():
        res = _compose(["exec", "-T", "redpanda", "timeout", "20", "rpk", "topic", "consume",
                        "transactions.dlq", "-n", "1", "--format", "json", "-X", "brokers=redpanda:9092"],
                       timeout=60)
        out = res.stdout.strip()
        if not out:
            raise AssertionError("rpk consume exit %d, no output: %s" % (res.returncode, res.stderr[-500:]))
        return json.JSONDecoder().raw_decode(out)[0]

    record = _poll(dlq_record, 120, "a record in transactions.dlq", interval=1)
    header_keys = {h["key"] for h in record.get("headers") or []}
    assert {"error", "original_topic"} <= header_keys, record
    _poll(lambda: _validation_errors() > errors_before, 60, "chronosml_errors_total{type=validation} to increase")

    # (5) republishing the same events keeps one row each
    publish()
    publish()
    time.sleep(10)  # let the replays be consumed; a duplicate would show up now
    per_id = _per_id_rows(in_list)
    assert len(per_id) == len(ids), per_id
    assert all(line.endswith("|1") for line in per_id), per_id

    # (6) /metrics of both services expose the CONTRACT section 4 names
    _, producer_text = _http_get("producer", 8001, "/metrics")
    for name in PRODUCER_METRICS:
        assert re.search(r"^# TYPE %s " % name, producer_text, re.M), "producer lacks %s" % name
    _, inference_text = _http_get("inference-api", 8000, "/metrics")
    for name in INFERENCE_METRICS:
        assert re.search(r"^# TYPE %s " % name, inference_text, re.M), "inference-api lacks %s" % name
    assert re.search(r'^chronosml_model_info\{[^}]*model_version="%s"' % re.escape(expected_version),
                     inference_text, re.M), "chronosml_model_info lacks the fixture model_version"

    # (7) the real forecaster is alive and exposes its error counter (it needs no model or database)
    status, _ = _http_get("forecaster", 8002, "/health")
    assert status == 200
    _, forecaster_text = _http_get("forecaster", 8002, "/metrics")
    assert re.search(r'^chronosml_errors_total\{service="forecaster"[^}]*\}\s', forecaster_text, re.M), \
        "forecaster lacks chronosml_errors_total{service=\"forecaster\"}"


def test_compose_mvp_end_to_end_with_real_services():
    tools.require_docker()
    try:
        try:
            _ok(["up", "-d", "--build", "--wait"], timeout=UP_TIMEOUT)
            _scenario()
        except (AssertionError, subprocess.TimeoutExpired) as exc:
            logs = ""
            try:
                logs = _compose(["logs", "--tail", "200"], timeout=120).stdout
            except Exception as log_exc:  # noqa: BLE001
                logs = "could not collect logs: %r" % (log_exc,)
            pytest.fail("%s\n--- docker compose logs --tail 200 ---\n%s" % (exc, logs))
    finally:
        _compose(["down", "-v", "--remove-orphans"], timeout=300)
