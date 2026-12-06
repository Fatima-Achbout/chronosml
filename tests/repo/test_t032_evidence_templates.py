import re

from tests._lib import paths

EVID = paths.REPO_ROOT / "docs" / "evidence"
FILES = [
    "README.md",
    "scenario-1-poisoned-data.md",
    "scenario-2-drift-retraining.md",
    "scenario-3-predictive-scaling.md",
    "load-test-report.md",
    "chaos-experiment-report.md",
]
TEMPLATES = FILES[1:]
SCENARIO_ITEMS = {
    "scenario-1-poisoned-data.md": [
        "pipeline log", "check result", "deployment status", "active model version"],
    "scenario-2-drift-retraining.md": [
        "drift report", "Prefect run", "metric comparison", "MLflow version",
        "deployment history"],
    "scenario-3-predictive-scaling.md": [
        "Grafana curves", "predicted metric", "KEDA events", "pod count", "latency"],
}
REPORT_TERMS = ["hardware", "duration", "p50", "p95", "p99", "pass criteria"]
MEASURE_LABEL = re.compile(
    r"\b(p50|p95|p99|throughput|duration|error rate)\b", re.I)
ID_REGEX = r"^(SC1|SC2|SC3|LOAD|CHAOS|E2E)-[0-9]{8}-[0-9]{2}$"
PLACEHOLDER = "TODO(measure)"


def _text(name):
    return (EVID / name).read_text(encoding="utf-8")


def test_all_files_exist():
    assert not [f for f in FILES if not (EVID / f).is_file()]


def test_scenario_templates_have_evidence_items():
    for name, items in SCENARIO_ITEMS.items():
        text = _text(name)
        missing = [i for i in items if i.lower() not in text.lower()]
        assert not missing, (name, missing)


def test_templates_have_required_sections():
    for name in TEMPLATES:
        text = _text(name)
        assert re.search(r"^## Reproduction commands", text, re.M), name
        assert re.search(r"^## Verdict\s+NOT RUN\s*$", text, re.M), name
        assert re.search(r"^## Observed result", text, re.M), name
    for name in SCENARIO_ITEMS:
        text = _text(name)
        for section in ["Precondition", "Trigger", "Expected result", "Evidence list"]:
            assert re.search(r"^## %s" % section, text, re.M), (name, section)
        rows = [l for l in text.splitlines()
                if l.startswith("|") and not l.startswith("|--") and "Owner" not in l]
        assert rows, name
        for row in rows:
            owner = row.split("|")[2].strip()
            assert owner in {"E1", "E2", "E3"}, (name, row)


def test_report_templates_have_required_fields():
    for name in ["load-test-report.md", "chaos-experiment-report.md"]:
        text = _text(name).lower()
        missing = [t for t in REPORT_TERMS if t.lower() not in text]
        assert not missing, (name, missing)
        assert "cpu" in text and "ram" in text and "os" in text and "docker" in text


def test_measurement_lines_are_placeholders_only():
    checked = 0
    for name in TEMPLATES:
        for line in _text(name).splitlines():
            m = re.match(r"^\s*[-*]\s+([^:]+):(.*)$", line)
            if not m or not MEASURE_LABEL.search(m.group(1)):
                continue
            checked += 1
            value = m.group(2)
            assert PLACEHOLDER in value, (name, line)
            assert not re.search(r"\d", value.replace(PLACEHOLDER, "")), (name, line)
    assert checked >= 15


def test_every_template_marks_missing_measurements():
    for name in ["scenario-3-predictive-scaling.md", "load-test-report.md",
                 "chaos-experiment-report.md"]:
        for label in ["p50", "p95", "p99", "Throughput", "Duration", "Error rate"]:
            assert re.search(r"^- %s: TODO\(measure\)$" % label, _text(name), re.M), (
                name, label)


def test_readme_defines_test_id_scheme():
    text = _text("README.md")
    assert ID_REGEX in text
    assert "docs/evidence/runs/<test-id>/" in text
    for part in ["logs/", "screenshots/", "csv/", "summary.md"]:
        assert part in text
    assert "ISO 8601" in text and "UTC" in text
    for owner in ["E1", "E2", "E3"]:
        assert "`%s`" % owner in text
    assert PLACEHOLDER in text
    assert "nothing is filled in without a real run" in text.lower()


def test_example_ids_match_regex():
    rx = re.compile(ID_REGEX)
    text = _text("README.md")
    examples = re.findall(r"`((?:SC[123]|LOAD|CHAOS|E2E)-\d{8}-\d{2})`", text)
    assert len(examples) >= 3
    for ex in examples:
        assert rx.match(ex), ex
    for good in ["SC1-20261206-01", "SC2-20261206-12", "SC3-20270101-99",
                 "LOAD-20261207-02", "CHAOS-20261208-01", "E2E-20261209-03"]:
        assert rx.match(good), good
    for bad in ["SC4-20261206-01", "SC1-2026126-01", "LOAD-20261207-1",
                "chaos-20261208-01", "E2E-20261209-001", "SC1-20261206-01x"]:
        assert not rx.match(bad), bad
