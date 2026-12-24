import re

import pytest

from tests._lib import compose, contract, platform, tools
from tests._lib.paths import REPO_ROOT

COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
SERVICES = ["redpanda", "postgres", "minio", "victoriametrics", "grafana"]
# One-shot init services (T-011), outside the CONTRACT section 8 budget.
INIT_SERVICES = ["redpanda-init", "minio-init"]
# Application services added by T-012; mlflow and prefect are in profile ui.
APP_SERVICES = ["producer", "inference-api", "forecaster"]
UI_APP_SERVICES = ["mlflow", "prefect", "console"]
# vmalert is an E1 proposal (ADR-0012, T-029): not in CONTRACT sections 1 and 8, so its budget and port come from
# tests/_lib/platform.py and the ADR (port 8880).
EXTRA_SERVICES = ["vmalert"]
VMALERT_PORTS = [8880]
MIB = 1024 * 1024


@pytest.fixture(scope="module")
def model():
    tools.require_docker()
    return compose.config([COMPOSE_FILE], ENV_EXAMPLE, profiles=["ui"])


def test_config_with_env_example_succeeds(model):
    assert model["name"] == "chronosml"
    assert "version" not in model


def test_missing_variables_fail_fast(tmp_path):
    tools.require_docker()
    empty = tmp_path / "empty.env"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(compose.ComposeError) as exc:
        compose.config([COMPOSE_FILE], empty, profiles=["ui"])
    # Compose reports the first missing variable it meets; application services add more variable names.
    assert re.search(r"[A-Z][A-Z0-9_]+ is required, copy \.env\.example to \.env", str(exc.value))


def test_services_and_ui_profile():
    tools.require_docker()
    default = compose.config([COMPOSE_FILE], ENV_EXAMPLE)
    assert sorted(default["services"]) == sorted(
        [s for s in SERVICES if s != "grafana"] + EXTRA_SERVICES + INIT_SERVICES + APP_SERVICES)
    ui = compose.config([COMPOSE_FILE], ENV_EXAMPLE, profiles=["ui"])
    assert sorted(ui["services"]) == sorted(
        SERVICES + EXTRA_SERVICES + INIT_SERVICES + APP_SERVICES + UI_APP_SERVICES)


def test_network_and_volumes(model):
    assert list(model["networks"]) == ["chronosml"]
    assert sorted(model["volumes"]) == sorted(
        ["redpanda-data", "postgres-data", "minio-data", "vm-data", "grafana-data", "models"])
    for name in SERVICES + EXTRA_SERVICES:
        assert list(model["services"][name]["networks"]) == ["chronosml"]


@pytest.mark.parametrize("name", SERVICES + EXTRA_SERVICES)
def test_image_pinned(model, name):
    image = model["services"][name]["image"]
    assert ":" in image.rsplit("/", 1)[-1], image
    tag = image.rsplit(":", 1)[1]
    assert tag and tag != "latest", image


@pytest.mark.parametrize("name", SERVICES + EXTRA_SERVICES)
def test_healthcheck_and_limits(model, name):
    svc = model["services"][name]
    hc = svc.get("healthcheck")
    assert hc and hc.get("test"), name
    cpu, mem_mib = platform.VMALERT_BUDGET if name == "vmalert" else contract.resource_budget()[name]
    limits = svc["deploy"]["resources"]["limits"]
    assert float(limits["cpus"]) == cpu
    assert int(limits["memory"]) == mem_mib * MIB


@pytest.mark.parametrize("name", SERVICES + EXTRA_SERVICES)
def test_ports_loopback_and_contract(model, name):
    allowed = VMALERT_PORTS if name == "vmalert" else contract.services()[name]["ports"]
    for port in model["services"][name].get("ports", []):
        assert port["host_ip"] == "127.0.0.1", (name, port)
        assert int(port["target"]) in allowed, (name, port)


def test_secret_env_wiring(model):
    pg = model["services"]["postgres"]["environment"]
    assert pg["POSTGRES_USER"] == "chronos"
    assert pg["POSTGRES_PASSWORD"] == "change-me-dev-only"
    mn = model["services"]["minio"]["environment"]
    assert mn["MINIO_ROOT_USER"] == "chronos-minio"
    assert mn["MINIO_ROOT_PASSWORD"] == "change-me-dev-only"
    assert model["services"]["grafana"]["environment"]["GF_SECURITY_ADMIN_PASSWORD"] == "change-me-dev-only"


def test_no_literal_secret_in_yaml():
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    assert "change-me-dev-only" not in text
    assert not re.search(r":latest\b", text)
