"""T-020: Helm chart for the data dependencies (static checks only, no cluster)."""
import re
from functools import lru_cache

import pytest
import yaml

from tests._lib import contract, helm, k8s, tools
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-data"
NAMESPACE = "chronosml-data"
VALUES = "gitops/envs/local/values-data.yaml"
INIT_SQL = "tests/fixtures/db/init.sql"
STATEFULSETS = ["redpanda", "postgres", "minio"]
# Compose service names holding the images the chart must reuse.
HOOK_IMAGES = {"redpanda-init-topics": "redpanda-init", "minio-init-buckets": "minio-init"}


@lru_cache(maxsize=None)
def rendered():
    return helm.template(CHART, "data", NAMESPACE, [VALUES], set_files={"postgres.initSql": INIT_SQL})


@lru_cache(maxsize=None)
def docs():
    return [d for d in yaml.safe_load_all(rendered()) if d]


def named(kind, name):
    found = [d for d in docs() if d["kind"] == kind and d["metadata"]["name"] == name]
    assert len(found) == 1, f"expected exactly one {kind} {name}, got {len(found)}"
    return found[0]


def containers(doc):
    return doc["spec"]["template"]["spec"]["containers"]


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
    assert chart["name"] == "chronosml-data"
    assert chart["version"] == "0.1.0"


def test_helm_lint():
    args = ["lint", "--strict", "/repo/" + CHART, "--values", "/repo/" + VALUES,
            "--set-file", "postgres.initSql=/repo/" + INIT_SQL]
    res = tools.docker_run("helm", args)
    assert res.returncode == 0, res.stdout + res.stderr


def test_kubeconform():
    res = k8s.kubeconform(rendered())
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout


def test_values_file_has_no_secrets_nor_sql():
    text = (REPO_ROOT / VALUES).read_text(encoding="utf-8")
    values = yaml.safe_load(text)
    assert values["namespace"] == NAMESPACE
    assert "initSql" not in values.get("postgres", {})
    assert "change-me" not in text


def test_missing_init_sql_fails():
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "data", NAMESPACE, [VALUES])
    assert "postgres.initSql is required" in str(err.value)


def test_init_configmap():
    data = named("ConfigMap", "postgres-init")["data"]
    assert data["01-init.sql"].strip() == (REPO_ROOT / INIT_SQL).read_text(encoding="utf-8").strip()
    for db in ("mlflow", "prefect"):
        assert f"datname = '{db}'" in data["00-create-databases.sql"]
    sts = named("StatefulSet", "postgres")
    pod = sts["spec"]["template"]["spec"]
    assert pod["volumes"] == [{"name": "init", "configMap": {"name": "postgres-init"}}]
    mounts = {m["name"]: m["mountPath"] for m in containers(sts)[0]["volumeMounts"]}
    assert mounts["init"] == "/docker-entrypoint-initdb.d"


def test_resource_kinds_and_namespace():
    assert sorted((d["kind"], d["metadata"]["name"]) for d in docs()) == sorted([
        ("ConfigMap", "postgres-init"),
        ("Job", "minio-init-buckets"), ("Job", "redpanda-init-topics"),
        ("Service", "minio"), ("Service", "postgres"), ("Service", "redpanda"),
        ("StatefulSet", "minio"), ("StatefulSet", "postgres"), ("StatefulSet", "redpanda"),
    ])
    for d in docs():
        assert d["metadata"]["namespace"] == NAMESPACE


def test_no_secret_objects():
    assert not [d for d in docs() if d["kind"] == "Secret"]
    assert "kind: Secret" not in rendered()
    assert "change-me" not in rendered()


@pytest.mark.parametrize("name", STATEFULSETS)
def test_service_ports_match_contract(name):
    expected = contract.services()[name]["ports"]
    svc = named("Service", name)
    assert [p["port"] for p in svc["spec"]["ports"]] == expected
    assert [p["targetPort"] for p in svc["spec"]["ports"]] == expected
    sts = named("StatefulSet", name)
    assert [p["containerPort"] for p in containers(sts)[0]["ports"]] == expected
    assert sts["spec"]["serviceName"] == name
    assert svc["spec"]["selector"] == {"app": name, "app.kubernetes.io/name": name,
                                       "app.kubernetes.io/instance": "data"}
    labels = sts["spec"]["template"]["metadata"]["labels"]
    assert all(labels[k] == v for k, v in svc["spec"]["selector"].items())


@pytest.mark.parametrize("name", STATEFULSETS)
def test_statefulset_shape_and_pvc(name):
    sts = named("StatefulSet", name)
    assert sts["spec"]["replicas"] == 1
    pvcs = sts["spec"]["volumeClaimTemplates"]
    assert len(pvcs) == 1 and pvcs[0]["metadata"]["name"] == "data"
    assert pvcs[0]["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert pvcs[0]["spec"]["resources"]["requests"]["storage"]
    assert any(m["name"] == "data" for m in containers(sts)[0]["volumeMounts"])


@pytest.mark.parametrize("name", STATEFULSETS)
def test_probes_and_resources_match_contract(name):
    cpu_limit, mem_limit = contract.resource_budget()[name]
    for c in containers(named("StatefulSet", name)):
        assert c["livenessProbe"] and c["readinessProbe"]
        res = c["resources"]
        assert cpu(res["limits"]["cpu"]) == cpu_limit
        assert mib(res["limits"]["memory"]) == mem_limit
        assert 0 < cpu(res["requests"]["cpu"]) <= cpu_limit
        assert 0 < mib(res["requests"]["memory"]) <= mem_limit


def test_probe_commands_follow_conventions():
    redpanda = containers(named("StatefulSet", "redpanda"))[0]
    for probe in ("livenessProbe", "readinessProbe"):
        assert "rpk cluster health" in redpanda[probe]["exec"]["command"][-1]
    postgres = containers(named("StatefulSet", "postgres"))[0]
    for probe in ("livenessProbe", "readinessProbe"):
        assert "pg_isready" in postgres[probe]["exec"]["command"][-1]
    minio = containers(named("StatefulSet", "minio"))[0]
    assert minio["livenessProbe"]["httpGet"] == {"path": "/minio/health/live", "port": 9000}
    assert minio["readinessProbe"]["httpGet"] == {"path": "/minio/health/ready", "port": 9000}


def test_topic_job_lists_both_topics():
    job = named("Job", "redpanda-init-topics")
    c = containers(job)[0]
    script = "\n".join(c["command"] + c["args"])
    created = re.findall(r"^\s*create (\S+) -p (\d+) -r (\d+)", script, re.M)
    assert created == [("transactions", "3", "1"), ("transactions.dlq", "3", "1")]
    assert "already[ _]exists" in script


@pytest.mark.parametrize("name", ["redpanda-init-topics", "minio-init-buckets"])
def test_hooks(name):
    job = named("Job", name)
    ann = job["metadata"]["annotations"]
    assert ann["helm.sh/hook"] == "post-install,post-upgrade"
    assert "before-hook-creation" in ann["helm.sh/hook-delete-policy"]
    assert job["spec"]["template"]["spec"]["restartPolicy"] == "Never"


def test_bucket_job_creates_both_buckets_idempotently():
    c = containers(named("Job", "minio-init-buckets"))[0]
    script = "\n".join(c["command"] + c["args"])
    assert re.findall(r"mc mb --ignore-existing local/(\S+)", script) == ["mlflow", "data"]


def test_images_equal_compose():
    compose = compose_images()
    for name in STATEFULSETS:
        assert containers(named("StatefulSet", name))[0]["image"] == compose[name]
    for job, compose_name in HOOK_IMAGES.items():
        assert containers(named("Job", job))[0]["image"] == compose[compose_name]
    for d in docs():
        if d["kind"] in ("StatefulSet", "Job"):
            for c in containers(d):
                assert not c["image"].endswith(":latest") and ":" in c["image"]


def test_credentials_only_from_existing_secrets():
    expected = {
        "postgres": ("chronosml-postgres", {"POSTGRES_USER", "POSTGRES_PASSWORD"}),
        "minio": ("chronosml-minio", {"MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"}),
    }
    for name, (secret, variables) in expected.items():
        env = {e["name"]: e for e in containers(named("StatefulSet", name))[0]["env"]}
        for var in variables:
            assert env[var]["valueFrom"]["secretKeyRef"]["name"] == secret
            assert "value" not in env[var]
    job_env = {e["name"]: e for e in containers(named("Job", "minio-init-buckets"))[0]["env"]}
    assert job_env["MINIO_ROOT_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "chronosml-minio"


def test_secret_names_configurable():
    text = helm.template(CHART, "data", NAMESPACE, [VALUES], set_files={"postgres.initSql": INIT_SQL},
                         set_values={"postgres.existingSecret": "other-pg", "minio.existingSecret": "other-minio"})
    assert "name: other-pg" in text and "name: other-minio" in text
    assert "chronosml-postgres" not in text and "chronosml-minio" not in text


@pytest.mark.parametrize("name", STATEFULSETS)
def test_security_context(name):
    sts = named("StatefulSet", name)
    pod = sts["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    sc = containers(sts)[0]["securityContext"]
    assert sc["runAsNonRoot"] is True
    assert sc["runAsUser"] == pod["securityContext"]["runAsUser"] != 0
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["capabilities"] == {"drop": ["ALL"]}
    assert pod["securityContext"]["fsGroup"] == pod["securityContext"]["runAsGroup"]


def test_redpanda_command_and_advertised_address():
    args = containers(named("StatefulSet", "redpanda"))[0]["args"]
    assert "--kafka-addr=internal://0.0.0.0:9092" in args
    assert "--advertise-kafka-addr=internal://redpanda.chronosml-data.svc.cluster.local:9092" in args
    assert "--memory=768M" in args


def test_latest_image_fails():
    with pytest.raises(helm.HelmError) as err:
        helm.template(CHART, "data", NAMESPACE, [VALUES], set_files={"postgres.initSql": INIT_SQL},
                      set_values={"minio.image": "minio/minio:latest"})
    assert "latest" in str(err.value)
