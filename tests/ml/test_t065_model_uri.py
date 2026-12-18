"""T-065: MODEL_URI loading (models:/chronosml-fraud@champion) in the inference API and models/export. SYNTHETIC data only.

Host tests: URI parsing, the REST client against httpx.MockTransport (alias found, alias missing, server error,
sha mismatch), the retry loop, late model attachment in the app, the main wiring and export_model.py with a fake
fetch. Live tests start the tests/e2e/compose.mlflow.yml mini stack (postgres, minio, minio-init, mlflow, redpanda,
redpanda-init; no host port, unique project name), register versions with the training image, set the alias through
the REST API from a helper container (test setup only) and run the inference image with MODEL_URI.
"""
import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from tests._lib import dockerfile_policy
from tests._lib.images import TEST_LABEL, build_image, free_port, wait_http
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

API_DIR = REPO_ROOT / "application" / "inference-api"
TRAINING = REPO_ROOT / "models" / "training"
EXPORT = REPO_ROOT / "models" / "export"
ARTIFACT = REPO_ROOT / "models" / "artifact"
FIXTURE_MODEL = REPO_ROOT / "tests" / "fixtures" / "model"
OVERRIDE = "tests/e2e/compose.mlflow.yml"
NETWORK = "chronosml-t064"
STACK = ("postgres", "minio", "mlflow", "redpanda")  # minio-init runs as a dependency of mlflow
FIXTURE_DATE = "2026-12-18T00:00:00Z"
GIT_SHA = "0123456789abcdef0123456789abcdef01234567"
UP_TIMEOUT = 1500
PASSWORD = "pw-sentinel-8c1f-not-a-real-secret"

sys.path.insert(0, str(API_DIR))
from chronos_inference import artifact as api_artifact, config as config_mod, registry  # noqa: E402
from chronos_inference.api import create_app  # noqa: E402
from chronos_inference.model import ModelLoadError  # noqa: E402
from chronos_inference.probes import Probes  # noqa: E402

exp = load_module(EXPORT / "export_model.py", "t065_export_model")
gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t065_generate")
prep = load_module(REPO_ROOT / "data" / "prepare.py", "t065_prepare")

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
    "MODEL_URI": "models:/chronosml-fraud@champion",
    "MODEL_PATH": "/models/model.json",
    "MLFLOW_TRACKING_URI": "http://user:" + PASSWORD + "@mlflow.test:5000",
    "FRAUD_THRESHOLD": "0.5",
    "LOG_LEVEL": "INFO",
}


# ---------------------------------------------------------------- fake MLflow (host tests)

def _fixture_files():
    return {name: (FIXTURE_MODEL / name).read_bytes() for name in ("model.json", "model.json.sha256", "metadata.json")}


class FakeMlflow:
    """httpx.MockTransport handler that serves registered versions, aliases and artifact files."""

    def __init__(self):
        self.versions = {}  # version -> {"run_id": str, "files": {name: bytes}}
        self.aliases = {}  # alias -> version
        self.fail_status = None
        self.requests = []

    def add(self, version, files=None, run_id=None):
        self.versions[str(version)] = {"run_id": run_id or "run%s" % version, "files": files or _fixture_files()}

    def _version_doc(self, version):
        entry = self.versions[version]
        return {"model_version": {"name": "chronosml-fraud", "version": version, "run_id": entry["run_id"],
                                  "source": "runs:/%s/model" % entry["run_id"], "status": "READY"}}

    def _run(self, run_id):
        for entry in self.versions.values():
            if entry["run_id"] == run_id:
                return entry
        return None

    def __call__(self, request):
        self.requests.append(request)
        if self.fail_status:
            return httpx.Response(self.fail_status, json={"error_code": "INTERNAL_ERROR", "message": PASSWORD})
        path, q = request.url.path, dict(request.url.params)
        missing = httpx.Response(404, json={"error_code": "RESOURCE_DOES_NOT_EXIST", "message": "nope"})
        if path == "/api/2.0/mlflow/registered-models/alias":
            version = self.aliases.get(q.get("alias"))
            return self._found(version, q) if version else missing
        if path == "/api/2.0/mlflow/model-versions/get":
            return self._found(q.get("version"), q) if q.get("version") in self.versions else missing
        if path == "/api/2.0/mlflow/artifacts/list":
            entry = self._run(q["run_id"])
            if entry is None or q["path"] != "model":
                return missing
            return httpx.Response(200, json={"files": [{"path": "model/" + n, "is_dir": False, "file_size": len(d)}
                                                       for n, d in sorted(entry["files"].items())]})
        if path == "/get-artifact":
            entry = self._run(q["run_id"])
            name = q["path"].split("/", 1)[1]
            if entry is None or name not in entry["files"]:
                return missing
            return httpx.Response(200, content=entry["files"][name])
        return httpx.Response(404, json={})

    def _found(self, version, q):
        if q.get("name") != "chronosml-fraud":
            return httpx.Response(404, json={"error_code": "RESOURCE_DOES_NOT_EXIST"})
        return httpx.Response(200, json=self._version_doc(version))


def make_client(fake):
    http_client = httpx.Client(base_url="http://mlflow.test:5000", transport=httpx.MockTransport(fake))
    return registry.RegistryClient("http://mlflow.test:5000", http_client)


def fake_model_kwargs():
    return {"loader": lambda data: object(), "predictor": lambda model, rows: [0.25 for _ in rows]}


# ---------------------------------------------------------------- host tests: URI and REST client

def test_parse_model_uri_alias_and_version():
    assert registry.parse_model_uri("models:/chronosml-fraud@champion") == registry.ModelUri("chronosml-fraud", alias="champion")
    assert registry.parse_model_uri("models:/chronosml-fraud/2") == registry.ModelUri("chronosml-fraud", version="2")
    assert registry.parse_model_uri(" models:/chronosml-fraud/007 ").version == "7"


@pytest.mark.parametrize("uri", [
    "", "chronosml-fraud", "models:/", "models:/chronosml-fraud", "models:/chronosml-fraud@", "models:/chronosml-fraud/",
    "models:/chronosml-fraud/latest", "models:/chronosml-fraud/Production", "models:/chronosml-fraud/1/2",
    "models:/chronosml-fraud@a@b", "runs:/abc/model", "models:/../x@champion", "models:/a b@champion", "http://x/models:/a/1",
])
def test_parse_model_uri_rejects_other_forms(uri):
    with pytest.raises(registry.RegistryError):
        registry.parse_model_uri(uri)


def test_alias_found_downloads_verifies_and_uses_the_registered_version(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    fake = FakeMlflow()
    fake.add(7)
    fake.aliases["champion"] = "7"
    backend = registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                          **fake_model_kwargs())
    files = _fixture_files()
    assert backend.version == "7"  # the registered version, not the "0" of metadata.json
    assert backend.metadata_version == "0"
    assert backend.name == "chronosml-fraud"
    assert backend.sha256 == hashlib.sha256(files["model.json"]).hexdigest()
    assert backend.predict_proba([[0.0] * 30]) == [0.25]
    assert list(tmp_path.iterdir()) == []  # the download directory is removed
    paths = [r.url.path for r in fake.requests]
    assert paths[0] == "/api/2.0/mlflow/registered-models/alias"
    assert paths.count("/get-artifact") == 3 and paths.count("/api/2.0/mlflow/artifacts/list") == 1


def test_explicit_version_uses_model_versions_get():
    fake = FakeMlflow()
    fake.add(3)
    backend = registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud/3"),
                                          **fake_model_kwargs())
    assert backend.version == "3"
    assert fake.requests[0].url.path == "/api/2.0/mlflow/model-versions/get"
    assert dict(fake.requests[0].url.params) == {"name": "chronosml-fraud", "version": "3"}


def test_alias_missing_is_an_error_and_downloads_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    fake = FakeMlflow()
    fake.add(1)
    with pytest.raises(registry.RegistryError, match="HTTP 404"):
        registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                    **fake_model_kwargs())
    assert [r.url.path for r in fake.requests] == ["/api/2.0/mlflow/registered-models/alias"]
    assert list(tmp_path.iterdir()) == []


def test_server_error_and_unreachable_server_are_errors_without_secrets():
    fake = FakeMlflow()
    fake.add(1)
    fake.aliases["champion"] = "1"
    fake.fail_status = 500
    with pytest.raises(registry.RegistryError) as err:
        registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                    **fake_model_kwargs())
    assert "HTTP 500" in str(err.value) and PASSWORD not in str(err.value)

    def refuse(request):
        raise httpx.ConnectError("connection refused for http://user:%s@mlflow.test" % PASSWORD)

    client = registry.RegistryClient("http://user:%s@mlflow.test:5000" % PASSWORD,
                                     httpx.Client(base_url="http://mlflow.test:5000", transport=httpx.MockTransport(refuse)))
    with pytest.raises(registry.RegistryError) as err:
        client.resolve(registry.parse_model_uri("models:/chronosml-fraud@champion"))
    assert "unreachable" in str(err.value) and "ConnectError" in str(err.value)
    assert PASSWORD not in str(err.value) and PASSWORD not in client.where


def test_sha_mismatch_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    files = _fixture_files()
    files["model.json"] = files["model.json"] + b"\n"  # still valid JSON, different digest
    fake = FakeMlflow()
    fake.add(2, files)
    fake.aliases["champion"] = "2"
    with pytest.raises(ModelLoadError, match="sha256 mismatch"):
        registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                    **fake_model_kwargs())
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("drop,expect", [("model.json.sha256", "missing file"), ("metadata.json", "missing file"),
                                          ("model.json", "missing file")])
def test_missing_artifact_files_are_refused(drop, expect):
    files = _fixture_files()
    del files[drop]
    fake = FakeMlflow()
    fake.add(1, files)
    fake.aliases["champion"] = "1"
    with pytest.raises(ModelLoadError, match=expect):
        registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                    **fake_model_kwargs())


def test_forbidden_or_unexpected_files_and_bad_names_are_refused():
    for extra in ("model.pkl", "notes.txt"):
        files = _fixture_files()
        files[extra] = b"x"
        fake = FakeMlflow()
        fake.add(1, files)
        fake.aliases["champion"] = "1"
        with pytest.raises(ModelLoadError, match="forbidden|unexpected"):
            registry.load_from_registry(make_client(fake), registry.parse_model_uri("models:/chronosml-fraud@champion"),
                                        **fake_model_kwargs())

    def evil(request):
        if request.url.path.endswith("registered-models/alias"):
            return httpx.Response(200, json={"model_version": {"version": "1", "run_id": "r1", "source": "runs:/r1/model"}})
        return httpx.Response(200, json={"files": [{"path": "model/..", "is_dir": False}]})

    client = registry.RegistryClient("http://mlflow.test:5000",
                                     httpx.Client(base_url="http://mlflow.test:5000", transport=httpx.MockTransport(evil)))
    with pytest.raises(registry.RegistryError, match="unsafe name"):
        registry.load_from_registry(client, registry.parse_model_uri("models:/chronosml-fraud@champion"), **fake_model_kwargs())


def test_registry_client_rejects_bad_tracking_uris():
    for bad in ("", "mlflow:5000", "ftp://mlflow", "file:///tmp/x"):
        with pytest.raises(registry.RegistryError):
            registry.RegistryClient(bad)
    assert registry.redact_url("http://user:%s@mlflow:5000/x?token=1#f" % PASSWORD) == "http://mlflow:5000/x"


def test_build_loader_needs_a_tracking_uri_and_a_valid_model_uri():
    cfg = config_mod.load_config(dict(ENV, MLFLOW_TRACKING_URI="ftp://mlflow"))
    with pytest.raises(registry.RegistryError, match="MLFLOW_TRACKING_URI"):
        registry.build_loader(cfg)
    # an unset tracking URI falls back to the CONTRACT default
    assert config_mod.load_config(dict(ENV, MLFLOW_TRACKING_URI="")).mlflow_tracking_uri == "http://mlflow:5000"
    with pytest.raises(registry.RegistryError, match="MODEL_URI"):
        registry.build_loader(config_mod.load_config(dict(ENV, MODEL_URI="models:/chronosml-fraud/latest")))
    assert callable(registry.build_loader(config_mod.load_config(ENV)))


def test_file_version_override_only_applies_when_given():
    from chronos_inference.model import FileModel

    kwargs = fake_model_kwargs()
    assert FileModel(str(FIXTURE_MODEL / "model.json"), **kwargs).version == "0"
    assert FileModel(str(FIXTURE_MODEL / "model.json"), version="5", **kwargs).version == "5"


# ---------------------------------------------------------------- host tests: retry, app, main

def test_retrying_loader_retries_until_the_model_loads():
    calls, errors, loaded = [], [], []

    def load():
        calls.append(1)
        if len(calls) < 3:
            raise registry.RegistryError("MLflow unreachable at http://mlflow:5000 (ConnectError)")
        return "backend"

    loader = registry.RetryingLoader(load, loaded.append, errors.append, initial_delay=0.01, max_delay=0.02)
    loader.run()
    assert loaded == ["backend"] and len(calls) == 3 and len(errors) == 2 and loader.attempts == 3


def test_retrying_loader_backoff_doubles_and_is_capped():
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) >= 6

        def wait(self, delay):
            waits.append(delay)
            return False

        def set(self):
            pass

    loader = registry.RetryingLoader(lambda: (_ for _ in ()).throw(registry.RegistryError("down")), lambda b: None,
                                     initial_delay=1.0, max_delay=30.0)
    loader._stop = Stop()
    loader.run()
    assert waits == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0]


def test_retrying_loader_stops_on_request_and_logs_no_secret(caplog):
    def load():
        raise RuntimeError("boom " + PASSWORD)  # unknown exception types are logged by type only

    loader = registry.RetryingLoader(load, lambda b: None, initial_delay=60.0)
    with caplog.at_level("WARNING", logger="inference-api"):
        loader.start()
        deadline = time.monotonic() + 10
        while loader.attempts < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        loader.stop(timeout=5)
    assert loader.attempts == 1 and not loader._thread.is_alive()
    assert "RuntimeError" in caplog.text and PASSWORD not in caplog.text


class FakeBackend:
    name = "chronosml-fraud"
    version = "4"
    sha256 = "b" * 64

    def predict_proba(self, rows):
        return [0.1 for _ in rows]


def test_app_attaches_a_model_after_startup_and_starts_the_consumer_once():
    cfg = config_mod.load_config(dict(ENV, MODEL_URI=""))
    started = []

    class Runner:
        def start(self):
            started.append("start")

        def stop(self):
            started.append("stop")

    app = create_app(cfg, None, Probes(postgres=lambda: True, redpanda=lambda: True), start_consumer=True,
                     consumer_factory=lambda metrics, backend: Runner())
    with TestClient(app) as client:
        resp = client.get("/ready")
        assert resp.status_code == 503 and resp.json()["checks"]["model"] == "fail"
        assert resp.headers["X-Model-Version"] == "none"
        assert "chronosml_model_info{" not in client.get("/metrics").text
        assert started == []
        assert app.state.attach_model(FakeBackend()) is True
        assert app.state.attach_model(FakeBackend()) is False  # the first model wins
        assert started == ["start"]
        resp = client.get("/ready")
        assert resp.status_code == 200 and resp.json()["model_version"] == "4"
        assert resp.headers["X-Model-Version"] == "4"
        assert 'model_version="4",model_sha256="%s"' % ("b" * 64) in client.get("/metrics").text
        assert client.post("/predict", json=json.loads((REPO_ROOT / "tests/fixtures/api/predict_request.json").read_text())
                           ).status_code == 200
    assert started == ["start", "stop"]


@pytest.fixture
def main_mod(monkeypatch):
    """The entry point module with a recording stub instead of the Kafka consumer and fast retries."""
    from chronos_inference import __main__ as module

    class Runner:
        def start(self):
            pass

        def stop(self):
            pass

    module.built = []
    monkeypatch.setattr(module, "build_consumer", lambda cfg, model, metrics: module.built.append(model) or Runner())
    original = registry.RetryingLoader.__init__
    monkeypatch.setattr(registry.RetryingLoader, "__init__", lambda self, load, on_loaded, on_error=None, **kw: original(
        self, load, on_loaded, on_error, initial_delay=0.01, max_delay=0.02))
    return module


def test_main_loads_from_the_registry_in_the_background_and_never_uses_model_path(main_mod):
    attempts = []
    seen = {}

    def registry_loader(cfg):
        seen["uri"] = cfg.model_uri
        seen["tracking"] = cfg.mlflow_tracking_uri

        def load():
            attempts.append(1)
            if len(attempts) < 2:
                raise registry.RegistryError("alias 'champion' of chronosml-fraud: MLflow answered HTTP 404")
            return FakeBackend()

        return load

    def run(app, level):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            deadline = time.monotonic() + 30
            while client.get("/health").headers["X-Model-Version"] == "none" and time.monotonic() < deadline:
                time.sleep(0.05)
            assert client.get("/health").headers["X-Model-Version"] == "4"
            deadline = time.monotonic() + 10
            while not main_mod.built and time.monotonic() < deadline:
                time.sleep(0.05)

    code = main_mod.main(environ=ENV, run=run, registry_loader=registry_loader,
                         model_factory=lambda path: pytest.fail("MODEL_PATH must not be used when MODEL_URI is set"))
    assert code == 0 and len(attempts) == 2
    assert len(main_mod.built) == 1 and isinstance(main_mod.built[0], FakeBackend)  # the consumer starts after the late load
    assert seen["uri"] == "models:/chronosml-fraud@champion"
    assert seen["tracking"] == ENV["MLFLOW_TRACKING_URI"]


def test_main_exits_2_on_unusable_model_uri_or_tracking_uri(main_mod, capsys):
    def never(app, level):
        pytest.fail("the server must not start")

    assert main_mod.main(environ=dict(ENV, MODEL_URI="models:/chronosml-fraud/latest"), run=never) == 2
    assert main_mod.main(environ=dict(ENV, MLFLOW_TRACKING_URI="ftp://mlflow"), run=never) == 2
    out = capsys.readouterr().out
    assert "configuration error" in out and "MODEL_URI" in out and "MLFLOW_TRACKING_URI" in out
    assert PASSWORD not in out


def test_main_with_empty_model_uri_uses_model_path(main_mod):
    def run(app, level):
        with TestClient(app) as client:
            assert client.get("/health").headers["X-Model-Version"] == "4"

    code = main_mod.main(environ=dict(ENV, MODEL_URI=""), run=run, model_factory=lambda path: FakeBackend(),
                         registry_loader=lambda cfg: pytest.fail("the registry must not be used"))
    assert code == 0 and len(main_mod.built) == 1


def test_image_ships_httpx_and_no_mlflow_package():
    pins = [x.strip().lower() for x in (API_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert all("==" in line for line in pins)
    names = [re.split(r"[=\[]", line)[0] for line in pins]
    assert "httpx" in names and "mlflow" not in names and "boto3" not in names
    assert dockerfile_policy.check(API_DIR / "Dockerfile") == []
    host_pin = next(x for x in (REPO_ROOT / "tests" / "requirements-app.txt").read_text().splitlines() if x.startswith("httpx=="))
    assert host_pin.lower() in pins


# ---------------------------------------------------------------- host tests: export_model.py

def export_fake(fake):
    def fetch(path, params):
        url = httpx.URL("http://mlflow.test" + path, params=params)
        resp = fake(httpx.Request("GET", url))
        return resp.status_code, resp.content

    return fetch


def test_export_release_layout(tmp_path):
    fake = FakeMlflow()
    files = _fixture_files()
    meta = json.loads(files["metadata.json"])
    meta["version"] = "2"
    files["metadata.json"] = (json.dumps(meta, sort_keys=True, indent=2) + "\n").encode()
    fake.add(2, files)
    fake.aliases["champion"] = "2"
    result = exp.export_version(export_fake(fake), str(tmp_path / "out"), alias="champion")
    digest = hashlib.sha256(files["model.json"]).hexdigest()
    assert result["version"] == "2" and result["sha256"] == digest
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "chronosml-fraud-v2.json", "chronosml-fraud-v2.json.sha256", "metadata.json"]
    assert (tmp_path / "out" / "chronosml-fraud-v2.json").read_bytes() == files["model.json"]
    assert (tmp_path / "out" / "chronosml-fraud-v2.json.sha256").read_text() == "%s  chronosml-fraud-v2.json\n" % digest
    assert (tmp_path / "out" / "metadata.json").read_bytes() == files["metadata.json"]


def test_export_artifact_layout_passes_verify(tmp_path):
    fake = FakeMlflow()
    files = _fixture_files()
    meta = json.loads(files["metadata.json"])
    meta["version"] = "3"
    files["metadata.json"] = (json.dumps(meta, sort_keys=True, indent=2) + "\n").encode()
    fake.add(3, files)
    exp.export_version(export_fake(fake), str(tmp_path / "out"), version="3", layout="artifact")
    assert api_artifact.verify_artifact(str(tmp_path / "out")) == []
    res = subprocess.run([sys.executable, str(ARTIFACT / "chronosml_artifact.py"), "verify", str(tmp_path / "out")],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_export_failures_write_nothing(tmp_path):
    out = tmp_path / "out"
    fake = FakeMlflow()
    bad = _fixture_files()
    bad["model.json"] += b"\n"
    fake.add(1, bad)
    fake.aliases["champion"] = "1"
    with pytest.raises(exp.ExportError, match="sha256 mismatch"):
        exp.export_version(export_fake(fake), str(out), alias="champion")
    with pytest.raises(exp.ExportError, match="HTTP 404"):
        exp.export_version(export_fake(fake), str(out), alias="missing")
    with pytest.raises(exp.ExportError, match="metadata.json says version 0"):
        fake.add(5)
        exp.export_version(export_fake(fake), str(out), version="5")
    fake.fail_status = 500
    with pytest.raises(exp.ExportError, match="HTTP 500"):
        exp.export_version(export_fake(fake), str(out), version="1")
    assert not out.exists()


def test_export_cli_exit_codes(tmp_path, capsys):
    fake = FakeMlflow()
    files = _fixture_files()
    meta = json.loads(files["metadata.json"])
    meta["version"] = "1"
    files["metadata.json"] = (json.dumps(meta, sort_keys=True, indent=2) + "\n").encode()
    fake.add(1, files)
    factory = lambda uri: export_fake(fake)  # noqa: E731
    argv = ["--tracking-uri", "http://mlflow.test:5000", "--version", "1", "--out", str(tmp_path / "o")]
    assert exp.main(argv, fetch_factory=factory) == 0
    assert json.loads(capsys.readouterr().out)["model_version"] == "1"
    assert exp.main(argv[:2] + ["--alias", "nope", "--out", str(tmp_path / "p")], fetch_factory=factory) == 1
    assert "ERROR:" in capsys.readouterr().err
    with pytest.raises(SystemExit) as err:
        exp.main(["--tracking-uri", "http://x", "--out", str(tmp_path)], fetch_factory=factory)
    assert err.value.code == 2


# ---------------------------------------------------------------- live helpers

def _env_example():
    values = {}
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def _compose(project, args, timeout=300):
    cmd = ["docker", "compose", "-p", project, "-f", "docker-compose.yml", "-f", OVERRIDE,
           "--env-file", ".env.example", "--profile", "ui", *args]
    return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _out(res):
    return (res.stdout or "") + (res.stderr or "")


def _helper(image, script, *args, mounts=(), tracking_uri=None):
    """Run a python snippet in `image` on the stack network (test setup only)."""
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "--network", NETWORK]
    if tracking_uri:
        cmd += ["-e", f"MLFLOW_TRACKING_URI={tracking_uri}"]
    for host, target, mode in mounts:
        cmd += ["-v", f"{host.as_posix()}:{target}:{mode}"]
    cmd += ["--entrypoint", "python", image, "-c", script, *args]
    res = run(cmd, timeout=600)
    assert res.returncode == 0, _out(res)[-4000:]
    return res.stdout


ALIAS_SCRIPT = r'''
import json, sys, urllib.request
base, action, version = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
body = {"name": "chronosml-fraud", "alias": "champion"}
if action == "set":
    body["version"] = version
req = urllib.request.Request(base + "/api/2.0/mlflow/registered-models/alias", data=json.dumps(body).encode(),
                             method="POST" if action == "set" else "DELETE", headers={"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=60).read()
'''

REGISTER_SCRIPT = r'''
import sys
from mlflow import MlflowClient
client = MlflowClient(tracking_uri=sys.argv[1])
exp = client.get_experiment_by_name("chronosml-fraud")
run = client.create_run(exp.experiment_id)
client.log_artifacts(run.info.run_id, "/work/tampered", "model")
mv = client.create_model_version("chronosml-fraud", "runs:/%s/model" % run.info.run_id, run_id=run.info.run_id)
client.set_terminated(run.info.run_id, "FINISHED")
print(mv.version)
'''


def set_alias(trainer, uri, version):
    _helper(trainer, ALIAS_SCRIPT, uri, "set", str(version))


def delete_alias(trainer, uri):
    _helper(trainer, ALIAS_SCRIPT, uri, "delete", "0")


def http(url, body=None, timeout=20):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, headers, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        status, headers, raw = exc.code, exc.headers, exc.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, headers, json.loads(text)
    except ValueError:
        return status, headers, text


class Service:
    def __init__(self, name, port):
        self.name = name
        self.base = f"http://127.0.0.1:{port}"

    def logs(self):
        res = run(["docker", "logs", self.name], timeout=120)
        return (res.stdout or "") + (res.stderr or "")

    def app_logs(self):
        """Logs without the chatty kafka client lines (for failure messages)."""
        return "\n".join(x for x in self.logs().splitlines() if " kafka." not in x)

    def restart(self):
        res = run(["docker", "restart", "-t", "5", self.name], timeout=120)
        assert res.returncode == 0, _out(res)
        wait_http(self.base + "/health", timeout=60)

    def wait_ready(self, predicate, timeout=150):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                status, headers, body = http(self.base + "/ready")
                last = (status, body)
                if predicate(status, headers, body):
                    return status, headers, body
            except (urllib.error.URLError, OSError) as exc:
                last = repr(exc)
            time.sleep(1)
        pytest.fail(f"/ready did not reach the expected state, last: {last}\n{self.app_logs()[-3000:]}")

    def wait_log(self, text, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if text in self.logs():
                return
            time.sleep(1)
        pytest.fail(f"log line {text!r} not seen:\n{self.app_logs()[-3000:]}")


@contextlib.contextmanager
def inference(image, env_example):
    """The inference image on the stack network: read-only, tmpfs /tmp, MODEL_URI and no model volume."""
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    port = free_port()
    env = {k: env_example[k] for k in ("KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "TOPIC_TRANSACTIONS_DLQ",
                                       "KAFKA_CONSUMER_GROUP", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER",
                                       "POSTGRES_PASSWORD", "POSTGRES_DB", "MODEL_PATH", "FRAUD_THRESHOLD",
                                       "MLFLOW_TRACKING_URI", "AWS_SECRET_ACCESS_KEY")}
    env["MODEL_URI"] = "models:/chronosml-fraud@champion"
    cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--network", NETWORK, "--read-only",
           "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
           "-p", f"127.0.0.1:{port}:8000"]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    cmd.append(image)
    try:
        res = run(cmd, timeout=300)
        assert res.returncode == 0, _out(res)
        svc = Service(name, port)
        svc.secrets = [env_example["POSTGRES_PASSWORD"], env_example["AWS_SECRET_ACCESS_KEY"]]
        wait_http(svc.base + "/health", timeout=90)
        yield svc
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)


def model_info_sha(svc, version):
    text = http(svc.base + "/metrics")[2]
    match = re.search(r'chronosml_model_info\{[^}]*model_version="%s"[^}]*model_sha256="([0-9a-f]{64})"' % version, text)
    assert match, text[-2000:]
    return match.group(1)


def sha_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def images():
    require_docker()
    trainer = build_image(REPO_ROOT / "models", "trainer", dockerfile=TRAINING / "Dockerfile")
    return trainer, build_image(API_DIR, "inference-api")


@pytest.fixture(scope="module")
def registry_stack(images, tmp_path_factory):
    """Stack up, two versions registered by the training image (no alias), torn down afterwards."""
    trainer, _ = images
    env = _env_example()
    work = tmp_path_factory.mktemp("t065")
    work.chmod(0o777)  # containers run as uid 10001
    csv = work / "creditcard.csv"
    assert gen.main(["--rows", "20000", "--out", str(csv)]) == 0
    prep.split(csv, work, seed=42)
    project = "chronosml-t065-" + uuid.uuid4().hex[:8]
    try:
        res = _compose(project, ["up", "-d", "--wait", "--wait-timeout", "600", *STACK], timeout=UP_TIMEOUT)
        assert res.returncode == 0, _out(res)[-4000:]
        res = _compose(project, ["up", "--no-deps", "redpanda-init"], timeout=300)  # one-shot: creates the topics
        assert res.returncode == 0, _out(res)[-4000:]
        # Same data, different boosting rounds: different model bytes, versions 1 and 2 (seed alone does not change them).
        params = yaml.safe_load((TRAINING / "params.yaml").read_text(encoding="utf-8"))
        for seed, rounds in ((42, params["n_estimators"]), (43, 20)):
            (work / f"params{seed}.yaml").write_text(yaml.safe_dump(dict(params, n_estimators=rounds)), encoding="utf-8")
            cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{work.as_posix()}:/work", "--network", NETWORK,
                   "-e", f"MLFLOW_TRACKING_URI={env['MLFLOW_TRACKING_URI']}", "-e", f"GIT_SHA={GIT_SHA}", trainer,
                   "--train", "/work/train.csv", "--test", "/work/test.csv", "--out", f"/work/v{seed}",
                   "--metrics-out", f"/work/v{seed}-metrics.json", "--seed", str(seed), "--train-date", FIXTURE_DATE,
                   "--params", f"/work/params{seed}.yaml", "--mlflow"]
            res = run(cmd, timeout=900)
            assert res.returncode == 0, _out(res)[-4000:]
        yield {"env": env, "work": work, "uri": env["MLFLOW_TRACKING_URI"],
               "sha": {"1": sha_of(work / "v42" / "model.json"), "2": sha_of(work / "v43" / "model.json")}}
    finally:
        _compose(project, ["down", "-v", "--remove-orphans", "--timeout", "10"], timeout=300)


# ---------------------------------------------------------------- live tests

@pytest.mark.live
def test_model_uri_alias_lifecycle(images, registry_stack):
    trainer, image = images
    env, uri, sha = registry_stack["env"], registry_stack["uri"], registry_stack["sha"]
    assert sha["1"] != sha["2"]
    set_alias(trainer, uri, 1)
    with inference(image, env) as svc:
        status, headers, body = svc.wait_ready(lambda s, h, b: s == 200)
        assert body["status"] == "ready" and body["model_version"] == "1" and body["model_name"] == "chronosml-fraud"
        assert body["checks"] == {"model": "ok", "postgres": "ok", "redpanda": "ok"}
        assert headers["X-Model-Version"] == "1"
        assert model_info_sha(svc, "1") == sha["1"]
        request = json.loads((REPO_ROOT / "tests/fixtures/api/predict_request.json").read_text(encoding="utf-8"))
        status, headers, body = http(svc.base + "/predict", request)
        assert status == 200 and body["model_version"] == "1" and headers["X-Model-Version"] == "1"

        # move the alias to version 2 and restart: the new version is served
        set_alias(trainer, uri, 2)
        svc.restart()
        status, headers, body = svc.wait_ready(lambda s, h, b: s == 200)
        assert body["model_version"] == "2" and headers["X-Model-Version"] == "2"
        assert model_info_sha(svc, "2") == sha["2"]

        # alias deleted: the service stays up, answers 503 not_ready and keeps retrying
        delete_alias(trainer, uri)
        svc.restart()
        svc.wait_log("attempt 2")
        status, headers, body = http(svc.base + "/ready")
        assert status == 503 and body["status"] == "not_ready" and body["checks"]["model"] == "fail"
        assert "model_version" not in body and headers["X-Model-Version"] == "none"
        assert http(svc.base + "/predict", request)[0] == 503
        assert http(svc.base + "/health")[0] == 200
        assert "chronosml_model_info{" not in http(svc.base + "/metrics")[2]

        # the alias comes back: the retry loop loads it without a restart
        set_alias(trainer, uri, 1)
        status, headers, body = svc.wait_ready(lambda s, h, b: s == 200, timeout=180)
        assert body["model_version"] == "1" and model_info_sha(svc, "1") == sha["1"]
        logs = svc.logs()
    for secret in svc.secrets:
        assert secret not in logs
    assert "loaded (sha256 %s)" % sha["1"] in logs


@pytest.mark.live
def test_model_with_a_wrong_sha_file_is_never_served(images, registry_stack):
    trainer, image = images
    env, uri, work = registry_stack["env"], registry_stack["uri"], registry_stack["work"]
    tampered = work / "tampered"
    shutil.copytree(work / "v42", tampered)
    (tampered / "model.json").write_bytes((work / "v42" / "model.json").read_bytes() + b"\n")  # sha file now wrong
    tampered.chmod(0o755)
    for item in tampered.iterdir():
        item.chmod(0o644)
    version = _helper(trainer, REGISTER_SCRIPT, uri, mounts=[(work, "/work", "ro")], tracking_uri=uri).strip().splitlines()[-1]
    assert version.isdigit() and int(version) > 2
    set_alias(trainer, uri, version)
    with inference(image, env) as svc:
        svc.wait_log("sha256 mismatch")
        svc.wait_log("attempt 2")
        status, headers, body = http(svc.base + "/ready")
        assert status == 503 and body["checks"]["model"] == "fail" and headers["X-Model-Version"] == "none"
        assert http(svc.base + "/predict", json.loads(
            (REPO_ROOT / "tests/fixtures/api/predict_request.json").read_text(encoding="utf-8")))[0] == 503
        assert "chronosml_model_info{" not in http(svc.base + "/metrics")[2]
        logs = svc.logs()
    for secret in svc.secrets:
        assert secret not in logs
    set_alias(trainer, uri, 1)  # leave a sane registry state


@pytest.mark.live
def test_export_model_output_passes_verify(images, registry_stack, tmp_path):
    trainer, image = images
    uri, work, sha = registry_stack["uri"], registry_stack["work"], registry_stack["sha"]
    set_alias(trainer, uri, 2)
    out = tmp_path / "out"
    out.mkdir()
    out.chmod(0o777)
    mounts = [(EXPORT, "/export", "ro"), (ARTIFACT, "/artifact", "ro"), (out, "/out", "rw")]

    def export(*args):
        cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "--network", NETWORK]
        for host, target, mode in mounts:
            cmd += ["-v", f"{host.as_posix()}:{target}:{mode}"]
        cmd += ["--entrypoint", "python", image, "/export/export_model.py", "--tracking-uri", uri, *args]
        return run(cmd, timeout=300)

    res = export("--alias", "champion", "--out", "/out/release")
    assert res.returncode == 0, _out(res)
    assert json.loads(res.stdout)["model_sha256"] == sha["2"]
    release = out / "release"
    assert sorted(p.name for p in release.iterdir()) == ["chronosml-fraud-v2.json", "chronosml-fraud-v2.json.sha256", "metadata.json"]
    assert (release / "chronosml-fraud-v2.json").read_bytes() == (work / "v43" / "model.json").read_bytes()
    assert (release / "chronosml-fraud-v2.json.sha256").read_text() == "%s  chronosml-fraud-v2.json\n" % sha["2"]
    assert (release / "metadata.json").read_bytes() == (work / "v43" / "metadata.json").read_bytes()

    res = export("--version", "1", "--layout", "artifact", "--out", "/out/volume")
    assert res.returncode == 0, _out(res)
    volume = out / "volume"
    verify = subprocess.run([sys.executable, str(ARTIFACT / "chronosml_artifact.py"), "verify", str(volume)],
                            capture_output=True, text=True)
    assert verify.returncode == 0, verify.stderr
    for name in ("model.json", "model.json.sha256", "metadata.json"):
        assert (volume / name).read_bytes() == (work / "v42" / name).read_bytes()

    res = export("--version", "99", "--out", "/out/missing")
    assert res.returncode == 1 and "ERROR:" in res.stderr and not (out / "missing").exists()
