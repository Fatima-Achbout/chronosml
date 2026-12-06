import json
import re

import pytest

from tests._lib import compose, tools
from tests._lib.paths import REPO_ROOT

COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
PROJECT = "chronosml-t011"
INIT_DIR = "/docker-entrypoint-initdb.d"


@pytest.fixture(scope="module")
def model():
    tools.require_docker()
    return compose.config([COMPOSE_FILE], ENV_EXAMPLE)


def _command_text(svc):
    cmd = svc["command"]
    return cmd if isinstance(cmd, str) else "\n".join(cmd)


def _mounts(svc):
    return {v["target"]: v for v in svc.get("volumes", [])}


@pytest.mark.parametrize("init,dep", [("redpanda-init", "redpanda"), ("minio-init", "minio")])
def test_init_services_wait_for_healthy_dependency(model, init, dep):
    svc = model["services"][init]
    assert svc["restart"] == "no"
    assert svc["depends_on"][dep]["condition"] == "service_healthy"
    limits = svc["deploy"]["resources"]["limits"]
    assert float(limits["cpus"]) <= 0.1
    assert int(limits["memory"]) <= 128 * 1024 * 1024


def test_redpanda_init_creates_both_topics(model):
    cmd = _command_text(model["services"]["redpanda-init"])
    assert re.search(r"\btransactions -p 3 -r 1\b", cmd)
    assert re.search(r"\btransactions\.dlq -p 3 -r 1\b", cmd)
    assert "already" in cmd and "exists" in cmd  # idempotent


def test_minio_init_creates_both_buckets(model):
    cmd = _command_text(model["services"]["minio-init"])
    assert re.search(r"mc mb --ignore-existing \S*/mlflow\b", cmd)
    assert re.search(r"mc mb --ignore-existing \S*/data\b", cmd)


@pytest.mark.parametrize("name", ["redpanda-init", "minio-init", "postgres", "redpanda", "minio"])
def test_images_pinned(model, name):
    image = model["services"][name]["image"]
    assert ":" in image.rsplit("/", 1)[-1], image
    assert image.rsplit(":", 1)[1] not in ("", "latest"), image


def test_postgres_init_mounts(model):
    mounts = _mounts(model["services"]["postgres"])
    first = mounts[INIT_DIR + "/00-create-databases.sql"]
    second = mounts[INIT_DIR + "/01-init.sql"]
    for m in (first, second):
        assert m["type"] == "bind"
        assert m.get("read_only") is True
    assert first["source"].replace("\\", "/").endswith("infrastructure/compose/postgres-init/00-create-databases.sql")
    assert second["source"].replace("\\", "/").endswith("application/db/init.sql")
    # Never let Docker create a directory in the Engineer 2 area when the file is missing.
    assert second.get("bind", {}).get("create_host_path") is False
    assert INIT_DIR + "/00-create-databases.sql" < INIT_DIR + "/01-init.sql"
    assert (REPO_ROOT / "infrastructure/compose/postgres-init/00-create-databases.sql").is_file()


def test_database_script_creates_mlflow_and_prefect():
    sql = (REPO_ROOT / "infrastructure/compose/postgres-init/00-create-databases.sql").read_text(encoding="utf-8")
    assert "\r" not in sql
    for db in ("mlflow", "prefect"):
        assert "'%s'" % db in sql
    assert "current_user" in sql


@pytest.mark.parametrize("service,volume,target", [
    ("postgres", "postgres-data", "/var/lib/postgresql/data"),
    ("redpanda", "redpanda-data", "/var/lib/redpanda/data"),
    ("minio", "minio-data", "/data"),
])
def test_named_data_volumes(model, service, volume, target):
    mount = _mounts(model["services"][service])[target]
    assert mount["type"] == "volume"
    assert mount["source"] == volume
    assert volume in model["volumes"]


def _dc(override, *args, timeout=600):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", str(COMPOSE_FILE), "-f", str(override),
           "--env-file", str(ENV_EXAMPLE), *args]
    return tools.run(cmd, timeout=timeout)


def test_live_topics_and_buckets_created(tmp_path):
    tools.require_docker()
    override = tmp_path / "override.yml"
    override.write_text(
        "services:\n"
        "  redpanda:\n    ports: !reset []\n"
        "  minio:\n    ports: !reset []\n"
        "networks:\n  chronosml:\n    name: chronosml-t011\n",
        encoding="utf-8")
    try:
        up = _dc(override, "up", "-d", "--wait", "redpanda", "minio", "redpanda-init", "minio-init",
                 timeout=900)
        assert up.returncode == 0, up.stdout + up.stderr

        # 'up --wait' may return before one-shot containers finish: wait for them to exit.
        for init in ("minio-init", "redpanda-init"):
            cid = _dc(override, "ps", "-a", "-q", init).stdout.strip()
            assert cid, init
            waited = tools.run(["docker", "wait", cid], timeout=300)
            assert waited.returncode == 0, waited.stderr
            info = tools.run(["docker", "inspect", cid])
            state = json.loads(info.stdout)[0]["State"]
            assert state["Status"] == "exited" and state["ExitCode"] == 0, (init, state)

        topics = _dc(override, "exec", "-T", "redpanda", "rpk", "topic", "list")
        assert topics.returncode == 0, topics.stderr
        parts = {}
        for line in topics.stdout.splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 2:
                parts[cols[0]] = cols[1]
        assert parts.get("transactions") == "3", topics.stdout
        assert parts.get("transactions.dlq") == "3", topics.stdout

        # Idempotency: a second run of each init job against existing topics/buckets exits 0.
        outputs = {}
        for init in ("redpanda-init", "minio-init"):
            again = _dc(override, "run", "--rm", "--no-deps", init, timeout=300)
            assert again.returncode == 0, (init, again.stdout + again.stderr)
            outputs[init] = again.stdout
        listing = outputs["minio-init"]
        assert re.search(r"\bmlflow/", listing) and re.search(r"\bdata/", listing), listing
    finally:
        _dc(override, "down", "-v", "--remove-orphans", timeout=300)
