"""T-048: versioned event schema v1 and inference API pydantic models."""
import copy
import importlib.util
import json
import sys

import pytest
from pydantic import ValidationError

from tests._lib import event_schema as ref
from tests._lib.paths import REPO_ROOT

SCHEMAS = REPO_ROOT / "application" / "schemas"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
VALID = sorted((FIXTURES / "events" / "valid").glob("*.json"))
INVALID_DIR = FIXTURES / "events" / "invalid"
INVALID = sorted(p for p in INVALID_DIR.glob("*.json") if p.name != "expected.json")


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cs = _load_module("chronosml_schemas", SCHEMAS / "chronosml_schemas.py")
exporter = _load_module("chronosml_schemas_export", SCHEMAS / "export.py")


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _lf(data):
    return data.replace(b"\r\n", b"\n")


def test_constants():
    assert cs.FEATURE_NAMES[0] == "Time"
    assert cs.FEATURE_NAMES[1:] == ["V%d" % i for i in range(1, 29)]
    assert len(cs.FEATURE_NAMES) == 29
    assert cs.MODEL_FEATURES == cs.FEATURE_NAMES + ["Amount"]
    assert cs.FEATURE_NAMES == ref.FEATURE_NAMES


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_valid_fixture_validates(path):
    event, message = cs.validate_event(_load(path))
    assert message == ""
    assert isinstance(event, cs.TransactionEventV1)
    assert event.schema_version == 1


def test_invalid_fixtures_fail_with_expected_message():
    expected = _load(INVALID_DIR / "expected.json")
    assert sorted(expected) == [p.name for p in INVALID]
    for path in INVALID:
        event, message = cs.validate_event(_load(path))
        assert event is None, path.name
        assert expected[path.name] in message, (path.name, message)


def test_missing_and_extra_feature_name_the_field():
    event = _load(VALID[0])
    missing = copy.deepcopy(event)
    del missing["features"]["V3"]
    assert "features.V3 is missing" in cs.validate_event(missing)[1]
    extra = copy.deepcopy(event)
    extra["features"]["V29"] = 1.0
    assert "features.V29" in cs.validate_event(extra)[1]


def test_non_object_inputs():
    assert cs.validate_event([]) == (None, "event must be a JSON object")
    assert cs.validate_event(None)[0] is None
    event = _load(VALID[0])
    event["features"] = [1, 2]
    assert "features must be an object" in cs.validate_event(event)[1]


def test_rejects_bool_nan_inf_and_strings():
    event = _load(VALID[0])
    for value in (True, False, float("nan"), float("inf"), float("-inf"), "1.5", None):
        for target in ("amount", "features.V1"):
            bad = copy.deepcopy(event)
            if target == "amount":
                bad["amount"] = value
            else:
                bad["features"]["V1"] = value
            assert cs.validate_event(bad)[0] is None, (target, value)


def _mutations(event):
    """Deterministic set of single-point mutations of a valid event."""
    bad_values = [
        None, True, False, 0, 1, 2, -1, 1.0, 0.5, "", "x", "1", [], {},
        float("nan"), float("inf"), "2026-12-06T10:15:30.100Z",
        "2026-12-06T10:15:30Z", "2026-13-06T10:15:30.100Z",
        "0f8fad5b-d9cb-469f-a165-70867728950e", "not-a-uuid",
        "dataset", "drift-injection", "poisoned-test", "other",
    ]
    out = []
    for key in event:
        if key == "features":
            continue
        deleted = copy.deepcopy(event)
        del deleted[key]
        out.append(("delete " + key, deleted))
        for value in bad_values:
            mutated = copy.deepcopy(event)
            mutated[key] = value
            out.append(("%s=%r" % (key, value), mutated))
    for name in event["features"]:
        deleted = copy.deepcopy(event)
        del deleted["features"][name]
        out.append(("delete features." + name, deleted))
        for value in bad_values:
            mutated = copy.deepcopy(event)
            mutated["features"][name] = value
            out.append(("features.%s=%r" % (name, value), mutated))
    for extra in ("V0", "V29", "Amount", "foo"):
        mutated = copy.deepcopy(event)
        mutated["features"][extra] = 1.0
        out.append(("extra features." + extra, mutated))
    unknown = copy.deepcopy(event)
    unknown["unknown_top_level"] = 1
    out.append(("unknown top-level field", unknown))
    # label / label_available combinations
    for available in (True, False):
        for label in (None, 0, 1):
            mutated = copy.deepcopy(event)
            mutated["label_available"] = available
            mutated["label"] = label
            out.append(("combo %s/%s" % (available, label), mutated))
    return out


def test_agrees_with_reference_validator_on_fixtures():
    for path in VALID + INVALID:
        obj = _load(path)
        ours = cs.validate_event(obj)[0] is not None
        assert ours == (ref.validate_event(obj) == []), path.name


def test_agrees_with_reference_validator_on_mutations():
    count = 0
    accepted = rejected = 0
    for path in VALID:
        for label, mutated in _mutations(_load(path)):
            ours = cs.validate_event(mutated)[0] is not None
            theirs = ref.validate_event(mutated) == []
            assert ours == theirs, (path.name, label, cs.validate_event(mutated)[1])
            accepted += ours
            rejected += not ours
            count += 1
    assert count > 1000
    assert accepted > 0 and rejected > 0


def test_model_validation_error_is_raised_directly():
    with pytest.raises(ValidationError):
        cs.TransactionEventV1.model_validate({})


API = FIXTURES / "api"
MODEL_OF_FIXTURE = [
    ("predict_request.json", cs.PredictRequest),
    ("predict_response.json", cs.PredictResponse),
    ("error_response.json", cs.ErrorResponse),
    ("ready_200.json", cs.ReadyResponse),
    ("ready_503.json", cs.ReadyResponse),
]
EXAMPLE_OF_MODEL = {
    "transaction-event.v1.example.json": cs.TransactionEventV1,
    "predict-request.example.json": cs.PredictRequest,
    "predict-response.example.json": cs.PredictResponse,
    "ready-response.200.example.json": cs.ReadyResponse,
    "ready-response.503.example.json": cs.ReadyResponse,
    "error-response.example.json": cs.ErrorResponse,
}


@pytest.mark.parametrize("name,model", MODEL_OF_FIXTURE, ids=[m[0] for m in MODEL_OF_FIXTURE])
def test_api_fixtures_validate(name, model):
    model.model_validate(_load(API / name))


@pytest.mark.parametrize("name", sorted(EXAMPLE_OF_MODEL))
def test_examples_validate_and_have_all_features(name):
    data = _load(SCHEMAS / "examples" / name)
    EXAMPLE_OF_MODEL[name].model_validate(data)
    if "features" in data:
        assert list(data["features"]) == cs.FEATURE_NAMES
    if name.startswith("transaction-event"):
        assert cs.validate_event(data)[1] == ""
        assert data["event_id"] == "0f8fad5b-d9cb-469f-a165-70867728950e"
        assert data["transaction_id"] == "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    if name == "predict-request.example.json":
        event = _load(SCHEMAS / "examples" / "transaction-event.v1.example.json")
        assert data["features"] == event["features"] and data["amount"] == event["amount"]


def test_examples_folder_is_complete():
    names = {p.name for p in (SCHEMAS / "examples").glob("*.json")}
    assert names == set(EXAMPLE_OF_MODEL)


def test_api_models_agree_with_reference_validators():
    request = _load(API / "predict_request.json")
    response = _load(API / "predict_response.json")
    error = _load(API / "error_response.json")
    ready200 = _load(API / "ready_200.json")
    ready503 = _load(API / "ready_503.json")

    def ok(model, obj):
        try:
            model.model_validate(obj)
            return True
        except ValidationError:
            return False

    no_v3 = copy.deepcopy(request)
    del no_v3["features"]["V3"]
    assert not ok(cs.PredictRequest, no_v3)
    assert ref.validate_predict_request(no_v3)
    with pytest.raises(ValidationError) as info:
        cs.PredictRequest.model_validate(no_v3)
    assert "features.V3 is missing" in cs.format_errors(info.value)

    cases = [
        (cs.PredictResponse, ref.validate_predict_response, response, dict(response, decision="legit")),
        (cs.PredictResponse, ref.validate_predict_response, response, dict(response, fraud_score=1.5)),
        (cs.PredictResponse, ref.validate_predict_response, response, dict(response, model_version="")),
        (cs.PredictResponse, ref.validate_predict_response, response, dict(response, scored_at="2026-12-06")),
        (cs.PredictResponse, ref.validate_predict_response, response, dict(response, fraud_score=True)),
        (cs.PredictRequest, ref.validate_predict_request, request, dict(request, amount=True)),
        (cs.PredictRequest, ref.validate_predict_request, request, dict(request, transaction_id="x")),
        (cs.ErrorResponse, ref.validate_error, error, {"error": dict(error["error"], code="nope")}),
        (cs.ErrorResponse, ref.validate_error, error, {"error": dict(error["error"], request_id="")}),
        (cs.ErrorResponse, ref.validate_error, error, {"error": "x"}),
        (cs.ReadyResponse, ref.validate_ready_200, ready200, dict(ready200, status="not_ready")),
        (
            cs.ReadyResponse,
            ref.validate_ready_200,
            ready200,
            dict(ready200, checks=dict(ready200["checks"], postgres="fail")),
        ),
        (cs.ReadyResponse, ref.validate_ready_200, ready200, {k: v for k, v in ready200.items() if k != "model_name"}),
        (cs.ReadyResponse, ref.validate_ready_503, ready503, dict(ready503, status="ready")),
        (
            cs.ReadyResponse,
            ref.validate_ready_503,
            ready503,
            dict(ready503, checks={"model": "ok", "postgres": "ok", "redpanda": "ok"}),
        ),
        (
            cs.ReadyResponse,
            ref.validate_ready_503,
            ready503,
            dict(ready503, checks={"model": "ok", "postgres": "maybe", "redpanda": "ok"}),
        ),
    ]
    for model, validator, good, bad in cases:
        assert ok(model, good) and validator(good) == []
        assert not ok(model, bad), bad
        assert validator(bad), bad


def test_committed_json_schemas_equal_fresh_export(tmp_path):
    expected = {
        "transaction-event.v1.schema.json",
        "predict-request.schema.json",
        "predict-response.schema.json",
        "ready-response.schema.json",
        "error-response.schema.json",
    }
    committed = SCHEMAS / "json"
    assert {p.name for p in committed.glob("*.json")} == expected
    out = tmp_path / "json"
    paths = exporter.export(out)
    assert {p.name for p in paths} == expected
    for name in expected:
        assert _lf((out / name).read_bytes()) == _lf((committed / name).read_bytes()), name
        json.loads((committed / name).read_text(encoding="utf-8"))


def test_event_json_schema_lists_all_features():
    schema = _load(SCHEMAS / "json" / "transaction-event.v1.schema.json")
    features = schema["$defs"]["TransactionFeatures"]
    assert list(features["properties"]) == cs.FEATURE_NAMES
    assert features["additionalProperties"] is False
    assert sorted(features["required"]) == sorted(cs.FEATURE_NAMES)
    assert schema["properties"]["schema_version"]["const"] == 1
