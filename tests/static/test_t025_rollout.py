"""T-025: Argo Rollouts canary with VictoriaMetrics analysis for inference-api (static checks only).

Live canary and abort behaviour needs a cluster and is verified manually (release runbook).
"""
import re
from functools import lru_cache

import pytest
import yaml

from tests._lib import contract, helm, k8s
from tests._lib.paths import REPO_ROOT

CHART = "infrastructure/helm/chronosml-service"
NAMESPACE = "chronosml-app"
VALUES = "gitops/envs/local/values-inference-api.yaml"
TEMPLATE_NAME = "chronosml-canary-health"
VM_ADDRESS = "http://victoriametrics.chronosml-obs.svc.cluster.local:8428"


@lru_cache(maxsize=None)
def render(service, rollout_enabled=None):
    """Render with the service values file; rollout_enabled overrides rollout.enabled when given."""
    sets = None
    if rollout_enabled is not None:
        sets = {"rollout.enabled": "true" if rollout_enabled else "false"}
    return helm.template(CHART, service, NAMESPACE, [f"gitops/envs/local/values-{service}.yaml"],
                         set_values=sets)


@lru_cache(maxsize=None)
def docs(service, rollout_enabled=None):
    return [d for d in yaml.safe_load_all(render(service, rollout_enabled)) if d]


def only(service, kind_name, rollout_enabled=None):
    found = [d for d in docs(service, rollout_enabled) if d["kind"] == kind_name]
    assert len(found) == 1, f"{service}: expected one {kind_name}, got {len(found)}"
    return found[0]


def values():
    return yaml.safe_load((REPO_ROOT / VALUES).read_text(encoding="utf-8"))


def chart_defaults():
    return yaml.safe_load((REPO_ROOT / CHART / "values.yaml").read_text(encoding="utf-8"))


def test_inference_api_renders_rollout_not_deployment():
    kinds = [d["kind"] for d in docs("inference-api")]
    assert "Rollout" in kinds
    assert "Deployment" not in kinds
    assert kinds.count("AnalysisTemplate") == 1


@pytest.mark.parametrize("service", ["producer", "forecaster"])
def test_other_services_keep_deployment(service):
    kinds = [d["kind"] for d in docs(service)]
    assert "Deployment" in kinds
    assert "Rollout" not in kinds and "AnalysisTemplate" not in kinds


def test_rollout_disabled_by_default_and_enabled_for_inference_api():
    assert chart_defaults()["rollout"]["enabled"] is False
    assert values()["rollout"]["enabled"] is True


def test_kubeconform_with_crds():
    res = k8s.kubeconform(render("inference-api"), crds=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout
    assert "Skipped: 0" in res.stdout, res.stdout
    assert re.search(r"Valid: [5-9]", res.stdout), res.stdout  # Rollout + AnalysisTemplate validated


def test_rollout_spec():
    rollout = only("inference-api", "Rollout")
    assert rollout["apiVersion"] == "argoproj.io/v1alpha1"
    assert rollout["metadata"]["name"] == "inference-api"
    assert rollout["metadata"]["namespace"] == NAMESPACE
    spec = rollout["spec"]
    assert spec["revisionHistoryLimit"] == 10
    assert spec["selector"]["matchLabels"]["app"] == "inference-api"
    canary = spec["strategy"]["canary"]
    assert canary["abortScaleDownDelaySeconds"] == 30
    # replica-count based canary: no traffic router
    assert "trafficRouting" not in canary
    assert canary["steps"] == [
        {"setWeight": 25},
        {"pause": {"duration": "60s"}},
        {"analysis": {"templates": [{"templateName": TEMPLATE_NAME}]}},
        {"setWeight": 50},
        {"pause": {"duration": "60s"}},
        {"setWeight": 100},
    ]


def test_analysis_template_provider_and_metrics():
    tpl = only("inference-api", "AnalysisTemplate")
    assert tpl["apiVersion"] == "argoproj.io/v1alpha1"
    assert tpl["metadata"]["name"] == TEMPLATE_NAME
    assert tpl["metadata"]["namespace"] == NAMESPACE
    metrics = {m["name"]: m for m in tpl["spec"]["metrics"]}
    assert list(metrics) == ["error-ratio", "p99-latency"]
    for m in metrics.values():
        assert m["provider"]["prometheus"]["address"] == VM_ADDRESS
        assert m["interval"] == "30s"
        assert m["count"] == 4
    err = metrics["error-ratio"]
    assert err["successCondition"] == "result[0] < 0.01"
    assert err["failureLimit"] == 1
    q = err["provider"]["prometheus"]["query"]
    assert 'status=~"5.."' in q and "[2m]" in q
    # Both sides fall back to 0: an empty vector would end the analysis in Error and abort the canary.
    assert q.count("or vector(0)") == 2
    p99 = metrics["p99-latency"]
    assert "successCondition" not in p99 and "failureCondition" not in p99
    q99 = p99["provider"]["prometheus"]["query"]
    assert "histogram_quantile(0.99," in q99 and "[2m]" in q99
    assert "rate(chronosml_http_request_duration_seconds_bucket" in q99


def test_analysis_selectors_use_labels_that_the_scrape_job_writes():
    scrape = (REPO_ROOT / "observability" / "victoriametrics" / "scrape-k8s.yml").read_text(encoding="utf-8")
    written = set(re.findall(r"target_label: ([a-z][a-z_]*)", scrape)) | {"path", "status", "method", "le"}
    for m in only("inference-api", "AnalysisTemplate")["spec"]["metrics"]:
        query = m["provider"]["prometheus"]["query"]
        for selector in re.findall(r"\{([^}]*)\}", query):
            labels = set(re.findall(r"([a-z_]+)=~?", selector))
            assert labels <= written, (m["name"], labels - written)
            assert 'service="inference-api"' in selector and 'path="/predict"' in selector


def test_analysis_queries_use_only_contract_metrics():
    tpl = only("inference-api", "AnalysisTemplate")
    contract_metrics = set(contract.metrics())
    used = set()
    for m in tpl["spec"]["metrics"]:
        query = m["provider"]["prometheus"]["query"]
        used |= set(re.findall(r"\bchronosml_[a-z0-9_]+", query))
    assert used, "queries reference no chronosml metric"
    for name in used:
        base = re.sub(r"_(bucket|sum|count)$", "", name) if name not in contract_metrics else name
        assert base in contract_metrics, f"{name} is not a CONTRACT section 4 metric"
    assert {"chronosml_http_requests_total",
            "chronosml_http_request_duration_seconds"} <= {
        re.sub(r"_bucket$", "", n) for n in used}


def test_thresholds_come_from_values():
    analysis = chart_defaults()["rollout"]["analysis"]
    assert analysis["errorRatioMax"] == 0.01
    assert analysis["interval"] == "30s" and analysis["count"] == 4 and analysis["failureLimit"] == 1
    text = helm.template(CHART, "inference-api", NAMESPACE, [VALUES],
                         set_values={"rollout.analysis.errorRatioMax": "0.05",
                                     "rollout.analysis.interval": "10s",
                                     "rollout.analysis.count": "3",
                                     "rollout.analysis.failureLimit": "2",
                                     "rollout.analysis.window": "5m",
                                     "rollout.pauseDuration": "30s",
                                     "rollout.revisionHistoryLimit": "4"})
    parsed = [d for d in yaml.safe_load_all(text) if d]
    tpl = next(d for d in parsed if d["kind"] == "AnalysisTemplate")
    err = tpl["spec"]["metrics"][0]
    # --set-string yields strings for numbers: Helm renders them verbatim, YAML re-parses them.
    assert err["successCondition"] == "result[0] < 0.05"
    assert err["interval"] == "10s" and err["count"] == 3 and err["failureLimit"] == 2
    assert "[5m]" in err["provider"]["prometheus"]["query"]
    rollout = next(d for d in parsed if d["kind"] == "Rollout")
    assert rollout["spec"]["revisionHistoryLimit"] == 4
    assert rollout["spec"]["strategy"]["canary"]["steps"][1] == {"pause": {"duration": "30s"}}


def test_pod_template_identical_to_deployment_form():
    rollout = only("inference-api", "Rollout")
    dep = only("inference-api", "Deployment", rollout_enabled=False)
    assert rollout["spec"]["template"] == dep["spec"]["template"]
    assert rollout["spec"]["selector"] == dep["spec"]["selector"]
    # KEDA owns the replica count (T-034): both forms omit spec.replicas when keda.enabled.
    assert rollout["spec"].get("replicas") == dep["spec"].get("replicas")
    c = rollout["spec"]["template"]["spec"]["containers"][0]
    assert c["livenessProbe"]["httpGet"] == {"path": "/health", "port": 8000}
    assert c["readinessProbe"]["httpGet"] == {"path": "/ready", "port": 8000}
    assert c["resources"]["limits"] and c["securityContext"]["readOnlyRootFilesystem"] is True
