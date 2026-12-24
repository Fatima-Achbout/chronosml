"""T-019: Helm chart for the custom services (static checks only, no cluster)."""
from functools import lru_cache
import re
import subprocess

import pytest
import yaml

from tests._lib import contract, helm, k8s
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-service"
NAMESPACE = "chronosml-app"
SERVICES = ["producer", "inference-api", "forecaster"]
SECRET_VARS = {
    "POSTGRES_USER", "POSTGRES_PASSWORD", "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY", "GRAFANA_ADMIN_PASSWORD",
}
# CONTRACT section 3 "Read by" column: variables each service may receive.
READS = {
    "producer": {"KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "PRODUCER_RATE_EPS",
                 "DATASET_PATH", "LOG_LEVEL"},
    "inference-api": {"KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "TOPIC_TRANSACTIONS_DLQ",
                      "KAFKA_CONSUMER_GROUP", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB",
                      "MODEL_URI", "MODEL_PATH", "FRAUD_THRESHOLD", "MLFLOW_TRACKING_URI",
                      "MLFLOW_S3_ENDPOINT_URL", "LOG_LEVEL"},
    "forecaster": {"FORECAST_REFRESH_SECONDS", "VM_URL", "LOG_LEVEL"},
}
EXPECTED_SECRETS = {
    "producer": [],
    "inference-api": ["chronosml-postgres", "chronosml-minio"],
    "forecaster": [],
}


def values_file(service):
    return f"gitops/envs/local/values-{service}.yaml"


@lru_cache(maxsize=None)
def rendered(service):
    return helm.template(CHART, service, NAMESPACE, [values_file(service)])


@lru_cache(maxsize=None)
def docs(service):
    return [d for d in yaml.safe_load_all(rendered(service)) if d]


def kind(service, name):
    found = [d for d in docs(service) if d["kind"] == name]
    assert len(found) == 1, f"{service}: expected exactly one {name}, got {len(found)}"
    return found[0]


def workload(service):
    """The Deployment, or the Rollout when rollout.enabled is true (T-025)."""
    found = [d for d in docs(service) if d["kind"] in ("Deployment", "Rollout")]
    assert len(found) == 1, f"{service}: expected one Deployment or Rollout, got {len(found)}"
    return found[0]


def container(service):
    containers = workload(service)["spec"]["template"]["spec"]["containers"]
    assert len(containers) == 1
    return containers[0]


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
    assert chart["name"] == "chronosml-service"
    assert chart["version"] == "0.1.0"


@pytest.mark.parametrize("service", SERVICES)
def test_helm_lint(service):
    res = helm.lint(CHART, values_file(service))
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("service", SERVICES)
def test_values_file(service):
    values = yaml.safe_load((REPO_ROOT / values_file(service)).read_text(encoding="utf-8"))
    assert values["namespace"] == NAMESPACE
    assert values["name"] == service
    # CI writes the first seven characters of the released commit on each deploy.
    tag = values["image"]["tag"]
    assert re.fullmatch(r"[0-9a-f]{7}", tag) and tag != "0000000"
    subprocess.run(["git", "merge-base", "--is-ancestor", tag, "HEAD"],
                   cwd=REPO_ROOT, check=True, timeout=30)
    assert re.fullmatch(rf"ghcr\.io/[a-z0-9][a-z0-9._-]*/chronosml-{service}", values["image"]["repository"])
    assert values["envFromSecrets"] == EXPECTED_SECRETS[service]
    text = (REPO_ROOT / values_file(service)).read_text(encoding="utf-8")
    assert "change-me" not in text
    assert "0000000" in text and "CI deploy job" in text


@pytest.mark.parametrize("service", SERVICES)
def test_kubeconform(service):
    res = k8s.kubeconform(rendered(service), crds=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout


@pytest.mark.parametrize("service", SERVICES)
def test_resource_kinds_and_namespace(service):
    expected = ["ConfigMap", "Deployment", "Service", "ServiceAccount"]
    if service == "inference-api":
        expected = ["AnalysisTemplate", "ConfigMap", "Rollout", "ScaledObject", "Service",
                    "ServiceAccount"]
    assert sorted(d["kind"] for d in docs(service)) == expected
    for d in docs(service):
        assert d["metadata"]["namespace"] == NAMESPACE


@pytest.mark.parametrize("service", SERVICES)
def test_service_port_and_name(service):
    port = contract.services()[service]["ports"][0]
    svc = kind(service, "Service")
    assert svc["metadata"]["name"] == service
    assert [p["port"] for p in svc["spec"]["ports"]] == [port]
    assert [p["targetPort"] for p in svc["spec"]["ports"]] == [port]
    assert container(service)["ports"][0]["containerPort"] == port


@pytest.mark.parametrize("service", SERVICES)
def test_probes(service):
    port = contract.services()[service]["ports"][0]
    c = container(service)
    assert c["livenessProbe"]["httpGet"] == {"path": "/health", "port": port}
    assert c["readinessProbe"]["httpGet"] == {"path": "/ready", "port": port}


@pytest.mark.parametrize("service", SERVICES)
def test_stopping_pod_keeps_answering_for_a_moment(service):
    command = container(service)["lifecycle"]["preStop"]["exec"]["command"]
    assert command[0] == "sleep" and 0 < int(command[1]) < 30


@pytest.mark.parametrize("service", SERVICES)
def test_resources_match_contract(service):
    cpu_limit, mem_limit = contract.resource_budget()[service]
    res = container(service)["resources"]
    assert cpu(res["limits"]["cpu"]) == cpu_limit
    assert mib(res["limits"]["memory"]) == mem_limit
    assert 0 < cpu(res["requests"]["cpu"]) <= cpu(res["limits"]["cpu"])
    assert 0 < mib(res["requests"]["memory"]) <= mib(res["limits"]["memory"])


@pytest.mark.parametrize("service", SERVICES)
def test_security_context(service):
    pod = workload(service)["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["serviceAccountName"] == service
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["runAsUser"] == 10001
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    sc = container(service)["securityContext"]
    assert sc["runAsNonRoot"] is True
    assert sc["runAsUser"] == 10001
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["capabilities"] == {"drop": ["ALL"]}
    assert sc["seccompProfile"] == {"type": "RuntimeDefault"}
    sa = kind(service, "ServiceAccount")
    assert sa["metadata"]["name"] == service
    assert sa["automountServiceAccountToken"] is False


@pytest.mark.parametrize("service", SERVICES)
def test_tmp_emptydir(service):
    pod = workload(service)["spec"]["template"]["spec"]
    mounts = {m["mountPath"]: m["name"] for m in container(service)["volumeMounts"]}
    assert "/tmp" in mounts
    volume = next(v for v in pod["volumes"] if v["name"] == mounts["/tmp"])
    assert "emptyDir" in volume


@pytest.mark.parametrize("service", SERVICES)
def test_scrape_annotations_and_labels(service):
    port = contract.services()[service]["ports"][0]
    template = workload(service)["spec"]["template"]
    ann = template["metadata"]["annotations"]
    assert ann["prometheus.io/scrape"] == "true"
    assert ann["prometheus.io/port"] == str(port)
    assert ann["prometheus.io/path"] == "/metrics"
    labels = template["metadata"]["labels"]
    assert labels["app"] == service
    assert labels["app.kubernetes.io/name"] == service
    assert labels["app.kubernetes.io/instance"] == service
    assert labels["app.kubernetes.io/part-of"] == "chronosml"
    selector = workload(service)["spec"]["selector"]["matchLabels"]
    assert selector["app"] == service
    assert kind(service, "Service")["spec"]["selector"]["app"] == service


@pytest.mark.parametrize("service", SERVICES)
def test_image(service):
    image = container(service)["image"]
    values = yaml.safe_load((REPO_ROOT / values_file(service)).read_text(encoding="utf-8"))
    assert image == f"{values['image']['repository']}:{values['image']['tag']}"


@pytest.mark.parametrize("service", SERVICES)
def test_configmap_keys(service):
    data = kind(service, "ConfigMap")["data"]
    assert data, "ConfigMap must not be empty"
    assert set(data) <= set(contract.env_vars())
    assert not set(data) & SECRET_VARS
    assert set(data) == READS[service] - ({"MODEL_PATH"} if service == "inference-api" else set())
    assert all(isinstance(v, str) for v in data.values())
    for key, value in data.items():
        if key.endswith(("_HOST", "_SERVERS", "_URL", "_URI", "_ENDPOINT_URL")) and "svc" in value:
            assert ".svc.cluster.local" in value


@pytest.mark.parametrize("service", SERVICES)
def test_env_from_and_no_secret_values(service):
    env_from = container(service)["envFrom"]
    assert env_from[0] == {"configMapRef": {"name": service}}
    secrets = [e["secretRef"]["name"] for e in env_from if "secretRef" in e]
    assert secrets == EXPECTED_SECRETS[service]
    assert "kind: Secret" not in rendered(service)
    assert "change-me-dev-only" not in rendered(service)
    assert "env" not in container(service) or not container(service)["env"]


def test_secret_names_configurable():
    text = helm.template(CHART, "inference-api", NAMESPACE, [values_file("inference-api")],
                         set_values={"envFromSecrets[0]": "other-pg", "envFromSecrets[1]": "other-minio"})
    secrets = [e["secretRef"]["name"] for d in yaml.safe_load_all(text) if d and d["kind"] in ("Deployment", "Rollout")
               for e in d["spec"]["template"]["spec"]["containers"][0]["envFrom"] if "secretRef" in e]
    assert secrets == ["other-pg", "other-minio"]


def test_producer_dataset_is_fetched_from_minio():
    """DATASET_PATH must exist in the pod: an init container fills a volume mounted read-only by the producer."""
    pod = workload("producer")["spec"]["template"]["spec"]
    assert [c["name"] for c in pod["initContainers"]] == ["fetch-dataset"]
    init = pod["initContainers"][0]
    data = yaml.safe_load((REPO_ROOT / "infrastructure/helm/chronosml-data/values.yaml").read_text(encoding="utf-8"))
    assert init["image"] == data["minio"]["mcImage"]
    env = {e["name"]: e for e in init["env"]}
    bucket = env["DATASET_OBJECT"]["value"].split("/")[0]
    assert bucket in data["minio"]["buckets"]
    path = kind("producer", "ConfigMap")["data"]["DATASET_PATH"]
    assert env["DATASET_PATH"]["value"] == path
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        assert env[key]["valueFrom"]["secretKeyRef"] == {"name": "chronosml-minio", "key": key}
    assert init["securityContext"] == container("producer")["securityContext"]
    folder = path.rsplit("/", 1)[0]
    init_mount = next(m for m in init["volumeMounts"] if m["mountPath"] == folder)
    main_mount = next(m for m in container("producer")["volumeMounts"] if m["mountPath"] == folder)
    assert main_mount["name"] == init_mount["name"] and main_mount["readOnly"] is True
    assert any(v["name"] == main_mount["name"] and "emptyDir" in v for v in pod["volumes"])


@pytest.mark.parametrize("service", ["inference-api", "forecaster"])
def test_other_services_have_no_dataset_init(service):
    assert "initContainers" not in workload(service)["spec"]["template"]["spec"]


def test_empty_image_tag_fails():
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "producer", NAMESPACE, [values_file("producer")],
                      set_values={"image.tag": ""})
    assert "image.tag is required" in str(err.value)


@pytest.mark.parametrize("tag", ["latest", "LATEST"])
def test_latest_image_tag_fails(tag):
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "producer", NAMESPACE, [values_file("producer")],
                      set_values={"image.tag": tag})
    assert "latest" in str(err.value)


def test_custom_tag_is_used():
    text = helm.template(CHART, "producer", NAMESPACE, [values_file("producer")],
                         set_values={"image.tag": "abc1234"})
    assert "chronosml-producer:abc1234" in text
