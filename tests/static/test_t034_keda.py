"""T-034: KEDA ScaledObject for inference-api with forecast trigger and lag fallback (static checks).

Live scaling needs a cluster with KEDA and is verified manually (scenario-3 runbook).
"""
import re
from functools import lru_cache

import pytest
import yaml

from tests._lib import contract, helm, k8s

CHART = "infrastructure/helm/chronosml-service"
NAMESPACE = "chronosml-app"
VM_ADDRESS = "http://victoriametrics.chronosml-obs.svc.cluster.local:8428"
FORECAST_QUERY = ('max(chronosml_forecast_requests_per_second{horizon="5m"} >= 0) '
                  'and on() ((time() - max(chronosml_forecast_timestamp_seconds)) <= 120)')
LAG_QUERY = 'max(chronosml_consumer_lag{topic="transactions",group="inference-api"})'


@lru_cache(maxsize=None)
def render(service, overrides=()):
    return helm.template(CHART, service, NAMESPACE, [f"gitops/envs/local/values-{service}.yaml"],
                         set_values=dict(overrides) or None)


def docs(service, overrides=()):
    return [d for d in yaml.safe_load_all(render(service, overrides)) if d]


def only(service, kind, overrides=()):
    found = [d for d in docs(service, overrides) if d["kind"] == kind]
    assert len(found) == 1, f"{service}: expected one {kind}, got {len(found)}"
    return found[0]


def triggers(overrides=()):
    return {t["name"]: t for t in only("inference-api", "ScaledObject", overrides)["spec"]["triggers"]}


def test_kubeconform_with_crds():
    res = k8s.kubeconform(render("inference-api"), crds=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout
    assert "Skipped: 0" in res.stdout, res.stdout
    assert "ScaledObject" in render("inference-api")


def test_bounds_and_timing():
    spec = only("inference-api", "ScaledObject")["spec"]
    assert spec["minReplicaCount"] == 1
    assert spec["maxReplicaCount"] == 4
    assert spec["pollingInterval"] == 15
    assert spec["cooldownPeriod"] == 120


def test_scale_target_is_rollout():
    so = only("inference-api", "ScaledObject")
    assert so["apiVersion"] == "keda.sh/v1alpha1"
    assert so["metadata"]["name"] == "inference-api"
    assert so["metadata"]["namespace"] == NAMESPACE
    assert so["spec"]["scaleTargetRef"] == {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Rollout", "name": "inference-api"}
    assert only("inference-api", "Rollout")["metadata"]["name"] == "inference-api"


def test_scale_target_is_deployment_without_rollout():
    ref = only("inference-api", "ScaledObject", (("rollout.enabled", "false"),))["spec"]["scaleTargetRef"]
    assert ref == {"apiVersion": "apps/v1", "kind": "Deployment", "name": "inference-api"}
    dep = only("inference-api", "Deployment", (("rollout.enabled", "false"),))
    assert "replicas" not in dep["spec"]


def test_forecast_trigger():
    t = triggers()
    assert list(t) == ["forecast", "lag"]
    f = t["forecast"]
    assert f["type"] == "prometheus"
    meta = f["metadata"]
    assert meta["query"] == FORECAST_QUERY
    for part in ("time() -", "<= 120", ">= 0"):
        assert part in meta["query"]
    assert meta["threshold"] == "100"
    assert meta["ignoreNullValues"] == "true"
    assert meta["serverAddress"] == VM_ADDRESS


def test_lag_trigger():
    meta = triggers()["lag"]["metadata"]
    assert triggers()["lag"]["type"] == "prometheus"
    assert meta["query"] == LAG_QUERY
    assert meta["serverAddress"] == VM_ADDRESS
    assert int(meta["threshold"]) > 0


def test_forecast_disabled_leaves_only_lag():
    t = triggers((("keda.forecast.enabled", "false"),))
    assert list(t) == ["lag"]
    so = only("inference-api", "ScaledObject", (("keda.forecast.enabled", "false"),))
    assert so["spec"]["minReplicaCount"] == 1 and so["spec"]["maxReplicaCount"] == 4


def test_values_are_configurable():
    t = triggers((("keda.forecast.targetPerReplica", "50"), ("keda.forecast.staleAfterSeconds", "60"),
                  ("keda.lag.threshold", "250")))
    assert t["forecast"]["metadata"]["threshold"] == "50"
    assert "<= 60)" in t["forecast"]["metadata"]["query"]
    assert t["lag"]["metadata"]["threshold"] == "250"


@pytest.mark.parametrize("service", ["producer", "forecaster"])
def test_other_services_render_no_scaledobject(service):
    assert "ScaledObject" not in [d["kind"] for d in docs(service)]


def test_rollout_has_no_replicas_when_keda_enabled():
    assert "replicas" not in only("inference-api", "Rollout")["spec"]


def test_replicas_kept_when_keda_disabled():
    overrides = (("keda.enabled", "false"),)
    kinds = [d["kind"] for d in docs("inference-api", overrides)]
    assert "ScaledObject" not in kinds
    assert only("inference-api", "Rollout", overrides)["spec"]["replicas"] == 1
    assert only("producer", "Deployment")["spec"]["replicas"] >= 1


def test_queries_use_only_contract_metrics():
    contract_metrics = set(contract.metrics())
    used = set()
    for t in triggers().values():
        used |= set(re.findall(r"\bchronosml_[a-z0-9_]+", t["metadata"]["query"]))
    assert used == {"chronosml_forecast_requests_per_second", "chronosml_forecast_timestamp_seconds",
                    "chronosml_consumer_lag"}
    assert used <= contract_metrics
