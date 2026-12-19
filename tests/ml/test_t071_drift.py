"""T-071: EvidentlyAI drift and data-quality monitor (mlops/drift, ADR-0007, ADR-0018). SYNTHETIC data only.

Host tests cover the pure logic (policy.py, windows.py, the CLI with a fake runner and a fake HTTP
client). Live tests build the image and run real Evidently on generated clean, seasonal and corrupted
data, then push the gauges into the pinned VictoriaMetrics image and read them back.
"""
import contextlib
import importlib.util
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from tests._lib import images
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

DRIFT = REPO_ROOT / "mlops" / "drift"
DECISIONS = REPO_ROOT / "docs" / "decisions"
ADR = DECISIONS / "0018-ml-lifecycle-metrics.md"

policy = load_module(DRIFT / "policy.py", "t071_policy")
windows = load_module(DRIFT / "windows.py", "t071_windows")


@contextlib.contextmanager
def _siblings():
    """drift.py imports `policy` and `windows` by name; bind them to this test's copies meanwhile."""
    saved = {n: sys.modules.get(n) for n in ("policy", "windows")}
    sys.modules["policy"], sys.modules["windows"] = policy, windows
    try:
        yield
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


with _siblings():
    drift = load_module(DRIFT / "drift.py", "t071_drift")


def _load_generator():
    spec = importlib.util.spec_from_file_location("t071_generate", REPO_ROOT / "data" / "generate_dataset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


THRESHOLDS = policy.load_thresholds(DRIFT / "thresholds.yaml")
REQUIRED = THRESHOLDS["quality"]["required_columns"]
METRIC_NAMES = [
    "chronosml_drift_share_drifted_columns",
    "chronosml_drift_detected",
    "chronosml_data_quality_alerts",
    "chronosml_drift_last_run_timestamp_seconds",
]


def make_table(n=400, seed=0, fraud=1):
    """A clean synthetic window as a windows.Table."""
    rng = np.random.default_rng(seed)
    columns = {name: rng.standard_normal(n) for name in REQUIRED}
    columns["Time"] = np.sort(rng.uniform(0, 172800, n))
    columns["Amount"] = rng.lognormal(3.4, 1.1, n)
    labels = np.zeros(n)
    labels[:fraud] = 1.0
    columns["Class"] = labels
    return windows.Table(columns, n)


def rules(alerts):
    return sorted({a["rule"] for a in alerts})


# ================================================================== host: thresholds


def test_committed_thresholds_are_valid_and_match_the_specification():
    assert THRESHOLDS["drift"]["p_value_threshold"] == 0.05
    assert THRESHOLDS["drift"]["dataset_share"] == 0.3
    assert 1 <= THRESHOLDS["windows"]["reference_rows"] <= policy.MAX_WINDOW_ROWS
    assert 1 <= THRESHOLDS["windows"]["current_rows"] <= policy.MAX_WINDOW_ROWS
    assert set(THRESHOLDS["drift"]["columns"]) <= set(REQUIRED)
    assert "Class" not in THRESHOLDS["drift"]["columns"] and "Time" not in THRESHOLDS["drift"]["columns"]
    expected = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]
    assert REQUIRED == expected  # data/schema.json order


@pytest.mark.parametrize("mutate", [
    lambda d: d["windows"].update(current_rows=5000),
    lambda d: d["windows"].pop("sample_seed"),
    lambda d: d["drift"].update(dataset_share=0),
    lambda d: d["drift"].update(columns=["Nope"]),
    lambda d: d["quality"].update(label_share_min=0.5, label_share_max=0.1),
    lambda d: d["quality"].update(max_missing_share="x"),
    lambda d: d.pop("quality"),
])
def test_invalid_thresholds_are_rejected(mutate):
    import copy

    data = copy.deepcopy(THRESHOLDS)
    mutate(data)
    with pytest.raises(policy.ThresholdError):
        policy.validate_thresholds(data)


def test_thresholds_file_errors_are_readable(tmp_path):
    with pytest.raises(policy.ThresholdError):
        policy.load_thresholds(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(policy.ThresholdError):
        policy.load_thresholds(bad)


# ================================================================== host: data-quality rules


def test_clean_window_has_no_alert():
    assert policy.check_quality(make_table(), THRESHOLDS) == []


def test_quality_catches_nan():
    table = make_table()
    table.columns["V3"][[3, 9]] = np.nan
    alerts = policy.check_quality(table, THRESHOLDS)
    assert rules(alerts) == ["missing_values"]
    assert alerts[0]["column"] == "V3" and alerts[0]["value"] == pytest.approx(2 / 400)


def test_quality_catches_infinite_values():
    table = make_table()
    table.columns["V4"][0] = np.inf
    table.columns["V5"][1] = -np.inf
    alerts = policy.check_quality(table, THRESHOLDS)
    assert rules(alerts) == ["non_finite_values"]
    assert {a["column"] for a in alerts} == {"V4", "V5"}


def test_quality_catches_negative_amount():
    table = make_table()
    table.columns["Amount"][5] = -10.0
    alerts = policy.check_quality(table, THRESHOLDS)
    assert rules(alerts) == ["negative_amount"]
    assert alerts[0]["value"] == 1


def test_quality_catches_a_missing_column():
    table = make_table()
    del table.columns["V28"]
    alerts = policy.check_quality(table, THRESHOLDS)
    assert rules(alerts) == ["schema_mismatch"]
    assert alerts[0]["column"] == "V28"


def test_quality_label_share_and_invalid_labels():
    table = make_table(fraud=100)  # 25 percent fraud against a maximum of 5 percent
    assert rules(policy.check_quality(table, THRESHOLDS)) == ["label_share_out_of_range"]
    table = make_table()
    table.columns["Class"][7] = 2.0
    assert rules(policy.check_quality(table, THRESHOLDS)) == ["invalid_labels"]
    unlabelled = make_table()
    unlabelled.columns["Class"][:] = np.nan  # events without a label are fine
    assert policy.check_quality(unlabelled, THRESHOLDS) == []


def test_quality_small_window_and_malformed_records():
    assert rules(policy.check_quality(make_table(n=50), THRESHOLDS)) == ["insufficient_rows"]
    table = make_table()
    table.n_malformed, table.n_lines = 3, 403
    assert rules(policy.check_quality(table, THRESHOLDS)) == ["malformed_records"]


def test_thresholds_control_the_quality_rules():
    import copy

    loose = copy.deepcopy(THRESHOLDS)
    loose["quality"]["max_missing_share"] = 0.01
    table = make_table()
    table.columns["V3"][0] = np.nan  # 0.25 percent of 400 rows
    assert policy.check_quality(table, THRESHOLDS) != []
    assert policy.check_quality(table, loose) == []


# ================================================================== host: decisions


def test_dataset_drift_needs_the_share_threshold():
    cols = {"c%d" % i: i < 3 for i in range(10)}  # 3 of 10 = 0.3
    thresholds = {"drift": {"columns": list(cols), "dataset_share": 0.3}}
    decision = policy.decide_drift(cols, thresholds)
    assert decision["drift_detected"] is True
    assert decision["share_drifted_columns"] == pytest.approx(0.3)
    assert decision["drifted_columns"] == ["c0", "c1", "c2"]
    cols["c2"] = False
    assert policy.decide_drift(cols, thresholds)["drift_detected"] is False
    assert policy.decide_drift({}, thresholds)["drift_detected"] is False


def test_policy_on_prepared_summaries():
    drift_only = policy.decide_drift({"a": {"drift_detected": True}, "b": {"drift_detected": True},
                                      "c": {"drift_detected": False}}, THRESHOLDS)
    assert policy.classify(drift_only["drift_detected"], []) == (policy.OUTCOME_DRIFT, True)
    assert policy.classify(False, []) == (policy.OUTCOME_NONE, False)
    alert = [{"rule": "missing_values"}]
    # a broken input is never a retraining candidate, with or without drift
    assert policy.classify(True, alert) == (policy.OUTCOME_QUALITY, False)
    assert policy.classify(False, alert) == (policy.OUTCOME_QUALITY, False)


def test_summary_has_the_specified_keys():
    decision = policy.decide_drift({"a": True, "b": False}, THRESHOLDS)
    summary = policy.build_summary(decision, [], 1000, 900, THRESHOLDS, "abc", "2026-12-18T10:00:00.000Z")
    for key in ("drift_detected", "share_drifted_columns", "drifted_columns", "data_quality_alerts",
                "n_reference", "n_current", "thresholds", "data_version", "generated_at"):
        assert key in summary, key
    assert summary["n_reference"] == 1000 and summary["n_current"] == 900 and summary["data_version"] == "abc"
    assert summary["synthetic_data"] is True
    json.dumps(summary)  # serialisable


# ================================================================== host: push payload


def test_push_payload_format():
    summary = {"share_drifted_columns": 0.4, "drift_detected": True,
               "data_quality_alerts": [{"rule": "a"}, {"rule": "b"}]}
    payload = policy.push_payload(summary, 1766053200123)
    lines = payload.splitlines()
    assert payload.endswith("\n") and len(lines) == 4
    assert [line.split()[0] for line in lines] == METRIC_NAMES
    for line in lines:
        assert re.fullmatch(r"chronosml_[a-z_]+ -?[0-9.e+]+ \d{13}", line), line
        assert "{" not in line  # no labels (ADR-0018)
    values = {line.split()[0]: float(line.split()[1]) for line in lines}
    assert values["chronosml_drift_share_drifted_columns"] == 0.4
    assert values["chronosml_drift_detected"] == 1.0
    assert values["chronosml_data_quality_alerts"] == 2.0
    assert values["chronosml_drift_last_run_timestamp_seconds"] == pytest.approx(1766053200.123)
    summary["drift_detected"] = False
    assert "chronosml_drift_detected 0 " in policy.push_payload(summary, 1766053200123)


def test_push_metrics_posts_to_the_import_endpoint():
    sent = []
    summary = {"share_drifted_columns": 0.0, "drift_detected": False, "data_quality_alerts": []}
    drift.push_metrics(summary, "http://vm:8428/", 1766053200000, post=lambda url, data: sent.append((url, data)) or 204)
    assert sent[0][0] == "http://vm:8428/api/v1/import/prometheus"
    assert sent[0][1] == policy.push_payload(summary, 1766053200000)
    with pytest.raises(drift.RunError):
        drift.push_metrics(summary, "http://vm:8428", 1, post=lambda url, data: 500)

    def boom(url, data):
        raise OSError("refused")

    with pytest.raises(drift.RunError):
        drift.push_metrics(summary, "http://vm:8428", 1, post=boom)


# ================================================================== host: windows and CLI


def _write_csv(path, table, columns=None):
    names = columns or list(table.columns)
    lines = [",".join(names)]
    for i in range(table.n_rows):
        lines.append(",".join("" if math.isnan(table.columns[c][i]) else repr(float(table.columns[c][i])) for c in names))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_read_csv_parses_gaps_and_garbage(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("Time,Amount,Class\n1,2.5,0\n2,,1\n3,abc,0\n4,inf\n\n", encoding="utf-8")
    table = windows.read_csv(path)
    assert table.n_rows == 4
    assert table.columns["Time"].tolist() == [1, 2, 3, 4]
    assert np.isnan(table.columns["Amount"][1:3]).all() and np.isinf(table.columns["Amount"][3])
    assert np.isnan(table.columns["Class"][3])
    with pytest.raises(windows.InputError):
        windows.read_csv(tmp_path / "missing.csv")
    (tmp_path / "empty.csv").write_text("", encoding="utf-8")
    with pytest.raises(windows.InputError):
        windows.read_table(tmp_path / "empty.csv")


def test_read_events_flattens_the_contract_event(tmp_path):
    sample = REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl"
    table = windows.read_events(sample)
    assert table.n_rows > 0 and table.n_malformed == 0
    assert set(REQUIRED) <= set(table.columns)
    first = json.loads(sample.read_text(encoding="utf-8").splitlines()[0])
    assert table.columns["Amount"][0] == first["amount"]
    assert table.columns["V7"][0] == first["features"]["V7"]
    path = tmp_path / "e.jsonl"
    event = dict(first, label_available=False)
    event.pop("label", None)
    path.write_text(json.dumps(event) + "\nnot json\n[1]\n", encoding="utf-8")
    broken = windows.read_events(path)
    assert broken.n_rows == 1 and broken.n_malformed == 2
    assert np.isnan(broken.columns["Class"]).all()
    assert "malformed_records" in rules(policy.check_quality(broken, THRESHOLDS))


def test_windows_are_deterministic():
    table = make_table(n=500)
    assert windows.tail(table, 100).columns["V1"].tolist() == table.columns["V1"][-100:].tolist()
    a, b = windows.sample(table, 100, 42), windows.sample(table, 100, 42)
    assert a.columns["V1"].tolist() == b.columns["V1"].tolist() and a.n_rows == 100
    assert a.columns["V1"].tolist() != windows.sample(table, 100, 43).columns["V1"].tolist()
    assert windows.sample(table, 1000, 42) is table and windows.tail(table, 1000) is table


class FakeConsumer:
    def __init__(self, messages):
        self.messages, self.pos, self.closed = messages, {}, False

    def partitions_for_topic(self, topic):
        return {0} if topic == "transactions" else None

    def assign(self, tps):
        self.tps = list(tps)

    def beginning_offsets(self, tps):
        return {tp: 0 for tp in tps}

    def end_offsets(self, tps):
        return {tp: len(self.messages) for tp in tps}

    def seek(self, tp, offset):
        self.pos[tp] = offset

    def position(self, tp):
        return self.pos[tp]

    def poll(self, timeout_ms=0):
        tp = self.tps[0]
        start = self.pos[tp]
        batch = [type("M", (), {"offset": i, "value": self.messages[i]}) for i in range(start, min(start + 2, len(self.messages)))]
        self.pos[tp] = start + len(batch)
        return {tp: batch} if batch else {}

    def close(self):
        self.closed = True


def test_kafka_adapter_reads_the_last_n_events_with_an_injected_client():
    sample = (REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl").read_text(encoding="utf-8").splitlines()
    messages = [line.encode("utf-8") for line in sample]
    messages.insert(1, b"garbage")
    consumers = []

    def factory(servers):
        consumers.append(FakeConsumer(messages))
        return consumers[-1]

    table = windows.read_kafka_events("redpanda:9092", "transactions", 3, timeout_s=5, consumer_factory=factory)
    assert table.n_rows + table.n_malformed == 3 and consumers[0].closed
    with pytest.raises(windows.InputError):
        windows.read_kafka_events("redpanda:9092", "other", 3, timeout_s=5, consumer_factory=factory)
    with pytest.raises(windows.InputError):
        windows.read_kafka_events("x", "transactions", 3, consumer_factory=lambda s: (_ for _ in ()).throw(OSError("no broker")))


class FakeRunner:
    """Stands in for evidently_runner: marks the columns in `drifted` as drifted."""

    def __init__(self, drifted=()):
        self.drifted = set(drifted)

    def usable_columns(self, reference, current, wanted):
        return [c for c in wanted if c in current.columns], [c for c in wanted if c not in current.columns]

    def run_report(self, reference, current, columns, p_value, out_dir):
        out_dir_path = Path(out_dir)
        out_dir_path.mkdir(parents=True, exist_ok=True)
        (out_dir_path / "report.html").write_text("<html></html>", encoding="utf-8")
        (out_dir_path / "report.json").write_text("{}", encoding="utf-8")
        return {c: {"drift_detected": c in self.drifted, "drift_score": 0.01, "stattest": "ks", "threshold": p_value}
                for c in columns}


def _args(tmp_path, reference, current, **extra):
    base = dict(reference=str(reference), current=str(current), from_kafka=None, topic="transactions",
                out=str(tmp_path / "out"), thresholds=str(DRIFT / "thresholds.yaml"), data_version=None, push=None)
    base.update(extra)
    return type("Args", (), base)()


def test_cli_run_writes_summary_and_pushes(tmp_path):
    reference = _write_csv(tmp_path / "ref.csv", make_table(n=1500, seed=1))
    current = _write_csv(tmp_path / "cur.csv", make_table(n=600, seed=2))
    sent = []
    moment = datetime(2026, 12, 18, 10, 0, 0, 123000, tzinfo=timezone.utc)
    drifted = THRESHOLDS["drift"]["columns"][:6]  # 6 of 15 = 0.4
    args = _args(tmp_path, reference, current, push="http://vm:8428")
    summary = drift.run(args, runner=FakeRunner(drifted), now=lambda: moment,
                        post=lambda url, data: sent.append((url, data)) or 204)
    on_disk = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert on_disk["drift_detected"] is True and on_disk["drifted_columns"] == drifted
    assert on_disk["share_drifted_columns"] == pytest.approx(0.4)
    assert on_disk["n_reference"] == 1000 and on_disk["n_current"] == 600
    assert on_disk["data_quality_alerts"] == [] and on_disk["outcome"] == "drift"
    assert on_disk["retraining_candidate"] is True
    assert on_disk["generated_at"] == "2026-12-18T10:00:00.123Z"
    assert re.fullmatch(r"[0-9a-f]{32}", on_disk["data_version"])
    assert on_disk["thresholds"]["drift"]["dataset_share"] == 0.3
    assert summary["drift_detected"] is True
    assert sent[0][0] == "http://vm:8428/api/v1/import/prometheus"
    assert "chronosml_drift_detected 1 %d" % int(moment.timestamp() * 1000) in sent[0][1]
    assert (tmp_path / "out" / "report.html").is_file() and (tmp_path / "out" / "report.json").is_file()


def test_cli_data_quality_alert_is_not_a_retraining_candidate(tmp_path):
    reference = _write_csv(tmp_path / "ref.csv", make_table(n=1500, seed=1))
    bad = make_table(n=600, seed=2)
    bad.columns["Amount"][:10] = -5.0
    bad.columns["V2"][:4] = np.nan
    current = _write_csv(tmp_path / "cur.csv", bad)
    summary = drift.run(_args(tmp_path, reference, current, data_version="v-test"),
                        runner=FakeRunner(THRESHOLDS["drift"]["columns"]))
    assert summary["drift_detected"] is True  # the data also moved ...
    assert rules(summary["data_quality_alerts"]) == ["missing_values", "negative_amount"]
    assert summary["outcome"] == "data_quality_alert" and summary["retraining_candidate"] is False
    assert summary["data_version"] == "v-test"


def test_cli_errors_exit_2(tmp_path, capsys):
    ref = _write_csv(tmp_path / "ref.csv", make_table(n=300))
    out = str(tmp_path / "o")
    assert drift.main(["--reference", str(tmp_path / "none.csv"), "--current", str(ref), "--out", out]) == 2
    assert drift.main(["--reference", str(ref), "--out", out]) == 2  # no current source
    assert drift.main(["--out", out]) == 2  # argparse error
    assert drift.main(["--reference", str(ref), "--current", str(ref), "--out", out,
                       "--thresholds", str(tmp_path / "none.yaml")]) == 2
    short = tmp_path / "short.csv"
    short.write_text("Time,Amount\n1,2\n3,4\n", encoding="utf-8")
    assert drift.main(["--reference", str(short), "--current", str(ref), "--out", out]) == 2
    assert "required columns" in capsys.readouterr().err
    assert drift.main(["--reference", str(ref), "--from-kafka", "nowhere:9092", "--out", out]) == 2


# ================================================================== host: documentation and files


def test_requirements_are_pinned_and_image_files_follow_policy():
    lines = [l.strip() for l in (DRIFT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
    pins = [l for l in lines if l and not l.startswith("#")]
    assert pins and all(re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][0-9A-Za-z.]*", l) for l in pins), pins
    names = {l.split("==")[0].lower() for l in pins}
    assert {"evidently", "pandas", "numpy", "scipy", "pyyaml", "httpx"} <= names
    dockerfile = (DRIFT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm" in dockerfile and "USER 10001" in dockerfile
    assert ":latest" not in dockerfile
    assert (DRIFT / ".dockerignore").is_file()


def _adr_table():
    text = ADR.read_text(encoding="utf-8")
    rows = [l for l in text.splitlines() if l.startswith("|")]
    header = [c.strip() for c in rows[0].strip("|").split("|")]
    assert header == ["Metric", "Type", "Labels", "Producer", "Unit"], header
    out = []
    for row in rows[2:]:
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert len(cells) == 5, row
        out.append(dict(zip(header, cells)))
    return text, out


def test_adr_0018_lists_the_pushed_metrics():
    text, table = _adr_table()
    names = [r["Metric"].strip("`") for r in table]
    assert set(METRIC_NAMES) <= set(names)
    for row in table:
        if row["Metric"].strip("`") in METRIC_NAMES:
            assert row["Type"] == "gauge" and "drift" in row["Producer"]
    assert "## Status\n\nProposed" in text and "contract" in text.lower()
    index = (DECISIONS / "README.md").read_text(encoding="utf-8")
    assert "(0018-ml-lifecycle-metrics.md)" in index
    assert "ADR-0018" in (REPO_ROOT / "docs" / "handover.md").read_text(encoding="utf-8").split("## Open items", 1)[1]
    adr7 = (DECISIONS / "0007-fraud-and-drift-thresholds.md").read_text(encoding="utf-8")
    assert "mlops/drift/thresholds.yaml" in adr7 and "0.3" in adr7 and "0.05" in adr7


def test_policy_metric_names_equal_the_adr_names():
    assert sorted(policy.METRICS.values()) == sorted(METRIC_NAMES)


# ================================================================== live


def _mount(path, target, mode):
    return "%s:%s:%s" % (path.as_posix(), target, mode)


@pytest.fixture(scope="module")
def drift_env(tmp_path_factory):
    """Build the image once and generate the SYNTHETIC datasets with the repository generator."""
    require_docker()
    image = images.build_image(DRIFT, "t071-drift")
    base = tmp_path_factory.mktemp("t071")
    data = base / "data"
    data.mkdir()
    gen = _load_generator()
    gen.generate(data / "reference.csv", rows=20000, seed=42)
    gen.generate(data / "normal.csv", rows=3000, seed=43)
    gen.generate(data / "seasonal.csv", rows=3000, seed=44, profile="seasonal")
    return {"image": image, "base": base, "data": data}


def _cli(env, name, reference, current, extra=(), network=None):
    out = env["base"] / ("out-" + name)
    out.mkdir(exist_ok=True)
    out.chmod(0o777)  # the image runs as uid 10001
    cmd = ["docker", "run", "--rm", "--label", images.TEST_LABEL]
    if network:
        cmd += ["--network", network]
    cmd += ["-v", _mount(env["data"], "/data", "ro"), "-v", _mount(out, "/out", "rw"), env["image"],
            "--reference", "/data/" + reference, "--current", "/data/" + current, "--out", "/out", *extra]
    res = run(cmd, timeout=900)
    summary_path = out / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else None
    return res, summary, out


@pytest.mark.live
def test_live_normal_vs_normal_is_not_drift(drift_env):
    res, summary, out = _cli(drift_env, "normal", "reference.csv", "normal.csv")
    assert res.returncode == 0, res.stdout + res.stderr
    assert summary["drift_detected"] is False, summary["drifted_columns"]
    assert summary["share_drifted_columns"] < THRESHOLDS["drift"]["dataset_share"]
    assert summary["data_quality_alerts"] == [] and summary["outcome"] == "no_drift"
    assert summary["n_reference"] == 1000 and summary["n_current"] == 1000
    assert re.fullmatch(r"[0-9a-f]{32}", summary["data_version"])
    assert all(r["stattest"] == "K-S p_value" for r in summary["column_results"].values()), summary["column_results"]
    # output files exist and are real Evidently output
    assert "evidently" in (out / "report.html").read_text(encoding="utf-8", errors="replace").lower()
    assert json.loads((out / "report.json").read_text(encoding="utf-8"))["metrics"]
    for key in ("drift_detected", "share_drifted_columns", "drifted_columns", "data_quality_alerts",
                "n_reference", "n_current", "thresholds", "data_version", "generated_at"):
        assert key in summary, key


@pytest.mark.live
def test_live_normal_vs_seasonal_is_drift(drift_env):
    res, summary, _ = _cli(drift_env, "seasonal", "reference.csv", "seasonal.csv")
    assert res.returncode == 0, res.stdout + res.stderr
    assert summary["drift_detected"] is True, summary["share_drifted_columns"]
    assert summary["share_drifted_columns"] >= THRESHOLDS["drift"]["dataset_share"]
    # the five features the seasonal profile moves (data/DATASET.md) are among the drifted columns
    assert {"Amount", "V2", "V5", "V7", "V9"} <= set(summary["drifted_columns"]), summary["drifted_columns"]
    assert summary["data_quality_alerts"] == []
    assert summary["outcome"] == "drift" and summary["retraining_candidate"] is True


@pytest.mark.live
def test_live_corrupted_current_file_raises_data_quality_alerts(drift_env):
    lines = (drift_env["data"] / "normal.csv").read_text(encoding="utf-8").splitlines()
    header, rows = lines[0].split(","), [l.split(",") for l in lines[1:]]
    for i in range(len(rows) - 40, len(rows)):  # corrupt inside the current window (last 1000 rows)
        rows[i][header.index("V3")] = ""
        rows[i][header.index("Amount")] = "-25.0"
        rows[i][header.index("V4")] = "inf"
    keep = [i for i, h in enumerate(header) if h != "V28"]  # and drop a column
    (drift_env["data"] / "corrupted.csv").write_text(
        "\n".join(",".join(r[i] for i in keep) for r in [header] + rows) + "\n", encoding="utf-8")
    res, summary, _ = _cli(drift_env, "corrupted", "reference.csv", "corrupted.csv")
    assert res.returncode == 0, res.stdout + res.stderr  # a monitor, not a gate
    found = {(a["rule"], a["column"]) for a in summary["data_quality_alerts"]}
    assert {("missing_values", "V3"), ("negative_amount", "Amount"), ("non_finite_values", "V4"),
            ("schema_mismatch", "V28")} <= found, found
    assert summary["outcome"] == "data_quality_alert" and summary["retraining_candidate"] is False


@pytest.mark.live
def test_live_events_jsonl_current_window(drift_env):
    lines = (drift_env["data"] / "normal.csv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    events = []
    for n, line in enumerate(lines[1:801]):
        cells = dict(zip(header, line.split(",")))
        events.append(json.dumps({
            "schema_version": 1, "event_id": "e%d" % n, "transaction_id": "t%d" % n,
            "event_timestamp": "2026-12-18T10:00:00.000Z", "amount": float(cells["Amount"]),
            "features": {k: float(v) for k, v in cells.items() if k not in ("Amount", "Class")},
            "label_available": True, "label": int(float(cells["Class"])), "source": "dataset"}))
    (drift_env["data"] / "events.jsonl").write_text("\n".join(events) + "\n", encoding="utf-8")
    res, summary, _ = _cli(drift_env, "events", "reference.csv", "events.jsonl")
    assert res.returncode == 0, res.stdout + res.stderr
    assert summary["n_current"] == 800 and summary["drift_detected"] is False
    assert summary["data_quality_alerts"] == []


@pytest.mark.live
def test_live_cli_error_exit_code(drift_env):
    res, summary, _ = _cli(drift_env, "error", "reference.csv", "does-not-exist.csv")
    assert res.returncode == 2 and summary is None
    assert "drift: error" in res.stderr


@pytest.mark.live
def test_live_push_into_victoriametrics_and_read_back(drift_env):
    port = images.free_port()
    vm_name = "chronosml-test-vm-%d" % port
    with images.network() as net:
        with images.container(
                PINNED_IMAGES["victoriametrics"],
                args=["-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"],
                network=net, ports={8428: port}, name=vm_name):
            base = "http://127.0.0.1:%d" % port
            images.wait_http(base + "/health", timeout=120)
            before = time.time()
            res, summary, _ = _cli(drift_env, "push", "reference.csv", "seasonal.csv",
                                   extra=["--push", "http://%s:8428" % vm_name], network=net)
            assert res.returncode == 0, res.stdout + res.stderr
            assert summary["drift_detected"] is True
            urllib.request.urlopen(urllib.request.Request(base + "/internal/force_flush", data=b""), timeout=30).read()

            def query(name):
                deadline = time.time() + 30
                while time.time() < deadline:
                    url = base + "/api/v1/query?" + urllib.parse.urlencode({"query": name})
                    with urllib.request.urlopen(url, timeout=30) as resp:
                        payload = json.loads(resp.read().decode("utf-8"))
                    if payload["status"] == "success" and payload["data"]["result"]:
                        return float(payload["data"]["result"][0]["value"][1])
                    time.sleep(0.5)
                pytest.fail("no data for %s" % name)

            assert query("chronosml_drift_detected") == 1.0
            assert query("chronosml_drift_share_drifted_columns") == pytest.approx(summary["share_drifted_columns"])
            assert query("chronosml_data_quality_alerts") == 0.0
            assert before - 5 <= query("chronosml_drift_last_run_timestamp_seconds") <= time.time() + 5
