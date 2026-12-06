"""T-016: Kind config, namespaces, kind.ps1 and cluster runbook (static checks only)."""
import re

import yaml

from tests._lib import contract, k8s, platform as plat, pwsh, tools
from tests._lib.paths import REPO_ROOT

KIND_CONFIG = REPO_ROOT / "infrastructure" / "kind" / "kind-config.yaml"
NAMESPACES = REPO_ROOT / "infrastructure" / "k8s" / "namespaces" / "namespaces.yaml"
SCRIPT = REPO_ROOT / "infrastructure" / "scripts" / "kind.ps1"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "kind-cluster.md"

PART_OF = "app.kubernetes.io/part-of"
PSA = "pod-security.kubernetes.io/enforce"
RESTRICTED = {"chronosml-app", "chronosml-test"}


def _namespaces():
    docs = [d for d in yaml.safe_load_all(NAMESPACES.read_text(encoding="utf-8")) if d]
    assert all(d["kind"] == "Namespace" and d["apiVersion"] == "v1" for d in docs)
    return {d["metadata"]["name"]: d["metadata"].get("labels", {}) for d in docs}


def test_namespaces_pass_kubeconform():
    tools.require_docker()
    res = k8s.kubeconform(NAMESPACES.relative_to(REPO_ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Valid: 5" in res.stdout and "Invalid: 0" in res.stdout, res.stdout


def test_kubeconform_rejects_invalid_manifest():
    tools.require_docker()
    bad = "apiVersion: v1\nkind: Namespace\nmetadata:\n  name: x\nunknownField: 1\n"
    assert k8s.kubeconform(bad).returncode != 0


def test_namespace_names_and_labels():
    found = _namespaces()
    assert sorted(found) == sorted(contract.namespaces() + [plat.TEST_NAMESPACE])
    for name, labels in found.items():
        assert labels.get(PART_OF) == "chronosml", name
        assert labels.get(PSA) == ("restricted" if name in RESTRICTED else "baseline"), name
    assert found[plat.TEST_NAMESPACE].get("chronosml.io/environment") == "test"
    for name, labels in found.items():
        if name != plat.TEST_NAMESPACE:
            assert "chronosml.io/environment" not in labels, name


def test_kind_config():
    cfg = yaml.safe_load(KIND_CONFIG.read_text(encoding="utf-8"))
    assert cfg["apiVersion"] == "kind.x-k8s.io/v1alpha4"
    assert cfg["kind"] == "Cluster"
    assert cfg["name"] == "chronosml"
    nodes = cfg["nodes"]
    assert [n["role"] for n in nodes] == ["control-plane", "worker"]
    for node in nodes:
        image = node["image"]
        assert re.fullmatch(r"kindest/node:v1\.30\.\d+", image), image
        assert "latest" not in image


def test_kind_script_parses():
    assert pwsh.parse_ok(SCRIPT) == []


def test_kind_script_dry_run_create():
    res = pwsh.run_ps(SCRIPT, ["-Action", "create", "-DryRun"])
    assert res.returncode == 0, res.stdout + res.stderr
    assert "kind create cluster" in res.stdout
    assert "infrastructure/kind/kind-config.yaml" in res.stdout
    assert "kubectl" in res.stdout and "infrastructure/k8s/namespaces/namespaces.yaml" in res.stdout


def test_kind_script_dry_run_delete_and_status():
    res = pwsh.run_ps(SCRIPT, ["-Action", "delete", "-DryRun"])
    assert res.returncode == 0 and "kind delete cluster --name chronosml" in res.stdout
    res = pwsh.run_ps(SCRIPT, ["-Action", "status", "-DryRun"])
    assert res.returncode == 0 and "get nodes" in res.stdout


def test_runbook_headings():
    text = RUNBOOK.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.M)
    for required in ("Prerequisites", "Resource requirements", "Create", "Verify",
                     "Delete", "Troubleshooting", "Evidence"):
        assert required in headings, required
