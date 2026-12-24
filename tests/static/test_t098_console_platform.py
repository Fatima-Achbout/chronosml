"""T-098: the console in Compose, in the Helm chart and in CI (ADR-0021, not in CONTRACT section 1 yet)."""
import pytest
import yaml

from tests._lib import compose, helm, k8s, tools
from tests._lib import platform as plat
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-service"
VALUES = "gitops/envs/local/values-console.yaml"
MIB = 1024 * 1024


@pytest.fixture(scope="module")
def service():
    tools.require_docker()
    model = compose.config([REPO_ROOT / "docker-compose.yml"], REPO_ROOT / ".env.example", profiles=["ui"])
    return model["services"]["console"]


@pytest.fixture(scope="module")
def rendered():
    return helm.template(CHART, "console", plat.NS_APP, [VALUES])


def test_compose_service(service):
    assert service["profiles"] == ["ui"]
    assert [(p["host_ip"], int(p["target"]), int(p["published"])) for p in service["ports"]] == [
        ("127.0.0.1", plat.CONSOLE_PORT, plat.CONSOLE_PORT)]
    limits = service["deploy"]["resources"]["limits"]
    assert (float(limits["cpus"]), int(limits["memory"])) == (plat.CONSOLE_BUDGET[0], plat.CONSOLE_BUDGET[1] * MIB)
    assert str(service["user"]) == "10001" and service["read_only"] is True and service["cap_drop"] == ["ALL"]
    assert ":%d/health" % plat.CONSOLE_PORT in " ".join(service["healthcheck"]["test"])
    assert service["logging"]["driver"] == "json-file"


def test_kubernetes_objects(rendered):
    result = k8s.kubeconform(rendered, crds=True)
    assert result.returncode == 0, result.stdout + result.stderr
    docs = {d["kind"]: d for d in yaml.safe_load_all(rendered) if d}
    assert sorted(docs) == ["ConfigMap", "Deployment", "Service", "ServiceAccount"]
    assert docs["Service"]["spec"].get("type", "ClusterIP") == "ClusterIP"  # no login: never exposed outside the cluster
    pod = docs["Deployment"]["spec"]["template"]["spec"]
    box = pod["containers"][0]
    assert box["readinessProbe"]["httpGet"] == {"path": "/ready", "port": plat.CONSOLE_PORT}
    assert box["resources"]["limits"] == {"cpu": "250m", "memory": "256Mi"}
    assert box["securityContext"]["readOnlyRootFilesystem"] is True
    assert [e["secretRef"]["name"] for e in box["envFrom"] if "secretRef" in e] == ["chronosml-postgres"]
    assert not {"POSTGRES_USER", "POSTGRES_PASSWORD"} & set(docs["ConfigMap"]["data"])


def test_image_is_built_scanned_and_deployed_by_ci():
    text = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"]
    for job in ("build", "trivy"):
        assert "console" in jobs[job]["strategy"]["matrix"]["service"], job
    assert "for svc in producer inference-api forecaster console;" in text
