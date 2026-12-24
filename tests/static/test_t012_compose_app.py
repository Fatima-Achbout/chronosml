import re

import pytest
import yaml

from tests._lib import compose, contract, tools
from tests._lib.paths import REPO_ROOT

COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
STUBS_FILE = REPO_ROOT / "infrastructure" / "stubs" / "compose.stubs.yml"
MLFLOW_DOCKERFILE = REPO_ROOT / "infrastructure" / "images" / "mlflow" / "Dockerfile"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
MIB = 1024 * 1024
CUSTOM = ["producer", "inference-api", "forecaster"]
SECRET_VARS = ["POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY", "GRAFANA_ADMIN_PASSWORD"]
INIT_SERVICES = ["redpanda-init", "minio-init"]
# vmalert is an E1 proposal (ADR-0012, T-029), not in CONTRACT section 1 yet.
# console is a proposal too (ADR-0021); its tests are in test_t098_console_platform.py.
EXTRA_SERVICES = ["vmalert", "console"]
HEALTH_PATH = {"producer": "/health", "inference-api": "/health", "forecaster": "/health",
               "mlflow": "/health", "prefect": "/api/health"}


def _posix(path):
    return str(path).replace("\\", "/")


@pytest.fixture(scope="module")
def base_ui():
    tools.require_docker()
    return compose.config([COMPOSE_FILE], ENV_EXAMPLE, profiles=["ui"])


@pytest.fixture(scope="module")
def stubs():
    tools.require_docker()
    return compose.config([COMPOSE_FILE, STUBS_FILE], ENV_EXAMPLE)


@pytest.fixture(scope="module")
def stubs_ui():
    tools.require_docker()
    return compose.config([COMPOSE_FILE, STUBS_FILE], ENV_EXAMPLE, profiles=["ui"])


def test_config_succeeds_base():
    tools.require_docker()
    model = compose.config([COMPOSE_FILE], ENV_EXAMPLE)
    assert {"producer", "inference-api", "forecaster"} <= set(model["services"])
    assert not {"mlflow", "prefect", "grafana"} & set(model["services"])


def test_config_succeeds_base_with_stubs(stubs):
    assert {"producer", "inference-api", "postgres"} <= set(stubs["services"])


def test_config_succeeds_base_with_stubs_and_ui(stubs_ui):
    assert {"mlflow", "prefect", "grafana", "producer", "inference-api"} <= set(stubs_ui["services"])


def test_all_contract_services_present_with_ui(base_ui):
    assert sorted(contract.services()) == sorted(
        s for s in base_ui["services"] if s not in INIT_SERVICES + EXTRA_SERVICES)
    assert len(contract.services()) == 10


def test_missing_required_variable_fails_fast(tmp_path):
    tools.require_docker()
    env = tmp_path / "partial.env"
    env.write_text("\n".join(
        line for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if not line.startswith("PRODUCER_RATE_EPS=")), encoding="utf-8")
    with pytest.raises(compose.ComposeError) as exc:
        compose.config([COMPOSE_FILE], env)
    assert "PRODUCER_RATE_EPS is required" in str(exc.value)


def test_every_contract_service_has_healthcheck(base_ui):
    for name in contract.services():
        hc = base_ui["services"][name].get("healthcheck")
        assert hc and hc.get("test"), name


@pytest.mark.parametrize("name", sorted(HEALTH_PATH))
def test_http_healthcheck_uses_python_urllib(base_ui, name):
    test = base_ui["services"][name]["healthcheck"]["test"]
    assert test[0] == "CMD"
    assert test[1] == "python"
    text = " ".join(test)
    assert "urllib.request" in text
    assert ":%d%s'" % (contract.services()[name]["ports"][0], HEALTH_PATH[name]) in text


def test_limits_equal_contract_budget(base_ui):
    budget = contract.resource_budget()
    assert sorted(budget) == sorted(contract.services())
    for name, (cpu, mem_mib) in budget.items():
        limits = base_ui["services"][name]["deploy"]["resources"]["limits"]
        assert float(limits["cpus"]) == cpu, name
        assert int(limits["memory"]) == mem_mib * MIB, name


def test_only_contract_ports_published_on_loopback(base_ui):
    for name, info in contract.services().items():
        ports = base_ui["services"][name].get("ports", [])
        for port in ports:
            assert port["host_ip"] == "127.0.0.1", (name, port)
            assert int(port["target"]) in info["ports"], (name, port)
            assert int(port["published"]) == int(port["target"]), (name, port)
    for name in CUSTOM + ["mlflow", "prefect"]:
        assert base_ui["services"][name].get("ports"), name


@pytest.mark.parametrize("name", CUSTOM + ["mlflow", "prefect"])
def test_non_root_read_only_hardened(base_ui, name):
    svc = base_ui["services"][name]
    assert str(svc["user"]) == "10001"
    assert svc["read_only"] is True
    assert "/tmp" in [t if isinstance(t, str) else t.get("target") for t in _tmpfs(svc)]
    assert svc["cap_drop"] == ["ALL"]
    assert any(o.startswith("no-new-privileges") for o in svc["security_opt"])


def _tmpfs(svc):
    tmpfs = svc.get("tmpfs") or []
    mounts = [v["target"] for v in svc.get("volumes", []) if v.get("type") == "tmpfs"]
    return [t.split(":")[0] for t in tmpfs] + mounts


def test_no_latest_image_tag(base_ui, stubs_ui):
    for model in (base_ui, stubs_ui):
        for name, svc in model["services"].items():
            image = svc["image"]
            assert ":" in image.rsplit("/", 1)[-1], (name, image)
            assert image.rsplit(":", 1)[1] not in ("", "latest"), (name, image)
    assert "latest" not in STUBS_FILE.read_text(encoding="utf-8").replace("latest-", "")


def test_custom_images_named_per_contract(base_ui):
    for name in CUSTOM:
        assert base_ui["services"][name]["image"] == "chronosml/%s:dev" % name
        assert _posix(base_ui["services"][name]["build"]["context"]).endswith("application/" + name)


def test_environment_keys_subset_of_contract(base_ui):
    allowed = set(contract.env_vars())
    for name in CUSTOM:
        keys = set(base_ui["services"][name]["environment"])
        assert keys <= allowed, (name, sorted(keys - allowed))


def test_environment_values_come_from_env_file(base_ui):
    example = contract.env_vars()
    for name in CUSTOM:
        for key, value in base_ui["services"][name]["environment"].items():
            assert value == example[key], (name, key)


def test_no_secret_literal_in_raw_files():
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    stubs_text = STUBS_FILE.read_text(encoding="utf-8")
    for raw in (text, stubs_text):
        assert "change-me-dev-only" not in raw
    raw_model = yaml.safe_load(text)
    for name, svc in raw_model["services"].items():
        env = svc.get("environment") or {}
        for key, value in env.items():
            if re.search(r"PASSWORD|SECRET|ACCESS_KEY", key):
                assert str(value).startswith("${"), (name, key)
    for svc_name in ("mlflow", "prefect"):
        flat = " ".join(str(x) for x in (raw_model["services"][svc_name].get("command") or []))
        flat += " ".join(str(v) for v in (raw_model["services"][svc_name].get("environment") or {}).values())
        assert "change-me" not in flat


def test_logging_rotation_on_every_service(base_ui):
    for name, svc in base_ui["services"].items():
        log = svc["logging"]
        assert log["driver"] == "json-file", name
        assert log["options"]["max-size"] and log["options"]["max-file"], name


def test_startup_dependencies(base_ui):
    svcs = base_ui["services"]

    def deps(name):
        return {k: v["condition"] for k, v in svcs[name]["depends_on"].items()}

    assert deps("producer") == {"redpanda": "service_healthy", "redpanda-init": "service_completed_successfully"}
    assert deps("inference-api") == {"redpanda": "service_healthy", "postgres": "service_healthy",
                                     "redpanda-init": "service_completed_successfully"}
    assert deps("forecaster") == {"victoriametrics": "service_healthy"}
    assert deps("mlflow") == {"postgres": "service_healthy", "minio-init": "service_completed_successfully"}
    assert deps("prefect") == {"postgres": "service_healthy"}


def test_inference_api_models_volume_read_only(base_ui):
    mount = {v["target"]: v for v in base_ui["services"]["inference-api"]["volumes"]}["/models"]
    assert mount["type"] == "volume" and mount["source"] == "models"
    assert mount["read_only"] is True
    assert "models" in base_ui["volumes"]
    assert base_ui["services"]["inference-api"]["environment"]["MODEL_PATH"].startswith("/models/")


def test_producer_dataset_mount(base_ui):
    dataset_path = contract.env_vars()["DATASET_PATH"]
    mount = {v["target"]: v for v in base_ui["services"]["producer"]["volumes"]}[dataset_path]
    assert mount["type"] == "bind" and mount["read_only"] is True
    assert _posix(mount["source"]).endswith("data/creditcard.csv")
    assert mount["bind"]["create_host_path"] is False


def test_mlflow_runtime(base_ui):
    svc = base_ui["services"]["mlflow"]
    cmd = svc["command"]
    assert cmd[:2] == ["mlflow", "server"]
    assert any(a.startswith("--backend-store-uri=postgresql://") and a.endswith("@postgres:5432/mlflow") for a in cmd)
    assert "--artifacts-destination=s3://mlflow" in cmd
    env = svc["environment"]
    assert env["MLFLOW_S3_ENDPOINT_URL"] == "http://minio:9000"
    assert env["AWS_ACCESS_KEY_ID"] == contract.env_vars()["AWS_ACCESS_KEY_ID"]
    assert env["AWS_SECRET_ACCESS_KEY"] == contract.env_vars()["AWS_SECRET_ACCESS_KEY"]
    assert svc["profiles"] == ["ui"]
    assert _posix(svc["build"]["context"]).endswith("infrastructure/images/mlflow")


def test_prefect_runtime(base_ui):
    svc = base_ui["services"]["prefect"]
    assert re.fullmatch(r"prefecthq/prefect:3\.\d+\.\d+(-python[\d.]+)?", svc["image"]), svc["image"]
    assert svc["command"][:3] == ["prefect", "server", "start"]
    assert svc["command"][3:5] == ["--host", "0.0.0.0"]
    url = svc["environment"]["PREFECT_API_DATABASE_CONNECTION_URL"]
    assert url.startswith("postgresql+asyncpg://") and url.endswith("@postgres:5432/prefect")
    assert svc["profiles"] == ["ui"]


def test_stub_override_is_marked():
    first = STUBS_FILE.read_text(encoding="utf-8").splitlines()[0]
    assert first == "# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)"


@pytest.mark.parametrize("name", ["producer", "inference-api"])
def test_stub_build_context_and_image(stubs, name):
    svc = stubs["services"][name]
    assert _posix(svc["build"]["context"]).endswith("infrastructure/stubs/" + name)
    assert "dockerfile" not in svc["build"] or svc["build"]["dockerfile"] == "Dockerfile"
    assert svc["image"] == "chronosml/%s-stub:dev" % name
    assert (REPO_ROOT / "infrastructure" / "stubs" / name / "Dockerfile").is_file()


def test_stub_postgres_init_mount(stubs):
    mounts = {v["target"]: v for v in stubs["services"]["postgres"]["volumes"]}
    init = "/docker-entrypoint-initdb.d/"
    assert _posix(mounts[init + "01-init.sql"]["source"]).endswith("tests/fixtures/db/init.sql")
    assert mounts[init + "01-init.sql"]["read_only"] is True
    assert _posix(mounts[init + "00-create-databases.sql"]["source"]).endswith(
        "infrastructure/compose/postgres-init/00-create-databases.sql")
    assert "application/db/init.sql" not in str(stubs["services"]["postgres"]["volumes"])


def test_stub_dataset_mount(stubs):
    dataset_path = contract.env_vars()["DATASET_PATH"]
    mounts = [v for v in stubs["services"]["producer"]["volumes"] if v["target"] == dataset_path]
    assert len(mounts) == 1
    assert _posix(mounts[0]["source"]).endswith("tests/fixtures/data/creditcard_sample.csv")
    assert mounts[0]["read_only"] is True


def test_stub_forecaster_enabled_by_default(stubs, stubs_ui):
    for model in (stubs, stubs_ui):
        svc = model["services"]["forecaster"]
        assert not svc.get("profiles")
        assert svc["image"] == "chronosml/forecaster-stub:dev"
        assert _posix(svc["build"]["context"]).endswith("infrastructure/stubs/forecaster")
        assert svc["environment"]["STUB_FORECAST_MODE"] == "constant"
    assert (REPO_ROOT / "infrastructure" / "stubs" / "forecaster" / "Dockerfile").is_file()


def test_stub_override_keeps_hardening_and_limits(stubs):
    budget = contract.resource_budget()
    for name in ("producer", "inference-api", "forecaster"):
        svc = stubs["services"][name]
        assert str(svc["user"]) == "10001" and svc["read_only"] is True
        assert int(svc["deploy"]["resources"]["limits"]["memory"]) == budget[name][1] * MIB


def test_mlflow_dockerfile_non_root_and_pinned():
    lines = [ln.strip() for ln in MLFLOW_DOCKERFILE.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    froms = [ln for ln in lines if ln.upper().startswith("FROM ")]
    assert len(froms) == 1
    image = froms[0].split()[1]
    assert image.startswith("ghcr.io/mlflow/mlflow:")
    assert re.fullmatch(r"v\d+\.\d+\.\d+", image.split(":", 1)[1]), image
    users = [ln.split()[1] for ln in lines if ln.upper().startswith("USER ")]
    assert users and users[-1] == "10001"
    run = " ".join(ln for ln in lines if "pip install" in ln)
    assert re.search(r"psycopg\[binary\]==\d+(\.\d+)+", run)
    assert re.search(r"boto3==\d+(\.\d+)+", run)
