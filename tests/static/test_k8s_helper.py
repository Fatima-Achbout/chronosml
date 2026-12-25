"""The kubeconform helper works without network and never hides a problem in a manifest."""
import json

from tests._lib import k8s, tools, update_schemas

SERVICE = """apiVersion: v1
kind: Service
metadata: {name: demo}
spec:
  ports: [{port: 80}]
"""


def test_schemas_match_the_list_of_the_refresh_script():
    found = {p.relative_to(k8s.SCHEMAS).with_suffix("").as_posix() for p in k8s.SCHEMAS.rglob("*.json")}
    expected = {"kubernetes/" + k for k in update_schemas.KUBERNETES_KINDS}
    expected |= {"crds/" + k for k in update_schemas.CATALOG_KINDS}
    expected |= {"crds/chaos-mesh.org/%s_v1alpha1" % k.lower() for k in update_schemas.CHAOS_MESH_KINDS}
    assert found == expected
    for path in k8s.SCHEMAS.rglob("*.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["type"] == "object", path.name


def test_the_container_has_no_network(monkeypatch):
    seen = {}
    monkeypatch.setattr(k8s.tools, "docker_run", lambda *a, **k: seen.update(k))
    k8s.kubeconform(SERVICE)
    assert seen["network"] == "none"


def test_valid_wrong_and_unknown_manifests():
    tools.require_docker()
    assert k8s.kubeconform(SERVICE).returncode == 0
    wrong = k8s.kubeconform(SERVICE + "  extra: 1\n")
    assert wrong.returncode != 0 and "Invalid: 1" in wrong.stdout, wrong.stdout
    unknown = k8s.kubeconform(SERVICE.replace("kind: Service", "kind: Unknown"))
    assert unknown.returncode != 0 and "could not find schema" in unknown.stdout, unknown.stdout


def test_removing_descriptions_keeps_a_property_with_that_name():
    schema = {"description": "help", "properties": {"description": {"type": "string", "description": "help"}}}
    assert update_schemas.without_descriptions(schema) == {"properties": {"description": {"type": "string"}}}
