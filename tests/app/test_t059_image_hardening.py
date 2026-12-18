"""T-059: runtime hardening of the producer and inference-api images (CONTRACT section 8).

Each image runs with --read-only, tmpfs /tmp, --cap-drop ALL and no-new-privileges, with
unreachable Kafka and PostgreSQL. All data is SYNTHETIC. The image size is information only.
"""
import json
import re
import time
import uuid

import pytest
import yaml

from tests._lib.images import TEST_LABEL, build_image
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN", "KEY")
LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")
LOG_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} (CRITICAL|ERROR|WARNING|INFO|DEBUG) \S+ \S.*$")
SAMPLE_CSV = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"
FIXTURE_MODEL = REPO_ROOT / "tests" / "fixtures" / "model"

# Dev placeholders only. Nothing listens on these loopback ports inside the containers.
COMMON = {"KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:9", "TOPIC_TRANSACTIONS": "transactions.v1"}
SERVICES = {
    "producer": {
        "env": {**COMMON, "PRODUCER_RATE_EPS": "1", "DATASET_PATH": "/data/creditcard.csv"},
        "mounts": [f"{SAMPLE_CSV.as_posix()}:/data/creditcard.csv:ro"],
    },
    "inference-api": {
        "env": {
            **COMMON,
            "TOPIC_TRANSACTIONS_DLQ": "transactions.v1.dlq",
            "KAFKA_CONSUMER_GROUP": "inference-api",
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": "9",
            "POSTGRES_USER": "chronos",
            "POSTGRES_PASSWORD": "test-placeholder",
            "POSTGRES_DB": "chronosml",
            "MODEL_PATH": "/models/model.json",
        },
        "mounts": [f"{FIXTURE_MODEL.as_posix()}:/models:ro"],
    },
}


def compose_healthcheck(service):
    """Return the exact healthcheck command (without the leading CMD) of docker-compose.yml."""
    data = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    test = data["services"][service]["healthcheck"]["test"]
    assert test[0] == "CMD", test
    return test[1:]


def start(image, service, level="INFO"):
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    spec = SERVICES[service]
    cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--read-only", "--tmpfs", "/tmp",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "-e", f"LOG_LEVEL={level}"]
    for key, value in spec["env"].items():
        cmd += ["-e", f"{key}={value}"]
    for mount in spec["mounts"]:
        cmd += ["-v", mount]
    cmd.append(image)
    res = run(cmd, timeout=300)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    return name


def wait_healthy(name, command, timeout=60):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        state = run(["docker", "inspect", "-f", "{{.State.Running}}", name], timeout=60).stdout.strip()
        assert state == "true", "container exited:\n" + run(["docker", "logs", name], timeout=60).stdout
        last = run(["docker", "exec", name, *command], timeout=60)
        if last.returncode == 0:
            return
        time.sleep(1)
    pytest.fail(f"healthcheck {command} still failing after {timeout}s: {last.stderr[-1000:]}")


def stdout_lines(name):
    res = run(["docker", "logs", name], timeout=120)
    return [line for line in res.stdout.splitlines() if line.strip()]


@pytest.fixture(scope="module", params=sorted(SERVICES))
def built(request):
    require_docker()
    service = request.param
    return service, build_image(REPO_ROOT / "application" / service, service)


@pytest.mark.live
def test_image_config_user_and_env(built):
    service, image = built
    res = run(["docker", "inspect", "--format", "{{json .Config}}", image], timeout=60)
    assert res.returncode == 0, res.stderr
    config = json.loads(res.stdout)
    assert config["User"] == "10001"
    for item in config.get("Env") or []:
        name, _, value = item.partition("=")
        if any(word in name.upper() for word in SECRET_WORDS):
            assert value == "", f"{service}: secret-looking ENV {name} has a value in the image"
    size = run(["docker", "image", "inspect", "--format", "{{.Size}}", image], timeout=60).stdout.strip()
    print(f"[info] {service} image size: {int(size) / 1048576:.1f} MiB (information only)")


@pytest.mark.live
def test_hardened_runtime_health_and_logs(built):
    service, image = built
    command = compose_healthcheck(service)
    name = start(image, service, "INFO")
    try:
        wait_healthy(name, command)
        host = json.loads(run(["docker", "inspect", "--format", "{{json .HostConfig}}", name], timeout=60).stdout)
        assert host["ReadonlyRootfs"] is True
        assert "/tmp" in host["Tmpfs"]
        assert [c.upper() for c in host["CapDrop"]] == ["ALL"]
        assert "no-new-privileges:true" in host["SecurityOpt"]
        assert run(["docker", "exec", name, "id", "-u"], timeout=60).stdout.strip() == "10001"

        lines = stdout_lines(name)
        assert lines, "no log line on stdout"
        bad = [line for line in lines if not LOG_LINE.match(line)]
        assert not bad, f"lines that are not one record per line: {bad[:5]}"
        assert any(" starting " in line and " INFO " in line for line in lines), lines
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)


@pytest.mark.live
def test_log_level_is_respected(built):
    service, image = built
    name = start(image, service, "ERROR")
    try:
        wait_healthy(name, compose_healthcheck(service))
        lines = stdout_lines(name)
        for line in lines:
            assert LOG_LINE.match(line), line
            level = LOG_LINE.match(line).group(1)
            assert LEVELS.index(level) <= LEVELS.index("ERROR"), f"LOG_LEVEL=ERROR but got: {line}"
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)
