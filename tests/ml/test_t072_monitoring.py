"""T-072: model performance monitoring from labelled decisions, ML lifecycle dashboard and alerts.

Covers mlops/monitoring (performance.py, thresholds.yaml), ADR-0018 rows, the ml-lifecycle dashboard and
the four ML lifecycle alert rules. Data is SYNTHETIC. Host tests use fakes for the database and HTTP;
live tests start the pinned PostgreSQL image with application/db/init.sql and the pinned VictoriaMetrics
image, and run promtool in its pinned image.
"""
import copy
import json
import re
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
import yaml
from sklearn.metrics import f1_score, precision_score, recall_score

from tests._lib import adr_metrics, contract, vm
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.promql import metric_names
from tests._lib.tools import PINNED_IMAGES, docker_run, require_docker, run

MONITORING = REPO_ROOT / "mlops" / "monitoring"
DASHBOARD = REPO_ROOT / "observability" / "grafana" / "dashboards" / "chronosml-ml-lifecycle.json"
RULES = REPO_ROOT / "observability" / "alerts" / "chronosml-rules.yml"
INIT_SQL = REPO_ROOT / "application" / "db" / "init.sql"
FIXTURE_METADATA = REPO_ROOT / "tests" / "fixtures" / "model" / "metadata.json"

perf = load_module(MONITORING / "performance.py", "t072_performance")
THRESHOLDS = perf.load_thresholds(MONITORING / "thresholds.yaml")

PERFORMANCE_METRICS = [
    "chronosml_model_window_precision",
    "chronosml_model_window_recall",
    "chronosml_model_window_labelled",
    "chronosml_model_performance_alert",
]
DRIFT_METRICS = [
    "chronosml_drift_share_drifted_columns",
    "chronosml_drift_detected",
    "chronosml_data_quality_alerts",
    "chronosml_drift_last_run_timestamp_seconds",
]
ML_ALERTS = ["DriftDetected", "DataQualityAlert", "ModelPerformanceDegraded", "DriftMonitorStale"]
PASSWORD = "dev-only-test-password"  # throwaway container, never reused


# ------------------------------------------------------------------ helpers

def make_arrays(n_pos, n_neg, tp, fp, seed):
    """y_true and y_pred with exactly `tp` caught positives and `fp` false alarms, shuffled."""
    truth = np.array([1] * n_pos + [0] * n_neg)
    pred = np.array([1] * tp + [0] * (n_pos - tp) + [1] * fp + [0] * (n_neg - fp))
    order = np.random.default_rng(seed).permutation(truth.size)
    return truth[order], pred[order]


# Version -> (n_pos, n_neg, tp, fp, expected status). Champion baseline: precision 0.9, recall 0.9.
CASES = {
    "t072-ok": (60, 340, 54, 6, "ok"),                         # precision 0.9, recall 0.9
    "t072-recall": (40, 460, 20, 5, "degraded"),               # recall 0.5, precision 0.8
    "t072-precision": (50, 200, 50, 150, "degraded"),          # recall 1.0, precision 0.25
    "t072-few": (5, 195, 0, 2, "insufficient_labels"),         # 5 labelled positives only
}
BASELINE = {"precision": 0.9, "recall": 0.9, "version": "champion"}


def write_metadata(tmp_path, precision=0.9, recall=0.9):
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps({"version": "champion", "metrics": {"precision": precision, "recall": recall}}),
                    encoding="utf-8")
    return path


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((sql, params))

    def fetchall(self):
        return self.conn.rows


class FakeConnection:
    def __init__(self, rows):
        self.rows, self.calls, self.closed = rows, [], False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


def rows_for(arrays):
    out = []
    for version, (truth, pred) in arrays.items():
        out.extend((version, "fraud" if p else "legit", int(t)) for t, p in zip(truth, pred))
    return out


def parse_lines(payload):
    """{(name, model_version): (value, timestamp)} from the push payload; fails on any other format."""
    parsed = {}
    for line in payload.strip().split("\n"):
        match = re.fullmatch(r'(chronosml_[a-z_]+)\{model_version="((?:[^"\\]|\\.)*)"\} (\S+) (\d+)', line)
        assert match, line
        parsed[(match.group(1), match.group(2))] = (float(match.group(3)), int(match.group(4)))
    return parsed


# ================================================================== host: thresholds and baseline

def test_committed_thresholds_match_the_specification():
    assert THRESHOLDS["baseline"]["max_recall_drop"] == 0.10
    assert THRESHOLDS["baseline"]["max_precision_drop"] == 0.10
    assert THRESHOLDS["labels"]["min_positives"] >= 1
    assert THRESHOLDS["window"]["hours"] > 0
    text = (MONITORING / "thresholds.yaml").read_text(encoding="utf-8")
    assert "SYNTHETIC" in text and "INITIAL ASSUMPTION" in text


@pytest.mark.parametrize("mutate", [
    lambda d: d["baseline"].update(max_recall_drop=1.5),
    lambda d: d["baseline"].update(max_precision_drop="x"),
    lambda d: d["baseline"].pop("max_recall_drop"),
    lambda d: d["labels"].update(min_positives=0),
    lambda d: d["labels"].update(min_positives=2.5),
    lambda d: d["window"].update(hours=0),
    lambda d: d.pop("labels"),
])
def test_invalid_thresholds_are_rejected(mutate):
    data = copy.deepcopy(THRESHOLDS)
    mutate(data)
    with pytest.raises(perf.ThresholdError):
        perf.validate_thresholds(data)


def test_threshold_file_errors_are_readable(tmp_path):
    with pytest.raises(perf.ThresholdError, match="cannot read"):
        perf.load_thresholds(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("window: [", encoding="utf-8")
    with pytest.raises(perf.ThresholdError):
        perf.load_thresholds(bad)


def test_baseline_comes_from_metadata_metrics(tmp_path):
    fixture = json.loads(FIXTURE_METADATA.read_text(encoding="utf-8"))["metrics"]
    base = perf.load_baseline(FIXTURE_METADATA)
    assert base["precision"] == fixture["precision"] and base["recall"] == fixture["recall"]
    path = write_metadata(tmp_path, 0.8, 0.7)
    assert perf.load_baseline(path) == {"version": "champion", "precision": 0.8, "recall": 0.7}


@pytest.mark.parametrize("content", ["not json", "[]", '{"metrics": 3}', '{"metrics": {"precision": 0.5}}',
                                     '{"metrics": {"precision": 0.5, "recall": 1.5}}'])
def test_baseline_errors_are_readable(tmp_path, content):
    path = tmp_path / "metadata.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(perf.MonitorError):
        perf.load_baseline(path)
    with pytest.raises(perf.MonitorError, match="cannot read"):
        perf.load_baseline(tmp_path / "absent.json")


# ================================================================== host: metrics equal scikit-learn

@pytest.mark.parametrize("seed", range(5))
def test_metrics_equal_scikit_learn_on_random_arrays(seed):
    rng = np.random.default_rng(seed)
    truth = (rng.random(500) < 0.2).astype(int)
    pred = np.where(rng.random(500) < 0.7, truth, 1 - truth)
    got = perf.compute_metrics(truth, pred)
    assert got["precision"] == pytest.approx(precision_score(truth, pred, zero_division=0), abs=1e-12)
    assert got["recall"] == pytest.approx(recall_score(truth, pred, zero_division=0), abs=1e-12)
    assert got["f1"] == pytest.approx(f1_score(truth, pred, zero_division=0), abs=1e-12)
    assert got["n_labelled"] == 500 and got["positives"] == int(truth.sum())


@pytest.mark.parametrize("truth,pred", [([0, 0, 0], [0, 0, 0]), ([0, 0], [1, 1]), ([1, 1], [0, 0]), ([1], [1])])
def test_degenerate_arrays_follow_scikit_learn_zero_division(truth, pred):
    got = perf.compute_metrics(np.array(truth), np.array(pred))
    assert got["precision"] == precision_score(truth, pred, zero_division=0)
    assert got["recall"] == recall_score(truth, pred, zero_division=0)
    assert got["f1"] == f1_score(truth, pred, zero_division=0)


# ================================================================== host: insufficient labels and alert decision

def evaluate(case, baseline=BASELINE, thresholds=THRESHOLDS):
    n_pos, n_neg, tp, fp, _ = CASES[case]
    return perf.evaluate_version(case, perf.compute_metrics(*make_arrays(n_pos, n_neg, tp, fp, 1)),
                                 baseline, thresholds)


@pytest.mark.parametrize("case", sorted(CASES))
def test_status_and_alert_per_case(case):
    result = evaluate(case)
    assert result["status"] == CASES[case][4]
    assert result["alert"] is (CASES[case][4] == "degraded")


def test_insufficient_labels_never_alert_even_with_zero_recall():
    result = evaluate("t072-few")
    assert result["recall"] == 0.0 and result["recall_drop"] == pytest.approx(0.9)
    assert result["status"] == perf.STATUS_INSUFFICIENT and result["alert"] is False and result["reasons"] == []


def test_min_positives_boundary():
    limit = THRESHOLDS["labels"]["min_positives"]
    for positives, status in ((limit - 1, perf.STATUS_INSUFFICIENT), (limit, perf.STATUS_DEGRADED)):
        values = {"precision": 0.9, "recall": 0.0, "f1": 0.0, "n_labelled": positives + 10,
                  "positives": positives, "tp": 0, "fp": 0, "fn": positives, "tn": 10}
        assert perf.evaluate_version("v", values, BASELINE, THRESHOLDS)["status"] == status


def test_drop_limit_is_strict_and_applies_to_recall_and_precision():
    def decide(precision, recall):
        values = {"precision": precision, "recall": recall, "f1": 0.5, "n_labelled": 1000, "positives": 100,
                  "tp": 0, "fp": 0, "fn": 0, "tn": 0}
        return perf.evaluate_version("v", values, BASELINE, THRESHOLDS)

    assert decide(0.9, 0.8)["alert"] is False          # drop exactly 0.10: not above the limit
    assert decide(0.8, 0.9)["alert"] is False
    assert decide(0.9, 0.79)["alert"] is True
    assert decide(0.79, 0.9)["alert"] is True
    assert decide(0.95, 1.0)["alert"] is False         # an improvement is never an alert
    both = decide(0.5, 0.5)
    assert len(both["reasons"]) == 2 and both["status"] == perf.STATUS_DEGRADED


def test_limits_come_from_the_thresholds_file():
    strict = copy.deepcopy(THRESHOLDS)
    strict["baseline"]["max_recall_drop"] = 0.01
    assert evaluate("t072-ok")["alert"] is False
    values = {"precision": 0.9, "recall": 0.85, "f1": 0.8, "n_labelled": 900, "positives": 100,
              "tp": 85, "fp": 9, "fn": 15, "tn": 791}
    assert perf.evaluate_version("v", values, BASELINE, strict)["alert"] is True


# ================================================================== host: SQL, window and CLI with fakes

def test_query_is_parameterised_and_selects_labelled_rows_only():
    sql = perf.LABELLED_SQL
    assert "label IS NOT NULL" in sql and "FROM decisions" in sql
    assert sql.count("%s") == 2 and "'" not in sql and "{" not in sql
    conn = FakeConnection([("a", "fraud", 1), ("a", "legit", 0), ("b", "legit", 1)])
    start, end = perf.window_bounds(24, datetime(2026, 12, 18, tzinfo=timezone.utc))
    grouped = perf.read_labelled(conn, start, end)
    assert conn.calls == [(sql, (start, end))]
    assert end - start == timedelta(hours=24)
    assert sorted(grouped) == ["a", "b"]
    assert grouped["a"][0].tolist() == [1, 0] and grouped["a"][1].tolist() == [1, 0]
    assert grouped["b"][0].tolist() == [1] and grouped["b"][1].tolist() == [0]


def test_window_end_must_be_timezone_aware():
    with pytest.raises(perf.MonitorError):
        perf.window_bounds(24, datetime(2026, 12, 18))


def test_cli_run_with_a_fake_connection_writes_the_summary_and_pushes(tmp_path):
    arrays = {case: make_arrays(*CASES[case][:4], seed=3) for case in CASES}
    conn = FakeConnection(rows_for(arrays))
    meta = write_metadata(tmp_path)
    out = tmp_path / "summary.json"
    sent = []
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    args = perf.build_parser().parse_args(["--metadata", str(meta), "--out", str(out),
                                           "--push", "http://vm:8428/"])
    summary = perf.run(args, connection=conn, now=lambda: now,
                       post=lambda url, data: sent.append((url, data)) or 204)
    assert [v["model_version"] for v in summary["versions"]] == sorted(CASES)
    assert {v["model_version"]: v["status"] for v in summary["versions"]} == {c: CASES[c][4] for c in CASES}
    assert summary["alerts"] == ["t072-precision", "t072-recall"]
    assert summary["synthetic_data"] is True
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(json.dumps(summary))
    assert conn.closed is False  # an injected connection belongs to the caller
    assert len(sent) == 1 and sent[0][0] == "http://vm:8428/api/v1/import/prometheus"
    parsed = parse_lines(sent[0][1])
    assert {name for name, _ in parsed} == set(PERFORMANCE_METRICS)
    assert len(parsed) == 4 * len(CASES)
    assert all(ts == int(now.timestamp() * 1000) for _, ts in parsed.values())


def test_summary_window_follows_the_override(tmp_path):
    meta = write_metadata(tmp_path)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    args = perf.build_parser().parse_args(["--metadata", str(meta), "--window-hours", "6"])
    summary = perf.run(args, connection=FakeConnection([]), now=lambda: now)
    assert summary["window"] == {"start": "2026-12-18T06:00:00+00:00", "end": "2026-12-18T12:00:00+00:00"}
    assert summary["versions"] == [] and summary["alerts"] == []
    args = perf.build_parser().parse_args(["--metadata", str(meta), "--window-hours", "0"])
    with pytest.raises(perf.MonitorError):
        perf.run(args, connection=FakeConnection([]), now=lambda: now)


def test_main_exit_codes(tmp_path, monkeypatch, capsys):
    assert perf.main(["--metadata", str(tmp_path / "absent.json")]) == perf.EXIT_ERROR
    assert "cannot read the champion metadata" in capsys.readouterr().err
    assert perf.main([]) == perf.EXIT_ERROR
    meta = write_metadata(tmp_path)
    for name in ("POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    assert perf.main(["--metadata", str(meta)]) == perf.EXIT_ERROR
    assert "missing environment variables" in capsys.readouterr().err
    assert perf.main(["--metadata", str(meta), "--end", "not-a-date"]) == perf.EXIT_ERROR


def test_database_failure_is_a_readable_error(tmp_path):
    class Broken(FakeConnection):
        def cursor(self):
            raise RuntimeError("connection lost")

    args = perf.build_parser().parse_args(["--metadata", str(write_metadata(tmp_path))])
    with pytest.raises(perf.MonitorError, match="cannot read the labelled decisions"):
        perf.run(args, connection=Broken([]))


# ================================================================== host: push format

def test_push_payload_format():
    results = [
        {"model_version": "1", "precision": 0.9, "recall": 0.75, "n_labelled": 400, "alert": False},
        {"model_version": 'we"ird\\v', "precision": 0.0, "recall": 1.0, "n_labelled": 5, "alert": True},
    ]
    payload = perf.push_payload(results, 1766059200123)
    assert payload.endswith("\n") and "\n\n" not in payload
    lines = payload.strip().split("\n")
    assert lines[0] == 'chronosml_model_window_precision{model_version="1"} 0.9 1766059200123'
    assert lines[1] == 'chronosml_model_window_recall{model_version="1"} 0.75 1766059200123'
    assert lines[2] == 'chronosml_model_window_labelled{model_version="1"} 400 1766059200123'
    assert lines[3] == 'chronosml_model_performance_alert{model_version="1"} 0 1766059200123'
    assert lines[7] == 'chronosml_model_performance_alert{model_version="we\\"ird\\\\v"} 1 1766059200123'
    assert [l.split("{")[0] for l in lines[:4]] == PERFORMANCE_METRICS


def test_push_metric_names_equal_the_adr_names():
    assert sorted(perf.METRICS.values()) == sorted(PERFORMANCE_METRICS)


def test_push_errors_are_readable():
    results = [{"model_version": "1", "precision": 1.0, "recall": 1.0, "n_labelled": 1, "alert": False}]
    with pytest.raises(perf.MonitorError, match="HTTP 500"):
        perf.push_metrics(results, "http://vm:8428", 1, post=lambda u, d: 500)

    def boom(url, data):
        raise OSError("refused")

    with pytest.raises(perf.MonitorError, match="refused"):
        perf.push_metrics(results, "http://vm:8428", 1, post=boom)
    called = []
    perf.push_metrics([], "http://vm:8428", 1, post=lambda u, d: called.append(u))
    assert called == []  # nothing to push


# ================================================================== host: ADR-0018, dashboard, rules

def test_adr_0018_lists_the_performance_metrics():
    table = adr_metrics.metrics()
    for name in PERFORMANCE_METRICS:
        assert table[name]["type"] == "gauge" and table[name]["labels"] == ["model_version"], name
        assert "monitoring" in table[name]["producer"]
    for name in DRIFT_METRICS:
        assert table[name]["labels"] == [], name
    assert not set(table) & set(contract.metrics())
    text = (REPO_ROOT / "docs" / "decisions" / "0018-ml-lifecycle-metrics.md").read_text(encoding="utf-8")
    assert "## Status\n\nProposed" in text and "SYNTHETIC" in text and "insufficient_labels" in text


def test_dashboard_uses_only_contract_and_adr_0018_metrics():
    dash = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    allowed = set(contract.metrics()) | set(adr_metrics.metrics()) | {"up"}
    used = set()
    for panel in dash["panels"]:
        for target in panel.get("targets", []):
            used.update(metric_names(target["expr"]))
    assert used
    for name in used:
        base = re.sub(r"_(bucket|sum|count)$", "", name) if name not in allowed else name
        assert base in allowed, name
    assert set(PERFORMANCE_METRICS + DRIFT_METRICS) <= used
    titles = " ".join(p["title"] for p in dash["panels"]).lower()
    for needle in ("drift share", "drift detected", "data-quality", "precision", "recall", "age of the last drift run"):
        assert needle in titles, needle


def test_ml_alert_rules_exist_and_have_runbook_sections():
    rules = {r["alert"]: r for g in yaml.safe_load(RULES.read_text(encoding="utf-8"))["groups"] for r in g["rules"]}
    doc = (REPO_ROOT / "docs" / "observability" / "alerts.md").read_text(encoding="utf-8")
    for name in ML_ALERTS:
        assert name in rules, name
        assert "### %s" % name in doc, name
        assert "| `%s` |" % name in doc, name
        assert rules[name]["annotations"]["runbook_url"].endswith("#" + name.lower())
    tests = (REPO_ROOT / "observability" / "alerts" / "tests" / "chronosml-rules.test.yml").read_text(encoding="utf-8")
    for name in ML_ALERTS:
        assert "alertname: %s" % name in tests, name


def test_monitor_readme_and_dockerless_imports():
    text = (MONITORING / "README.md").read_text(encoding="utf-8")
    for needle in ("SYNTHETIC", "insufficient_labels", "ADR-0018", "thresholds.yaml", "--push"):
        assert needle in text, needle
    source = (MONITORING / "performance.py").read_text(encoding="utf-8")
    top_imports = re.findall(r"^(?:import|from) (\w+)", source, re.M)
    assert set(top_imports) <= {"argparse", "json", "math", "os", "sys", "datetime", "numpy"}, top_imports


# ================================================================== live

@pytest.fixture(scope="module")
def postgres():
    """Pinned PostgreSQL with application/db/init.sql applied; yields (connection, port)."""
    import psycopg

    require_docker()
    name = "t072-pg-%s" % uuid.uuid4().hex[:10]
    res = run([
        "docker", "run", "-d", "--name", name, "-e", "POSTGRES_PASSWORD=" + PASSWORD,
        "-e", "POSTGRES_DB=chronosml", "-p", "127.0.0.1::5432",
        "-v", "%s:/docker-entrypoint-initdb.d/01-init.sql:ro" % INIT_SQL.as_posix(),
        PINNED_IMAGES["postgres"],
    ])
    assert res.returncode == 0, res.stderr
    try:
        port = run(["docker", "port", name, "5432/tcp"]).stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        dsn = "host=127.0.0.1 port=%s dbname=chronosml user=postgres password=%s connect_timeout=3" % (port, PASSWORD)
        deadline, conn = time.time() + 120, None
        while time.time() < deadline and conn is None:
            try:
                candidate = psycopg.connect(dsn, autocommit=True)
                with candidate.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.decisions')")
                    if cur.fetchone()[0] is not None:
                        conn = candidate
                    else:
                        candidate.close()
            except psycopg.OperationalError:
                pass
            if conn is None:
                time.sleep(1)
        if conn is None:
            pytest.fail("postgres did not become ready:\n" + run(["docker", "logs", name]).stdout[-2000:])
        try:
            yield conn, int(port)
        finally:
            conn.close()
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)


def seed(conn, end):
    """Insert SYNTHETIC decisions: labelled rows in the window, plus rows the monitor must ignore."""
    arrays = {case: make_arrays(*CASES[case][:4], seed=11) for case in CASES}
    rng = np.random.default_rng(5)
    rows = []

    def add(version, decision, label, created_at):
        rows.append((str(uuid.uuid4()), str(uuid.uuid4()), "kafka:transactions:0:%d" % len(rows),
                     0.9 if decision == "fraud" else 0.1, decision, version, label, created_at, created_at))

    for version, (truth, pred) in arrays.items():
        for t, p in zip(truth, pred):
            add(version, "fraud" if p else "legit", int(t), end - timedelta(minutes=float(rng.uniform(1, 12 * 60))))
    for _ in range(100):  # unlabelled: label IS NULL must be excluded
        add("t072-ok", "fraud", None, end - timedelta(minutes=30))
    for _ in range(100):  # older than the 24 h window: must be excluded
        add("t072-ok", "legit", 1, end - timedelta(hours=72))
    for _ in range(10):  # after the window end: must be excluded
        add("t072-ok", "legit", 1, end + timedelta(hours=1))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO decisions (transaction_id, event_id, features_ref, fraud_score, decision, "
            "model_version, label, event_timestamp, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    return arrays


@pytest.fixture(scope="module")
def seeded(postgres):
    conn, port = postgres
    end = datetime.now(timezone.utc).replace(microsecond=0)
    return conn, port, end, seed(conn, end)


@pytest.mark.live
def test_live_metrics_equal_scikit_learn_on_the_seeded_database(seeded):
    conn, _, end, arrays = seeded
    start, end = perf.window_bounds(24, end)
    grouped = perf.read_labelled(conn, start, end)
    assert sorted(grouped) == sorted(CASES)
    for version, (truth, pred) in arrays.items():
        got = perf.compute_metrics(*grouped[version])
        assert got["n_labelled"] == truth.size and got["positives"] == int(truth.sum()), version
        assert got["precision"] == pytest.approx(precision_score(truth, pred, zero_division=0), abs=1e-12), version
        assert got["recall"] == pytest.approx(recall_score(truth, pred, zero_division=0), abs=1e-12), version
        assert got["f1"] == pytest.approx(f1_score(truth, pred, zero_division=0), abs=1e-12), version


@pytest.mark.live
def test_live_insufficient_labels_and_alert_decisions(seeded):
    conn, _, end, _ = seeded
    start, end = perf.window_bounds(24, end)
    results = {r["model_version"]: r for r in perf.evaluate(perf.read_labelled(conn, start, end), BASELINE, THRESHOLDS)}
    assert {v: r["status"] for v, r in results.items()} == {c: CASES[c][4] for c in CASES}
    assert results["t072-few"]["alert"] is False
    assert results["t072-recall"]["alert"] and "recall" in results["t072-recall"]["reasons"][0]
    assert results["t072-precision"]["alert"] and "precision" in results["t072-precision"]["reasons"][0]
    assert results["t072-ok"]["alert"] is False


@pytest.mark.live
def test_live_cli_pushes_gauges_to_victoriametrics_and_they_read_back(seeded, tmp_path, monkeypatch):
    _, port, _, arrays = seeded
    meta = write_metadata(tmp_path)
    out = tmp_path / "summary.json"
    for key, value in (("POSTGRES_HOST", "127.0.0.1"), ("POSTGRES_PORT", str(port)), ("POSTGRES_DB", "chronosml"),
                       ("POSTGRES_USER", "postgres"), ("POSTGRES_PASSWORD", PASSWORD)):
        monkeypatch.setenv(key, value)
    with vm.running() as server:
        code = perf.main(["--metadata", str(meta), "--push", server.base_url, "--out", str(out)])
        assert code == perf.EXIT_OK
        server._request("/internal/force_flush")
        summary = json.loads(out.read_text(encoding="utf-8"))
        assert summary["alerts"] == ["t072-precision", "t072-recall"]
        for version, (truth, pred) in arrays.items():
            for metric, expected in (
                ("chronosml_model_window_precision", precision_score(truth, pred, zero_division=0)),
                ("chronosml_model_window_recall", recall_score(truth, pred, zero_division=0)),
                ("chronosml_model_window_labelled", truth.size),
                ("chronosml_model_performance_alert", 1.0 if CASES[version][4] == "degraded" else 0.0),
            ):
                result = server.wait_for('%s{model_version="%s"}' % (metric, version))
                assert float(result[0]["value"][1]) == pytest.approx(expected, abs=1e-9), (metric, version)
        # the rule expression of ModelPerformanceDegraded sees exactly the degraded versions
        firing = server.query("last_over_time(chronosml_model_performance_alert[1d]) == 1")
        assert sorted(s["metric"]["model_version"] for s in firing) == ["t072-precision", "t072-recall"]


@pytest.mark.live
def test_live_promtool_checks_and_unit_tests_pass_in_the_pinned_image():
    require_docker()
    res = docker_run("promtool", ["check", "rules", "/repo/observability/alerts/chronosml-rules.yml"],
                     entrypoint="promtool", timeout=300)
    assert res.returncode == 0, res.stdout + res.stderr
    expected = sum(len(g["rules"]) for g in yaml.safe_load(RULES.read_text(encoding="utf-8"))["groups"])
    assert expected > 0
    assert "%d rules found" % expected in res.stdout + res.stderr
    res = docker_run("promtool", ["test", "rules", "/repo/observability/alerts/tests/chronosml-rules.test.yml"],
                     entrypoint="promtool", timeout=300)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "SUCCESS" in res.stdout + res.stderr
