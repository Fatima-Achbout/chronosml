"""T-013: live end-to-end smoke test of the Compose MVP, built on the E1 stubs.

Path under test: producer stub -> Redpanda -> inference-api stub -> PostgreSQL (project.txt section 8,
Sprint 2 checkpoint; section 6 acceptance 'MVP processes simulated transactions end to end and keeps
predictions').

CAVEAT: this proves the PLATFORM WIRING (Compose, networking, health checks, topics, DLQ, persistence,
idempotent writes). It does NOT prove Engineer 2's model: the stubs score with a fixed logistic
function (model_version 'stub-0'), not XGBoost.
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

PROJECT = "chronosml-e2e"
COMPOSE = [
    "docker", "compose", "-p", PROJECT,
    "-f", "docker-compose.yml",
    "-f", "infrastructure/stubs/compose.stubs.yml",
    "-f", "tests/e2e/compose.e2e.yml",
    "--env-file", ".env.example",
]
UP_TIMEOUT = 900
DB_POLL_TIMEOUT = 180
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "events"
FEATURES_REF = re.compile(r"^kafka:transactions:[0-2]:[0-9]+$")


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


def _scenario():
    # (1) event reaches PostgreSQL
    _poll(lambda: int(_psql("select count(*) from decisions") or 0) >= 1, DB_POLL_TIMEOUT,
          "at least one row in decisions")

    # (2) latest row carries the stub model version, a valid decision and a Kafka reference
    row = _psql("select model_version, decision, features_ref from decisions order by created_at desc limit 1")
    model_version, decision, ref = row.split("|")
    assert model_version == "stub-0", row
    assert decision in ("fraud", "legit"), row
    assert FEATURES_REF.match(ref), row

    # (3) replaying the same events twice keeps exactly one row per transaction_id
    ids = [json.loads(line)["transaction_id"] for line in
           (FIXTURES / "sample.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(ids) == 3, ids
    for _ in range(2):
        _ok(["run", "--rm", "--no-deps", "-T", "producer", "--from-jsonl", "/fixtures/events/sample.jsonl"],
            timeout=180)
    in_list = ",".join("'%s'" % i for i in ids)
    _poll(lambda: int(_psql("select count(*) from decisions where transaction_id in (%s)" % in_list)) >= len(ids),
          DB_POLL_TIMEOUT, "replayed events in decisions")
    time.sleep(10)  # let the second replay be consumed; a duplicate would show up now
    per_id = _psql("select transaction_id, count(*) from decisions where transaction_id in (%s) "
                   "group by transaction_id order by transaction_id" % in_list).splitlines()
    assert len(per_id) == len(ids), per_id
    assert all(line.endswith("|1") for line in per_id), per_id

    # (4) an invalid event ends up in the DLQ with error and original_topic headers
    invalid = json.loads((FIXTURES / "invalid" / "missing_v3.json").read_text(encoding="utf-8"))
    invalid["transaction_id"] = str(uuid.uuid4())
    # rpk compresses with snappy by default; the stub consumer (kafka-python, no snappy library) only reads
    # uncompressed or gzip batches, like the producer stub, so publish uncompressed.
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
        # rpk pretty-prints one JSON object per record; -n 1 yields exactly one.
        return json.JSONDecoder().raw_decode(out)[0]

    record = _poll(dlq_record, 120, "a record in transactions.dlq", interval=1)
    header_keys = {h["key"] for h in record.get("headers") or []}
    assert {"error", "original_topic"} <= header_keys, record

    # (5) /ready from inside the inference-api container
    code = ("import json,urllib.request;r=urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=5);"
            "print(r.status);print(r.read().decode())")
    out = _ok(["exec", "-T", "inference-api", "python", "-c", code]).splitlines()
    assert out[0] == "200", out
    checks = json.loads(out[1])["checks"]
    assert checks and all(v == "ok" for v in checks.values()), checks

    # (6) every running service is healthy
    raw = _ok(["ps", "--format", "json"]).strip()
    entries = json.loads(raw) if raw.startswith("[") else [json.loads(l) for l in raw.splitlines() if l.strip()]
    names = {e["Service"] for e in entries}
    assert {"redpanda", "postgres", "minio", "victoriametrics", "producer", "inference-api"} <= names, names
    unhealthy = {e["Service"]: (e.get("State"), e.get("Health")) for e in entries if e.get("Health") != "healthy"}
    assert not unhealthy, unhealthy


def test_compose_mvp_end_to_end_with_stubs():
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
