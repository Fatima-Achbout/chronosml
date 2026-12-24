"""T-088: model evaluation report (models/evaluation/report.py).

All data is SYNTHETIC. Host tests use fixed arrays; the live test trains on generated rows,
exports scores with evaluate.py predict, runs report.py in the training image and compares
every reported metric with a scikit-learn recomputation on the host.
"""
import json
import os

import numpy as np
import pytest

from tests._lib.images import TEST_LABEL, build_image
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

MODELS = REPO_ROOT / "models"
TRAINING = MODELS / "training"
EVALUATION = MODELS / "evaluation"
FIXED_DATE = "2026-12-18T00:00:00Z"

rep = load_module(EVALUATION / "report.py", "t088_report")
prep = load_module(REPO_ROOT / "data" / "prepare.py", "t088_prepare")
gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t088_generate")

Y = [1, 1, 1, 0, 0, 0, 0, 0]
S = [0.9, 0.6, 0.2, 0.7, 0.5, 0.4, 0.1, 0.0]


# ---------------------------------------------------------------- host tests

def test_fixed_arrays_by_hand():
    m = rep.evaluate_scores(Y, S, 0.5)
    assert m["confusion_matrix"] == {"tn": 3, "fp": 2, "fn": 1, "tp": 2}
    assert m["precision"] == pytest.approx(0.5)
    assert m["recall"] == pytest.approx(2 / 3)
    assert m["accuracy"] == pytest.approx(5 / 8)
    assert m["brier"] == pytest.approx(np.mean((np.array(S) - np.array(Y)) ** 2))
    assert rep.class_balance(Y) == {"n": 8, "positives": 3, "negatives": 5, "fraud_rate": 3 / 8}


def test_metrics_match_scikit_learn():
    from sklearn import metrics as skm

    rng = np.random.default_rng(1)
    y = (rng.random(500) < 0.1).astype(int)
    s = np.clip(rng.random(500) * 0.6 + y * 0.35, 0, 1)
    m = rep.evaluate_scores(y, s, 0.4)
    pred = s >= 0.4
    assert m["precision"] == pytest.approx(skm.precision_score(y, pred), abs=1e-12)
    assert m["recall"] == pytest.approx(skm.recall_score(y, pred), abs=1e-12)
    assert m["f1"] == pytest.approx(skm.f1_score(y, pred), abs=1e-12)
    assert m["pr_auc"] == pytest.approx(skm.average_precision_score(y, s), abs=1e-12)
    assert m["roc_auc"] == pytest.approx(skm.roc_auc_score(y, s), abs=1e-12)
    assert m["brier"] == pytest.approx(skm.brier_score_loss(y, s), abs=1e-12)
    assert m["accuracy"] == pytest.approx(skm.accuracy_score(y, pred), abs=1e-12)
    assert [r["threshold"] for r in m["threshold_sweep"]] == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
    for row in m["threshold_sweep"]:
        p = s >= row["threshold"]
        assert row["precision"] == pytest.approx(skm.precision_score(y, p, zero_division=0), abs=1e-12)
        assert row["recall"] == pytest.approx(skm.recall_score(y, p, zero_division=0), abs=1e-12)


def test_precision_at_recall_levels():
    rows = rep.precision_at_recall(Y, S, [0.3, 0.7, 1.0])
    # thresholds: 0.9 -> p=1 r=1/3 ; 0.6 -> p=2/3 r=2/3 ; 0.2 -> p=3/6 r=1 ; 0.1 -> p=3/7 ; 0.0 -> p=3/8
    assert rows[0]["precision"] == pytest.approx(1.0)
    assert rows[1]["precision"] == pytest.approx(0.5)
    assert rows[2]["precision"] == pytest.approx(0.5)
    assert rep.precision_at_recall([0, 0], [0.1, 0.2], [0.5]) == [{"recall_level": 0.5, "precision": None}]


def test_accuracy_misleads_on_imbalance():
    y = [0] * 98 + [1] * 2
    s = [0.0] * 100
    m = rep.evaluate_scores(y, s, 0.5)
    base = m["accuracy_vs_baseline"]
    assert m["accuracy"] == pytest.approx(0.98) and base["baseline_accuracy"] == pytest.approx(0.98)
    assert m["recall"] == 0.0 and base["baseline_recall"] == 0.0
    assert "misleads" in base["note"]


def test_single_class_and_invalid_input():
    m = rep.evaluate_scores([0, 0, 0], [0.1, 0.2, 0.3], 0.5)
    assert m["roc_auc"] is None and m["pr_auc"] is None
    assert all(r["precision"] is None for r in m["precision_at_recall"])
    with pytest.raises(ValueError):
        rep.evaluate_scores([0, 1], [0.1], 0.5)
    with pytest.raises(ValueError):
        rep.evaluate_scores([0, 2], [0.1, 0.2], 0.5)
    with pytest.raises(ValueError):
        rep.evaluate_scores([0, 1], [0.1, float("nan")], 0.5)
    with pytest.raises(ValueError):
        rep.evaluate_scores([0, 1], [0.1, 0.2], 1.5)


def test_mcc_matches_scikit_learn():
    from sklearn.metrics import matthews_corrcoef

    assert rep.evaluate_scores(Y, S, 0.5)["mcc"] == pytest.approx(matthews_corrcoef(Y, np.array(S) >= 0.5))
    assert rep.evaluate_scores([0, 0, 1], [0.1, 0.1, 0.1], 0.5)["mcc"] == 0.0


def test_review_zone_by_hand():
    # threshold 0.5: scores 0.2 (fraud), 0.4 and 0.1 (legit) are in the zone
    assert rep.review_zone(Y, S, 0.5) == {"from_score": 0.1, "rows": 3, "frauds": 1, "recall_with_review": 1.0}
    assert rep.review_zone([0, 0], [0.2, 0.0], 0.5)["recall_with_review"] is None


def test_confidence_intervals():
    rng = np.random.default_rng(3)
    y = (rng.random(800) < 0.1).astype(int)
    s = np.clip(rng.random(800) * 0.6 + y * 0.35, 0, 1)
    m = rep.evaluate_scores(y, s, 0.4)
    for key, (low, high) in m["confidence_95"].items():
        assert 0 <= low <= m[key] <= high <= 1 and low < high, key
    assert rep.evaluate_scores(y, s, 0.4)["confidence_95"] == m["confidence_95"]
    assert rep.evaluate_scores([0, 0], [0.1, 0.2], 0.5)["confidence_95"] is None


def test_a_gain_must_be_larger_than_chance():
    rng = np.random.default_rng(4)
    y = (rng.random(800) < 0.1).astype(int)
    weak = np.clip(rng.random(800) * 0.8 + y * 0.1, 0, 1)
    strong = np.clip(rng.random(800) * 0.5 + y * 0.45, 0, 1)
    same = rep.pr_auc_gain(y, strong, strong)
    assert same["delta"] == 0 and same["clear"] is False
    assert rep.pr_auc_gain(y, weak, strong)["clear"] is True


def fake_report(with_candidate):
    entry = lambda v: ({"path": "m%s" % v, "version": v, "sha256": "ab" * 32, "data_version": "dv-%s" % v,
                        "train_date": FIXED_DATE}, v.encode())
    scores = {b"1": np.array(S), b"2": np.clip(np.array(S) + np.array(Y) * 0.2, 0, 1)}
    info = {"path": "test.csv", "sha256": "cd" * 32, "data_version": "dvc-123",
            "data_version_source": "--data-version", "split_seed": 42}
    return rep.build_report("T", entry("1"), entry("2") if with_candidate else (None, None), np.array(Y),
                            info, 0.5, lambda data: scores[data])


def test_comparison_and_rendering():
    single = fake_report(False)
    assert "candidate" not in single and "comparison" not in single
    both = fake_report(True)
    cmp_ = both["comparison"]
    assert cmp_["recall"]["delta"] == pytest.approx(cmp_["recall"]["candidate"] - cmp_["recall"]["champion"])
    assert cmp_["pr_auc"]["delta"] >= 0
    for report in (single, both):
        text = rep.render_markdown(report)
        assert "synthetic" in text.lower() and "no real-world performance claim" in text
        for needle in ("Confusion matrix", "Class balance", "Precision at fixed recall", "Threshold sweep",
                       "majority-class baseline", "| brier |", "| mcc |", "Review zone", "dvc-123", "ab" * 32):
            assert needle in text, needle
        assert ("Champion / candidate comparison" in text) == ("candidate" in report)
        assert ("PR-AUC gain" in text) == ("candidate" in report)
        assert json.loads(rep.dumps(report))["dataset"] == "synthetic"


def test_main_fails_closed(tmp_path, capsys):
    out = tmp_path / "out"
    csv = tmp_path / "t.csv"
    csv.write_text("x\n", encoding="utf-8")
    assert rep.main(["--model", str(tmp_path / "missing"), "--test", str(csv), "--out-root", str(out)]) == 1
    assert "not a valid model artifact" in capsys.readouterr().err
    assert rep.main(["--model", str(REPO_ROOT / "tests" / "fixtures" / "model"), "--test", str(csv),
                     "--threshold", "2", "--out-root", str(out)]) == 1
    assert rep.main(["--model", str(REPO_ROOT / "tests" / "fixtures" / "model"), "--test", str(csv),
                     "--id", "../evil", "--out-root", str(out)]) == 1
    assert not out.exists()


def test_template_dockerfile_and_readme():
    template = (EVALUATION / "REPORT_TEMPLATE.md").read_text(encoding="utf-8")
    for needle in ("Confusion matrix", "Class balance", "Precision at fixed recall", "Threshold sweep",
                   "majority-class", "Brier", "data_version", "sha256", "synthetic"):
        assert needle.lower() in template.lower(), needle
    assert "report.py" in (TRAINING / "Dockerfile").read_text(encoding="utf-8")
    assert "models/evaluation" in (MODELS / "README.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- live test

def open_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o777)  # the container runs as uid 10001
    return path


def docker_py(image, workdir, args, extra=()):
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{workdir.as_posix()}:/work", *extra,
           "--entrypoint", "python", image]
    res = run(cmd + list(args), timeout=900)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    return res


def train(image, work, name, seed):
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{work.as_posix()}:/work", image,
           "--train", "/work/train.csv", "--test", "/work/test.csv", "--out", f"/work/{name}",
           "--seed", str(seed), "--train-date", FIXED_DATE, "--data-version", "dvc-synthetic-t088"]
    res = run(cmd, timeout=900)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")


@pytest.mark.live
def test_report_in_image_matches_scikit_learn(tmp_path):
    from sklearn import metrics as skm

    require_docker()
    image = build_image(MODELS, "trainer", dockerfile=TRAINING / "Dockerfile")
    work = open_dir(tmp_path / "work")
    csv = work / "creditcard.csv"
    assert gen.main(["--rows", "20000", "--out", str(csv)]) == 0
    prep.split(csv, work, seed=42)
    train(image, work, "champion", 42)
    train(image, work, "candidate", 7)

    preds = {}
    for name in ("champion", "candidate"):
        res = docker_py(image, work, ["/app/evaluate.py", "predict", "--model", f"/work/{name}",
                                      "--csv", "/work/test.csv"])
        preds[name] = np.array([p["fraud_score"] for p in json.loads(res.stdout)["predictions"]])
    y = np.array([int(line.rsplit(",", 1)[1]) for line in
                  (work / "test.csv").read_text(encoding="utf-8").splitlines()[1:] if line])
    assert len(y) == len(preds["champion"])

    # report.py is COPYed into the training image (/app/report.py); no bind mount of the sources.
    script, extra = "/app/report.py", ()
    out_root = open_dir(work / "out")
    docker_py(image, work, [script, "--model", "/work/champion", "--candidate", "/work/candidate",
                            "--test", "/work/test.csv", "--threshold", "0.5", "--id", "T088",
                            "--data-version", "dvc-synthetic-t088", "--out-root", "/work/out"], extra)
    report = json.loads((out_root / "T088" / "report.json").read_text(encoding="utf-8"))
    md = (out_root / "T088" / "report.md").read_text(encoding="utf-8")
    assert "synthetic" in md.lower() and "synthetic" in json.dumps(report).lower()

    assert report["test_set"]["data_version"] == "dvc-synthetic-t088"
    assert report["test_set"]["class_balance"]["n"] == len(y)
    for name in ("champion", "candidate"):
        entry, s = report[name], preds[name]
        meta = json.loads((work / name / "metadata.json").read_text(encoding="utf-8"))
        assert entry["data_version"] == meta["data_version"] and entry["version"] == meta["version"]
        assert entry["sha256"] == (work / name / "model.json.sha256").read_text().split()[0]
        m, pred = entry["metrics"], s >= 0.5
        tn, fp, fn, tp = skm.confusion_matrix(y, pred).ravel()
        assert m["confusion_matrix"] == {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}
        approx = lambda v: pytest.approx(v, abs=1e-9)
        assert m["precision"] == approx(skm.precision_score(y, pred, zero_division=0))
        assert m["recall"] == approx(skm.recall_score(y, pred, zero_division=0))
        assert m["f1"] == approx(skm.f1_score(y, pred, zero_division=0))
        assert m["pr_auc"] == approx(skm.average_precision_score(y, s))
        assert m["roc_auc"] == approx(skm.roc_auc_score(y, s))
        assert m["brier"] == approx(skm.brier_score_loss(y, s))
        assert m["accuracy"] == approx(skm.accuracy_score(y, pred))
        assert m["accuracy_vs_baseline"]["baseline_accuracy"] == approx(max(y.mean(), 1 - y.mean()))
        prec, rec, _ = skm.precision_recall_curve(y, s)
        for row in m["precision_at_recall"]:
            assert row["precision"] == approx(prec[rec >= row["recall_level"]].max())
        assert len(m["threshold_sweep"]) == 9
        for row in m["threshold_sweep"]:
            p = s >= row["threshold"]
            assert row["precision"] == approx(skm.precision_score(y, p, zero_division=0))
            assert row["recall"] == approx(skm.recall_score(y, p, zero_division=0))
            assert row["f1"] == approx(skm.f1_score(y, p, zero_division=0))
    for key, row in report["comparison"].items():
        assert row["delta"] == pytest.approx(row["candidate"] - row["champion"], abs=1e-12), key
