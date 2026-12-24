"""T-027: VictoriaMetrics scrape config for Compose (Prometheus format)."""
import json
import time
import urllib.parse
import urllib.request
import uuid

import pytest
import yaml

from tests._lib import compose, contract, tools
from tests._lib.paths import REPO_ROOT

SCRAPE_FILE = REPO_ROOT / "observability" / "victoriametrics" / "scrape-compose.yml"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
STUB_DIR = REPO_ROOT / "infrastructure" / "stubs" / "inference-api"
IMAGE = "chronosml/inference-api-stub:t027"
CUSTOM = {"producer", "inference-api", "forecaster"}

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


def _config():
    return yaml.safe_load(SCRAPE_FILE.read_text(encoding="utf-8"))


def _targets(cfg):
    for job in cfg["scrape_configs"]:
        for sc in job["static_configs"]:
            for target in sc["targets"]:
                yield job, sc, target


def test_vm_image_accepts_file_dry_run():
    tools.require_docker()
    res = tools.docker_run(
        "victoriametrics",
        ["-promscrape.config=/repo/observability/victoriametrics/scrape-compose.yml", "-dryRun"],
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_global_interval_is_15s():
    assert _config()["global"]["scrape_interval"] == "15s"
    for job in _config()["scrape_configs"]:
        assert "scrape_interval" not in job, job["job_name"]


def test_every_target_is_a_contract_service_and_port():
    services = contract.services()
    seen = 0
    for job, sc, target in _targets(_config()):
        host, port = target.rsplit(":", 1)
        assert host in services, target
        assert int(port) in services[host]["ports"], target
        seen += 1
    assert seen == len(_config()["scrape_configs"])


def test_custom_services_present_with_metrics_path():
    jobs = {j["job_name"]: j for j in _config()["scrape_configs"]}
    expected = {"producer": "producer:8001", "inference-api": "inference-api:8000",
                "forecaster": "forecaster:8002"}
    for name, target in expected.items():
        assert name in jobs
        assert jobs[name]["metrics_path"] == "/metrics"
        assert jobs[name]["static_configs"][0]["targets"] == [target]


def test_infrastructure_jobs():
    jobs = {j["job_name"]: j for j in _config()["scrape_configs"]}
    assert jobs["redpanda"]["metrics_path"] == "/public_metrics"
    assert jobs["redpanda"]["static_configs"][0]["targets"] == ["redpanda:9644"]
    assert jobs["minio"]["metrics_path"] == "/minio/v2/metrics/cluster"
    assert jobs["minio"]["static_configs"][0]["targets"] == ["minio:9000"]
    assert jobs["victoriametrics"]["static_configs"][0]["targets"] == ["victoriametrics:8428"]
    assert jobs["grafana"]["static_configs"][0]["targets"] == ["grafana:3000"]
    assert "postgres" not in jobs


def test_every_target_has_service_label():
    count = 0
    for job, sc, target in _targets(_config()):
        assert sc["labels"]["service"] == target.rsplit(":", 1)[0], target
        assert sc["labels"]["service"] in contract.services()
        count += 1
    assert count >= 7


def test_compose_wiring():
    tools.require_docker()
    model = compose.config([COMPOSE_FILE], ENV_EXAMPLE)
    vm = model["services"]["victoriametrics"]
    cmd = vm["command"]
    assert "-promscrape.config=/etc/victoriametrics/scrape-compose.yml" in cmd
    assert "-retentionPeriod=15d" in cmd
    assert "-search.latencyOffset=1s" in cmd  # fresh samples for the forecaster and KEDA
    assert "-storageDataPath=/victoria-metrics-data" in cmd
    mounts = {v["target"]: v for v in vm["volumes"]}
    assert mounts["/victoria-metrics-data"]["source"] == "vm-data"
    cfg = mounts["/etc/victoriametrics/scrape-compose.yml"]
    assert cfg["read_only"] is True
    assert str(cfg["source"]).replace("\\", "/").endswith("observability/victoriametrics/scrape-compose.yml")
    assert model["services"]["minio"]["environment"]["MINIO_PROMETHEUS_AUTH_TYPE"] == "public"


# ------------------------------------------------------------------- live
def _vm_query(base, query):
    url = base + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode())["data"]["result"]


@pytest.mark.live
def test_live_vm_scrapes_inference_api_stub(tmp_path):
    tools.require_docker()
    cfg = _config()
    cfg["scrape_configs"] = [j for j in cfg["scrape_configs"] if j["job_name"] == "inference-api"]
    assert len(cfg["scrape_configs"]) == 1
    conf_dir = tmp_path / "conf"
    conf_dir.mkdir()
    (conf_dir / "scrape.yml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

    suffix = uuid.uuid4().hex[:8]
    network = "t027-net-" + suffix
    api_name = "t027-api-" + suffix
    vm_name = "t027-vm-" + suffix
    try:
        res = tools.run(["docker", "build", "-t", IMAGE, str(STUB_DIR)], timeout=900)
        assert res.returncode == 0, res.stdout + res.stderr
        res = tools.run(["docker", "network", "create", network])
        assert res.returncode == 0, res.stderr

        args = ["docker", "run", "-d", "--name", api_name, "--network", network,
                "--network-alias", "inference-api", "--read-only", "--tmpfs", "/tmp"]
        for k, v in STUB_ENV.items():
            args += ["-e", f"{k}={v}"]
        res = tools.run(args + [IMAGE])
        assert res.returncode == 0, res.stdout + res.stderr

        res = tools.run([
            "docker", "run", "-d", "--name", vm_name, "--network", network,
            "-p", "127.0.0.1::8428",
            "-v", f"{conf_dir.as_posix()}:/etc/vm:ro",
            tools.PINNED_IMAGES["victoriametrics"],
            "-promscrape.config=/etc/vm/scrape.yml", "-retentionPeriod=15d",
            "-storageDataPath=/tmp/vm-data", "-httpListenAddr=:8428",
        ])
        assert res.returncode == 0, res.stdout + res.stderr
        port_out = tools.run(["docker", "port", vm_name, "8428/tcp"]).stdout.strip().splitlines()
        assert port_out, "no published port"
        base = "http://127.0.0.1:%d" % int(port_out[0].rsplit(":", 1)[1])

        deadline = time.time() + 90
        up = info = []
        while time.time() < deadline:
            try:
                up = _vm_query(base, 'up{job="inference-api"}')
                info = _vm_query(base, "chronosml_model_info")
                if up and up[0]["value"][1] == "1" and info:
                    break
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(3)
        logs = tools.run(["docker", "logs", vm_name]).stderr[-2000:]
        assert up and up[0]["value"][1] == "1", "up{job=inference-api} not 1: %r\n%s" % (up, logs)
        assert up[0]["metric"].get("service") == "inference-api"
        assert info, "chronosml_model_info not scraped"
    finally:
        tools.run(["docker", "rm", "-f", vm_name, api_name], timeout=120)
        tools.run(["docker", "network", "rm", network], timeout=60)
        tools.run(["docker", "rmi", "-f", IMAGE], timeout=120)
