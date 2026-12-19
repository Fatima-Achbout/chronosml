"""T-029: alert rules, promtool unit tests, vmalert wiring and the alert-inspection document."""
import re

import pytest
import yaml

from tests._lib import adr_metrics, compose, contract, platform, promql, tools
from tests._lib.paths import REPO_ROOT

ALERTS_DIR = REPO_ROOT / "observability" / "alerts"
RULES_FILE = ALERTS_DIR / "chronosml-rules.yml"
RULE_TESTS_FILE = ALERTS_DIR / "tests" / "chronosml-rules.test.yml"
DOC_FILE = REPO_ROOT / "docs" / "observability" / "alerts.md"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"

EXPECTED_ALERTS = {
    "ChronosmlTargetDown": "critical",
    "InferenceHighErrorRate": "warning",
    "InferenceLatencyP99AboveObjective": "info",
    "ConsumerLagHigh": "warning",
    "DeadLetterEventsIncreasing": "info",
    "ForecastStale": "warning",
    "ForecastInvalid": "warning",
    "ModelInfoMissing": "critical",
    "DriftDetected": "warning",
    "DataQualityAlert": "warning",
    "ModelPerformanceDegraded": "warning",
    "DriftMonitorStale": "warning",
    "PromotionBlocked": "warning",
}
HISTOGRAM_SUFFIXES = ("_bucket", "_sum", "_count")


def _rules():
    data = yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))
    return [rule for group in data["groups"] for rule in group["rules"]]


def _doc():
    return DOC_FILE.read_text(encoding="utf-8")


def _github_anchor(heading):
    slug = heading.strip().lower()
    slug = re.sub(r"[^\w\- ]", "", slug)
    return slug.replace(" ", "-")


def _doc_anchors():
    anchors = set()
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*$", _doc(), re.M):
        anchors.add(_github_anchor(match.group(1)))
    return anchors


def _threshold_table():
    """Rows of the table under '## Thresholds', as dicts keyed by header cell."""
    section = re.search(r"^## Thresholds\s*$(.*?)(?=^## )", _doc(), re.M | re.S)
    assert section, "section '## Thresholds' not found in alerts.md"
    lines = [ln for ln in section.group(1).splitlines() if ln.lstrip().startswith("|")]
    assert len(lines) > 2, "threshold table is empty"
    header = [c.strip() for c in lines[0].strip().strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == len(header), line
        rows.append(dict(zip(header, cells)))
    return header, rows


def _run(image_key, args, entrypoint=None):
    tools.require_docker()
    return tools.docker_run(image_key, args, entrypoint=entrypoint, timeout=300)


# ------------------------------------------------------------------ external tools

def test_promtool_check_rules():
    res = _run("promtool", ["check", "rules", "/repo/observability/alerts/chronosml-rules.yml"],
               entrypoint="promtool")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "12 rules found" not in res.stdout + res.stderr
    assert "13 rules found" in res.stdout + res.stderr


def test_promtool_test_rules():
    res = _run("promtool", ["test", "rules", "/repo/observability/alerts/tests/chronosml-rules.test.yml"],
               entrypoint="promtool")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "SUCCESS" in res.stdout + res.stderr


def test_vmalert_dry_run():
    res = _run("vmalert", ["-dryRun", "-rule=/repo/observability/alerts/chronosml-rules.yml"])
    assert res.returncode == 0, res.stdout + res.stderr


def test_tool_images_pinned():
    for key in ("promtool", "vmalert"):
        image = tools.PINNED_IMAGES[key]
        assert ":" in image and not image.endswith(":latest"), image


# ------------------------------------------------------------------ rule file content

def test_expected_alerts_and_severities():
    rules = _rules()
    assert sorted(r["alert"] for r in rules) == sorted(EXPECTED_ALERTS)
    for rule in rules:
        assert rule["labels"]["severity"] == EXPECTED_ALERTS[rule["alert"]], rule["alert"]


def test_expected_for_durations():
    expected = {
        "ChronosmlTargetDown": "2m", "InferenceHighErrorRate": "5m",
        "InferenceLatencyP99AboveObjective": "5m", "ConsumerLagHigh": "5m",
        "ForecastStale": "1m", "ModelInfoMissing": "5m",
    }
    by_name = {r["alert"]: r for r in _rules()}
    for name, duration in expected.items():
        assert by_name[name]["for"] == duration, name
    for name in ("DeadLetterEventsIncreasing", "ForecastInvalid"):
        assert "for" not in by_name[name], name


def test_expected_thresholds_in_expressions():
    by_name = {r["alert"]: " ".join(str(r["expr"]).split()) for r in _rules()}
    assert "> 0.05" in by_name["InferenceHighErrorRate"]
    assert 'status=~"5.."' in by_name["InferenceHighErrorRate"]
    assert "> 0.02" in by_name["InferenceLatencyP99AboveObjective"]
    assert 'path="/predict"' in by_name["InferenceLatencyP99AboveObjective"]
    assert "> 1000" in by_name["ConsumerLagHigh"]
    assert 'type="validation"' in by_name["DeadLetterEventsIncreasing"]
    assert "[5m]) > 0" in by_name["DeadLetterEventsIncreasing"]
    assert "> 120" in by_name["ForecastStale"]
    assert "< 0" in by_name["ForecastInvalid"]
    assert "absent(chronosml_model_info)" in by_name["ModelInfoMissing"]
    assert by_name["ChronosmlTargetDown"].endswith("== 0")


def test_every_rule_has_labels_and_annotations():
    for rule in _rules():
        name = rule["alert"]
        assert rule["labels"].get("severity") in ("critical", "warning", "info"), name
        assert rule["labels"].get("service"), name
        for key in ("summary", "description", "runbook_url"):
            assert str(rule["annotations"].get(key, "")).strip(), (name, key)


def test_runbook_anchor_exists_in_alerts_doc():
    anchors = _doc_anchors()
    for rule in _rules():
        url = rule["annotations"]["runbook_url"]
        path, sep, anchor = url.partition("#")
        assert path == "docs/observability/alerts.md" and sep, (rule["alert"], url)
        assert anchor in anchors, (rule["alert"], anchor)
        assert anchor == rule["alert"].lower(), (rule["alert"], anchor)


def test_metrics_are_contract_adr_0018_metrics_or_up():
    known = dict(contract.metrics())
    known.update(adr_metrics.metrics())
    allowed = set(known) | {"up"}
    for rule in _rules():
        for name in promql.metric_names(str(rule["expr"])):
            base = name
            for suffix in HISTOGRAM_SUFFIXES:
                if name.endswith(suffix) and known.get(name[: -len(suffix)], {}).get("type") == "histogram":
                    base = name[: -len(suffix)]
            assert base in allowed, (rule["alert"], name)
        assert promql.metric_names(str(rule["expr"])), rule["alert"]


def test_ml_lifecycle_rules_use_adr_0018_metrics_and_last_over_time():
    by_name = {r["alert"]: " ".join(str(r["expr"]).split()) for r in _rules()}
    assert "chronosml_drift_detected" in by_name["DriftDetected"]
    assert "chronosml_data_quality_alerts" in by_name["DriftDetected"]  # blocked by a quality alert
    assert "chronosml_data_quality_alerts" in by_name["DataQualityAlert"]
    assert "chronosml_model_performance_alert" in by_name["ModelPerformanceDegraded"]
    assert "> 3600" in by_name["DriftMonitorStale"]
    assert "chronosml_drift_last_run_timestamp_seconds" in by_name["DriftMonitorStale"]
    for name in ("DriftDetected", "DataQualityAlert", "ModelPerformanceDegraded", "DriftMonitorStale"):
        assert "last_over_time(" in by_name[name], name  # pushed samples are single points
    adr = adr_metrics.metrics()
    assert adr["chronosml_model_performance_alert"]["labels"] == ["model_version"]
    assert not set(adr) & set(contract.metrics())  # ADR-0018 names are not (yet) contract names


def test_promotion_blocked_rule_reads_the_adr_0018_counter():
    """T-093: the pipeline pushes the counter; the rule compares the last value with the one an hour earlier."""
    by_name = {r["alert"]: r for r in _rules()}
    rule = by_name["PromotionBlocked"]
    expr = " ".join(str(rule["expr"]).split())
    assert "chronosml_promotion_blocked_total" in expr and "last_over_time(" in expr
    assert "offset 1h" in expr and "* 0" in expr  # the first sample of a new series still counts
    assert "for" not in rule and rule["labels"]["service"] == "promotion-pipeline"
    assert "{{ $labels.gate }}" in rule["annotations"]["summary"]
    adr = adr_metrics.metrics()["chronosml_promotion_blocked_total"]
    assert adr["type"] == "counter" and adr["labels"] == ["gate"]
    assert "mlops/pipeline" in adr["producer"]
    assert "chronosml_promotion_blocked_total" not in contract.metrics()


def test_forecast_rules_match_contract_stale_rule():
    contract_text = (REPO_ROOT / "docs" / "CONTRACT.md").read_text(encoding="utf-8")
    assert "time() - chronosml_forecast_timestamp_seconds > 120" in contract_text
    by_name = {r["alert"]: str(r["expr"]) for r in _rules()}
    assert "time() - chronosml_forecast_timestamp_seconds > 120" in by_name["ForecastStale"]


# ------------------------------------------------------------------ unit test file coverage

def test_unit_tests_cover_fire_and_no_fire_for_each_alert():
    data = yaml.safe_load(RULE_TESTS_FILE.read_text(encoding="utf-8"))
    assert data["rule_files"] == ["../chronosml-rules.yml"]
    fires, quiet = set(), set()
    for case in data["tests"]:
        assert case["input_series"], case["name"]
        for check in case["alert_rule_test"]:
            (fires if check["exp_alerts"] else quiet).add(check["alertname"])
    assert fires == set(EXPECTED_ALERTS), sorted(set(EXPECTED_ALERTS) ^ fires)
    assert quiet == set(EXPECTED_ALERTS), sorted(set(EXPECTED_ALERTS) ^ quiet)
    assert "SYNTHETIC" in RULE_TESTS_FILE.read_text(encoding="utf-8")


# ------------------------------------------------------------------ documentation

def test_every_alert_in_threshold_table():
    header, rows = _threshold_table()
    for column in ("Alert", "Threshold", "Owner", "Rationale", "How to tune after measurement"):
        assert column in header, column
    listed = {re.sub(r"`", "", row["Alert"]) for row in rows}
    assert listed == set(EXPECTED_ALERTS)
    for row in rows:
        for column in ("Threshold", "Owner", "Rationale", "How to tune after measurement"):
            assert row[column], (row["Alert"], column)
    assert "initial assumption" in _doc().lower()


def test_doc_has_inspection_procedure_and_open_routing_item():
    text = _doc()
    for needle in ("/api/v1/alerts", 'ALERTS{alertstate="firing"}', "docker compose logs",
                   "Notification routing (open item)", "-notifier.blackhole", "Evidence to record",
                   "http://localhost:8880"):
        assert needle in text, needle
    assert re.search(r"^## Inspection procedure\s*$", text, re.M)
    assert re.search(r"^## Rules\s*$", text, re.M)


def test_doc_lists_each_alert_in_rules_table():
    section = re.search(r"^## Rules\s*$(.*?)(?=^## )", _doc(), re.M | re.S).group(1)
    for name in EXPECTED_ALERTS:
        assert "`%s`" % name in section, name


# ------------------------------------------------------------------ Compose wiring

@pytest.fixture(scope="module")
def vmalert():
    tools.require_docker()
    model = compose.config([COMPOSE_FILE], ENV_EXAMPLE)
    return model["services"]["vmalert"]


def test_vmalert_image_pinned_and_budget(vmalert):
    assert vmalert["image"] == tools.PINNED_IMAGES["vmalert"]
    cpu, mem_mib = platform.VMALERT_BUDGET
    limits = vmalert["deploy"]["resources"]["limits"]
    assert float(limits["cpus"]) == cpu
    assert int(limits["memory"]) == mem_mib * 1024 * 1024


def test_vmalert_port_and_healthcheck(vmalert):
    ports = vmalert["ports"]
    assert len(ports) == 1
    assert ports[0]["host_ip"] == "127.0.0.1"
    assert int(ports[0]["target"]) == 8880 and int(ports[0]["published"]) == 8880
    test = " ".join(vmalert["healthcheck"]["test"])
    assert ":8880/health" in test


def test_vmalert_command_flags(vmalert):
    cmd = vmalert["command"]
    assert "-datasource.url=http://victoriametrics:8428" in cmd
    assert "-remoteWrite.url=http://victoriametrics:8428" in cmd
    assert "-remoteRead.url=http://victoriametrics:8428" in cmd
    assert "-notifier.blackhole" in cmd
    assert "-httpListenAddr=:8880" in cmd
    rule_flags = [a for a in cmd if a.startswith("-rule=")]
    assert len(rule_flags) == 1


def test_vmalert_rules_mounted_read_only(vmalert):
    rule_flag = next(a for a in vmalert["command"] if a.startswith("-rule="))
    target = rule_flag.split("=", 1)[1]
    mounts = {v["target"]: v for v in vmalert["volumes"]}
    assert target in mounts
    mount = mounts[target]
    assert mount["type"] == "bind" and mount["read_only"] is True
    assert str(mount["source"]).replace("\\", "/").endswith("observability/alerts/chronosml-rules.yml")


def test_vmalert_starts_after_victoriametrics(vmalert):
    assert vmalert["depends_on"]["victoriametrics"]["condition"] == "service_healthy"
    assert list(vmalert["networks"]) == ["chronosml"]
    assert vmalert["logging"]["driver"] == "json-file"
