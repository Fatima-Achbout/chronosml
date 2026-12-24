"""T-017: Terraform module for the Kind cluster and namespaces (static checks only)."""
import re
import subprocess

import pytest
import yaml

from tests._lib import terraform, tools
from tests._lib.paths import REPO_ROOT

MODULE = REPO_ROOT / "infrastructure" / "terraform"
NAMESPACES_YAML = REPO_ROOT / "infrastructure" / "k8s" / "namespaces" / "namespaces.yaml"
KIND_CONFIG = REPO_ROOT / "infrastructure" / "kind" / "kind-config.yaml"


def _read(name):
    return (MODULE / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def results():
    tools.require_docker()
    return terraform.validate(MODULE)


@pytest.mark.parametrize("step", ["fmt", "init", "validate"])
def test_terraform_step_passes(results, step):
    assert step in results, f"step {step} did not run: {list(results)}"
    res = results[step]
    assert res.returncode == 0, res.stdout + res.stderr


def test_provider_versions_pinned():
    text = _read("versions.tf")
    assert re.search(r'required_version\s*=\s*">=\s*1\.6"', text)
    for source in ("tehcyx/kind", "hashicorp/kubernetes"):
        m = re.search(r'source\s*=\s*"%s"\s*version\s*=\s*"([^"]+)"' % re.escape(source), text)
        assert m, source
        assert re.fullmatch(r"~>\s*\d+\.\d+(\.\d+)?", m.group(1)), m.group(1)


def test_namespaces_match_yaml():
    docs = [d for d in yaml.safe_load_all(NAMESPACES_YAML.read_text(encoding="utf-8")) if d]
    expected = {d["metadata"]["name"]: d["metadata"]["labels"] for d in docs}
    text = _read("namespaces.tf")
    block = re.search(r"namespaces\s*=\s*\{(.*?)\n  \}\n\}", text, re.S).group(1)
    found = {}
    for m in re.finditer(r'"(chronosml-[a-z]+)"\s*=\s*\{(.*?)\n    \}', block, re.S):
        found[m.group(1)] = dict(re.findall(r'"([^"]+)"\s*=\s*"([^"]+)"', m.group(2)))
    assert sorted(found) == sorted(expected)
    common = dict(re.findall(r'\{\s*"([^"]+)"\s*=\s*"([^"]+)"\s*\}', text))
    for name, labels in expected.items():
        assert {**common, **found[name]} == labels, name


def test_node_image_matches_kind_config():
    m = re.search(r'variable "node_image".*?default\s*=\s*"([^"]+)"', _read("variables.tf"), re.S)
    assert m
    cfg = yaml.safe_load(KIND_CONFIG.read_text(encoding="utf-8"))
    assert {n["image"] for n in cfg["nodes"]} == {m.group(1)}
    m2 = re.search(r'variable "cluster_name".*?default\s*=\s*"([^"]+)"', _read("variables.tf"), re.S)
    assert m2.group(1) == cfg["name"]
    main = _read("main.tf")
    assert main.count("role  =") == len(cfg["nodes"])
    assert "wait_for_ready  = true" in main


def test_gitignore_and_outputs():
    ignore = _read(".gitignore")
    for entry in (".terraform/", "*.tfstate*", "crash.log"):
        assert entry in ignore.splitlines(), entry
    assert 'output "kubeconfig_path"' in _read("outputs.tf")
    assert 'output "cluster_endpoint"' in _read("outputs.tf")


def test_no_state_or_terraform_dir_in_repo(results):
    # A deployed cluster leaves its state in the working copy: it must be ignored, never committed.
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                         cwd=str(REPO_ROOT), capture_output=True, text=True, check=True).stdout
    assert not [f for f in out.splitlines() if ".tfstate" in f or ".terraform/" in f]
