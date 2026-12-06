"""T-018: Terraform platform add-ons (static checks only, no cluster)."""
import re

import pytest
import yaml

from tests._lib import terraform, tools
from tests._lib.paths import REPO_ROOT

MODULE = REPO_ROOT / "infrastructure" / "terraform"
VALUES = MODULE / "values"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "kind-cluster.md"

ADDONS = {
    "argocd": {"values": "argocd.yaml", "namespace": "argocd", "var": "enable_argocd", "row": "ArgoCD"},
    "argo_rollouts": {"values": "argo-rollouts.yaml", "namespace": "argo-rollouts", "var": "enable_argo_rollouts", "row": "Argo Rollouts"},
    "keda": {"values": "keda.yaml", "namespace": "keda", "var": "enable_keda", "row": "KEDA"},
    "sealed_secrets": {"values": "sealed-secrets.yaml", "namespace": "kube-system", "var": "enable_sealed_secrets", "row": "Sealed Secrets"},
    "chaos_mesh": {"values": "chaos-mesh.yaml", "namespace": "chaos-mesh", "var": "enable_chaos_mesh", "row": "Chaos Mesh"},
}
CONTRACT_TOTAL_MIB = 8.6 * 1024
VMALERT_MIB = 128
LIMIT_MIB = 16 * 1024


def _addons_tf():
    return (MODULE / "addons.tf").read_text(encoding="utf-8")


def _releases():
    text = _addons_tf()
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r'resource "helm_release" "(\w+)" \{(.*?)\n\}', text, re.S)
    }


def _load(name):
    return yaml.safe_load((VALUES / name).read_text(encoding="utf-8"))


def _resources_blocks(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else key
            if key == "resources" and isinstance(value, dict):
                if "requests" in value or "limits" in value:
                    yield here, value
                else:
                    # per-component sub-blocks (e.g. KEDA resources.operator)
                    for sub, block in value.items():
                        yield f"{here}.{sub}", block
            else:
                yield from _resources_blocks(value, here)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from _resources_blocks(item, f"{path}[{i}]")


# Resource key paths read by the pinned charts (argo-cd 7.7.11, argo-rollouts 2.38.0,
# keda 2.16.1, sealed-secrets 2.17.1, chaos-mesh 2.7.0). Keys elsewhere are ignored by Helm.
EXPECTED_PATHS = {
    "argocd.yaml": {
        "controller.resources", "server.resources", "repoServer.resources",
        "applicationSet.resources", "redis.resources", "redisSecretInit.resources",
    },
    "argo-rollouts.yaml": {"controller.resources", "dashboard.resources"},
    "keda.yaml": {"resources.operator", "resources.metricServer", "resources.webhooks"},
    "sealed-secrets.yaml": {"resources"},
    "chaos-mesh.yaml": {
        "chaosDaemon.resources", "controllerManager.resources", "dashboard.resources",
    },
}


def _mib(value):
    m = re.fullmatch(r"(\d+)(Mi|Gi)", str(value))
    assert m, value
    return int(m.group(1)) * (1024 if m.group(2) == "Gi" else 1)


def _millicpu(value):
    m = re.fullmatch(r"(\d+)m", str(value))
    assert m, value
    return int(m.group(1))


def _limits(name):
    mem = cpu = 0
    for _, block in _resources_blocks(_load(name)):
        mem += _mib(block["limits"]["memory"])
        cpu += _millicpu(block["limits"]["cpu"])
    return cpu, mem


@pytest.fixture(scope="module")
def results():
    tools.require_docker()
    return terraform.validate(MODULE)


@pytest.mark.parametrize("step", ["fmt", "init", "validate"])
def test_terraform_step_passes(results, step):
    assert step in results, f"step {step} did not run: {list(results)}"
    res = results[step]
    assert res.returncode == 0, res.stdout + res.stderr


def test_helm_provider_pinned():
    text = (MODULE / "versions.tf").read_text(encoding="utf-8")
    m = re.search(r'source\s*=\s*"hashicorp/helm"\s*version\s*=\s*"([^"]+)"', text)
    assert m
    assert re.fullmatch(r"~>\s*\d+\.\d+(\.\d+)?", m.group(1)), m.group(1)


def test_every_helm_release_has_version_and_namespace():
    releases = _releases()
    assert sorted(releases) == sorted(ADDONS)
    for name, body in releases.items():
        version = re.search(r'^\s*version\s*=\s*"(\d+\.\d+\.\d+)"', body, re.M)
        assert version, f"{name}: pinned version missing"
        ns = re.search(r'^\s*namespace\s*=\s*"([^"]+)"', body, re.M)
        assert ns, f"{name}: namespace missing"
        assert ns.group(1) == ADDONS[name]["namespace"]
        assert f'values/{ADDONS[name]["values"]}' in body
    namespaces = [re.search(r'^\s*namespace\s*=\s*"([^"]+)"', b, re.M).group(1) for b in releases.values()]
    assert len(set(namespaces)) == len(namespaces), "each add-on needs its own namespace"


def test_enable_toggles():
    variables = (MODULE / "variables.tf").read_text(encoding="utf-8")
    releases = _releases()
    for name, info in ADDONS.items():
        m = re.search(r'variable "%s" \{(.*?)\n\}' % info["var"], variables, re.S)
        assert m, info["var"]
        assert "type        = bool" in m.group(1)
        default = re.search(r"default\s*=\s*(true|false)", m.group(1)).group(1)
        assert default == ("false" if name == "chaos_mesh" else "true"), name
        assert f"count = var.{info['var']} ? 1 : 0" in releases[name]


@pytest.mark.parametrize("name", [a["values"] for a in ADDONS.values()])
def test_values_resources_complete(name):
    data = _load(name)
    assert isinstance(data, dict)
    blocks = list(_resources_blocks(data))
    assert blocks, f"{name}: no resources block"
    assert {p for p, _ in blocks} == EXPECTED_PATHS[name], f"{name}: resources not at chart key paths"
    for path, block in blocks:
        for section in ("requests", "limits"):
            assert section in block, f"{name}:{path} missing {section}"
            for res in ("cpu", "memory"):
                assert block[section].get(res), f"{name}:{path}.{section}.{res} missing"
        assert _mib(block["requests"]["memory"]) <= _mib(block["limits"]["memory"]), path
        assert _millicpu(block["requests"]["cpu"]) <= _millicpu(block["limits"]["cpu"]), path


def test_expected_paths_cover_all_values_files():
    assert sorted(EXPECTED_PATHS) == sorted(a["values"] for a in ADDONS.values())
    keda = _load("keda.yaml")
    assert sorted(keda) == ["prometheus", "resources"], "KEDA values: only resources and prometheus"
    assert keda["prometheus"] == {"operator": {"enabled": True, "port": 8080}}
    assert sorted(keda["resources"]) == ["metricServer", "operator", "webhooks"]


def test_argocd_and_rollouts_unneeded_parts_disabled():
    argocd = _load("argocd.yaml")
    assert argocd["dex"]["enabled"] is False
    assert argocd["notifications"]["enabled"] is False
    assert _load("argo-rollouts.yaml")["dashboard"]["enabled"] is False


def test_chaos_mesh_values():
    data = _load("chaos-mesh.yaml")
    assert data["controllerManager"]["enableFilterNamespace"] is True
    assert data["chaosDaemon"]["runtime"] == "containerd"
    assert data["chaosDaemon"]["socketPath"] == "/run/containerd/containerd.sock"


def _runbook_rows():
    rows = {}
    for line in RUNBOOK.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 2:
            rows[cells[0]] = cells[1]
    return rows


def test_memory_budget_below_16_gib_and_runbook_matches():
    total_cpu = total_mem = 0
    rows = _runbook_rows()
    for info in ADDONS.values():
        cpu, mem = _limits(info["values"])
        label = next(k for k in rows if k.startswith(info["row"]))
        assert f"CPU limit {cpu}m" in rows[label], (label, cpu, rows[label])
        assert f"memory limit {mem} MiB" in rows[label], (label, mem, rows[label])
        total_cpu += cpu
        total_mem += mem
    total_row = rows["Add-ons total"]
    assert f"CPU limit {total_cpu}m" in total_row, total_row
    assert f"memory limit {total_mem} MiB" in total_row, total_row
    vmalert = next(v for k, v in rows.items() if k.startswith("vmalert"))
    assert f"memory limit {VMALERT_MIB} MiB" in vmalert
    assert total_mem + CONTRACT_TOTAL_MIB + VMALERT_MIB < LIMIT_MIB
