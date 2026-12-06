"""T-037: Chaos Mesh experiments bounded to chronosml-test (static checks only).

Real runs need a cluster with Chaos Mesh and are manual (docs/runbooks/chaos.md).
"""
import json
import re
import urllib.request

import pytest
import yaml

from tests._lib import helm, k8s, tools
from tests._lib.paths import REPO_ROOT
from tests._lib.yamlutil import load_all

CHAOS_DIR = REPO_ROOT / "infrastructure" / "chaos"
NAMESPACES_YAML = REPO_ROOT / "infrastructure" / "k8s" / "namespaces" / "namespaces.yaml"
NAMESPACES_TF = REPO_ROOT / "infrastructure" / "terraform" / "namespaces.tf"
TEST_VALUES = "gitops/envs/test/values-inference-api.yaml"
CHART = "infrastructure/helm/chronosml-service"
NS = "chronosml-test"
INJECT = "chaos-mesh.org/inject"
MAX_SECONDS = 600
ALLOWED_KINDS = {"NetworkChaos", "PodChaos"}
# Pinned to the chaos-mesh chart version in infrastructure/terraform/addons.tf.
CHAOS_MESH_VERSION = "2.7.0"
CHAOS_MESH_CRDS = ("https://raw.githubusercontent.com/chaos-mesh/chaos-mesh/"
                   f"v{CHAOS_MESH_VERSION}/manifests/crd.yaml")
UNITS = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0}


def go_seconds(text):
    """Parse a Go duration such as '5m', '1h30m' or '1.5s' into seconds."""
    text = str(text)
    assert re.fullmatch(r"(\d+(\.\d+)?(ns|us|\u00b5s|ms|s|m|h))+", text), f"bad Go duration {text!r}"
    return sum(float(n) * UNITS[u] for n, u in
               re.findall(r"(\d+(?:\.\d+)?)(ns|us|\u00b5s|ms|s|m|h)", text))


def manifests():
    files = sorted(CHAOS_DIR.glob("*.yaml"))
    assert [f.name for f in files] == ["network-delay.yaml", "pod-kill.yaml"]
    return [(f, d) for f in files for d in load_all(f)]


def by_kind(kind):
    found = [d for _, d in manifests() if d["kind"] == kind]
    assert len(found) == 1, kind
    return found[0]


def test_go_duration_parser():
    assert go_seconds("5m") == 300
    assert go_seconds("1h30m") == 5400
    assert go_seconds("500ms") == pytest.approx(0.5)
    with pytest.raises(AssertionError):
        go_seconds("5 minutes")


def _strict(node):
    """Close every object that lists properties, as openapi2jsonschema does for the CRDs-catalog."""
    if isinstance(node, dict):
        if ("properties" in node and "additionalProperties" not in node
                and not node.get("x-kubernetes-preserve-unknown-fields")):
            node["additionalProperties"] = False
        for value in node.values():
            _strict(value)
    elif isinstance(node, list):
        for item in node:
            _strict(item)
    return node


def _chaos_mesh_schemas(target):
    """Write kubeconform JSON schemas for the Chaos Mesh CRDs of the pinned chart version.

    The datreeio CRDs-catalog (k8s.CRD_SCHEMA_LOCATION) has no chaos-mesh.org entry, so the
    schemas come from the CRDs of the same release Terraform installs (addons.tf, 2.7.0).
    """
    with urllib.request.urlopen(CHAOS_MESH_CRDS, timeout=120) as resp:
        crds = [d for d in yaml.safe_load_all(resp.read().decode("utf-8")) if d]
    written = set()
    for crd in crds:
        if crd.get("kind") != "CustomResourceDefinition":
            continue
        kind = crd["spec"]["names"]["kind"]
        for version in crd["spec"]["versions"]:
            schema = _strict(version["schema"]["openAPIV3Schema"])
            name = f"{kind.lower()}_{version['name']}.json"
            (target / name).write_text(json.dumps(schema), encoding="utf-8")
            written.add(kind)
    assert ALLOWED_KINDS <= written, written
    return target


def test_chaos_manifests_pass_kubeconform_with_crds(tmp_path):
    tools.require_docker()
    # Same flags as k8s.kubeconform(..., crds=True) plus the Chaos Mesh schema directory.
    schemas = _chaos_mesh_schemas(tmp_path)
    args = ["-strict", "-summary", "-kubernetes-version", k8s.KUBERNETES_VERSION,
            "-schema-location", "default", "-schema-location", k8s.CRD_SCHEMA_LOCATION,
            "-schema-location", "/schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"]
    targets = ["/repo/" + f.relative_to(REPO_ROOT).as_posix() for f in sorted(CHAOS_DIR.glob("*.yaml"))]
    res = tools.docker_run("kubeconform", args + targets,
                           mounts=[(REPO_ROOT, "/repo", "ro"), (schemas, "/schemas", "ro")])
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Valid: 2" in res.stdout and "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout
    assert "Skipped: 0" in res.stdout, res.stdout
    bad = yaml.safe_load((CHAOS_DIR / "pod-kill.yaml").read_text(encoding="utf-8"))
    bad["spec"]["unknownField"] = 1
    res = tools.docker_run("kubeconform", args + ["-"], stdin=yaml.safe_dump(bad),
                           mounts=[(REPO_ROOT, "/repo", "ro"), (schemas, "/schemas", "ro")])
    assert res.returncode != 0, "schemas must reject unknown fields"


def test_crd_version_matches_terraform():
    text = (REPO_ROOT / "infrastructure" / "terraform" / "addons.tf").read_text(encoding="utf-8")
    body = re.search(r'resource "helm_release" "chaos_mesh" \{(.*?)\n\}', text, re.S).group(1)
    assert re.search(r'^\s*version\s*=\s*"%s"' % re.escape(CHAOS_MESH_VERSION), body, re.M)


def test_kinds_limited():
    kinds = [d["kind"] for _, d in manifests()]
    assert sorted(kinds) == ["NetworkChaos", "PodChaos"]
    assert set(kinds) <= ALLOWED_KINDS
    for _, d in manifests():
        assert d["apiVersion"] == "chaos-mesh.org/v1alpha1"


def test_every_object_bound_to_test_namespace():
    for f, d in manifests():
        assert d["metadata"]["namespace"] == NS, f.name
        selector = d["spec"]["selector"]
        assert selector["namespaces"] == [NS], f.name
        assert selector["labelSelectors"] == {"app": "inference-api"}, f.name
        assert set(selector) <= {"namespaces", "labelSelectors"}, f.name


def test_no_other_namespace_mentioned_in_manifests():
    for f in CHAOS_DIR.glob("*.yaml"):
        names = set(re.findall(r"chronosml-[a-z]+", f.read_text(encoding="utf-8")))
        assert names == {NS}, (f.name, names)


def test_durations_bounded():
    for f, d in manifests():
        spec = d["spec"]
        if d["kind"] == "PodChaos" and spec["action"] == "pod-kill":
            assert spec["mode"] == "one", f.name
            continue
        assert "duration" in spec, f"{f.name}: duration required"
        assert 0 < go_seconds(spec["duration"]) <= MAX_SECONDS, f.name


def test_network_delay_parameters():
    spec = by_kind("NetworkChaos")["spec"]
    assert spec["action"] == "delay"
    assert spec["delay"] == {"latency": "50ms", "jitter": "10ms"}
    assert spec["mode"] == "fixed-percent"
    assert str(spec["value"]) == "50"
    assert spec["duration"] == "5m"


def test_pod_kill_parameters():
    spec = by_kind("PodChaos")["spec"]
    assert spec["action"] == "pod-kill"
    assert spec["mode"] == "one"


def test_no_schedule_or_workflow_files():
    allowed = {"network-delay.yaml", "pod-kill.yaml", "README.md"}
    assert {p.name for p in CHAOS_DIR.iterdir()} == allowed
    text = "".join(f.read_text(encoding="utf-8") for f in CHAOS_DIR.glob("*.yaml"))
    assert not re.search(r"^kind:\s*(Schedule|Workflow)\b", text, re.M)


def test_readme_lists_experiments():
    text = (CHAOS_DIR / "README.md").read_text(encoding="utf-8")
    for needle in ("network-delay.yaml", "pod-kill.yaml", "Hypothesis", "Blast radius",
                   "kubectl delete -f infrastructure/chaos/network-delay.yaml",
                   "kubectl delete -f infrastructure/chaos/pod-kill.yaml"):
        assert needle in text, needle


def test_inject_annotation_only_on_test_namespace_yaml():
    docs = load_all(NAMESPACES_YAML)
    annotated = {d["metadata"]["name"]: d["metadata"].get("annotations", {}).get(INJECT) for d in docs}
    assert annotated.pop(NS) == "enabled"
    assert all(v is None for v in annotated.values()), annotated
    assert len(annotated) == 4
    for d in docs:
        assert INJECT not in d["metadata"].get("labels", {})


def test_inject_annotation_only_on_test_namespace_hcl():
    text = NAMESPACES_TF.read_text(encoding="utf-8")
    assert text.count(INJECT) == 1, "annotation key must appear once"
    assert re.search(r'chaos_namespace\s*=\s*"%s"' % NS, text)
    assert re.search(r'chaos_inject_annotation\s*=\s*"%s"' % re.escape(INJECT), text)
    assert re.search(r"each\.key\s*==\s*local\.chaos_namespace\s*\?\s*\{\s*\(local\.chaos_inject_annotation\)\s*=\s*\"enabled\"\s*\}\s*:\s*\{\}", text)
    assert text.count("annotations") == 1
    for other in ("chronosml-app", "chronosml-data", "chronosml-mlops", "chronosml-obs"):
        assert not re.search(r'chaos_namespace\s*=\s*"%s"' % other, text)


def test_test_values_render_into_test_namespace():
    tools.require_docker()
    values = yaml.safe_load((REPO_ROOT / TEST_VALUES).read_text(encoding="utf-8"))
    assert values["namespace"] == NS
    assert values["replicaCount"] == 2
    assert values["rollout"]["enabled"] is False and values["keda"]["enabled"] is False
    local = yaml.safe_load((REPO_ROOT / "gitops/envs/local/values-inference-api.yaml").read_text(encoding="utf-8"))
    assert values["image"] == local["image"]
    rendered = helm.template(CHART, "inference-api", NS, [TEST_VALUES])
    docs = [d for d in yaml.safe_load_all(rendered) if d]
    kinds = [d["kind"] for d in docs]
    assert "Deployment" in kinds and "Rollout" not in kinds and "ScaledObject" not in kinds
    for d in docs:
        assert d["metadata"]["namespace"] == NS, d["kind"]
    dep = next(d for d in docs if d["kind"] == "Deployment")
    assert dep["spec"]["replicas"] == 2
    assert dep["spec"]["selector"]["matchLabels"]["app"] == "inference-api"
    assert dep["spec"]["template"]["metadata"]["labels"]["app"] == "inference-api"
    res = k8s.kubeconform(rendered, crds=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout


def test_runbook_sections():
    text = (REPO_ROOT / "docs" / "runbooks" / "chaos.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.M)
    for required in ("Prerequisites", "Steady-state checks", "Run", "Observe", "Abort",
                     "Recovery verification", "Evidence capture"):
        assert required in headings, required
    for needle in ("enable_chaos_mesh=true", "kubectl get networkchaos", "kubectl delete -f",
                   "docs/evidence/chaos-experiment-report.md", "never fill", "Grafana"):
        assert needle.lower() in text.lower() or needle in text, needle
