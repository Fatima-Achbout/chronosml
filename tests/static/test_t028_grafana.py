"""T-028: Grafana provisioning, platform overview and ML lifecycle dashboards."""
import base64
import json
import re
import time
import urllib.request
import uuid

import pytest
import yaml

from tests._lib import adr_metrics, contract, tools
from tests._lib.paths import REPO_ROOT
from tests._lib.promql import metric_names

GRAFANA_DIR = REPO_ROOT / "observability" / "grafana"
DASHBOARDS = GRAFANA_DIR / "dashboards"
PROVISIONING = GRAFANA_DIR / "provisioning"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DS_UID = "victoriametrics"
FILES = {"chronosml-platform": "chronosml-platform.json",
         "chronosml-ml-lifecycle": "chronosml-ml-lifecycle.json"}
HISTOGRAM_SUFFIXES = ("_bucket", "_sum", "_count")


def _load(uid):
    return json.loads((DASHBOARDS / FILES[uid]).read_text(encoding="utf-8"))


def _panels(dash):
    for panel in dash["panels"]:
        yield panel
        for sub in panel.get("panels", []):
            yield sub


def _exprs(dash):
    for panel in _panels(dash):
        for target in panel.get("targets", []):
            yield panel, target["expr"]


def _used_metrics(dash):
    used = set()
    for _, expr in _exprs(dash):
        used.update(metric_names(expr))
    return used


def _allowed_metric(name):
    known = dict(contract.metrics())
    known.update(adr_metrics.metrics())
    if name == "up" or name in known:
        return True
    for suffix in HISTOGRAM_SUFFIXES:
        base = name[: -len(suffix)] if name.endswith(suffix) else None
        if base and known.get(base, {}).get("type") == "histogram":
            return True
    return False


# ------------------------------------------------------------ promql helper
def test_metric_names_helper():
    assert metric_names("up") == ["up"]
    assert metric_names(
        'histogram_quantile(0.99, sum by (le, model_version) '
        '(rate(chronosml_inference_duration_seconds_bucket{path="/predict",status=~"2.."}[$__rate_interval])))'
    ) == ["chronosml_inference_duration_seconds_bucket"]
    assert metric_names(
        'sum(rate(a_total{x="up"}[5m])) / sum(rate(b_total[1h] offset 5m)) and on (job) c'
    ) == ["a_total", "b_total", "c"]
    assert metric_names("vector(0.02)") == []
    assert metric_names("sum without (instance) (chronosml_consumer_lag)") == ["chronosml_consumer_lag"]


# ------------------------------------------------------------ dashboards
@pytest.mark.parametrize("uid", sorted(FILES))
def test_dashboard_structure(uid):
    dash = _load(uid)
    assert dash["uid"] == uid
    assert dash["title"].strip()
    panels = list(_panels(dash))
    assert panels
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))
    for panel in panels:
        assert panel["title"].strip()
        assert set(panel["gridPos"]) == {"x", "y", "w", "h"}


def test_dashboard_uids_and_titles_unique():
    dashes = [_load(uid) for uid in FILES]
    assert len({d["uid"] for d in dashes}) == len(dashes)
    assert len({d["title"] for d in dashes}) == len(dashes)


@pytest.mark.parametrize("uid", sorted(FILES))
def test_every_datasource_is_victoriametrics(uid):
    dash = _load(uid)
    seen = 0
    for panel in _panels(dash):
        if panel["type"] == "text":
            assert "targets" not in panel
            continue
        assert panel["datasource"]["uid"] == DS_UID, panel["title"]
        assert panel["targets"], panel["title"]
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == DS_UID, panel["title"]
            assert target["expr"].strip()
            seen += 1
    assert seen


@pytest.mark.parametrize("uid", sorted(FILES))
def test_only_contract_and_adr_0018_metrics_used(uid):
    used = _used_metrics(_load(uid))
    assert used
    for name in used:
        assert _allowed_metric(name), "neither a contract nor an ADR-0018 metric: %s" % name


def test_allow_rule_is_contract_plus_adr_0018_and_nothing_else():
    assert _allowed_metric("chronosml_drift_detected")
    assert _allowed_metric("chronosml_model_window_recall")
    assert _allowed_metric("chronosml_promotion_blocked_total")  # T-093, pushed by mlops/pipeline
    assert not _allowed_metric("chronosml_drift_invented")
    assert not _allowed_metric("chronosml_model_window_f1")
    assert not _allowed_metric("chronosml_drift_detected_bucket")
    # contract metric names and histogram suffixes stay allowed
    assert _allowed_metric("chronosml_predictions_total")
    assert _allowed_metric("chronosml_http_request_duration_seconds_bucket")


def test_ml_lifecycle_drift_and_performance_panels():
    used = _used_metrics(_load("chronosml-ml-lifecycle"))
    assert {
        "chronosml_drift_share_drifted_columns", "chronosml_drift_detected",
        "chronosml_data_quality_alerts", "chronosml_drift_last_run_timestamp_seconds",
        "chronosml_model_window_precision", "chronosml_model_window_recall",
        "chronosml_model_window_labelled", "chronosml_model_performance_alert",
    } <= used
    dash = _load("chronosml-ml-lifecycle")
    exprs = [e for _, e in _exprs(dash)]
    assert any("time() - " in e and "chronosml_drift_last_run_timestamp_seconds" in e for e in exprs)
    # one series per model version, so the legend names it
    for metric in ("chronosml_model_window_precision", "chronosml_model_window_recall"):
        targets = [t for p in _panels(dash) for t in p.get("targets", []) if metric in t["expr"]]
        assert targets and all("{{model_version}}" in t["legendFormat"] for t in targets), metric
    text = [p for p in _panels(dash) if p["type"] == "text"]
    assert text and "SYNTHETIC" in text[0]["options"]["content"]
    assert "ADR-0018" in text[0]["options"]["content"]


def test_platform_signal_groups():
    used = _used_metrics(_load("chronosml-platform"))
    groups = {
        "service health": {"up"},
        "transaction volume": {"chronosml_events_published_total", "chronosml_events_consumed_total",
                               "chronosml_http_requests_total"},
        "errors": {"chronosml_errors_total"},
        "latency": {"chronosml_http_request_duration_seconds_bucket",
                    "chronosml_inference_duration_seconds_bucket",
                    "chronosml_db_write_duration_seconds_bucket"},
        "consumer lag": {"chronosml_consumer_lag"},
    }
    for name, metrics in groups.items():
        assert metrics <= used, (name, sorted(metrics - used))


def test_ml_lifecycle_signal_groups():
    used = _used_metrics(_load("chronosml-ml-lifecycle"))
    assert {"chronosml_predictions_total", "chronosml_model_info", "chronosml_errors_total"} <= used


def test_predict_latency_panel_and_objective_line():
    dash = _load("chronosml-platform")
    panel = next(p for p in _panels(dash) if p["title"].startswith("/predict latency"))
    exprs = [t["expr"] for t in panel["targets"]]
    for quantile in ("0.5", "0.95", "0.99"):
        assert any("histogram_quantile(%s," % quantile in e
                   and "chronosml_http_request_duration_seconds_bucket" in e
                   and 'path="/predict"' in e for e in exprs), quantile
    objective = [t for t in panel["targets"] if "vector(0.02)" in t["expr"]]
    assert len(objective) == 1
    assert "objective, not guaranteed" in objective[0]["legendFormat"]
    steps = panel["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert any(s["value"] == 0.02 for s in steps)


def test_ml_panels_use_contract_selectors():
    dash = _load("chronosml-ml-lifecycle")
    exprs = [e for _, e in _exprs(dash)]
    assert any("by (decision)" in e and "chronosml_predictions_total" in e for e in exprs)
    assert any("by (model_version)" in e and "chronosml_predictions_total" in e for e in exprs)
    assert any(e.strip() == "chronosml_model_info" for e in exprs)
    assert any('chronosml_errors_total{type="validation"}' in e for e in exprs)
    assert any('decision="fraud"' in e for e in exprs)


# ------------------------------------------------------------ provisioning
def test_datasource_provisioning():
    cfg = yaml.safe_load((PROVISIONING / "datasources" / "victoriametrics.yml").read_text(encoding="utf-8"))
    assert cfg["apiVersion"] == 1
    assert len(cfg["datasources"]) == 1
    ds = cfg["datasources"][0]
    assert ds["type"] == "prometheus"
    assert ds["uid"] == DS_UID
    assert ds["url"] == "http://victoriametrics:8428"
    assert ds["isDefault"] is True
    assert ds["access"] == "proxy"


def test_dashboard_provider():
    cfg = yaml.safe_load((PROVISIONING / "dashboards" / "chronosml.yml").read_text(encoding="utf-8"))
    assert cfg["apiVersion"] == 1
    provider = cfg["providers"][0]
    assert provider["type"] == "file"
    assert provider["folder"] == "ChronosML"
    assert provider["allowUiUpdates"] is False
    assert provider["options"]["path"] == "/var/lib/grafana/dashboards"


def test_compose_grafana_wiring():
    raw = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]["grafana"]
    env = raw["environment"]
    assert env["GF_SECURITY_ADMIN_PASSWORD"] == (
        "${GRAFANA_ADMIN_PASSWORD:?GRAFANA_ADMIN_PASSWORD is required, copy .env.example to .env}")
    assert str(env["GF_USERS_ALLOW_SIGN_UP"]).lower() == "false"
    assert str(env["GF_AUTH_ANONYMOUS_ENABLED"]).lower() == "false"
    volumes = raw["volumes"]
    assert "./observability/grafana/provisioning:/etc/grafana/provisioning:ro" in volumes
    assert "./observability/grafana/dashboards:/var/lib/grafana/dashboards:ro" in volumes
    assert raw["profiles"] == ["ui"]


# ------------------------------------------------------------ live
def _api(url, user, password):
    req = urllib.request.Request(url)
    token = base64.b64encode(("%s:%s" % (user, password)).encode()).decode()
    req.add_header("Authorization", "Basic " + token)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode())


@pytest.mark.live
def test_live_grafana_provisions_dashboards():
    tools.require_docker()
    raw = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]["grafana"]
    image = raw["image"]
    assert re.fullmatch(r"grafana/grafana:\d+\.\d+\.\d+", image), image
    password = "t028-test-" + uuid.uuid4().hex[:8]
    name = "t028-grafana-" + uuid.uuid4().hex[:8]
    try:
        res = tools.run([
            "docker", "run", "-d", "--name", name, "-p", "127.0.0.1::3000",
            "-e", "GF_SECURITY_ADMIN_PASSWORD=" + password,
            "-e", "GF_USERS_ALLOW_SIGN_UP=false",
            "-e", "GF_AUTH_ANONYMOUS_ENABLED=false",
            "-v", "%s:/etc/grafana/provisioning:ro" % PROVISIONING.as_posix(),
            "-v", "%s:/var/lib/grafana/dashboards:ro" % DASHBOARDS.as_posix(),
            image,
        ], timeout=900)
        assert res.returncode == 0, res.stdout + res.stderr
        port_out = tools.run(["docker", "port", name, "3000/tcp"]).stdout.strip().splitlines()
        assert port_out, "no published port"
        base = "http://127.0.0.1:%d" % int(port_out[0].rsplit(":", 1)[1])

        deadline = time.time() + 120
        healthy = False
        while time.time() < deadline and not healthy:
            try:
                with urllib.request.urlopen(base + "/api/health", timeout=3) as resp:
                    healthy = json.loads(resp.read().decode()).get("database") == "ok"
            except (OSError, ValueError):
                time.sleep(2)
        assert healthy, tools.run(["docker", "logs", name]).stderr[-2000:]

        found = set()
        deadline = time.time() + 60
        while time.time() < deadline and set(FILES) - found:
            try:
                found = {r["uid"] for r in _api(base + "/api/search?type=dash-db", "admin", password)}
            except (OSError, ValueError, KeyError):
                pass
            if set(FILES) - found:
                time.sleep(2)
        assert set(FILES) <= found, (found, tools.run(["docker", "logs", name]).stderr[-2000:])

        sources = _api(base + "/api/datasources", "admin", password)
        assert [s["uid"] for s in sources if s["isDefault"]] == [DS_UID]
    finally:
        tools.run(["docker", "rm", "-f", name], timeout=120)
