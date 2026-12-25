"""Refresh the Kubernetes schemas kept in tests/_lib/schemas.

Usage, from the repository root: python -m tests._lib.update_schemas

The tests validate manifests with these files and never download a schema, so an outage of
raw.githubusercontent.com cannot fail them. When a manifest uses a new kind, kubeconform reports
"could not find schema": add the kind below, run this script and commit the result.
"""
import json
import urllib.request

import yaml

from tests._lib.k8s import KUBERNETES_VERSION, SCHEMAS

RAW = "https://raw.githubusercontent.com/"
KUBERNETES = RAW + "yannh/kubernetes-json-schema/d1c4696e4196b30341bd6831f1eaead0585ce936/v" + KUBERNETES_VERSION + "-standalone-strict/"
CRDS_CATALOG = RAW + "datreeio/CRDs-catalog/949aa8790a8382b195262b7b0655f7c91989fb62/"
# The catalog has no Chaos Mesh entry: these come from the CRDs of the release Terraform installs (addons.tf).
CHAOS_MESH_VERSION = "2.7.0"
CHAOS_MESH_CRDS = RAW + "chaos-mesh/chaos-mesh/v" + CHAOS_MESH_VERSION + "/manifests/crd.yaml"

KUBERNETES_KINDS = (
    "clusterrole-rbac-v1", "clusterrolebinding-rbac-v1", "configmap-v1", "deployment-apps-v1", "job-batch-v1",
    "namespace-v1", "service-v1", "serviceaccount-v1", "statefulset-apps-v1",
)
CATALOG_KINDS = (
    "argoproj.io/analysistemplate_v1alpha1", "argoproj.io/application_v1alpha1", "argoproj.io/appproject_v1alpha1",
    "argoproj.io/rollout_v1alpha1", "keda.sh/scaledobject_v1alpha1",
)
CHAOS_MESH_KINDS = ("NetworkChaos", "PodChaos")


def download(url):
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read().decode("utf-8")


def without_descriptions(node):
    """Drop the help texts, which validation ignores. A property called "description" is an object and stays."""
    if isinstance(node, dict):
        return {k: without_descriptions(v) for k, v in node.items() if not (k == "description" and isinstance(v, str))}
    return [without_descriptions(v) for v in node] if isinstance(node, list) else node


def strict(node):
    """Close every object that lists properties, as openapi2jsonschema does for the CRDs-catalog."""
    if isinstance(node, dict):
        if ("properties" in node and "additionalProperties" not in node
                and not node.get("x-kubernetes-preserve-unknown-fields")):
            node["additionalProperties"] = False
        for value in node.values():
            strict(value)
    elif isinstance(node, list):
        for item in node:
            strict(item)
    return node


def write(name, schema):
    path = SCHEMAS / (name + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(without_descriptions(schema), separators=(",", ":"), sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def main():
    for kind in KUBERNETES_KINDS:
        write("kubernetes/" + kind, json.loads(download(KUBERNETES + kind + ".json")))
    for kind in CATALOG_KINDS:
        write("crds/" + kind, json.loads(download(CRDS_CATALOG + kind + ".json")))
    for crd in yaml.safe_load_all(download(CHAOS_MESH_CRDS)):
        if crd and crd["kind"] == "CustomResourceDefinition" and crd["spec"]["names"]["kind"] in CHAOS_MESH_KINDS:
            for version in crd["spec"]["versions"]:
                name = "crds/chaos-mesh.org/%s_%s" % (crd["spec"]["names"]["singular"], version["name"])
                write(name, strict(version["schema"]["openAPIV3Schema"]))


if __name__ == "__main__":
    main()
