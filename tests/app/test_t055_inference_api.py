"""T-055: inference API HTTP layer (application/inference-api, package chronos_inference)."""
import hashlib
import json
import logging
import re
import shutil
import sys
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from tests._lib import contract, dockerfile_policy
from tests._lib.paths import REPO_ROOT

API_DIR = REPO_ROOT / "application" / "inference-api"
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "api"

sys.path.insert(0, str(API_DIR))
from chronos_inference import artifact, config as config_mod, model as model_mod, schemas  # noqa: E402
from chronos_inference.__main__ import main  # noqa: E402
from chronos_inference.api import NO_MODEL_VERSION, create_app  # noqa: E402
from chronos_inference.probes import Probes  # noqa: E402

PASSWORD = "pw-sentinel-8c1f-not-a-real-secret"
ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "redpanda:9092",
    "TOPIC_TRANSACTIONS": "transactions",
    "TOPIC_TRANSACTIONS_DLQ": "transactions.dlq",
    "KAFKA_CONSUMER_GROUP": "inference-api",
    "POSTGRES_HOST": "postgres",
    "POSTGRES_PORT": "5432",
    "POSTGRES_USER": "chronos",
    "POSTGRES_PASSWORD": PASSWORD,
    "POSTGRES_DB": "chronosml",
    "MODEL_URI": "",
    "MODEL_PATH": "/models/model.json",
    "FRAUD_THRESHOLD": "0.5",
    "LOG_LEVEL": "INFO",
}
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ fakes


class FakeBackend:
    name = "chronosml-fraud"
    version = "3"
    sha256 = "a" * 64

    def __init__(self, score=0.9132, error=None):
        self.score = score
        self.error = error
        self.rows = []

    def predict_proba(self, rows):
        self.rows.extend(rows)
        if self.error:
            raise self.error
        return [self.score for _ in rows]


def probes(postgres=True, redpanda=True):
    return Probes(postgres=lambda: postgres, redpanda=lambda: redpanda)


def make_client(backend="default", threshold="0.5", pg=True, rp=True, **kw):
    cfg = config_mod.load_config(dict(ENV, FRAUD_THRESHOLD=threshold))
    backend = FakeBackend() if backend == "default" else backend
    app = create_app(cfg, backend, probes(pg, rp))
    return TestClient(app, **kw), backend


@pytest.fixture(autouse=True)
def restore_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


# ----------------------------------------------------------------- config


def test_config_defaults_and_values():
    cfg = config_mod.load_config(dict(ENV, FRAUD_THRESHOLD=""))
    assert cfg.fraud_threshold == 0.5
    assert cfg.postgres_port == 5432 and cfg.model_path == "/models/model.json" and cfg.model_uri == ""
    assert PASSWORD not in repr(cfg)
    assert config_mod.load_config(dict(ENV, FRAUD_THRESHOLD="0")).fraud_threshold == 0.0
    assert config_mod.load_config(dict(ENV, FRAUD_THRESHOLD="1")).fraud_threshold == 1.0


def test_config_model_uri_only_is_accepted():
    cfg = config_mod.load_config(dict(ENV, MODEL_PATH="", MODEL_URI="models:/chronosml-fraud@champion"))
    assert cfg.model_uri and cfg.model_path == ""


@pytest.mark.parametrize("bad", ["-0.1", "1.5", "abc", "nan", "inf"])
def test_config_rejects_bad_threshold_without_echoing_it(bad):
    with pytest.raises(config_mod.ConfigError) as exc:
        config_mod.load_config(dict(ENV, FRAUD_THRESHOLD=bad))
    assert "FRAUD_THRESHOLD" in str(exc.value) and bad not in str(exc.value)


def test_config_names_every_missing_variable_but_no_values():
    env = {k: v for k, v in ENV.items() if k not in ("TOPIC_TRANSACTIONS", "POSTGRES_DB", "MODEL_PATH")}
    with pytest.raises(config_mod.ConfigError) as exc:
        config_mod.load_config(env)
    text = str(exc.value)
    assert all(name in text for name in ("TOPIC_TRANSACTIONS", "POSTGRES_DB", "MODEL_PATH"))
    assert PASSWORD not in text


@pytest.mark.parametrize("bad", ["abc", "0", "70000"])
def test_config_rejects_bad_port(bad):
    with pytest.raises(config_mod.ConfigError, match="POSTGRES_PORT"):
        config_mod.load_config(dict(ENV, POSTGRES_PORT=bad))


# ------------------------------------------------------------ health/ready


def test_health():
    client, _ = make_client(pg=False, rp=False, backend=None)
    response = client.get("/health")
    assert response.status_code == 200 and response.json() == {"status": "ok"}


def test_ready_200_matches_fixture():
    client, _ = make_client()
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == fixture("ready_200.json")
    schemas.ReadyResponse.model_validate(response.json())


def test_ready_503_matches_fixture():
    client, _ = make_client(pg=False)
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == fixture("ready_503.json")
    schemas.ReadyResponse.model_validate(response.json())


def test_ready_503_without_model_and_with_raising_probe():
    cfg = config_mod.load_config(ENV)

    def boom():
        raise OSError("down")

    app = create_app(cfg, None, Probes(postgres=boom, redpanda=lambda: True))
    response = TestClient(app).get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "checks": {"model": "fail", "postgres": "fail", "redpanda": "ok"}}


# ----------------------------------------------------------------- predict


def test_predict_200_matches_fixture_shape():
    client, backend = make_client()
    request = fixture("predict_request.json")
    response = client.post("/predict", json=request)
    assert response.status_code == 200
    body = response.json()
    expected = fixture("predict_response.json")
    assert set(body) == set(expected)
    assert {k: v for k, v in body.items() if k != "scored_at"} == {k: v for k, v in expected.items() if k != "scored_at"}
    assert TS_RE.match(body["scored_at"])
    datetime.strptime(body["scored_at"], "%Y-%m-%dT%H:%M:%S.%fZ")
    schemas.PredictResponse.model_validate(body)
    assert response.headers["x-model-version"] == "3"
    assert response.headers["content-type"].startswith("application/json")
    # the model receives one row in MODEL_FEATURES order, Amount last
    assert len(backend.rows) == 1
    features = request["features"]
    assert backend.rows[0] == [features[name] for name in schemas.FEATURE_NAMES] + [request["amount"]]
    assert len(backend.rows[0]) == len(schemas.MODEL_FEATURES) == 30


@pytest.mark.parametrize(
    "score,threshold,decision",
    [
        (0.5, "0.5", "fraud"),  # boundary is fraud
        (0.4999999, "0.5", "legit"),
        (0.5000001, "0.5", "fraud"),
        (0.8, "0.9", "legit"),
        (0.9, "0.9", "fraud"),
        (0.0, "0", "fraud"),
        (1.0, "1", "fraud"),
        (0.0, "0.5", "legit"),
    ],
)
def test_threshold_boundary(score, threshold, decision):
    client, _ = make_client(backend=FakeBackend(score=score), threshold=threshold)
    body = client.post("/predict", json=fixture("predict_request.json")).json()
    assert body["decision"] == decision
    assert body["fraud_score"] == score and body["threshold"] == float(threshold)


def test_predict_validation_errors_are_422_with_field_names():
    client, backend = make_client()
    request = fixture("predict_request.json")

    missing = json.loads(json.dumps(request))
    del missing["features"]["V3"]
    response = client.post("/predict", json=missing)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["message"] == fixture("error_response.json")["error"]["message"] == "features.V3 is missing"
    assert re.fullmatch(r"[0-9a-f]{8}", error["request_id"])
    schemas.ErrorResponse.model_validate(response.json())

    wrong_type = json.loads(json.dumps(request))
    wrong_type["features"]["V3"] = "x"
    assert "features.V3 must be a number" in client.post("/predict", json=wrong_type).json()["error"]["message"]

    extra = json.loads(json.dumps(request))
    extra["features"]["V99"] = 1.0
    assert "features.V99 is not an allowed feature" in client.post("/predict", json=extra).json()["error"]["message"]

    bad_id = dict(request, transaction_id="not-a-uuid")
    assert "transaction_id is not a valid UUID string" in client.post("/predict", json=bad_id).json()["error"]["message"]

    no_amount = {k: v for k, v in request.items() if k != "amount"}
    assert client.post("/predict", json=no_amount).json()["error"]["message"] == "amount is missing"

    for body in ([1, 2], "text", 5):
        response = client.post("/predict", json=body)
        assert response.status_code == 422, body
        assert response.json()["error"]["message"] == "request must be a JSON object"
    empty = client.post("/predict")
    assert empty.status_code == 422 and empty.json()["error"]["message"] == "request body is missing"
    assert backend.rows == []  # nothing invalid reached the model


def test_predict_malformed_json_is_400():
    client, backend = make_client()
    response = client.post("/predict", content=b'{"transaction_id": ', headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request" and re.fullmatch(r"[0-9a-f]{8}", error["request_id"])
    assert response.headers["x-model-version"] == "3"
    assert backend.rows == []


def test_unknown_path_and_wrong_method():
    client, _ = make_client()
    not_found = client.get("/nope")
    assert not_found.status_code == 404 and not_found.json()["error"]["code"] == "invalid_request"
    wrong = client.get("/predict")
    assert wrong.status_code == 405 and wrong.json()["error"]["code"] == "invalid_request"
    assert client.post("/health").status_code == 405
    for response in (not_found, wrong):
        assert response.headers["x-model-version"] == "3"
        schemas.ErrorResponse.model_validate(response.json())


def test_no_model_gives_503_not_ready_and_documented_header():
    client, _ = make_client(backend=None)
    response = client.post("/predict", json=fixture("predict_request.json"))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "not_ready"
    assert response.headers["x-model-version"] == NO_MODEL_VERSION == "none"
    assert client.get("/health").headers["x-model-version"] == "none"
    assert client.get("/ready").headers["x-model-version"] == "none"
    assert client.get("/metrics").headers["x-model-version"] == "none"
    assert "chronosml_model_info{" not in client.get("/metrics").text


def test_model_failure_is_500_without_stack_trace():
    client, _ = make_client(backend=FakeBackend(error=RuntimeError("secret-internal-detail")))
    response = client.post("/predict", json=fixture("predict_request.json"))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret-internal-detail" not in response.text and "Traceback" not in response.text
    assert response.headers["x-model-version"] == "3"
    for bad in (float("nan"), 1.5, -0.1):
        client, _ = make_client(backend=FakeBackend(score=bad))
        assert client.post("/predict", json=fixture("predict_request.json")).status_code == 500


def test_unexpected_exception_in_a_route_is_a_clean_500():
    client, _ = make_client(raise_server_exceptions=False)

    def boom():
        raise RuntimeError("secret-internal-detail")

    client.app.add_api_route("/boom", boom, methods=["GET"])
    response = client.get("/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error" and re.fullmatch(r"[0-9a-f]{8}", body["error"]["request_id"])
    assert "secret-internal-detail" not in response.text and "Traceback" not in response.text
    assert response.headers["x-model-version"] == "3"
    text = client.get("/metrics").text
    assert 'chronosml_errors_total{service="inference-api",type="internal"} 1' in text
    assert 'chronosml_http_requests_total{method="GET",path="other",status="500"} 1' in text


def test_start_consumer_is_not_part_of_this_layer():
    with pytest.raises(NotImplementedError):
        create_app(config_mod.load_config(ENV), FakeBackend(), probes(), start_consumer=True)


# ----------------------------------------------------------------- metrics


def _inference_metric_names():
    rows = contract._table(contract._section(4), ["Metric", "Exposed by"])
    names = [
        contract._name(row["Metric"])
        for row in rows
        if "inference-api" in row["Exposed by"] or "all custom services" in row["Exposed by"]
    ]
    assert len(names) == 9, names
    return names


def _parse_metrics(text):
    types, samples = {}, []
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            _, _, name, kind = line.split()
            types[name] = kind
        elif line and not line.startswith("#"):
            match = re.fullmatch(r"(\w+)(?:\{(.*)\})? (\S+)", line)
            assert match, line
            labels = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', match.group(2) or ""))
            samples.append((match.group(1), labels, float(match.group(3))))
    return types, samples


def test_metrics_expose_every_contract_metric():
    client, _ = make_client()
    client.post("/predict", json=fixture("predict_request.json"))
    client.post("/predict", content=b"{", headers={"Content-Type": "application/json"})
    client.get("/health")
    client.get("/nope")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    types, samples = _parse_metrics(response.text)
    contract_metrics = contract.metrics()
    buckets = contract.latency_buckets()
    assert buckets[0] == 0.001 and buckets[-1] == 1

    for name in _inference_metric_names():
        assert types.get(name) == contract_metrics[name]["type"], name
        series = [labels for sample, labels, _ in samples if sample in (name, name + "_bucket", name + "_sum", name + "_count")]
        assert series, "no sample for %s" % name
        for labels in series:
            assert sorted(k for k in labels if k != "le") == sorted(contract_metrics[name]["labels"]), name
        if contract_metrics[name]["type"] == "histogram":
            seen = [labels["le"] for sample, labels, _ in samples if sample == name + "_bucket" and
                    {k: v for k, v in labels.items() if k != "le"} == {k: v for k, v in series[0].items() if k != "le"}]
            assert [float(x) for x in seen[:-1]] == buckets and seen[-1] == "+Inf", name

    def value(name, **labels):
        return [v for sample, got, v in samples if sample == name and got == labels]

    assert value("chronosml_model_info", model_name="chronosml-fraud", model_version="3", model_sha256="a" * 64) == [1.0]
    assert value("chronosml_predictions_total", decision="fraud", model_version="3") == [1.0]
    assert value("chronosml_predictions_total", decision="legit", model_version="3") == [0.0]
    assert value("chronosml_inference_duration_seconds_count", model_version="3") == [1.0]
    assert value("chronosml_http_requests_total", method="POST", path="/predict", status="200") == [1.0]
    assert value("chronosml_http_requests_total", method="POST", path="/predict", status="400") == [1.0]
    assert value("chronosml_http_requests_total", method="GET", path="other", status="404") == [1.0]
    assert value("chronosml_http_request_duration_seconds_count", method="POST", path="/predict") == [2.0]
    assert value("chronosml_errors_total", service="inference-api", type="validation") == [1.0]
    for kind in ("model", "db", "kafka", "internal"):
        assert value("chronosml_errors_total", service="inference-api", type=kind) == [0.0]
    paths = {labels["path"] for sample, labels, _ in samples if sample == "chronosml_http_requests_total"}
    assert paths <= {"/health", "/ready", "/predict", "/metrics", "other"}


def test_metrics_path_label_is_limited_to_known_routes():
    client, _ = make_client()
    for i in range(5):
        client.get("/random/%d" % i)
    _, samples = _parse_metrics(client.get("/metrics").text)
    paths = {labels["path"] for sample, labels, _ in samples if sample == "chronosml_http_requests_total"}
    assert paths == {"other"}


def test_errors_counted_for_missing_model():
    client, _ = make_client(backend=None)
    client.post("/predict", json=fixture("predict_request.json"))
    assert 'chronosml_errors_total{service="inference-api",type="model"} 1' in client.get("/metrics").text


# ------------------------------------------------------------- FileModel


META = {"version": 3, "train_date": "2026-12-06T10:00:00Z", "metrics": {}, "data_version": "synthetic-v1"}
MODEL_BYTES = b'{"learner": {"fake": true}}'


class Spy:
    """Loader and predictor fakes; `loaded` records parsed payloads."""

    def __init__(self):
        self.loaded = []

    def loader(self, data):
        self.loaded.append(data)
        return {"bytes": len(data)}

    @staticmethod
    def predictor(model, rows):
        return [0.25 for _ in rows]


def write_model(directory, metadata=None, data=MODEL_BYTES):
    artifact.write_artifact(str(directory), data, dict(META, **(metadata or {})))
    return directory / "model.json"


def test_file_model_loads_a_valid_artifact(tmp_path):
    path = write_model(tmp_path)
    spy = Spy()
    backend = model_mod.FileModel(str(path), loader=spy.loader, predictor=spy.predictor)
    assert backend.name == "chronosml-fraud" and backend.version == "3"
    assert backend.sha256 == hashlib.sha256(MODEL_BYTES).hexdigest()
    assert spy.loaded == [MODEL_BYTES]
    assert backend.predict_proba([[0.0] * 30]) == [0.25]
    client = TestClient(create_app(config_mod.load_config(ENV), backend, probes()))
    assert client.get("/ready").json()["model_version"] == "3"
    assert client.post("/predict", json=fixture("predict_request.json")).json()["fraud_score"] == 0.25
    assert client.get("/metrics").text.count('model_sha256="%s"' % backend.sha256) == 1


def test_file_model_loads_the_repository_fixture_artifact(tmp_path):
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "model", tmp_path / "m")
    spy = Spy()
    backend = model_mod.FileModel(str(tmp_path / "m" / "model.json"), loader=spy.loader, predictor=spy.predictor)
    meta = json.loads((tmp_path / "m" / "metadata.json").read_text(encoding="utf-8"))
    assert backend.version == str(meta["version"]) and spy.loaded


def test_file_model_rejects_bad_sha_before_parsing(tmp_path):
    path = write_model(tmp_path)
    path.write_bytes(b'{"learner": {"tampered": true}}')
    spy = Spy()
    with pytest.raises(model_mod.ModelLoadError, match="sha256 mismatch"):
        model_mod.FileModel(str(path), loader=spy.loader)
    assert spy.loaded == []


def test_file_model_rejects_missing_metadata(tmp_path):
    path = write_model(tmp_path)
    (tmp_path / "metadata.json").unlink()
    spy = Spy()
    with pytest.raises(model_mod.ModelLoadError, match="metadata.json"):
        model_mod.FileModel(str(path), loader=spy.loader)
    assert spy.loaded == []


def test_file_model_rejects_missing_model_file(tmp_path):
    write_model(tmp_path)
    with pytest.raises(model_mod.ModelLoadError):
        model_mod.FileModel(str(tmp_path / "other" / "model.json"), loader=Spy().loader)


def test_file_model_refuses_pickle_and_joblib(tmp_path):
    (tmp_path / "model.pkl").write_bytes(b"\x80\x04N.")
    (tmp_path / "model.joblib").write_bytes(b"x")
    spy = Spy()
    for name in ("model.pkl", "model.joblib"):
        with pytest.raises(model_mod.ModelLoadError, match="forbidden"):
            model_mod.FileModel(str(tmp_path / name), loader=spy.loader)
    # a pickle placed next to a valid artifact also fails verification
    good = tmp_path / "good"
    path = write_model(good)
    (good / "extra.pkl").write_bytes(b"\x80\x04N.")
    with pytest.raises(model_mod.ModelLoadError, match="forbidden file extension"):
        model_mod.FileModel(str(path), loader=spy.loader)
    assert spy.loaded == []


def test_file_model_rejects_wrong_feature_names(tmp_path):
    path = write_model(tmp_path, metadata={"feature_names": list(reversed(artifact.MODEL_FEATURES))})
    spy = Spy()
    with pytest.raises(model_mod.ModelLoadError, match="feature_names"):
        model_mod.FileModel(str(path), loader=spy.loader)
    assert spy.loaded == []


def test_file_model_wraps_loader_failures(tmp_path):
    path = write_model(tmp_path)

    def broken(data):
        raise ValueError("not a model")

    with pytest.raises(model_mod.ModelLoadError, match="cannot parse"):
        model_mod.FileModel(str(path), loader=broken)


def test_failed_model_load_gives_model_check_fail(tmp_path, capsys):
    path = write_model(tmp_path)
    path.write_bytes(b'{"learner": {"tampered": true}}')
    captured = {}
    env = dict(ENV, MODEL_PATH=str(path))
    code = main(environ=env, run=lambda app, level: captured.update(app=app))
    assert code == 0
    app = captured["app"]
    cfg = config_mod.load_config(env)
    client = TestClient(create_app(cfg, None, probes()))
    assert client.get("/ready").json()["checks"]["model"] == "fail"
    assert app.state.metrics.errors("model") == 1
    assert "sha256 mismatch" in capsys.readouterr().out


# ------------------------------------------------------ logs and secrets


def test_password_never_appears_in_logs(tmp_path, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    path = write_model(tmp_path)
    spy = Spy()
    captured = {}

    def run(app, level):
        captured["client"] = TestClient(app)

    def factory(model_path):
        return model_mod.FileModel(model_path, loader=spy.loader, predictor=spy.predictor)

    env = dict(ENV, MODEL_PATH=str(path), MODEL_URI="models:/chronosml-fraud@champion", LOG_LEVEL="DEBUG")
    assert main(environ=env, run=run, model_factory=factory) == 0
    client = captured["client"]
    client.post("/predict", json=fixture("predict_request.json"))
    client.post("/predict", content=b"{", headers={"Content-Type": "application/json"})
    client.get("/ready")
    # configuration failures
    assert main(environ=dict(ENV, FRAUD_THRESHOLD="9"), run=run) == 2
    assert main(environ={k: v for k, v in ENV.items() if k != "TOPIC_TRANSACTIONS"}, run=run) == 2
    # model failure
    (path).write_bytes(b"{}")
    main(environ=env, run=run)
    out = capsys.readouterr()
    logged = caplog.text + out.out + out.err
    assert "MODEL_URI is set" in logged and "configuration error" in logged
    assert PASSWORD not in logged
    assert PASSWORD not in repr(config_mod.load_config(ENV))


def test_main_exits_2_on_missing_configuration(capsys):
    assert main(environ={}, run=lambda *a: pytest.fail("must not start")) == 2
    assert "missing required environment variable" in capsys.readouterr().out


# ------------------------------------------------------ repository checks


def test_vendored_copies_are_identical_to_their_sources():
    pairs = [
        (REPO_ROOT / "application" / "schemas" / "chronosml_schemas.py", API_DIR / "chronos_inference" / "schemas.py"),
        (REPO_ROOT / "models" / "artifact" / "chronosml_artifact.py", API_DIR / "chronos_inference" / "artifact.py"),
    ]
    for source, copy in pairs:
        assert source.read_bytes() == copy.read_bytes(), "%s differs from %s" % (copy, source)


def test_build_files_follow_the_policy():
    assert dockerfile_policy.check(API_DIR / "Dockerfile") == []
    lines = [ln for ln in (API_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines and all("==" in ln for ln in lines)
    assert {ln.split("==")[0] for ln in lines} >= {"fastapi", "uvicorn", "pydantic", "xgboost"}
    assert "FROM python:3.12-slim-bookworm" in (API_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert (API_DIR / "README.md").is_file()
