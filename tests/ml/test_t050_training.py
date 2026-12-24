"""T-050: baseline XGBoost training in Docker and the committed sample model fixture.

All data is SYNTHETIC. The assertions are sanity checks, not performance claims.
"""
import hashlib
import json
import os

import pytest

from tests._lib.images import TEST_LABEL, build_image
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

TRAINING = REPO_ROOT / "models" / "training"
FIXTURE_CSV = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"
FIXTURE_MODEL = REPO_ROOT / "tests" / "fixtures" / "model"
FIXTURE_DATE = "2026-12-18T00:00:00Z"
PICKLE_LIKE = (".pkl", ".pickle", ".joblib", ".dill", ".npy", ".npz")

mx = load_module(TRAINING / "metrics.py", "t050_metrics")
art = load_module(REPO_ROOT / "models" / "artifact" / "chronosml_artifact.py", "t050_artifact")
prep = load_module(REPO_ROOT / "data" / "prepare.py", "t050_prepare")
gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t050_generate")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- host tests

def test_confusion_matrix_by_hand():
    y_true = [1, 1, 1, 0, 0, 0, 0, 0]
    scores = [0.9, 0.6, 0.2, 0.7, 0.5, 0.4, 0.1, 0.0]
    # threshold 0.5 (>=): predicted 1 at idx 0, 1, 3, 4 -> tp=2 fp=2 fn=1 tn=3
    result = mx.compute_metrics(y_true, scores)
    assert result["confusion_matrix"] == {"tn": 3, "fp": 2, "fn": 1, "tp": 2}
    assert result["precision"] == pytest.approx(2 / 4)
    assert result["recall"] == pytest.approx(2 / 3)
    assert result["f1"] == pytest.approx(2 * 0.5 * (2 / 3) / (0.5 + 2 / 3))
    assert result["n_test"] == 8 and result["positives"] == 3
    assert result["threshold"] == 0.5 and result["dataset"] == "synthetic"


def test_metrics_match_scikit_learn():
    from sklearn import metrics as skm

    import numpy as np

    rng = np.random.default_rng(0)
    y = rng.integers(0, 2, 300)
    s = rng.random(300) * 0.5 + y * 0.3
    result = mx.compute_metrics(y, s)
    pred = s >= 0.5
    assert result["precision"] == pytest.approx(skm.precision_score(y, pred), abs=1e-12)
    assert result["recall"] == pytest.approx(skm.recall_score(y, pred), abs=1e-12)
    assert result["f1"] == pytest.approx(skm.f1_score(y, pred), abs=1e-12)
    assert result["pr_auc"] == pytest.approx(skm.average_precision_score(y, s), abs=1e-12)
    assert result["roc_auc"] == pytest.approx(skm.roc_auc_score(y, s), abs=1e-12)
    tn, fp, fn, tp = skm.confusion_matrix(y, pred).ravel()
    assert result["confusion_matrix"] == {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}


def test_metrics_edge_cases():
    none_flagged = mx.compute_metrics([1, 0, 0], [0.1, 0.2, 0.3])
    assert (none_flagged["precision"], none_flagged["recall"], none_flagged["f1"]) == (0.0, 0.0, 0.0)
    single = mx.compute_metrics([0, 0], [0.1, 0.9])
    assert single["roc_auc"] is None and single["pr_auc"] is None
    with pytest.raises(ValueError):
        mx.compute_metrics([0, 1], [0.1])


def test_load_csv_checks_header(tmp_path):
    x, y = mx.load_csv(FIXTURE_CSV)
    assert x.shape == (200, 30) and int(y.sum()) == 4
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        mx.load_csv(bad)


def test_no_pickle_in_training_code():
    for path in TRAINING.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in ("import pickle", "joblib", "cloudpickle", "dill"):
            assert word not in text, (path.name, word)


def test_committed_fixture_is_a_valid_artifact():
    assert art.verify_artifact(FIXTURE_MODEL) == []
    meta = json.loads((FIXTURE_MODEL / "metadata.json").read_text(encoding="utf-8"))
    assert meta["train_date"] == FIXTURE_DATE and meta["version"] == "0"
    assert meta["metrics"]["dataset"] == "synthetic"
    assert meta["metrics"]["n_train"] + meta["metrics"]["n_test"] == 200


def test_dockerfile_and_ignore_files():
    text = (TRAINING / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm" in text and "USER 10001" in text
    reqs = (TRAINING / "requirements.txt").read_text(encoding="utf-8").split()
    assert all("==" in line for line in reqs)
    assert any(line.startswith("xgboost==2.1.") for line in reqs)
    assert (TRAINING / ".dockerignore").is_file() and (TRAINING / "Dockerfile.dockerignore").is_file()


# ---------------------------------------------------------------- live tests

@pytest.fixture(scope="module")
def image():
    require_docker()
    return build_image(REPO_ROOT / "models", "trainer", dockerfile=TRAINING / "Dockerfile")


def docker_py(image_name, workdir, args, entrypoint=None):
    """docker run --rm with `workdir` mounted read-write at /work."""
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{workdir.as_posix()}:/work"]
    if entrypoint:
        cmd += ["--entrypoint", entrypoint]
    cmd.append(image_name)
    return run(cmd + list(args), timeout=900)


def ok(res):
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    return res


def open_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o777)  # the container runs as uid 10001
    return path


def train(image_name, work, name, seed=42, extra=()):
    out = f"/work/{name}"
    return ok(docker_py(image_name, work, [
        "--train", "/work/train.csv", "--test", "/work/test.csv", "--out", out,
        "--seed", str(seed), "--train-date", FIXTURE_DATE, *extra,
    ]))


@pytest.fixture(scope="module")
def synthetic(image, tmp_path_factory):
    work = open_dir(tmp_path_factory.mktemp("t050"))
    csv = work / "creditcard.csv"
    assert gen.main(["--rows", "20000", "--out", str(csv)]) == 0
    prep.split(csv, work, seed=42)
    train(image, work, "run1")
    train(image, work, "run2")
    return work


@pytest.mark.live
def test_same_seed_gives_identical_model(synthetic):
    first, second = synthetic / "run1" / "model.json", synthetic / "run2" / "model.json"
    assert sha(first) == sha(second)
    assert (synthetic / "run1" / "metadata.json").read_bytes() == (synthetic / "run2" / "metadata.json").read_bytes()


@pytest.mark.live
def test_artifact_verifies_and_has_no_pickle(synthetic):
    out = synthetic / "run1"
    assert art.verify_artifact(out) == []
    assert not [p for p in synthetic.rglob("*") if p.name.lower().endswith(PICKLE_LIKE)]
    assert sorted(p.name for p in out.iterdir()) == ["metadata.json", "model.json", "model.json.sha256"]
    assert (synthetic / "metrics.json").is_file()


@pytest.mark.live
def test_metadata_metrics_equal_evaluate(image, synthetic):
    meta = json.loads((synthetic / "run1" / "metadata.json").read_text(encoding="utf-8"))
    recorded = meta["metrics"]
    assert json.loads((synthetic / "metrics.json").read_text(encoding="utf-8")) == recorded
    res = ok(docker_py(image, synthetic, ["/app/evaluate.py", "metrics", "--model", "/work/run1",
                                          "--data", "/work/test.csv"], entrypoint="python"))
    again = json.loads(res.stdout)
    for key in ("precision", "recall", "f1", "pr_auc", "roc_auc", "threshold"):
        assert recorded[key] == pytest.approx(again[key], abs=1e-9), key
    assert recorded["confusion_matrix"] == again["confusion_matrix"]
    for key in ("n_test", "positives", "dataset"):
        assert recorded[key] == again[key], key
    assert recorded["dataset"] == "synthetic"
    assert recorded["n_train"] > 0
    # sanity check only: the score ranks better than the positive rate, no performance claim
    assert recorded["pr_auc"] > recorded["positives"] / recorded["n_test"]


@pytest.mark.live
def test_container_runs_as_uid_10001(image):
    res = ok(run(["docker", "run", "--rm", "--label", TEST_LABEL, "--entrypoint", "id", image, "-u"], timeout=120))
    assert res.stdout.strip() == "10001"
    cfg = ok(run(["docker", "image", "inspect", "--format", "{{.Config.User}}", image], timeout=120))
    assert cfg.stdout.strip() == "10001"


@pytest.mark.live
def test_predict_scores_events_and_csv(image, synthetic, tmp_path):
    events = sorted((REPO_ROOT / "tests" / "fixtures" / "events" / "valid").glob("*.json"))
    mounts = open_dir(tmp_path / "ev")
    names = []
    for path in events:
        (mounts / path.name).write_bytes(path.read_bytes())
        names.append(f"/work/ev/{path.name}")
    res = ok(run(
        ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{tmp_path.as_posix()}:/work",
         "-v", f"{(synthetic / 'run1').as_posix()}:/model:ro", "--entrypoint", "python", image,
         "/app/evaluate.py", "predict", "--model", "/model", "--events", *names], timeout=300))
    preds = json.loads(res.stdout)["predictions"]
    assert len(preds) == len(events)
    assert all(0.0 <= p["fraud_score"] <= 1.0 for p in preds)
    res = ok(docker_py(image, synthetic, ["/app/evaluate.py", "predict", "--model", "/work/run1", "--csv",
                                          "/work/test.csv"], entrypoint="python"))
    assert len(json.loads(res.stdout)["predictions"]) == mx.load_csv(synthetic / "test.csv")[1].shape[0]


@pytest.mark.live
def test_fixture_is_reproduced_byte_for_byte(image, tmp_path):
    work = open_dir(tmp_path / "fx")
    prep.split(FIXTURE_CSV, work, seed=42)
    train(image, work, "model", extra=("--params", "/app/params.fixture.yaml"))
    for name in ("model.json", "model.json.sha256", "metadata.json"):
        assert (work / "model" / name).read_bytes() == (FIXTURE_MODEL / name).read_bytes(), name


def test_dataset_name_is_synthetic_unless_declared():
    assert mx.dataset_name({}) == mx.dataset_name({"CHRONOSML_DATASET_NAME": " "}) == "synthetic"
    assert mx.dataset_name({"CHRONOSML_DATASET_NAME": "kaggle-creditcard"}) == "kaggle-creditcard"
    with pytest.raises(ValueError):
        mx.dataset_name({"CHRONOSML_DATASET_NAME": "Not Valid"})
