"""T-064: MLflow tracking and model registration from the training entry point (SYNTHETIC data only).

Host tests check the pinned client, the Compose override and the pure helpers of tracking.py. The live
test starts the minimal stack (postgres, minio, minio-init, mlflow; tests/e2e/compose.mlflow.yml, no host
port, unique project name), trains on 20000 generated rows with --mlflow in the training image attached to
the stack network (no MinIO credentials: the tracking server proxies the artifacts), then reads everything
back through the MLflow REST API from a container on the same network. Metrics describe synthetic data.
"""
import hashlib
import json
import os
import re
import subprocess
import uuid

import pytest
import yaml

from tests._lib.images import TEST_LABEL, build_image
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

TRAINING = REPO_ROOT / "models" / "training"
OVERRIDE = REPO_ROOT / "tests" / "e2e" / "compose.mlflow.yml"
NETWORK = "chronosml-t064"
SERVICES = ("postgres", "minio", "minio-init", "mlflow")
FIXTURE_DATE = "2026-12-18T00:00:00Z"
GIT_SHA = "0123456789abcdef0123456789abcdef01234567"
UP_TIMEOUT = 1500

tr = load_module(TRAINING / "tracking.py", "t064_tracking")
mx = load_module(TRAINING / "metrics.py", "t064_metrics")
prep = load_module(REPO_ROOT / "data" / "prepare.py", "t064_prepare")
gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t064_generate")


def _env_example():
    values = {}
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


# ---------------------------------------------------------------- host tests

def test_client_pin_matches_server_version():
    reqs = (TRAINING / "requirements.txt").read_text(encoding="utf-8").split()
    assert all("==" in line for line in reqs)
    client = [line for line in reqs if line.startswith("mlflow")]
    assert len(client) == 1
    server = (REPO_ROOT / "infrastructure" / "images" / "mlflow" / "Dockerfile").read_text(encoding="utf-8")
    version = re.search(r"^FROM ghcr\.io/mlflow/mlflow:v(\d+\.\d+\.\d+)$", server, re.M).group(1)
    assert client[0].partition("==")[2] == version


def test_training_image_ships_tracking_module():
    assert "training/tracking.py" in (TRAINING / "Dockerfile").read_text(encoding="utf-8")
    assert "!training/tracking.py" in (TRAINING / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    assert "!tracking.py" in (TRAINING / ".dockerignore").read_text(encoding="utf-8")


def test_compose_override_has_no_host_ports_and_own_network():
    text = OVERRIDE.read_text(encoding="utf-8")
    assert re.search(r"^    name: %s$" % NETWORK, text, re.M)
    for service in ("postgres", "minio", "mlflow"):
        assert re.search(r"^  %s:\n    ports: !reset \[\]$" % service, text, re.M), service
    assert not re.search(r"^\s*-\s*\"?127\.0\.0\.1", text, re.M)


def test_flatten_metrics_skips_text_and_none():
    flat = tr.flatten_metrics({
        "dataset": "synthetic", "f1": 0.5, "roc_auc": None, "n_test": 7,
        "confusion_matrix": {"tn": 3, "fp": 1, "fn": 0, "tp": 2},
    })
    assert flat == {"f1": 0.5, "n_test": 7.0, "confusion_matrix_tn": 3.0, "confusion_matrix_fp": 1.0,
                    "confusion_matrix_fn": 0.0, "confusion_matrix_tp": 2.0}


def test_run_params_cover_booster_params_and_context():
    params = tr.run_params({"eta": 0.1, "seed": 42, "scale_pos_weight": 9.5}, 100, 42, 1000, "abc", "")
    assert params == {"eta": "0.1", "seed": "42", "scale_pos_weight": "9.5", "n_estimators": "100",
                      "n_train": "1000", "data_version": "abc", "git_sha": "unknown"}
    assert tr.run_params({}, 1, 1, 1, "x", GIT_SHA)["git_sha"] == GIT_SHA


def test_tracker_requires_a_uri_and_never_sets_an_alias():
    with pytest.raises(tr.TrackingError):
        tr.Tracker("", client=object())
    text = (TRAINING / "tracking.py").read_text(encoding="utf-8")
    assert "set_registered_model_alias" not in text


# ---------------------------------------------------------------- live test

QUERY = r'''
import json, hashlib, sys, urllib.error, urllib.parse, urllib.request
base = sys.argv[1].rstrip("/")


def call(path, query=None, body=None, raw=False):
    url = base + path + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = resp.read()
    return payload if raw else json.loads(payload)


def kv(items):
    return {i["key"]: i["value"] for i in items}


api = "/api/2.0/mlflow/"
exp = call(api + "experiments/get-by-name", {"experiment_name": "chronosml-fraud"})["experiment"]
runs = call(api + "runs/search", body={"experiment_ids": [exp["experiment_id"]]})["runs"]
model = call(api + "registered-models/get", {"name": "chronosml-fraud"})["registered_model"]
versions = call(api + "model-versions/search", {"filter": "name='chronosml-fraud'"})["model_versions"]
v1 = call(api + "model-versions/get", {"name": "chronosml-fraud", "version": "1"})["model_version"]
run_id = v1["run_id"]
files = call(api + "artifacts/list", {"run_id": run_id, "path": "model"}).get("files", [])


def download(name):
    return call("/get-artifact", {"run_id": run_id, "path": "model/" + name}, raw=True)


model_json = download("model.json")
try:
    call(api + "model-versions/get-by-alias", {"name": "chronosml-fraud", "alias": "champion"})
    by_alias = 200
except urllib.error.HTTPError as exc:
    by_alias = exc.code
print(json.dumps({
    "experiment": exp["name"],
    "runs": [{"id": r["info"]["run_id"], "status": r["info"]["status"], "params": kv(r["data"].get("params", [])),
              "metrics": {m["key"]: m["value"] for m in r["data"].get("metrics", [])},
              "tags": kv(r["data"].get("tags", []))} for r in runs],
    "model_name": model["name"],
    "aliases": model.get("aliases", []),
    "versions": sorted(v["version"] for v in versions),
    "v1": {"run_id": run_id, "source": v1["source"], "status": v1["status"], "aliases": v1.get("aliases", [])},
    "files": sorted(f["path"] for f in files),
    "model_sha256": hashlib.sha256(model_json).hexdigest(),
    "sha_file": download("model.json.sha256").decode(),
    "metadata": json.loads(download("metadata.json")),
    "by_alias_status": by_alias,
}))
'''


def _compose(project, args, timeout=300):
    cmd = ["docker", "compose", "-p", project, "-f", "docker-compose.yml", "-f", "tests/e2e/compose.mlflow.yml",
           "--env-file", ".env.example", "--profile", "ui", *args]
    return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _out(res):
    return (res.stdout or "") + (res.stderr or "")


def _train(image, work, name, tracking_uri=None, extra=()):
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{work.as_posix()}:/work"]
    if tracking_uri:
        # Only the tracking URI and the code version: no MinIO credentials reach the training client.
        cmd += ["--network", NETWORK, "-e", f"MLFLOW_TRACKING_URI={tracking_uri}", "-e", f"GIT_SHA={GIT_SHA}"]
    cmd += [image, "--train", "/work/train.csv", "--test", "/work/test.csv", "--out", f"/work/{name}",
            "--metrics-out", f"/work/{name}-metrics.json", "--seed", "42", "--train-date", FIXTURE_DATE, *extra]
    return run(cmd, timeout=900)


@pytest.mark.live
def test_training_run_is_tracked_and_registered_without_alias(tmp_path):
    require_docker()
    env = _env_example()
    image = build_image(REPO_ROOT / "models", "trainer", dockerfile=TRAINING / "Dockerfile")
    work = tmp_path / "work"
    work.mkdir()
    os.chmod(work, 0o777)  # the container runs as uid 10001
    csv = work / "creditcard.csv"
    assert gen.main(["--rows", "20000", "--out", str(csv)]) == 0
    prep.split(csv, work, seed=42)
    project = "chronosml-t064-" + uuid.uuid4().hex[:8]
    try:
        res = _compose(project, ["up", "-d", "--wait", "--wait-timeout", "600", *SERVICES], timeout=UP_TIMEOUT)
        assert res.returncode == 0, _out(res)[-4000:]

        res = _train(image, work, "tracked", env["MLFLOW_TRACKING_URI"], ["--mlflow"])
        assert res.returncode == 0, _out(res)[-4000:]
        assert "registered chronosml-fraud version 1" in res.stdout, res.stdout
        # Same inputs without --mlflow: the registry version is the only difference in the artifact.
        res = _train(image, work, "plain")
        assert res.returncode == 0, _out(res)[-4000:]

        query = run(["docker", "run", "--rm", "--label", TEST_LABEL, "--network", NETWORK, "--entrypoint", "python",
                     image, "-c", QUERY, env["MLFLOW_TRACKING_URI"]], timeout=300)
        assert query.returncode == 0, _out(query)[-4000:]
        got = json.loads(query.stdout)
    finally:
        _compose(project, ["down", "-v", "--remove-orphans", "--timeout", "10"], timeout=300)

    tracked = work / "tracked"
    metrics = json.loads((work / "tracked-metrics.json").read_text(encoding="utf-8"))
    meta_local = json.loads((tracked / "metadata.json").read_text(encoding="utf-8"))

    assert got["experiment"] == "chronosml-fraud"
    assert len(got["runs"]) == 1
    run_doc = got["runs"][0]
    assert run_doc["status"] == "FINISHED"
    expected = tr.flatten_metrics(metrics)
    assert set(run_doc["metrics"]) == set(expected)
    for key, value in expected.items():
        assert run_doc["metrics"][key] == pytest.approx(value, abs=1e-12), key
    assert metrics["dataset"] == "synthetic" and run_doc["tags"]["dataset"] == "synthetic"
    assert run_doc["tags"]["data_version"] == meta_local["data_version"]

    params = run_doc["params"]
    assert params["seed"] == "42" and params["git_sha"] == GIT_SHA
    assert params["n_train"] == str(metrics["n_train"])
    assert params["data_version"] == meta_local["data_version"]
    for key in ("objective", "max_depth", "eta", "n_estimators", "eval_metric", "tree_method", "nthread"):
        assert params[key] == str(yaml.safe_load((TRAINING / "params.yaml").read_text(encoding="utf-8"))[key]), key
    negatives = metrics["n_train"] - metrics["train_positives"]
    assert float(params["scale_pos_weight"]) == pytest.approx(negatives / metrics["train_positives"])

    assert got["model_name"] == "chronosml-fraud"
    assert got["versions"] == ["1"]
    assert got["v1"]["run_id"] == run_doc["id"]
    assert got["v1"]["source"] == f"runs:/{run_doc['id']}/model"
    assert got["aliases"] == [] and got["v1"]["aliases"] == []
    assert got["by_alias_status"] == 404

    assert got["files"] == ["model/metadata.json", "model/model.json", "model/model.json.sha256"]
    local_sha = hashlib.sha256((tracked / "model.json").read_bytes()).hexdigest()
    assert got["model_sha256"] == local_sha
    assert got["sha_file"] == f"{local_sha}  model.json\n"
    assert got["metadata"] == meta_local
    assert got["metadata"]["version"] == "1"
    assert got["metadata"]["metrics"] == metrics

    plain = work / "plain"
    assert (plain / "model.json").read_bytes() == (tracked / "model.json").read_bytes()
    assert (plain / "model.json.sha256").read_bytes() == (tracked / "model.json.sha256").read_bytes()
    assert json.loads((plain / "metadata.json").read_text(encoding="utf-8"))["version"] == "0"
