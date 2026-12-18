"""T-057: inference API Docker image with the real XGBoost backend.

The image runs with a read-only root filesystem, tmpfs /tmp and unreachable PostgreSQL and
Redpanda. All data is SYNTHETIC. The memory figure is a sanity bound, not a performance claim.
"""
import contextlib
import json
import re
import shutil
import urllib.error
import urllib.request
import uuid

import pytest

from tests._lib import dockerfile_policy
from tests._lib.images import TEST_LABEL, build_image, free_port, wait_http
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

API = REPO_ROOT / "application" / "inference-api"
TRAINING = REPO_ROOT / "models" / "training"
FIXTURE_MODEL = REPO_ROOT / "tests" / "fixtures" / "model"
EVENTS = REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl"
MEMORY_LIMIT_MIB = 768  # CONTRACT section 8 limit for the inference API
MIB = {"B": 1 / 1048576, "KIB": 1 / 1024, "KB": 1 / 1024, "MIB": 1.0, "MB": 1.0, "GIB": 1024.0, "GB": 1024.0}

# Dev placeholders only. Nothing listens on these loopback ports inside the container.
ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:9",
    "TOPIC_TRANSACTIONS": "transactions.v1",
    "TOPIC_TRANSACTIONS_DLQ": "transactions.v1.dlq",
    "KAFKA_CONSUMER_GROUP": "inference-api",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "9",
    "POSTGRES_USER": "chronos",
    "POSTGRES_PASSWORD": "test-placeholder",
    "POSTGRES_DB": "chronosml",
    "MODEL_PATH": "/models/model.json",
}


# ---------------------------------------------------------------- helpers

def http(url, body=None, timeout=20):
    """Return (status, headers, parsed JSON or text) without raising on HTTP errors."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, headers, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        status, headers, raw = exc.code, exc.headers, exc.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, headers, json.loads(text)
    except ValueError:
        return status, headers, text


class Service:
    def __init__(self, name, port):
        self.name = name
        self.base = f"http://127.0.0.1:{port}"

    def logs(self):
        res = run(["docker", "logs", self.name], timeout=120)
        return (res.stdout or "") + (res.stderr or "")

    def exec(self, cmd):
        return run(["docker", "exec", self.name, *cmd], timeout=120)


@contextlib.contextmanager
def service(image, model_dir=None):
    """Start the image read-only with tmpfs /tmp; model_dir is mounted read-only at /models."""
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    port = free_port()
    cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--read-only",
           "--tmpfs", "/tmp", "-p", f"127.0.0.1:{port}:8000"]
    for key, value in ENV.items():
        cmd += ["-e", f"{key}={value}"]
    if model_dir is not None:
        cmd += ["-v", f"{model_dir.as_posix()}:/models:ro"]
    cmd.append(image)
    try:
        res = run(cmd, timeout=300)
        assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
        svc = Service(name, port)
        try:
            wait_http(svc.base + "/health", timeout=60)
        except BaseException:
            print(svc.logs()[-4000:])
            raise
        yield svc
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)


def request_body(event):
    return {"transaction_id": event["transaction_id"], "features": event["features"], "amount": event["amount"]}


def sample_events():
    events = [json.loads(line) for line in EVENTS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert events, "fixture events are empty"
    return events


def mib(text):
    match = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    assert match, f"cannot parse memory usage: {text!r}"
    return float(match.group(1)) * MIB[match.group(2).upper()]


# ---------------------------------------------------------------- host tests

def test_dockerfile_follows_the_policy():
    assert dockerfile_policy.check(API / "Dockerfile") == []
    text = (API / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm" in text and "EXPOSE 8000" in text
    assert text.count("ENTRYPOINT") == 1 and "--workers" not in text


def test_requirements_are_pinned_and_xgboost_matches_training():
    def pins(path):
        lines = [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        assert all("==" in line for line in lines), path
        return {re.split(r"[=\[]", line)[0].lower(): line.split("==")[1] for line in lines}

    api, training = pins(API / "requirements.txt"), pins(TRAINING / "requirements.txt")
    for name in ("fastapi", "uvicorn", "pydantic", "xgboost", "numpy", "psycopg", "kafka-python"):
        assert name in api, name
    assert api["xgboost"] == training["xgboost"]
    assert api["numpy"] == training["numpy"]


def test_dockerignore_excludes_secrets_and_vcs():
    lines = (API / ".dockerignore").read_text(encoding="utf-8").split()
    assert ".env" in lines and ".git" in lines


# ---------------------------------------------------------------- live tests

@pytest.fixture(scope="module")
def image():
    require_docker()
    return build_image(API, "inference-api")


@pytest.fixture(scope="module")
def trainer():
    require_docker()
    return build_image(REPO_ROOT / "models", "trainer", dockerfile=TRAINING / "Dockerfile")


@pytest.mark.live
def test_ready_scores_and_memory(image, trainer, tmp_path):
    events = sample_events()
    with service(image, FIXTURE_MODEL) as svc:
        assert http(svc.base + "/health")[0] == 200
        status, _, body = http(svc.base + "/ready")
        assert status == 503, body
        assert body["status"] == "not_ready"
        assert body["checks"] == {"model": "ok", "postgres": "fail", "redpanda": "fail"}

        meta = json.loads((FIXTURE_MODEL / "metadata.json").read_text(encoding="utf-8"))
        scores = []
        for event in events:
            status, headers, body = http(svc.base + "/predict", request_body(event))
            assert status == 200, body
            assert body["model_version"] == meta["version"]
            assert headers["X-Model-Version"] == meta["version"]
            assert body["transaction_id"] == event["transaction_id"]
            scores.append(body["fraud_score"])

        # the process runs as uid 10001 (PID 1 is the single uvicorn process)
        assert svc.exec(["id", "-u"]).stdout.strip() == "10001"
        assert re.search(r"Uid:\s+10001\s+10001", svc.exec(["cat", "/proc/1/status"]).stdout)

        # one memory sample after the requests
        res = run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", svc.name], timeout=120)
        assert res.returncode == 0, res.stderr
        used = mib(res.stdout.split("/")[0])
        print(f"docker stats --no-stream: memory {res.stdout.strip()} ({used:.1f} MiB, limit {MEMORY_LIMIT_MIB} MiB)")
        assert 0 < used < MEMORY_LIMIT_MIB

    # reference scores: the training image, same events
    work = tmp_path / "events"
    work.mkdir()
    names = []
    for i, event in enumerate(events):
        (work / f"e{i}.json").write_text(json.dumps(request_body(event)), encoding="utf-8")
        names.append(f"/work/e{i}.json")
    res = run(["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{work.as_posix()}:/work:ro",
               "-v", f"{FIXTURE_MODEL.as_posix()}:/model:ro", "--entrypoint", "python", trainer,
               "/app/evaluate.py", "predict", "--model", "/model", "--events", *names], timeout=300)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    reference = [p["fraud_score"] for p in json.loads(res.stdout)["predictions"]]
    assert len(reference) == len(scores)
    for got, want in zip(scores, reference):
        assert got == pytest.approx(want, abs=1e-6)


@pytest.mark.live
def test_tampered_model_is_refused(image, tmp_path):
    model = tmp_path / "model"
    shutil.copytree(FIXTURE_MODEL, model)
    target = model / "model.json"
    data = bytearray(target.read_bytes())
    data[len(data) // 2] ^= 0x01
    target.write_bytes(bytes(data))
    model.chmod(0o755)
    for path in model.iterdir():
        path.chmod(0o644)
    with service(image, model) as svc:
        assert http(svc.base + "/health")[0] == 200
        status, _, body = http(svc.base + "/ready")
        assert status == 503
        assert body["checks"]["model"] == "fail"
        status, _, body = http(svc.base + "/predict", request_body(sample_events()[0]))
        assert status == 503, body
        assert "not_ready" in json.dumps(body)


@pytest.mark.live
def test_missing_model_keeps_the_process_up(image, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    empty.chmod(0o755)
    with service(image, empty) as svc:
        assert http(svc.base + "/health")[0] == 200
        status, _, body = http(svc.base + "/ready")
        assert status == 503
        assert body["checks"]["model"] == "fail"
        assert http(svc.base + "/predict", request_body(sample_events()[0]))[0] == 503
        assert http(svc.base + "/health")[0] == 200
        assert svc.exec(["id", "-u"]).stdout.strip() == "10001"
