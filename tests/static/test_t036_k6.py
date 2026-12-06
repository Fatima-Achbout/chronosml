"""T-036: k6 baseline and spike load tests against /predict (ADR-0005)."""
import json
import re
import time
import uuid

import pytest
import yaml

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

K6_DIR = REPO_ROOT / "tests" / "load" / "k6"
STUB_DIR = REPO_ROOT / "infrastructure" / "stubs" / "inference-api"
IMAGE = "chronosml/inference-api-stub:t036"
STUB_ENV = {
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


def _inspect(script):
    tools.require_docker()
    res = tools.docker_run("k6", ["inspect", f"/repo/tests/load/k6/{script}"], timeout=300)
    assert res.returncode == 0, res.stdout + res.stderr
    start = res.stdout.index("{")
    return json.loads(res.stdout[start:])


@pytest.fixture(scope="module")
def baseline_opts():
    return _inspect("baseline.js")


@pytest.fixture(scope="module")
def spike_opts():
    return _inspect("spike.js")


def _threshold_exprs(opts, metric):
    out = []
    for t in opts["thresholds"][metric]:
        out.append(t if isinstance(t, str) else t["threshold"])
    return out


def _assert_thresholds(opts):
    assert _threshold_exprs(opts, "http_req_failed") == ["rate<0.01"]
    assert _threshold_exprs(opts, "http_req_duration") == ["p(99)<20"]
    for metric in ("http_req_failed", "http_req_duration"):
        for t in opts["thresholds"][metric]:
            # k6 inspect prints a bare string when abortOnFail is false
            assert isinstance(t, str) or t.get("abortOnFail") is not True
    assert "abortOnFail: false" in (K6_DIR / "lib.js").read_text(encoding="utf-8")


def test_pinned_k6_image():
    assert tools.PINNED_IMAGES["k6"].startswith("grafana/k6:")
    assert not tools.PINNED_IMAGES["k6"].endswith(":latest")


def test_baseline_inspect(baseline_opts):
    sc = baseline_opts["scenarios"]
    assert list(sc) == ["baseline"]
    assert sc["baseline"]["executor"] == "constant-arrival-rate"
    assert sc["baseline"]["rate"] == 50
    assert sc["baseline"]["duration"] in ("5m", "5m0s")
    assert sc["baseline"]["preAllocatedVUs"] > 0 and sc["baseline"]["maxVUs"] >= sc["baseline"]["preAllocatedVUs"]
    _assert_thresholds(baseline_opts)
    assert "test_id" in baseline_opts["tags"]


def test_spike_inspect(spike_opts):
    sc = spike_opts["scenarios"]
    assert list(sc) == ["spike"]
    spike = sc["spike"]
    assert spike["executor"] == "ramping-arrival-rate"
    base = spike["startRate"]
    assert base == 50
    stages = spike["stages"]
    assert [s["target"] for s in stages] == [base, 10 * base, 10 * base, base]
    assert max(s["target"] for s in stages) == 10 * base
    assert [s["duration"] for s in stages] in (
        ["2m", "30s", "3m", "1m"],
        ["2m0s", "30s", "3m0s", "1m0s"],
    )
    _assert_thresholds(spike_opts)
    assert "test_id" in spike_opts["tags"]


def test_scripts_text_rules():
    lib = (K6_DIR / "lib.js").read_text(encoding="utf-8")
    assert "open('../../fixtures/api/predict_request.json')" in lib
    assert "X-Model-Version" in lib and "fraud_score" in lib and "model_version" in lib
    assert "http://inference-api:8000" in lib and "K6_SUMMARY_PATH" in lib and "TEST_ID" in lib
    for name in ("baseline.js", "spike.js", "lib.js"):
        text = (K6_DIR / name).read_text(encoding="utf-8")
        assert "https://" not in text and "http://jslib" not in text
    for name in ("baseline.js", "spike.js"):
        text = (K6_DIR / name).read_text(encoding="utf-8")
        assert "experimental objective" in text and "handleSummary" in text


def test_docs_exist_and_cover_required_topics():
    for rel in ("tests/load/README.md", "docs/runbooks/load-tests.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for word in ("PRODUCER_RATE_EPS", "port-forward", "load-test-report.md", "BASE_RPS", "K6_SUMMARY_PATH"):
            assert word in text, (rel, word)
        assert re.search(r"must not be (fabricated|invented)|never fabricat", text, re.I), rel


def test_docs_use_real_compose_network_name():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    net = compose["networks"]["chronosml"]["name"]
    assert net
    runbook = (REPO_ROOT / "docs" / "runbooks" / "load-tests.md").read_text(encoding="utf-8")
    found = []
    for rel in ("docs/runbooks/load-tests.md", "tests/load/README.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "chronosml_chronosml" not in text, rel
        found += [(rel, n) for n in re.findall(r"--network[ =]+(\S+)", text)]
    compose_cmds = [n for rel, n in found if rel.endswith("load-tests.md") and n != "host"]
    assert compose_cmds, "runbook must show a Compose --network command"
    for rel, n in found:
        assert n in (net, "host"), (rel, n, net)
    assert "--network " + net in runbook


@pytest.fixture(scope="module")
def stub_net():
    tools.require_docker()
    suffix = uuid.uuid4().hex[:8]
    net, name = f"t036-net-{suffix}", f"t036-api-{suffix}"
    try:
        res = tools.run(["docker", "build", "-t", IMAGE, str(STUB_DIR)], timeout=900)
        assert res.returncode == 0, res.stdout + res.stderr
        res = tools.run(["docker", "network", "create", net])
        assert res.returncode == 0, res.stdout + res.stderr
        cmd = ["docker", "run", "-d", "--name", name, "--network", net, "--read-only", "--tmpfs", "/tmp"]
        for k, v in STUB_ENV.items():
            cmd += ["-e", f"{k}={v}"]
        res = tools.run(cmd + [IMAGE])
        assert res.returncode == 0, res.stdout + res.stderr
        probe = "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2)"
        deadline = time.time() + 60
        while time.time() < deadline:
            if tools.run(["docker", "exec", name, "python", "-c", probe]).returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.fail("stub did not become healthy:\n" + tools.run(["docker", "logs", name]).stdout)
        yield net, name
    finally:
        tools.run(["docker", "rm", "-f", name], timeout=120)
        tools.run(["docker", "network", "rm", net], timeout=120)
        tools.run(["docker", "rmi", "-f", IMAGE], timeout=120)


@pytest.mark.live
def test_live_smoke_baseline(stub_net, tmp_path):
    """Smoke run of baseline.js against the inference-api STUB.

    Verifies that the script works end to end (requests sent, every check passes,
    summary JSON written). The latency of this run is NOT evidence: it uses the stub,
    a few seconds, a relaxed p99 threshold and a shared development machine.
    """
    net, name = stub_net
    tmp_path.chmod(0o777)
    res = tools.docker_run(
        "k6",
        [
            "run",
            "-e", "BASE_RPS=5",
            "-e", "DURATION=5s",
            "-e", f"TARGET_URL=http://{name}:8000",
            "-e", "TEST_ID=LOAD-SMOKE-T036",
            "-e", "LATENCY_P99_MS=1000",
            "-e", "K6_SUMMARY_PATH=/out/summary.json",
            "/repo/tests/load/k6/baseline.js",
        ],
        mounts=[(REPO_ROOT, "/repo", "ro"), (tmp_path, "/out", "rw")],
        network=net,
        timeout=300,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["metrics"]["http_reqs"]["values"]["count"] > 0
    assert summary["metrics"]["checks"]["values"]["rate"] == 1
    assert "p50=" in res.stdout and "p95=" in res.stdout and "p99=" in res.stdout
