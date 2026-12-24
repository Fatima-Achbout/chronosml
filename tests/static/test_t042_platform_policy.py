"""T-042: platform hardening review (resources, probes, persistence, image pins, non-root, 16 GB budget).

Renders every chart with every values file under gitops/envs/ (helm template, pinned Docker image)
and loads docker-compose.yml (base + stubs, profile ui). Static checks only, no cluster.

docs/architecture/resource-review.md contains a table generated from the same computation as the
worst-case memory check. The test recomputes it and fails when the document is out of date.
Regenerate the table after a resource change with (from the repository root):

    python -m tests.static.test_t042_platform_policy --write
"""
import re
import sys
from functools import lru_cache
from pathlib import Path

import pytest
import yaml

from tests._lib import compose, contract, helm
from tests._lib.paths import REPO_ROOT
from tests._lib.platform import CONSOLE_BUDGET, CUSTOM_SERVICES, VMALERT_BUDGET

ENVS = REPO_ROOT / "gitops" / "envs"
COMPOSE_FILES = [REPO_ROOT / "docker-compose.yml", REPO_ROOT / "infrastructure" / "stubs" / "compose.stubs.yml"]
ENV_EXAMPLE = REPO_ROOT / ".env.example"
TF_VALUES = REPO_ROOT / "infrastructure" / "terraform" / "values"
KIND_CONFIG = REPO_ROOT / "infrastructure" / "kind" / "kind-config.yaml"
DOC = REPO_ROOT / "docs" / "architecture" / "resource-review.md"
INIT_SQL = "tests/fixtures/db/init.sql"

BEGIN = "<!-- BEGIN GENERATED TABLE (python -m tests.static.test_t042_platform_policy --write) -->"
END = "<!-- END GENERATED TABLE -->"

LAPTOP_MIB = 16 * 1024
INIT_JOB_BUDGET = (0.1, 128)  # cpu limit, memory limit MiB
CUSTOM_UID = 10001

CHART_OF_VALUES = {
    "values-data.yaml": "chronosml-data",
    "values-obs.yaml": "chronosml-obs",
    "values-mlops.yaml": "chronosml-mlops",
    "values-inference-api.yaml": "chronosml-service",
    "values-producer.yaml": "chronosml-service",
    "values-forecaster.yaml": "chronosml-service",
    "values-console.yaml": "chronosml-service",
}
PERSISTENT = ("postgres", "redpanda", "minio", "victoriametrics", "grafana")
# Compose service -> Kubernetes container with the same third-party image.
SHARED_IMAGES = {
    "redpanda": "redpanda", "postgres": "postgres", "minio": "minio", "victoriametrics": "victoriametrics",
    "vmalert": "vmalert", "grafana": "grafana", "prefect": "prefect",
    "redpanda-init": "create-topics", "minio-init": "create-buckets",
}
# Add-on replica counts that are not 1. Chart defaults checked in the chart values.yaml of the pinned
# versions: argo-rollouts 2.38.0 controller.replicas=2, chaos-mesh 2.7.0 controllerManager.replicaCount=3.
# chaosDaemon is a DaemonSet: one pod per Kind node (infrastructure/kind/kind-config.yaml).
ADDON_REPLICAS = {"argo-rollouts/controller": 2, "chaos-mesh/controllerManager": 3}
DAEMONSET_ADDONS = ("chaos-mesh/chaosDaemon",)

LONG_RUNNING_KINDS = ("Deployment", "StatefulSet", "Rollout", "DaemonSet")


# ---------------------------------------------------------------- parsing helpers
def cpu_of(value):
    value = str(value)
    return float(value[:-1]) / 1000 if value.endswith("m") else float(value)


def mib_of(value):
    value = str(value)
    for suffix, factor in (("Gi", 1024), ("Mi", 1), ("Ki", 1 / 1024)):
        if value.endswith(suffix):
            return float(value[: -len(suffix)]) * factor
    raise AssertionError("unsupported quantity %r (use Mi or Gi)" % value)


def fmt(number):
    return ("%.3f" % number).rstrip("0").rstrip(".")


def rel(path):
    return Path(path).resolve().relative_to(REPO_ROOT).as_posix()


def image_problem(image):
    """None when pinned, else a message (no tag, ':latest')."""
    name = image.rsplit("/", 1)[-1]
    if "@sha256:" in name:
        return None
    if ":" not in name:
        return "untagged image %r" % image
    if name.rsplit(":", 1)[1].lower() == "latest":
        return "':latest' image %r" % image
    return None


# ---------------------------------------------------------------- Kubernetes renders
def values_files():
    return sorted(ENVS.rglob("values-*.yaml"))


@lru_cache(maxsize=None)
def rendered(values_path, set_values=()):
    path = Path(values_path)
    chart = "infrastructure/helm/" + CHART_OF_VALUES[path.name]
    namespace = yaml.safe_load(path.read_text(encoding="utf-8"))["namespace"]
    set_files = {"postgres.initSql": INIT_SQL} if CHART_OF_VALUES[path.name] == "chronosml-data" else None
    text = helm.template(chart, path.stem.replace("values-", ""), namespace, [path],
                         set_values=dict(set_values), set_files=set_files)
    return [d for d in yaml.safe_load_all(text) if d]


def pod_spec(doc):
    if doc["kind"] in ("Deployment", "StatefulSet", "Rollout", "DaemonSet", "Job"):
        return doc["spec"]["template"]["spec"]
    return None


@lru_cache(maxsize=None)
def k8s_containers():
    """One dict per container (and init container) of every rendered workload."""
    items = []
    for path in values_files():
        assert path.name in CHART_OF_VALUES, "no chart mapping for %s: extend CHART_OF_VALUES" % rel(path)
        docs = rendered(str(path))
        max_replicas = {d["spec"]["scaleTargetRef"]["name"]: int(d["spec"]["maxReplicaCount"])
                        for d in docs if d["kind"] == "ScaledObject"}
        for doc in docs:
            pod = pod_spec(doc)
            if pod is None:
                continue
            name = doc["metadata"]["name"]
            workload_runs = doc["kind"] in LONG_RUNNING_KINDS
            replicas = 1
            if workload_runs:
                replicas = max_replicas.get(name, doc["spec"].get("replicas", 1))
            main = pod.get("containers", [])
            for container in main + pod.get("initContainers", []):
                # An init container ends before the service starts: it follows the init job rules
                # (small budget, no probes) and is not added to the running total.
                long_running = workload_runs and container in main
                items.append({
                    "id": "%s:%s/%s" % (rel(path), doc["kind"], container["name"]),
                    "service": name if long_running else container["name"],
                    "workload": name,
                    "kind": doc["kind"],
                    "long_running": long_running,
                    "replicas": replicas,
                    "pod": pod,
                    "doc": doc,
                    "container": container,
                    "source": rel(path),
                })
    assert items, "no workload rendered"
    return items


def long_running():
    return [c for c in k8s_containers() if c["long_running"]]


def init_jobs():
    return [c for c in k8s_containers() if not c["long_running"]]


def k8s_uid(item):
    security = item["container"].get("securityContext", {})
    pod_security = item["pod"].get("securityContext", {})
    return security.get("runAsUser", pod_security.get("runAsUser"))


def k8s_non_root(item):
    security = item["container"].get("securityContext", {})
    pod_security = item["pod"].get("securityContext", {})
    return bool(security.get("runAsNonRoot", pod_security.get("runAsNonRoot"))) and k8s_uid(item) not in (None, 0)


# ---------------------------------------------------------------- add-ons (Terraform values)
def kind_node_count():
    return len(yaml.safe_load(KIND_CONFIG.read_text(encoding="utf-8"))["nodes"])


def _walk(node, path, disabled, found):
    if not isinstance(node, dict):
        return
    if node.get("enabled") is False or node.get("create") is False:
        disabled = True
    if isinstance(node.get("limits"), dict) and "cpu" in node["limits"]:
        if not disabled:
            found.append((path, node))
        return
    for key, child in node.items():
        _walk(child, path + [key], disabled, found)


@lru_cache(maxsize=None)
def addon_containers():
    """One dict per enabled add-on container with resource limits (Terraform values files)."""
    items = []
    for path in sorted(TF_VALUES.glob("*.yaml")):
        addon = path.stem
        found = []
        _walk(yaml.safe_load(path.read_text(encoding="utf-8")), [], False, found)
        for keys, node in found:
            parts = [k for k in keys if k != "resources"]
            component = ".".join(parts) if parts else "controller"
            key = "%s/%s" % (addon, component)
            replicas = ADDON_REPLICAS.get(key, 1)
            if key in DAEMONSET_ADDONS:
                replicas = kind_node_count()
            items.append({
                "service": key, "replicas": replicas, "source": rel(path),
                "cpu": cpu_of(node["limits"]["cpu"]), "mem": mib_of(node["limits"]["memory"]),
                "requests": node.get("requests"),
            })
    assert items, "no add-on resources found"
    return items


# ---------------------------------------------------------------- Compose model
@lru_cache(maxsize=None)
def compose_services():
    model = compose.config(COMPOSE_FILES, ENV_EXAMPLE, profiles=["ui"])
    return model["services"], model.get("volumes", {})


def compose_limits(svc):
    resources = svc.get("deploy", {}).get("resources", {})
    limits = resources.get("limits", {})
    reservations = resources.get("reservations", {})
    return limits, reservations


def compose_mib(value):
    """Compose memory (bytes as int or string, or a '512M' style string) in MiB."""
    text = str(value).strip().lower()
    for suffix, factor in (("gb", 1024), ("g", 1024), ("mb", 1), ("m", 1), ("kb", 1 / 1024), ("k", 1 / 1024)):
        if text.endswith(suffix):
            return float(text[: -len(suffix)]) * factor
    return float(text) / 1024 / 1024


def compose_one_shot(svc):
    return svc.get("restart") == "no"


# ---------------------------------------------------------------- budget and table
def budget():
    result = {name: (cpu, mem) for name, (cpu, mem) in contract.resource_budget().items()}
    result["vmalert"] = VMALERT_BUDGET
    result["console"] = CONSOLE_BUDGET  # ADR-0021
    return result


def table_rows():
    """Rows (service, cpu limit, memory limit MiB, replicas, source) of every long-running container."""
    rows = []
    for item in long_running():
        limits = item["container"]["resources"]["limits"]
        rows.append((item["service"], cpu_of(limits["cpu"]), mib_of(limits["memory"]), item["replicas"],
                     item["source"]))
    for addon in addon_containers():
        rows.append((addon["service"], addon["cpu"], addon["mem"], addon["replicas"], addon["source"]))
    return sorted(rows, key=lambda r: (r[4], r[0]))


def totals():
    rows = table_rows()
    return sum(r[1] * r[3] for r in rows), sum(r[2] * r[3] for r in rows)


def generated_block():
    lines = [BEGIN, "",
             "| Service | CPU limit | Memory limit (MiB) | Replicas | Source file |",
             "|---|---|---|---|---|"]
    for service, cpu, mem, replicas, source in table_rows():
        lines.append("| `%s` | %s | %s | %d | `%s` |" % (service, fmt(cpu), fmt(mem), replicas, source))
    cpu_total, mem_total = totals()
    lines += ["| **Total (limit x replicas)** | **%s** | **%s** (%.2f GiB) | | |" % (
        fmt(cpu_total), fmt(mem_total), mem_total / 1024), "", END]
    return "\n".join(lines)


def doc_text():
    return DOC.read_text(encoding="utf-8").replace("\r\n", "\n")


def doc_block(text):
    start, stop = text.find(BEGIN), text.find(END)
    assert start != -1 and stop > start, "resource-review.md lacks the generated table markers"
    return text[start: stop + len(END)]


def doc_exceptions(text):
    match = re.search(r"^## Documented exceptions\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, "resource-review.md lacks the '## Documented exceptions' section"
    return set(re.findall(r"`([^`]+)`", "\n".join(
        line for line in match.group(1).splitlines() if line.startswith("- "))))


# ================================================================ tests: document
def test_every_values_file_has_a_chart_mapping():
    names = [p.name for p in values_files()]
    assert len(names) >= 7, names
    assert not [n for n in names if n not in CHART_OF_VALUES], names
    assert {"values-inference-api.yaml", "values-data.yaml", "values-obs.yaml", "values-mlops.yaml"} <= set(names)


def test_resource_review_table_is_up_to_date():
    expected = generated_block()
    actual = doc_block(doc_text())
    assert actual == expected, (
        "docs/architecture/resource-review.md is out of date. Run "
        "'python -m tests.static.test_t042_platform_policy --write'. Expected block:\n" + expected)


def test_resource_review_documents_every_exception():
    names = doc_exceptions(doc_text())
    missing = set()
    for item in k8s_containers():
        if k8s_uid(item) != CUSTOM_UID:
            missing.add(item["service"])
    services, _ = compose_services()
    missing |= {name for name, svc in services.items() if str(svc.get("user", "")) != str(CUSTOM_UID)}
    assert missing <= names, "undocumented non-%d exceptions: %s" % (CUSTOM_UID, sorted(missing - names))
    # Kubernetes Grafana stores data in an emptyDir with the shipped values (see the exception text).
    assert "grafana (Kubernetes persistence)" in names


# ================================================================ tests: Kubernetes
def test_kubernetes_renders_cover_all_workloads():
    names = {c["service"] for c in long_running()}
    expected = {"producer", "inference-api", "forecaster", "redpanda", "postgres", "minio", "mlflow", "prefect",
                "victoriametrics", "grafana", "vmalert", "console"}
    assert expected <= names, sorted(expected - names)
    assert {c["service"] for c in init_jobs()} == {"create-topics", "create-buckets", "fetch-dataset"}


def test_kubernetes_requests_and_limits_present_and_consistent():
    problems = []
    for item in k8s_containers():
        resources = item["container"].get("resources") or {}
        missing = ["%s.%s" % (kind, res) for kind in ("requests", "limits") for res in ("cpu", "memory")
                   if not resources.get(kind, {}).get(res)]
        if missing:
            problems.append("%s lacks %s" % (item["id"], ", ".join(missing)))
            continue
        if cpu_of(resources["requests"]["cpu"]) > cpu_of(resources["limits"]["cpu"]):
            problems.append("%s cpu request above limit" % item["id"])
        if mib_of(resources["requests"]["memory"]) > mib_of(resources["limits"]["memory"]):
            problems.append("%s memory request above limit" % item["id"])
    assert not problems, problems


def test_kubernetes_limits_within_contract_budget():
    allowed = budget()
    problems = []
    for item in long_running():
        name = item["service"]
        assert name in allowed, "no CONTRACT section 8 budget for %s" % name
        limits = item["container"]["resources"]["limits"]
        if cpu_of(limits["cpu"]) > allowed[name][0]:
            problems.append("%s cpu limit %s above budget %s" % (item["id"], limits["cpu"], allowed[name][0]))
        if mib_of(limits["memory"]) > allowed[name][1]:
            problems.append("%s memory limit %s above budget %s MiB" % (item["id"], limits["memory"], allowed[name][1]))
    for item in init_jobs():
        limits = item["container"]["resources"]["limits"]
        if cpu_of(limits["cpu"]) > INIT_JOB_BUDGET[0] or mib_of(limits["memory"]) > INIT_JOB_BUDGET[1]:
            problems.append("%s init job above %s CPU / %s MiB" % (item["id"], *INIT_JOB_BUDGET))
    assert not problems, problems


def test_kubernetes_probes():
    problems = []
    for item in long_running():
        for probe in ("livenessProbe", "readinessProbe"):
            spec = item["container"].get(probe)
            if not spec or not any(k in spec for k in ("httpGet", "exec", "tcpSocket", "grpc")):
                problems.append("%s lacks %s" % (item["id"], probe))
    assert not problems, problems


def test_kubernetes_images_are_pinned():
    problems = [(i["id"], image_problem(i["container"]["image"])) for i in k8s_containers()
                if image_problem(i["container"]["image"])]
    assert not problems, problems


def test_kubernetes_custom_services_run_as_non_root():
    custom = [i for i in long_running() if i["service"] in CUSTOM_SERVICES + ("mlflow",)]
    assert {i["service"] for i in custom} == set(CUSTOM_SERVICES) | {"mlflow"}
    for item in custom:
        assert k8s_non_root(item), item["id"]
        assert k8s_uid(item) == CUSTOM_UID, item["id"]
        assert item["container"]["securityContext"]["readOnlyRootFilesystem"] is True, item["id"]
        assert item["container"]["securityContext"]["allowPrivilegeEscalation"] is False, item["id"]


def test_kubernetes_every_container_is_non_root():
    assert not [i["id"] for i in k8s_containers() if not k8s_non_root(i)]


@pytest.mark.parametrize("service", ["postgres", "redpanda", "minio", "victoriametrics"])
def test_kubernetes_persistent_storage(service):
    (item,) = [i for i in long_running() if i["service"] == service]
    assert item["kind"] == "StatefulSet"
    (claim,) = item["doc"]["spec"]["volumeClaimTemplates"]
    assert claim["spec"]["resources"]["requests"]["storage"]
    mounts = [m["name"] for m in item["container"]["volumeMounts"]]
    assert claim["metadata"]["name"] in mounts


def test_kubernetes_grafana_persistence_is_supported_and_exception_documented():
    obs = str(ENVS / "local" / "values-obs.yaml")
    enabled = rendered(obs, (("grafana.persistence.enabled", "true"),))
    pvcs = [d for d in enabled if d["kind"] == "PersistentVolumeClaim"]
    assert [p["metadata"]["name"] for p in pvcs] == ["grafana-data"]
    grafana = next(d for d in enabled if d["kind"] == "Deployment" and d["metadata"]["name"] == "grafana")
    volumes = {v["name"]: v for v in grafana["spec"]["template"]["spec"]["volumes"]}
    assert volumes["data"]["persistentVolumeClaim"]["claimName"] == "grafana-data"
    # Shipped values: emptyDir. Allowed only as a documented exception (the data is provisioned from Git).
    shipped = rendered(obs)
    shipped_grafana = next(d for d in shipped if d["kind"] == "Deployment" and d["metadata"]["name"] == "grafana")
    shipped_volumes = {v["name"]: v for v in shipped_grafana["spec"]["template"]["spec"]["volumes"]}
    if "persistentVolumeClaim" not in shipped_volumes["data"]:
        assert "grafana (Kubernetes persistence)" in doc_exceptions(doc_text())


# ================================================================ tests: Terraform add-ons
def test_addon_resources_have_requests_and_limits():
    problems = []
    for addon in addon_containers():
        requests = addon["requests"] or {}
        if not requests.get("cpu") or not requests.get("memory"):
            problems.append("%s lacks requests" % addon["service"])
        elif cpu_of(requests["cpu"]) > addon["cpu"] or mib_of(requests["memory"]) > addon["mem"]:
            problems.append("%s request above limit" % addon["service"])
    assert not problems, problems
    assert {a["service"].split("/")[0] for a in addon_containers()} == {
        "argocd", "argo-rollouts", "keda", "sealed-secrets", "chaos-mesh"}


# ================================================================ tests: worst case
def test_worst_case_memory_is_below_16_gib():
    rows = table_rows()
    inference = [r for r in rows if r[0] == "inference-api" and r[4].startswith("gitops/envs/local/")]
    assert [r[3] for r in inference] == [4], inference
    _, mem_total = totals()
    assert mem_total < LAPTOP_MIB, "worst case %.0f MiB is not below %d MiB" % (mem_total, LAPTOP_MIB)


def test_compose_worst_case_memory_is_below_16_gib():
    services, _ = compose_services()
    total = sum(compose_mib(compose_limits(s)[0]["memory"]) for s in services.values())
    total += 3 * 768  # inference-api scaled to 4 replicas instead of 1
    assert total < LAPTOP_MIB, total


# ================================================================ tests: Compose
def test_compose_requests_and_limits_present_and_within_budget():
    services, _ = compose_services()
    allowed = budget()
    problems = []
    for name, svc in services.items():
        limits, reservations = compose_limits(svc)
        missing = ["%s.%s" % (kind, res) for kind, source in (("limits", limits), ("reservations", reservations))
                   for res in ("cpus", "memory") if not source.get(res)]
        if missing:
            problems.append("%s lacks deploy.resources.%s" % (name, ", ".join(missing)))
            continue
        cpu_limit, mem_limit = float(limits["cpus"]), compose_mib(limits["memory"])
        if float(reservations["cpus"]) > cpu_limit or compose_mib(reservations["memory"]) > mem_limit:
            problems.append("%s reservation above limit" % name)
        cap = INIT_JOB_BUDGET if compose_one_shot(svc) else allowed.get(name)
        assert cap, "no budget for Compose service %s" % name
        if cpu_limit > cap[0] or mem_limit > cap[1]:
            problems.append("%s limits %s CPU / %s MiB above budget %s" % (name, cpu_limit, mem_limit, cap))
    assert not problems, problems


def test_compose_healthchecks():
    services, _ = compose_services()
    problems = []
    for name, svc in services.items():
        if compose_one_shot(svc):
            continue
        check = svc.get("healthcheck") or {}
        if not check.get("test") or check.get("disable"):
            problems.append("%s lacks a healthcheck" % name)
    assert not problems, problems


def test_compose_images_are_pinned():
    services, _ = compose_services()
    problems = [(n, image_problem(s["image"])) for n, s in services.items() if image_problem(s["image"])]
    assert not problems, problems


def test_compose_and_kubernetes_use_identical_third_party_images():
    services, _ = compose_services()
    by_container = {}
    for item in k8s_containers():
        by_container.setdefault(item["container"]["name"], set()).add(item["container"]["image"])
    for compose_name, container_name in SHARED_IMAGES.items():
        image = services[compose_name]["image"]
        assert not image.startswith("chronosml/"), compose_name
        assert by_container[container_name] == {image}, (compose_name, image, by_container[container_name])
    # Every third-party Compose image is covered by the mapping.
    third_party = {n for n, s in services.items() if not s["image"].startswith("chronosml/")}
    assert third_party == set(SHARED_IMAGES), sorted(third_party ^ set(SHARED_IMAGES))


def test_compose_persistent_storage():
    services, volumes = compose_services()
    for name in PERSISTENT:
        named = [v for v in services[name].get("volumes", []) if v.get("type") == "volume" and not v.get("read_only")]
        assert named, "%s has no writable named volume" % name
        assert all(v["source"] in volumes for v in named), name


def test_compose_custom_services_run_as_non_root():
    services, _ = compose_services()
    for name in CUSTOM_SERVICES + ("mlflow", "prefect"):
        svc = services[name]
        assert str(svc.get("user")) == str(CUSTOM_UID), name
        assert svc.get("read_only") is True, name
        assert "ALL" in svc.get("cap_drop", []), name
        assert not svc.get("privileged"), name


# ================================================================ regeneration
def _write():
    text = doc_text()
    start, stop = text.find(BEGIN), text.find(END)
    assert start != -1 and stop > start, "markers missing"
    DOC.write_text(text[:start] + generated_block() + text[stop + len(END):], encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if "--write" in sys.argv[1:]:
        _write()
        print("updated", rel(DOC))
    else:
        print(generated_block())
