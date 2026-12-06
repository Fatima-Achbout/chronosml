"""T-038: autoscaling dashboard (Scenario 3) and scrape job for the KEDA operator metrics.

Static checks only. Real curves, KEDA scaling and latency need a live cluster (manual step, see
docs/evidence/scenario-3-predictive-scaling.md).
"""
import json

import yaml

from tests._lib import contract, tools
from tests._lib.paths import REPO_ROOT
from tests._lib.promql import metric_names

DASHBOARD = REPO_ROOT / "observability" / "grafana" / "dashboards" / "chronosml-autoscaling.json"
SCRAPE_FILE = "observability/victoriametrics/scrape-k8s.yml"
KUSTOMIZATION = REPO_ROOT / "observability" / "kustomization.yaml"
DS_UID = "victoriametrics"
HISTOGRAM_SUFFIXES = ("_bucket", "_sum", "_count")
# Metrics exposed by the KEDA operator of the pinned chart keda 2.16.1 (appVersion 2.16.1), see
# https://keda.sh/docs/2.16/integrations/prometheus/ (section "Operator"). Labels include namespace,
# scaledObject, scaler, scalerIndex and metric.
KEDA_ALLOW_LIST = {
    "keda_scaler_metrics_value",
    "keda_scaler_detail_errors_total",
    "keda_scaled_object_errors_total",
}


def _dash():
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def _panels(dash):
    for panel in dash["panels"]:
        yield panel
        for sub in panel.get("panels", []):
            yield sub


def _exprs(dash):
    for panel in _panels(dash):
        for target in panel.get("targets", []):
            yield panel, target["expr"]


def _used():
    used = set()
    for _, expr in _exprs(_dash()):
        used.update(metric_names(expr))
    return used


def _allowed(name):
    known = contract.metrics()
    if name == "up" or name in known or name in KEDA_ALLOW_LIST:
        return True
    for suffix in HISTOGRAM_SUFFIXES:
        base = name[: -len(suffix)] if name.endswith(suffix) else None
        if base and known.get(base, {}).get("type") == "histogram":
            return True
    return False


def _panel_exprs(title_part):
    found = [p for p in _panels(_dash()) if title_part.lower() in p["title"].lower()]
    assert found, title_part
    return [t["expr"] for p in found for t in p["targets"]]


def test_dashboard_json_structure():
    dash = _dash()
    assert dash["uid"] == "chronosml-autoscaling"
    assert dash["title"].strip()
    panels = list(_panels(dash))
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))
    for panel in panels:
        assert panel["title"].strip()
        assert set(panel["gridPos"]) == {"x", "y", "w", "h"}
    other = [json.loads(p.read_text(encoding="utf-8")) for p in DASHBOARD.parent.glob("*.json") if p != DASHBOARD]
    assert dash["uid"] not in {d["uid"] for d in other}
    assert dash["title"] not in {d["title"] for d in other}


def test_datasource_is_victoriametrics():
    seen = 0
    for panel in _panels(_dash()):
        assert panel["datasource"]["uid"] == DS_UID, panel["title"]
        assert panel["targets"], panel["title"]
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == DS_UID, panel["title"]
            assert target["expr"].strip()
            seen += 1
    assert seen


def test_only_contract_up_or_allow_listed_keda_metrics():
    used = _used()
    assert used
    for name in used:
        assert _allowed(name), "metric not in the contract nor in the KEDA allow-list: %s" % name
    assert used & KEDA_ALLOW_LIST
    assert all(n.startswith("keda_") for n in KEDA_ALLOW_LIST)


def test_required_panels_and_expressions():
    forecast = _panel_exprs("forecast vs actual")
    assert 'chronosml_forecast_requests_per_second{horizon="5m"}' in forecast
    assert "sum(rate(chronosml_events_consumed_total[1m]))" in forecast

    age = _panel_exprs("forecast age")
    assert "time() - chronosml_forecast_timestamp_seconds" in age
    assert "vector(120)" in age

    assert any("chronosml_consumer_lag" in e for e in _panel_exprs("consumer lag"))

    ready = _panel_exprs("ready inference pods")
    assert any(e == 'count(up{job="kubernetes-pods",service="inference-api"} == 1)' for e in ready)

    per_replica = _panel_exprs("per ready replica")
    assert "vector(100)" in per_replica

    latency = _panel_exprs("/predict latency")
    for quantile in ("0.5", "0.95", "0.99"):
        assert any("histogram_quantile(%s," % quantile in e
                   and "chronosml_http_request_duration_seconds_bucket" in e
                   and 'path="/predict"' in e for e in latency), quantile
    assert latency.count("vector(0.02)") == 1

    assert any("keda_scaler_metrics_value" in e for e in _panel_exprs("keda scaler metric value"))
    errors = _panel_exprs("keda scaler errors")
    assert any("keda_scaler_detail_errors_total" in e for e in errors)


def test_threshold_lines_are_configured():
    panels = {p["title"]: p for p in _panels(_dash())}
    for title, value in (("Forecast age (s) and stale threshold", 120),
                         ("Load per ready replica vs target (events/s)", 100),
                         ("/predict latency p50 / p95 / p99 (s)", 0.02)):
        steps = panels[title]["fieldConfig"]["defaults"]["thresholds"]["steps"]
        assert any(s["value"] == value for s in steps), title


def test_scrape_job_for_keda_operator():
    cfg = yaml.safe_load((REPO_ROOT / SCRAPE_FILE).read_text(encoding="utf-8"))
    jobs = {j["job_name"]: j for j in cfg["scrape_configs"]}
    job = jobs["keda-operator"]
    (sd,) = job["kubernetes_sd_configs"]
    assert sd["role"] == "pod"
    assert sd["namespaces"]["names"] == ["keda"]
    assert job["metrics_path"] == "/metrics"
    keep = [r for r in job["relabel_configs"] if r.get("action") == "keep"]
    assert len(keep) == 1 and keep[0]["regex"] == "keda-operator"
    addr = [r for r in job["relabel_configs"] if r.get("target_label") == "__address__"]
    assert len(addr) == 1 and addr[0]["replacement"] == "$1:8080"
    # The existing job must still not discover the keda namespace.
    assert "keda" not in jobs["kubernetes-pods"]["kubernetes_sd_configs"][0]["namespaces"]["names"]


def test_vm_accepts_scrape_k8s_dry_run():
    tools.require_docker()
    res = tools.docker_run(
        "victoriametrics", ["-promscrape.config=/repo/" + SCRAPE_FILE, "-dryRun"])
    assert res.returncode == 0, res.stdout + res.stderr


def test_kustomize_output_contains_the_dashboard():
    cfg = yaml.safe_load(KUSTOMIZATION.read_text(encoding="utf-8"))
    gens = {g["name"]: g for g in cfg["configMapGenerator"]}
    assert ("chronosml-autoscaling.json=grafana/dashboards/chronosml-autoscaling.json"
            in gens["chronosml-grafana-dashboards"]["files"])
    res = tools.run(["kubectl", "kustomize", str(REPO_ROOT / "observability")])
    assert res.returncode == 0, res.stdout + res.stderr
    docs = [d for d in yaml.safe_load_all(res.stdout) if d]
    cm = next(d for d in docs if d["metadata"]["name"] == "chronosml-grafana-dashboards")
    assert "chronosml-autoscaling.json" in cm["data"]
    assert json.loads(cm["data"]["chronosml-autoscaling.json"])["uid"] == "chronosml-autoscaling"
