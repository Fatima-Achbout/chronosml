"""T-030: observability on Kubernetes (chart chronosml-obs, kustomize bundle, ArgoCD apps).

Static checks only (kustomize build, helm lint/template, kubeconform, VictoriaMetrics -dryRun).
Real deployment and scraping on a cluster are manual steps, not verified here.
"""
import json
import re
from functools import lru_cache

import pytest
import yaml

from tests._lib import contract, helm, k8s, tools
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-obs"
NAMESPACE = "chronosml-obs"
VALUES = "gitops/envs/local/values-obs.yaml"
OBS_DIR = REPO_ROOT / "observability"
SCRAPE_FILE = "observability/victoriametrics/scrape-k8s.yml"
APPS = REPO_ROOT / "gitops" / "argocd" / "apps"
PROJECT = REPO_ROOT / "gitops" / "argocd" / "project.yaml"
EXPECTED_CONFIGMAPS = {
    "chronosml-vm-scrape", "chronosml-alert-rules",
    "chronosml-grafana-provisioning", "chronosml-grafana-dashboards",
}
WORKLOADS = {"victoriametrics": "StatefulSet", "vmalert": "Deployment", "grafana": "Deployment"}
# vmalert is not in the CONTRACT section 8 table: budget of ADR-0012 (0.1 CPU / 128 MiB).
VMALERT_BUDGET = (0.1, 128)


@lru_cache(maxsize=None)
def kustomized():
    res = tools.run(["kubectl", "kustomize", str(OBS_DIR)])
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


@lru_cache(maxsize=None)
def kustomize_docs():
    return [d for d in yaml.safe_load_all(kustomized()) if d]


@lru_cache(maxsize=None)
def rendered():
    return helm.template(CHART, "obs", NAMESPACE, [VALUES])


@lru_cache(maxsize=None)
def docs():
    return [d for d in yaml.safe_load_all(rendered()) if d]


def named(kind, name):
    found = [d for d in docs() if d["kind"] == kind and d["metadata"]["name"] == name]
    assert len(found) == 1, f"expected exactly one {kind} {name}, got {len(found)}"
    return found[0]


def pod_spec(name):
    return named(WORKLOADS[name], name)["spec"]["template"]["spec"]


def cpu(value):
    value = str(value)
    return float(value[:-1]) / 1000 if value.endswith("m") else float(value)


def mib(value):
    value = str(value)
    if value.endswith("Gi"):
        return float(value[:-2]) * 1024
    assert value.endswith("Mi"), value
    return float(value[:-2])


def unix(text):
    return text.replace("\r\n", "\n")


def load_app(name):
    return yaml.safe_load((APPS / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- kustomize bundle

def test_kustomize_build_succeeds_and_contains_four_configmaps():
    cms = [d for d in kustomize_docs() if d["kind"] == "ConfigMap"]
    assert {d["metadata"]["name"] for d in cms} == EXPECTED_CONFIGMAPS
    assert len(kustomize_docs()) == len(cms) == 4
    for cm in cms:
        assert cm["metadata"]["namespace"] == NAMESPACE
    # disableNameSuffixHash: the exact names above prove that there is no hash suffix.


def test_kustomize_output_passes_kubeconform():
    res = k8s.kubeconform(kustomized())
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout
    assert "Valid: 4" in res.stdout, res.stdout


def test_kustomize_configmaps_carry_the_source_files():
    cms = {d["metadata"]["name"]: d["data"] for d in kustomize_docs()}
    obs = OBS_DIR

    def src(rel):
        return unix((obs / rel).read_text(encoding="utf-8"))

    cms = {n: {k: unix(v) for k, v in d.items()} for n, d in cms.items()}
    assert cms["chronosml-vm-scrape"] == {"scrape-k8s.yml": src("victoriametrics/scrape-k8s.yml")}
    assert cms["chronosml-alert-rules"] == {"chronosml-rules.yml": src("alerts/chronosml-rules.yml")}
    prov = cms["chronosml-grafana-provisioning"]
    assert prov == {
        "datasource.yml": src("grafana/provisioning/datasources/victoriametrics.yml"),
        "dashboards.yml": src("grafana/provisioning/dashboards/chronosml.yml"),
    }
    dashboards = sorted((obs / "grafana" / "dashboards").glob("*.json"))
    assert len(dashboards) >= 2
    assert cms["chronosml-grafana-dashboards"] == {
        p.name: unix(p.read_text(encoding="utf-8")) for p in dashboards}


def test_grafana_datasource_points_at_victoriametrics_service():
    data = {d["metadata"]["name"]: d["data"] for d in kustomize_docs()}["chronosml-grafana-provisioning"]
    ds = yaml.safe_load(data["datasource.yml"])["datasources"]
    assert [d["url"] for d in ds] == ["http://victoriametrics:8428"]
    provider = yaml.safe_load(data["dashboards.yml"])["providers"][0]
    assert provider["options"]["path"] == "/var/lib/grafana/dashboards"


# ---------------------------------------------------------------- scrape config

def test_vm_accepts_scrape_k8s_dry_run():
    tools.require_docker()
    res = tools.docker_run(
        "victoriametrics", ["-promscrape.config=/repo/" + SCRAPE_FILE, "-dryRun"])
    assert res.returncode == 0, res.stdout + res.stderr


def test_scrape_config_discovers_annotated_pods_only_in_allowed_namespaces():
    cfg = yaml.safe_load((REPO_ROOT / SCRAPE_FILE).read_text(encoding="utf-8"))
    assert cfg["global"]["scrape_interval"] == "15s"
    jobs = {j["job_name"]: j for j in cfg["scrape_configs"]}
    pods = jobs["kubernetes-pods"]
    (sd,) = pods["kubernetes_sd_configs"]
    assert sd["role"] == "pod"
    assert sd["namespaces"]["names"] == ["chronosml-app", "chronosml-data", "chronosml-test"]
    relabels = pods["relabel_configs"]

    def one(**match):
        found = [r for r in relabels if all(r.get(k) == v for k, v in match.items())]
        assert len(found) == 1, (match, found)
        return found[0]

    keep = one(action="keep")
    assert keep["source_labels"] == ["__meta_kubernetes_pod_annotation_prometheus_io_scrape"]
    assert keep["regex"] == "true"
    path = one(target_label="__metrics_path__")
    assert path["source_labels"] == ["__meta_kubernetes_pod_annotation_prometheus_io_path"]
    addr = one(target_label="__address__")
    assert addr["source_labels"] == ["__address__", "__meta_kubernetes_pod_annotation_prometheus_io_port"]
    assert addr["replacement"] == "$1:$2"
    assert one(target_label="namespace")["source_labels"] == ["__meta_kubernetes_namespace"]
    assert one(target_label="pod")["source_labels"] == ["__meta_kubernetes_pod_name"]
    assert one(target_label="service")["source_labels"] == ["__meta_kubernetes_pod_label_app"]
    # The address regex turns '10.0.0.1:1234;8000' into '10.0.0.1:8000'.
    assert re.fullmatch(addr["regex"], "10.0.0.1:1234;8000")
    assert re.sub(addr["regex"], r"\1:\2", "10.0.0.1:1234;8000") == "10.0.0.1:8000"
    # Static self-scrape of VictoriaMetrics.
    assert jobs["victoriametrics"]["static_configs"][0]["labels"]["service"] == "victoriametrics"


def test_cadvisor_job_keeps_only_cpu_and_memory_of_chronosml_namespaces():
    cfg = yaml.safe_load((REPO_ROOT / SCRAPE_FILE).read_text(encoding="utf-8"))
    job = {j["job_name"]: j for j in cfg["scrape_configs"]}["kubernetes-cadvisor"]
    assert job["metrics_path"] == "/metrics/cadvisor" and job["scheme"] == "https"
    assert job["authorization"] == {"credentials_file": "/var/run/secrets/kubernetes.io/serviceaccount/token"}
    keep = {r["source_labels"][0]: r["regex"] for r in job["metric_relabel_configs"] if r["action"] == "keep"}
    assert set(keep) == {"__name__", "namespace", "container"}
    for name in ("container_cpu_usage_seconds_total", "container_memory_working_set_bytes"):
        assert re.fullmatch(keep["__name__"], name)
    assert not re.fullmatch(keep["__name__"], "container_fs_reads_total")
    assert re.fullmatch(keep["namespace"], "chronosml-app") and not re.fullmatch(keep["namespace"], "kube-system")
    assert not re.fullmatch(keep["container"], "")


def test_resources_dashboard_reads_the_cadvisor_series_and_is_delivered():
    path = REPO_ROOT / "observability" / "grafana" / "dashboards" / "chronosml-resources.json"
    dash = json.loads(path.read_text(encoding="utf-8"))
    assert dash["uid"] == "chronosml-resources"
    exprs = [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]
    assert any("container_cpu_usage_seconds_total" in e for e in exprs)
    assert any("container_memory_working_set_bytes" in e for e in exprs)
    cm = {d["metadata"]["name"]: d["data"] for d in kustomize_docs()}["chronosml-grafana-dashboards"]
    assert json.loads(cm["chronosml-resources.json"]) == dash


# ---------------------------------------------------------------- Helm chart

def test_chart_metadata():
    chart = yaml.safe_load((REPO_ROOT / CHART / "Chart.yaml").read_text(encoding="utf-8"))
    assert chart["apiVersion"] == "v2"
    assert chart["name"] == "chronosml-obs"
    assert chart["version"] == "0.1.0"


def test_helm_lint():
    res = helm.lint(CHART, VALUES)
    assert res.returncode == 0, res.stdout + res.stderr


def test_rendered_chart_passes_kubeconform():
    res = k8s.kubeconform(rendered())
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout


def test_services_and_workloads():
    for name, port in (("victoriametrics", 8428), ("vmalert", 8880), ("grafana", 3000)):
        svc = named("Service", name)
        assert [p["port"] for p in svc["spec"]["ports"]] == [port]
        assert svc["metadata"]["namespace"] == NAMESPACE
        assert named(WORKLOADS[name], name)["metadata"]["namespace"] == NAMESPACE
    assert contract.services()["victoriametrics"]["ports"] == [8428]
    assert contract.services()["grafana"]["ports"] == [3000]


def test_victoriametrics_statefulset_has_pvc_and_retention():
    sts = named("StatefulSet", "victoriametrics")
    container = sts["spec"]["template"]["spec"]["containers"][0]
    assert "-retentionPeriod=15d" in container["args"]
    assert "-search.latencyOffset=1s" in container["args"]  # fresh samples for the forecaster and KEDA
    assert "-promscrape.config=/etc/victoriametrics/scrape-k8s.yml" in container["args"]
    (pvc,) = sts["spec"]["volumeClaimTemplates"]
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert pvc["spec"]["resources"]["requests"]["storage"]
    assert any(m["mountPath"] == "/victoria-metrics-data" and m["name"] == pvc["metadata"]["name"]
               for m in container["volumeMounts"])


def test_vmalert_uses_the_rules_and_the_service():
    args = pod_spec("vmalert")["containers"][0]["args"]
    for arg in ("-datasource.url=http://victoriametrics:8428", "-remoteWrite.url=http://victoriametrics:8428",
                "-remoteRead.url=http://victoriametrics:8428", "-rule=/etc/vmalert/rules/chronosml-rules.yml"):
        assert arg in args


def test_grafana_password_comes_from_existing_secret_and_storage_is_a_value():
    container = pod_spec("grafana")["containers"][0]
    env = {e["name"]: e for e in container["env"]}
    assert env["GF_SECURITY_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"] == {
        "name": "chronosml-grafana", "key": "admin-password"}
    assert "value" not in env["GF_SECURITY_ADMIN_PASSWORD"]
    # Default (values-obs.yaml): emptyDir, no PVC.
    volumes = {v["name"]: v for v in pod_spec("grafana")["volumes"]}
    assert volumes["data"] == {"name": "data", "emptyDir": {}}
    assert not [d for d in docs() if d["kind"] == "PersistentVolumeClaim"]
    # persistence.enabled=true: PVC.
    with_pvc = helm.template(CHART, "obs", NAMESPACE, [VALUES], set_values={"grafana.persistence.enabled": "true"})
    items = [d for d in yaml.safe_load_all(with_pvc) if d]
    pvcs = [d for d in items if d["kind"] == "PersistentVolumeClaim"]
    assert [p["metadata"]["name"] for p in pvcs] == ["grafana-data"]
    grafana = next(d for d in items if d["kind"] == "Deployment" and d["metadata"]["name"] == "grafana")
    data_volume = next(v for v in grafana["spec"]["template"]["spec"]["volumes"] if v["name"] == "data")
    assert data_volume["persistentVolumeClaim"]["claimName"] == "grafana-data"


def test_no_secret_is_rendered_and_values_hold_no_secret_value():
    assert not [d for d in docs() if d["kind"] == "Secret"]
    for path in (REPO_ROOT / CHART / "values.yaml", REPO_ROOT / VALUES):
        text = path.read_text(encoding="utf-8").lower()
        assert "change-me" not in text and "password:" not in text, path


@pytest.mark.parametrize("name", list(WORKLOADS))
def test_probes_and_resources_match_contract(name):
    budget = VMALERT_BUDGET if name == "vmalert" else contract.resource_budget()[name]
    cpu_limit, mem_limit = budget
    (c,) = pod_spec(name)["containers"]
    assert c["livenessProbe"] and c["readinessProbe"]
    res = c["resources"]
    assert cpu(res["limits"]["cpu"]) == cpu_limit
    assert mib(res["limits"]["memory"]) == mem_limit
    assert 0 < cpu(res["requests"]["cpu"]) <= cpu_limit
    assert 0 < mib(res["requests"]["memory"]) <= mem_limit


@pytest.mark.parametrize("name", list(WORKLOADS))
def test_restricted_security_contexts(name):
    spec = pod_spec(name)
    pod_sc = spec["securityContext"]
    assert pod_sc["runAsNonRoot"] is True and pod_sc["seccompProfile"] == {"type": "RuntimeDefault"}
    (c,) = spec["containers"]
    sc = c["securityContext"]
    assert sc["runAsNonRoot"] is True and sc["runAsUser"] > 0
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"] == {"drop": ["ALL"]}
    assert sc["seccompProfile"] == {"type": "RuntimeDefault"}
    assert "privileged" not in sc
    assert not c["image"].endswith(":latest") and ":" in c["image"]


def test_only_victoriametrics_mounts_a_service_account_token():
    assert pod_spec("victoriametrics")["automountServiceAccountToken"] is True
    assert pod_spec("victoriametrics")["serviceAccountName"] == "victoriametrics"
    assert pod_spec("vmalert")["automountServiceAccountToken"] is False
    assert pod_spec("grafana")["automountServiceAccountToken"] is False


def test_images_match_compose():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    for name in WORKLOADS:
        assert pod_spec(name)["containers"][0]["image"] == compose[name]["image"]


# ---------------------------------------------------------------- RBAC

def test_rbac_is_read_only_on_discovery_and_node_metrics():
    role = named("ClusterRole", "chronosml-obs-victoriametrics-discovery")
    assert role["rules"], "no rule"
    verbs, resources = set(), set()
    for rule in role["rules"]:
        assert rule["apiGroups"] == [""]
        assert "resourceNames" not in rule or rule["resourceNames"]
        verbs.update(rule["verbs"])
        resources.update(rule["resources"])
    assert verbs == {"get", "list", "watch"}
    assert resources == {"pods", "services", "endpoints", "nodes", "nodes/metrics"}
    # ADR-0020: nodes/metrics is enough for cAdvisor and is only read with get.
    assert [r["verbs"] for r in role["rules"] if "nodes/metrics" in r["resources"]] == [["get"]]
    assert "*" not in verbs | resources
    binding = named("ClusterRoleBinding", "chronosml-obs-victoriametrics-discovery")
    assert binding["roleRef"] == {
        "apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole",
        "name": "chronosml-obs-victoriametrics-discovery"}
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": "victoriametrics", "namespace": NAMESPACE}]
    sa = named("ServiceAccount", "victoriametrics")
    assert sa["metadata"]["namespace"] == NAMESPACE
    # The chart renders exactly one role and one binding.
    assert len([d for d in docs() if d["kind"] in ("Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding")]) == 2


# ---------------------------------------------------------------- chart <-> kustomize

def test_configmap_names_referenced_by_the_chart_equal_kustomize_names():
    referenced = set()
    keys = {d["metadata"]["name"]: set(d["data"]) for d in kustomize_docs()}
    for name in WORKLOADS:
        for volume in pod_spec(name).get("volumes", []):
            cm = volume.get("configMap")
            if not cm:
                continue
            referenced.add(cm["name"])
            for item in cm.get("items", []):
                assert item["key"] in keys[cm["name"]], (cm["name"], item["key"])
    assert referenced == EXPECTED_CONFIGMAPS == set(keys)
    # The files read by the containers exist as keys of the generated ConfigMaps.
    assert "scrape-k8s.yml" in keys["chronosml-vm-scrape"]
    assert "chronosml-rules.yml" in keys["chronosml-alert-rules"]
    assert not [d for d in docs() if d["kind"] == "ConfigMap"]  # the chart does not create them


# ---------------------------------------------------------------- ArgoCD

def test_argocd_applications():
    chart_app = load_app("obs.yaml")
    assert chart_app["metadata"]["name"] == "chronosml-obs"
    src = chart_app["spec"]["source"]
    assert src["path"] == CHART
    assert (REPO_ROOT / CHART / src["helm"]["valueFiles"][0]).resolve() == (REPO_ROOT / VALUES).resolve()
    cfg_app = load_app("obs-config.yaml")
    assert cfg_app["metadata"]["name"] == "chronosml-obs-config"
    assert cfg_app["spec"]["source"]["path"] == "observability"
    # ArgoCD finds kustomization.yaml itself. The API server drops an empty "kustomize: {}", and the root
    # application then stays OutOfSync for ever.
    assert "kustomize" not in cfg_app["spec"]["source"]
    assert (REPO_ROOT / "observability" / "kustomization.yaml").is_file()
    assert (OBS_DIR / "kustomization.yaml").is_file()
    for app in (chart_app, cfg_app):
        assert app["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"] == "1"
        assert app["spec"]["destination"]["namespace"] == NAMESPACE


def test_cluster_scoped_kinds_are_whitelisted_in_the_appproject():
    project = yaml.safe_load(PROJECT.read_text(encoding="utf-8"))
    whitelist = project["spec"]["clusterResourceWhitelist"]
    assert whitelist == [
        {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"},
        {"group": "rbac.authorization.k8s.io", "kind": "ClusterRoleBinding"},
    ]
    for entry in whitelist:
        assert "*" not in entry["group"] and "*" not in entry["kind"]
    # Every rendered object without a namespace is cluster scoped (the chart sets the namespace
    # on every namespaced object); its (group, kind) must be whitelisted.
    cluster_scoped = set()
    for d in docs():
        if not d["metadata"].get("namespace"):
            group = d["apiVersion"].split("/")[0] if "/" in d["apiVersion"] else ""
            cluster_scoped.add((group, d["kind"]))
        else:
            assert d["metadata"]["namespace"] == NAMESPACE
    assert cluster_scoped, "the chart must render ClusterRole and ClusterRoleBinding"
    allowed = {(e["group"], e["kind"]) for e in whitelist}
    assert cluster_scoped <= allowed, cluster_scoped - allowed
    # The kustomize bundle renders only namespaced ConfigMaps.
    assert all(d["metadata"].get("namespace") == NAMESPACE for d in kustomize_docs())
