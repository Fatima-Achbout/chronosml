"""T-031: Helm chart for the MLOps runtime (MLflow, Prefect). Static checks only, no cluster."""
import re
from functools import lru_cache

import pytest
import yaml

from tests._lib import contract, helm, k8s, tools
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-mlops"
NAMESPACE = "chronosml-mlops"
VALUES = "gitops/envs/local/values-mlops.yaml"
COMPONENTS = ["mlflow", "prefect"]
# Variables that are not in CONTRACT section 3. They are runtime-only: documented in
# the chart README and built from or needed by the pinned images (read-only root filesystem).
RUNTIME_ONLY = {
    "PREFECT_API_DATABASE_CONNECTION_URL", "HOME", "PREFECT_HOME", "PREFECT_UI_STATIC_DIRECTORY",
}
PROBES = {"mlflow": "/health", "prefect": "/api/health"}


@lru_cache(maxsize=None)
def rendered():
    return helm.template(CHART, "mlops", NAMESPACE, [VALUES])


def parse(text):
    return [d for d in yaml.safe_load_all(text) if d]


@lru_cache(maxsize=None)
def docs():
    return parse(rendered())


def named(kind, name, items=None):
    found = [d for d in (items or docs()) if d["kind"] == kind and d["metadata"]["name"] == name]
    assert len(found) == 1, f"expected exactly one {kind} {name}, got {len(found)}"
    return found[0]


def container(name):
    containers = named("Deployment", name)["spec"]["template"]["spec"]["containers"]
    assert len(containers) == 1
    return containers[0]


def env_of(name):
    return {e["name"]: e for e in container(name)["env"]}


def compose_images():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    return {name: svc["image"] for name, svc in compose["services"].items()}


def cpu(value):
    value = str(value)
    return float(value[:-1]) / 1000 if value.endswith("m") else float(value)


def mib(value):
    value = str(value)
    if value.endswith("Gi"):
        return float(value[:-2]) * 1024
    assert value.endswith("Mi"), value
    return float(value[:-2])


def test_chart_metadata():
    chart = yaml.safe_load((REPO_ROOT / CHART / "Chart.yaml").read_text(encoding="utf-8"))
    assert chart["apiVersion"] == "v2"
    assert chart["name"] == "chronosml-mlops"
    assert chart["version"] == "0.1.0"


def test_helm_lint():
    res = helm.lint(CHART, VALUES)
    assert res.returncode == 0, res.stdout + res.stderr


def test_kubeconform():
    res = k8s.kubeconform(rendered())
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout


def test_resource_kinds_and_namespace():
    assert sorted((d["kind"], d["metadata"]["name"]) for d in docs()) == sorted([
        ("Deployment", "mlflow"), ("Deployment", "prefect"),
        ("Service", "mlflow"), ("Service", "prefect"),
    ])
    for d in docs():
        assert d["metadata"]["namespace"] == NAMESPACE


@pytest.mark.parametrize("name", COMPONENTS)
def test_service_ports_match_contract(name):
    expected = contract.services()[name]["ports"]
    svc = named("Service", name)
    assert [p["port"] for p in svc["spec"]["ports"]] == expected
    assert [p["targetPort"] for p in svc["spec"]["ports"]] == expected
    assert [p["containerPort"] for p in container(name)["ports"]] == expected
    assert svc["spec"]["selector"] == {"app": name, "app.kubernetes.io/name": name,
                                       "app.kubernetes.io/instance": "mlops"}
    labels = named("Deployment", name)["spec"]["template"]["metadata"]["labels"]
    assert all(labels[k] == v for k, v in svc["spec"]["selector"].items())
    assert named("Deployment", name)["spec"]["selector"]["matchLabels"] == svc["spec"]["selector"]


@pytest.mark.parametrize("name", COMPONENTS)
def test_probes(name):
    port = contract.services()[name]["ports"][0]
    c = container(name)
    expected = {"path": PROBES[name], "port": port}
    if name == "mlflow":
        expected["httpHeaders"] = [{"name": "Host", "value": f"mlflow:{port}"}]
    for probe in ("livenessProbe", "readinessProbe"):
        assert c[probe]["httpGet"] == expected


@pytest.mark.parametrize("name", COMPONENTS)
def test_resources_match_contract(name):
    cpu_limit, mem_limit = contract.resource_budget()[name]
    res = container(name)["resources"]
    assert cpu(res["limits"]["cpu"]) == cpu_limit
    assert mib(res["limits"]["memory"]) == mem_limit
    assert 0 < cpu(res["requests"]["cpu"]) <= cpu_limit
    assert 0 < mib(res["requests"]["memory"]) <= mem_limit


@pytest.mark.parametrize("name", COMPONENTS)
def test_security_context(name):
    pod = named("Deployment", name)["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    sc = container(name)["securityContext"]
    assert sc["runAsNonRoot"] is True
    assert sc["runAsUser"] == pod["securityContext"]["runAsUser"] != 0
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"] == {"drop": ["ALL"]}
    # Read-only root filesystem: the only writable path is the emptyDir on /tmp.
    mounts = {m["name"]: m["mountPath"] for m in container(name)["volumeMounts"]}
    assert mounts == {"tmp": "/tmp"}
    assert pod["volumes"] == [{"name": "tmp", "emptyDir": {}}]


def test_mlflow_command_and_backend():
    c = container("mlflow")
    assert c["command"] == ["mlflow", "server"]
    assert "--host=0.0.0.0" in c["args"] and "--port=5000" in c["args"]
    assert ("--backend-store-uri=postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)"
            "@$(POSTGRES_HOST):$(POSTGRES_PORT)/mlflow") in c["args"]
    assert "--artifacts-destination=s3://mlflow" in c["args"]
    env = env_of("mlflow")
    assert env["POSTGRES_HOST"]["value"] == "postgres.chronosml-data.svc.cluster.local"
    assert env["POSTGRES_PORT"]["value"] == "5432"
    assert env["MLFLOW_S3_ENDPOINT_URL"]["value"] == "http://minio.chronosml-data.svc.cluster.local:9000"


def test_prefect_command_and_database_url():
    c = container("prefect")
    assert c["command"] == ["prefect", "server", "start", "--host", "0.0.0.0"]
    env = env_of("prefect")
    assert env["PREFECT_API_URL"]["value"] == contract.env_vars()["PREFECT_API_URL"] == "http://prefect:4200/api"
    assert env["PREFECT_API_DATABASE_CONNECTION_URL"]["value"] == (
        "postgresql+asyncpg://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@$(POSTGRES_HOST):$(POSTGRES_PORT)/prefect")
    # $(VAR) only expands variables defined earlier in the env list.
    names = [e["name"] for e in c["env"]]
    for var in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT"):
        assert names.index(var) < names.index("PREFECT_API_DATABASE_CONNECTION_URL")


@pytest.mark.parametrize("name", COMPONENTS)
def test_env_names_are_contract_names(name):
    allowed = set(contract.env_vars()) | RUNTIME_ONLY
    names = list(env_of(name))
    assert len(names) == len(set(names))
    assert set(names) <= allowed, set(names) - allowed
    extra = set(names) - set(contract.env_vars())
    assert extra <= RUNTIME_ONLY


def test_runtime_only_variables_are_documented():
    readme = (REPO_ROOT / CHART / "README.md").read_text(encoding="utf-8")
    assert "runtime-only" in readme.lower()
    for var in RUNTIME_ONLY - {"HOME"}:
        assert var in readme, var
    assert "--backend-store-uri" in readme and "--artifacts-destination" in readme


def test_credentials_only_from_existing_secrets():
    expected = {
        "POSTGRES_USER": "chronosml-postgres", "POSTGRES_PASSWORD": "chronosml-postgres",
        "AWS_ACCESS_KEY_ID": "chronosml-minio", "AWS_SECRET_ACCESS_KEY": "chronosml-minio",
    }
    mlflow = env_of("mlflow")
    prefect = env_of("prefect")
    for var, secret in expected.items():
        ref = mlflow[var]["valueFrom"]["secretKeyRef"]
        assert ref == {"name": secret, "key": var}
        assert "value" not in mlflow[var]
    for var in ("POSTGRES_USER", "POSTGRES_PASSWORD"):
        assert prefect[var]["valueFrom"]["secretKeyRef"] == {"name": "chronosml-postgres", "key": var}
        assert "value" not in prefect[var]
    assert "AWS_SECRET_ACCESS_KEY" not in prefect


def test_secret_names_configurable():
    text = helm.template(CHART, "mlops", NAMESPACE, [VALUES],
                         set_values={"postgres.existingSecret": "other-pg", "minio.existingSecret": "other-minio"})
    assert "name: other-pg" in text and "name: other-minio" in text
    assert "chronosml-postgres" not in text and "chronosml-minio" not in text


def test_no_secret_objects_and_no_password_literal():
    assert not [d for d in docs() if d["kind"] == "Secret"]
    assert "kind: Secret" not in rendered()
    assert "change-me" not in rendered()
    values_text = (REPO_ROOT / VALUES).read_text(encoding="utf-8")
    chart_values = (REPO_ROOT / CHART / "values.yaml").read_text(encoding="utf-8")
    for text in (values_text, chart_values):
        assert "change-me" not in text
        assert not re.search(r"(?i)^\s*\w*(password|secret_access_key)\w*\s*:\s*\S", text, re.M)
    # The only place a password may appear is a $(VAR) reference or a secretKeyRef.
    for line in rendered().splitlines():
        if "PASSWORD" in line.upper() and "value" in line and "$(" not in line:
            pytest.fail("password literal: " + line)


def test_values_file():
    values = yaml.safe_load((REPO_ROOT / VALUES).read_text(encoding="utf-8"))
    assert values["namespace"] == NAMESPACE
    assert values["mlflow"]["enabled"] is True and values["prefect"]["enabled"] is True


def test_mlflow_image_from_repository_and_tag():
    image = container("mlflow")["image"]
    # The CI deploy job replaces the tag after every merge.
    assert re.fullmatch(r"ghcr\.io/fatima-achbout/chronosml-mlflow:[0-9a-f]{7}", image), image


@pytest.mark.parametrize("tag", ["", "latest", "LATEST"])
def test_mlflow_tag_required_and_not_latest(tag):
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "mlops", NAMESPACE, [VALUES], set_values={"mlflow.image.tag": tag})
    assert "mlflow.image.tag is required" in str(err.value) or "latest" in str(err.value)


def test_prefect_image_equals_compose():
    compose = compose_images()["prefect"]
    assert container("prefect")["image"] == compose == "prefecthq/prefect:3.6.25-python3.12"
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "mlops", NAMESPACE, [VALUES], set_values={"prefect.image": "prefecthq/prefect:latest"})
    assert "latest" in str(err.value)


def test_mlflow_image_is_built_from_repo_dockerfile():
    dockerfile = (REPO_ROOT / "infrastructure" / "images" / "mlflow" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001" in dockerfile
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert compose["services"]["mlflow"]["build"]["context"] == "./infrastructure/images/mlflow"


def test_disable_mlflow_removes_its_objects():
    text = helm.template(CHART, "mlops", NAMESPACE, [VALUES], set_values={"mlflow.enabled": "false"})
    items = parse(text)
    assert sorted((d["kind"], d["metadata"]["name"]) for d in items) == [
        ("Deployment", "prefect"), ("Service", "prefect")]
    assert "mlflow" not in text.replace("mlops", "")  # no object, label or reference left


def test_disable_prefect_removes_its_objects():
    text = helm.template(CHART, "mlops", NAMESPACE, [VALUES], set_values={"prefect.enabled": "false"})
    items = parse(text)
    assert sorted((d["kind"], d["metadata"]["name"]) for d in items) == [
        ("Deployment", "mlflow"), ("Service", "mlflow")]
    assert "prefect" not in text.lower()


def test_disabled_mlflow_needs_no_tag():
    text = helm.template(CHART, "mlops", NAMESPACE, [VALUES],
                         set_values={"mlflow.enabled": "false", "mlflow.image.tag": ""})
    assert "name: prefect" in text


def test_tools_use_pinned_images():
    # Guard: the helm and kubeconform images used above are pinned (never ':latest').
    for tool in ("helm", "kubeconform"):
        assert not tools.PINNED_IMAGES[tool].endswith(":latest")
