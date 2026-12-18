"""T-008: contract fixtures (sample events, API payloads, synthetic dataset, stub init.sql)."""
import csv
import importlib.util
import json
import re

import pytest

from tests._lib import event_schema as es
from tests._lib.paths import REPO_ROOT

FIXTURES = REPO_ROOT / "tests" / "fixtures"
VALID = sorted((FIXTURES / "events" / "valid").glob("*.json"))
INVALID_DIR = FIXTURES / "events" / "invalid"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_valid_events_have_required_variety():
    assert len(VALID) >= 3
    events = [_load(p) for p in VALID]
    assert any(e["label"] == 1 for e in events)
    assert any(e["label"] == 0 for e in events)
    assert any(e["label"] is None and e["label_available"] is False for e in events)


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_valid_event_validates(path):
    assert es.validate_event(_load(path)) == []


def test_sample_jsonl_matches_valid_events():
    lines = (FIXTURES / "events" / "sample.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(x) for x in lines] == [_load(p) for p in VALID]


def test_invalid_events_fail_with_expected_substring():
    expected = _load(INVALID_DIR / "expected.json")
    files = sorted(p for p in INVALID_DIR.glob("*.json") if p.name != "expected.json")
    assert len(files) >= 5
    assert sorted(expected) == [p.name for p in files]
    for path in files:
        errors = es.validate_event(_load(path))
        assert errors, path.name
        assert any(expected[path.name] in e for e in errors), (path.name, errors)
    names = {p.stem for p in files}
    assert {"missing_v3", "schema_version_2", "label_2", "bad_uuid", "amount_not_numeric"} <= names


def test_validator_rejects_other_violations():
    event = _load(VALID[0])
    for field, value in [
        ("event_timestamp", "2026-12-06T10:15:30Z"),
        ("event_timestamp", "2026-12-06T10:15:30.100+01:00"),
        ("label_available", "yes"),
        ("source", "other"),
        ("amount", True),
    ]:
        bad = dict(event, **{field: value})
        assert es.validate_event(bad), (field, value)
    bad = dict(event, features=dict(event["features"], V29=1.0))
    assert es.validate_event(bad)
    assert es.validate_event([]) == ["event must be a JSON object"]


def test_api_fixtures_validate():
    api = FIXTURES / "api"
    assert es.validate_predict_request(_load(api / "predict_request.json")) == []
    assert es.validate_predict_response(_load(api / "predict_response.json")) == []
    assert es.validate_error(_load(api / "error_response.json"), status=400) == []
    assert es.validate_ready_200(_load(api / "ready_200.json")) == []
    assert es.validate_ready_503(_load(api / "ready_503.json")) == []


def test_api_validators_reject_bad_payloads():
    response = _load(FIXTURES / "api" / "predict_response.json")
    assert es.validate_predict_response(dict(response, decision="legit"))
    assert es.validate_predict_response(dict(response, fraud_score=1.5))
    assert es.validate_error({"error": {"code": "nope", "message": "m", "request_id": "r"}})
    request = _load(FIXTURES / "api" / "predict_request.json")
    del request["features"]["V3"]
    assert es.validate_predict_request(request)


def test_csv_has_lf_line_endings_only():
    data = (FIXTURES / "data" / "creditcard_sample.csv").read_bytes()
    assert b"\r" not in data, "creditcard_sample.csv must use LF line endings (see tests/fixtures/.gitattributes)"


def test_csv_regenerates_byte_identical(tmp_path):
    script = FIXTURES / "data" / "generate_sample.py"
    spec = importlib.util.spec_from_file_location("generate_sample", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = tmp_path / "creditcard_sample.csv"
    module.generate(out)
    assert out.read_bytes() == (FIXTURES / "data" / "creditcard_sample.csv").read_bytes()


def test_csv_shape():
    with open(FIXTURES / "data" / "creditcard_sample.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header, data = rows[0], rows[1:]
    assert header == ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]
    assert len(header) == 31  # Time, V1..V28, Amount, Class
    assert len(data) == 200
    assert all(len(r) == len(header) for r in data)
    frauds = sum(1 for r in data if r[-1] == "1")
    assert {r[-1] for r in data} == {"0", "1"}
    assert 2 <= frauds <= 6


def test_sample_model_fixture_files():
    model_dir = FIXTURES / "model"
    assert sorted(p.name for p in model_dir.iterdir()) == ["metadata.json", "model.json", "model.json.sha256"]
    for path in model_dir.iterdir():
        assert b"\r" not in path.read_bytes(), path.name
    doc = _load(model_dir / "model.json")
    assert "learner" in doc
    meta = _load(model_dir / "metadata.json")
    assert meta["model_name"] == "chronosml-fraud"
    assert meta["metrics"]["dataset"] == "synthetic"


def _normalize(sql):
    return re.sub(r"\s+", " ", sql).strip()


def test_init_sql_equals_contract_block():
    contract = (REPO_ROOT / "docs" / "CONTRACT.md").read_text(encoding="utf-8")
    section = contract.split("## 6.", 1)[1].split("\n## ", 1)[0]
    block = re.search(r"```sql\n(.*?)```", section, re.S).group(1)
    lines = (FIXTURES / "db" / "init.sql").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "-- STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)"
    body = []
    header = True
    for line in lines:
        if header and line.startswith("--"):
            continue
        header = False
        body.append(line)
    assert _normalize("\n".join(body)) == _normalize(block)
