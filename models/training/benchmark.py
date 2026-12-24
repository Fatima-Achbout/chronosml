"""Senior-engineer ML benchmarking, validation, resilience & error-analysis pipeline for ChronosML.

Records all 7 production comparison metrics for every model in one unified table:
  1. Val PR-AUC & Test PR-AUC (primary ranking metric; threshold tuned on Val only)
  2. Precision, Recall & F1 (both at default 0.5 and at validation-tuned threshold)
  3. p99 single-event CPU inference latency (ms vs 20 ms ChronosML budget)
  4. Model artifact size (MB)
  5. Drift resilience (PR-AUC drop on ChronosML's exact `seasonal` transform)
  6. Poisoning resilience (PR-AUC drop when trained on ChronosML's `poisoned` label-flip attack)
  7. Safe export compliance (native JSON / ONNX vs forbidden pickle)

Plus: TimeSeriesSplit CV (overfit gap), native XGBoost TreeSHAP, worst FN/FP dollar impact,
Amount-bucket slices, and Brier calibration.

Usage:
  python models/training/benchmark.py \
      --train reports/time-split/train.csv \
      --val reports/time-split/val.csv \
      --test reports/time-split/test.csv \
      --out-dir reports/senior-benchmark
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import xgboost as xgb
import yaml
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import metrics as mx  # noqa: E402

try:
    import lightgbm as lgb
except ImportError:
    lgb = None

# Feature indices matching mx.FEATURES = ["Time", "V1".."V28", "Amount"]
IDX_TIME = 0
IDX_V2, IDX_V5, IDX_V7, IDX_V9, IDX_V14 = 2, 5, 7, 9, 14
IDX_AMOUNT = 29


def apply_seasonal_drift(X, y):
    """Apply ChronosML's exact `seasonal` drift profile (data/DATASET.md) to legit rows."""
    Xd = np.array(X, dtype=np.float64, copy=True)
    legit = (y == 0)
    Xd[legit, IDX_TIME] += 10800.0
    Xd[legit, IDX_AMOUNT] *= 1.8
    Xd[legit, IDX_V2] += 1.2
    Xd[legit, IDX_V5] -= 1.0
    Xd[legit, IDX_V7] += 1.5
    Xd[legit, IDX_V9] -= 1.2
    return Xd


def apply_label_poisoning(X, y, poison_rate=0.02, seed=42):
    """Apply ChronosML's exact `poisoned` label-flip attack (data/DATASET.md) in V14 < -1.0."""
    yp = np.array(y, dtype=np.int64, copy=True)
    n_flips = int(round(len(y) * poison_rate))
    rng = np.random.default_rng(seed)
    region_fraud = np.where((X[:, IDX_V14] < -1.0) & (y == 1))[0]
    region_legit = np.where((X[:, IDX_V14] < -1.0) & (y == 0))[0]
    n_f2l = min(len(region_fraud), n_flips // 2)
    n_l2f = min(len(region_legit), n_flips - n_f2l)
    if n_f2l > 0:
        yp[rng.choice(region_fraud, size=n_f2l, replace=False)] = 0
    if n_l2f > 0:
        yp[rng.choice(region_legit, size=n_l2f, replace=False)] = 1
    return yp, int(n_f2l + n_l2f)


def select_thresholds(y_true, scores, target_recall=0.80, min_precision=0.70):
    """Tune thresholds on validation scores only (never on test)."""
    prec, rec, thr = precision_recall_curve(y_true, scores)
    if len(thr) == 0:
        return {"best_f1_thr": 0.5, "best_f1": 0.0, "business_thr": 0.5, "business_note": "no thresholds"}
    f1s = np.where((prec[:-1] + rec[:-1]) > 0, 2 * prec[:-1] * rec[:-1] / (prec[:-1] + rec[:-1]), 0.0)
    best_idx = int(np.argmax(f1s))

    feasible = np.where((rec[:-1] >= target_recall) & (prec[:-1] >= min_precision))[0]
    if len(feasible) > 0:
        biz_idx = int(feasible[np.argmax(f1s[feasible])])
        note = "met recall>=%.2f & precision>=%.2f" % (target_recall, min_precision)
    else:
        rec_ok = np.where(rec[:-1] >= target_recall)[0]
        if len(rec_ok) > 0:
            biz_idx = int(rec_ok[np.argmax(prec[rec_ok])])
            note = "met recall>=%.2f (best available precision)" % target_recall
        else:
            biz_idx = best_idx
            note = "fallback to best F1"

    return {
        "best_f1_thr": float(thr[best_idx]),
        "best_f1": float(f1s[best_idx]),
        "business_thr": float(thr[biz_idx]),
        "business_precision": float(prec[biz_idx]),
        "business_recall": float(rec[biz_idx]),
        "business_note": note,
    }


def summarize_scores(y_true, scores, threshold):
    m = mx.compute_metrics(y_true, scores, threshold=threshold)
    m["brier"] = float(brier_score_loss(y_true, np.clip(scores, 0.0, 1.0)))
    cm = m["confusion_matrix"]
    m["accuracy"] = float((cm["tp"] + cm["tn"]) / len(y_true))
    return m


def benchmark_single_row_latency_ms(predict_fn, X_sample, n_runs=200):
    """Measure p50/p95/p99 single-transaction CPU inference latency (ms)."""
    n = min(n_runs, len(X_sample))
    latencies = []
    for i in range(n):
        row = X_sample[i : i + 1]
        t0 = time.perf_counter()
        predict_fn(row)
        latencies.append((time.perf_counter() - t0) * 1000.0)
    arr = np.asarray(latencies, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
    }


def _estimate_object_bytes(obj, seen=None):
    """Estimate in-memory model size without using any forbidden serialization library."""
    if seen is None:
        seen = set()
    oid = id(obj)
    if oid in seen:
        return 0
    seen.add(oid)
    if isinstance(obj, np.ndarray):
        return int(obj.nbytes)
    total = sys.getsizeof(obj)
    if isinstance(obj, dict):
        for k, v in obj.items():
            total += _estimate_object_bytes(k, seen) + _estimate_object_bytes(v, seen)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            total += _estimate_object_bytes(item, seen)
    elif hasattr(obj, "__dict__"):
        total += _estimate_object_bytes(obj.__dict__, seen)
    return total


def measure_model_size_mb(model, kind):
    """Measure artifact size in MB (native JSON for XGBoost, native txt for LightGBM, in-memory estimate for sklearn)."""
    if kind == "xgb":
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "model.json")
            model.save_model(p)
            return round(os.path.getsize(p) / (1024.0 * 1024.0), 3)
    if kind == "lgb":
        txt = model.booster_.model_to_string().encode("utf-8")
        return round(len(txt) / (1024.0 * 1024.0), 3)
    return round(_estimate_object_bytes(model) / (1024.0 * 1024.0), 3)


def run_timeseries_cv(X_train, y_train, xgb_params, rounds, n_splits=4):
    """Expanding-window TimeSeriesSplit CV to check stability & overfitting gap."""
    tscv = TimeSeriesSplit(n_splits=n_splits)
    folds = []
    for fold_idx, (tr_idx, va_idx) in enumerate(tscv.split(X_train), start=1):
        y_tr, y_va = y_train[tr_idx], y_train[va_idx]
        if y_tr.sum() == 0 or y_va.sum() == 0:
            continue
        p = dict(xgb_params)
        p["scale_pos_weight"] = float((len(y_tr) - y_tr.sum()) / y_tr.sum())
        dtr = xgb.DMatrix(X_train[tr_idx], label=y_tr)
        dva = xgb.DMatrix(X_train[va_idx], label=y_va)
        bst = xgb.train(p, dtr, num_boost_round=rounds, verbose_eval=False)
        tr_pr = float(average_precision_score(y_tr, bst.predict(dtr)))
        va_pr = float(average_precision_score(y_va, bst.predict(dva)))
        folds.append({
            "fold": fold_idx,
            "n_train": int(len(tr_idx)),
            "n_val": int(len(va_idx)),
            "val_positives": int(y_va.sum()),
            "rounds": int(rounds),
            "train_pr_auc": round(tr_pr, 5),
            "val_pr_auc": round(va_pr, 5),
            "overfit_gap": round(tr_pr - va_pr, 5),
        })
    return folds


def error_and_slice_analysis(booster, X_test, y_test, scores, threshold):
    """Phase 8: Native TreeSHAP importance, worst errors, and Amount slices."""
    dtest = xgb.DMatrix(X_test)
    contribs = booster.predict(dtest, pred_contribs=True)
    mean_abs_shap = np.mean(np.abs(contribs[:, :-1]), axis=0)
    top_idx = np.argsort(mean_abs_shap)[::-1][:10]
    top_shap = [
        {"feature": mx.FEATURES[i], "mean_abs_shap": round(float(mean_abs_shap[i]), 5)}
        for i in top_idx
    ]

    preds = (scores >= threshold).astype(np.int64)
    amounts = X_test[:, IDX_AMOUNT]
    fn_mask = (y_test == 1) & (preds == 0)
    fp_mask = (y_test == 0) & (preds == 1)

    fn_idx = np.where(fn_mask)[0]
    worst_fn = sorted(fn_idx, key=lambda i: amounts[i], reverse=True)[:10]
    fp_idx = np.where(fp_mask)[0]
    worst_fp = sorted(fp_idx, key=lambda i: scores[i], reverse=True)[:10]

    buckets = [("<10", 0.0, 10.0), ("10-100", 10.0, 100.0), ("100-500", 100.0, 500.0), (">=500", 500.0, float("inf"))]
    slices = []
    for label, lo, hi in buckets:
        mask = (amounts >= lo) & (amounts < hi)
        if mask.sum() == 0:
            continue
        m = mx.compute_metrics(y_test[mask], scores[mask], threshold=threshold)
        slices.append({
            "amount_bucket": label,
            "rows": int(mask.sum()),
            "frauds": int(y_test[mask].sum()),
            "pr_auc": round(m["pr_auc"], 5) if m["pr_auc"] is not None else None,
            "precision": round(m["precision"], 5),
            "recall": round(m["recall"], 5),
            "f1": round(m["f1"], 5),
        })

    return {
        "top_shap_features": top_shap,
        "missed_fraud_count": int(fn_mask.sum()),
        "missed_fraud_total_amount": round(float(amounts[fn_mask].sum()), 2),
        "caught_fraud_total_amount": round(float(amounts[(y_test == 1) & (preds == 1)].sum()), 2),
        "false_positive_count": int(fp_mask.sum()),
        "top_missed_frauds_by_amount": [
            {"row_idx": int(i), "amount": round(float(amounts[i]), 2), "score": round(float(scores[i]), 4)}
            for i in worst_fn
        ],
        "top_false_positives_by_score": [
            {"row_idx": int(i), "amount": round(float(amounts[i]), 2), "score": round(float(scores[i]), 4)}
            for i in worst_fp
        ],
        "amount_slices": slices,
    }


def write_markdown_report(path, report):
    lines = [
        "# ChronosML Senior-Engineer Benchmark Report",
        "",
        "## 1. Dataset & Split Summary (Leak-Free)",
        f"- Train: `{report['splits']['train']['rows']}` rows (`{report['splits']['train']['positives']}` fraud)",
        f"- Val: `{report['splits']['val']['rows']}` rows (`{report['splits']['val']['positives']}` fraud)",
        f"- Test (locked holdout): `{report['splits']['test']['rows']}` rows (`{report['splits']['test']['positives']}` fraud)",
        f"- Poisoning stress test: `{report['poison_config']['n_flipped']}` labels flipped in `V14 < -1.0` (`poison_rate={report['poison_config']['poison_rate']}`)",
        "",
        "## 2. Unified 7-Metric Model Comparison Table (Ranked by Val PR-AUC)",
        "",
        "*Note: Thresholds are tuned strictly on `val.csv` and applied unchanged to `test.csv`. Drift drop = `Test PR-AUC - Seasonal PR-AUC`. Poison drop = `Test PR-AUC - Poisoned-Train Test PR-AUC` (smaller drop = more resilient).*",
        "",
        "| Model | Val PR-AUC | Test PR-AUC | Test P / R / F1 @0.5 | Test P / R / F1 @Tuned (thr) | p99 Latency (ms) | Size (MB) | Drift Drop (Seasonal) | Poison Drop | Safe Export |",
        "|---|---:|---:|---|---|---:|---:|---:|---:|---|",
    ]
    for r in sorted(report["models"], key=lambda x: x["val"]["pr_auc"], reverse=True):
        t05 = r["test_at_0.5"]
        tt = r["test_at_tuned"]
        thr = r["thresholds"]["best_f1_thr"]
        p99 = r["latency"]["p99_ms"]
        sla = "OK" if p99 <= 20.0 else "FAIL"
        lines.append(
            f"| {r['model']} | **{r['val']['pr_auc']:.4f}** | **{t05['pr_auc']:.4f}** | "
            f"{t05['precision']:.3f} / {t05['recall']:.3f} / {t05['f1']:.3f} | "
            f"{tt['precision']:.3f} / {tt['recall']:.3f} / **{tt['f1']:.3f}** (`{thr:.3f}`) | "
            f"{p99:.2f} ({sla}) | {r['size_mb']:.2f} | "
            f"{r['drift_pr_auc_drop']:+.4f} (`{r['seasonal_pr_auc']:.4f}`) | "
            f"{r['poison_pr_auc_drop']:+.4f} (`{r['poisoned_pr_auc']:.4f}`) | {r['safe_export']} |"
        )

    lines += [
        "",
        "## 3. Overfitting & Calibration Check (Train vs. Val)",
        "",
        "| Model | Train PR-AUC | Val PR-AUC | Overfit Gap | Val Brier | Train Time (s) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in sorted(report["models"], key=lambda x: x["val"]["pr_auc"], reverse=True):
        lines.append(
            f"| {r['model']} | {r['train_pr_auc']:.4f} | {r['val']['pr_auc']:.4f} | "
            f"{r['overfit_gap']:+.4f} | {r['val']['brier']:.5f} | {r['train_sec']:.1f} |"
        )

    lines += [
        "",
        "## 4. TimeSeriesSplit Cross-Validation (Tuned XGBoost)",
        "",
        "| Fold | Train Rows | Val Rows | Val Frauds | Rounds | Train PR-AUC | Val PR-AUC | Gap |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for f in report["timeseries_cv"]:
        lines.append(
            f"| {f['fold']} | {f['n_train']} | {f['n_val']} | {f['val_positives']} | "
            f"{f['rounds']} | {f['train_pr_auc']:.4f} | {f['val_pr_auc']:.4f} | {f['overfit_gap']:+.4f} |"
        )

    w = report["winner_test_evaluation"]
    lines += [
        "",
        f"## 5. Error Analysis, TreeSHAP & Amount Slices (`{w['model']}` on Test Set at Tuned Threshold `{w['tuned_threshold']:.4f}`)",
        f"- Caught fraud value: **${w['error_analysis']['caught_fraud_total_amount']:,.2f}** | Missed fraud value: **${w['error_analysis']['missed_fraud_total_amount']:,.2f}** ({w['error_analysis']['missed_fraud_count']} FN, {w['error_analysis']['false_positive_count']} FP)",
        "",
        "### Top 10 Features by Mean |TreeSHAP|",
        "| Feature | Mean |SHAP| |",
        "|---|---:|",
    ]
    for item in w["error_analysis"]["top_shap_features"]:
        lines.append(f"| `{item['feature']}` | {item['mean_abs_shap']:.5f} |")

    lines += [
        "",
        "### Performance by Transaction Amount Slice",
        "| Amount Bucket | Rows | Frauds | PR-AUC | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for s in w["error_analysis"]["amount_slices"]:
        pr_str = f"{s['pr_auc']:.4f}" if s["pr_auc"] is not None else "n/a"
        lines.append(f"| {s['amount_bucket']} | {s['rows']} | {s['frauds']} | {pr_str} | {s['precision']:.4f} | {s['recall']:.4f} | {s['f1']:.4f} |")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Senior-engineer fraud model benchmark & resilience suite.")
    parser.add_argument("--train", required=True)
    parser.add_argument("--val", required=True)
    parser.add_argument("--test", required=True)
    parser.add_argument("--out-dir", default="reports/senior-benchmark")
    parser.add_argument("--params-default", default=str(HERE / "params.yaml"))
    parser.add_argument("--params-tuned", default=str(HERE / "params.tuned.yaml"))
    parser.add_argument("--target-recall", type=float, default=0.80)
    parser.add_argument("--min-precision", type=float, default=0.70)
    parser.add_argument("--poison-rate", type=float, default=0.02,
                        help="label-flip fraction in V14 < -1.0 for poisoning resilience test")
    parser.add_argument("--cv-splits", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    X_train, y_train = mx.load_csv(args.train)
    X_val, y_val = mx.load_csv(args.val)
    X_test, y_test = mx.load_csv(args.test)
    X_test_seasonal = apply_seasonal_drift(X_test, y_test)
    y_train_poisoned, n_flipped = apply_label_poisoning(X_train, y_train, args.poison_rate, args.seed)
    spw = float((len(y_train) - y_train.sum()) / y_train.sum())
    spw_poison = float((len(y_train_poisoned) - y_train_poisoned.sum()) / max(1, y_train_poisoned.sum()))

    with open(args.params_default, "r", encoding="utf-8") as f:
        default_yaml = yaml.safe_load(f)
    with open(args.params_tuned, "r", encoding="utf-8") as f:
        tuned_yaml = yaml.safe_load(f)

    dtrain = xgb.DMatrix(X_train, label=y_train)
    dtrain_p = xgb.DMatrix(X_train, label=y_train_poisoned)
    dval = xgb.DMatrix(X_val)
    dtest = xgb.DMatrix(X_test)
    dtest_s = xgb.DMatrix(X_test_seasonal)

    models_out = []

    def evaluate_model(name, kind, safe_export, fit_fn, score_fn, single_row_fn):
        t0 = time.perf_counter()
        model = fit_fn(X_train, y_train, spw, dtrain)
        train_s = time.perf_counter() - t0

        tr_scores = score_fn(model, X_train, dtrain)
        va_scores = score_fn(model, X_val, dval)
        te_scores = score_fn(model, X_test, dtest)
        se_scores = score_fn(model, X_test_seasonal, dtest_s)

        # Poisoning resilience: retrain on poisoned labels, evaluate on clean test
        model_p = fit_fn(X_train, y_train_poisoned, spw_poison, dtrain_p)
        po_scores = score_fn(model_p, X_test, dtest)

        tr_pr = float(average_precision_score(y_train, tr_scores))
        va_m = summarize_scores(y_val, va_scores, threshold=0.5)
        thrs = select_thresholds(y_val, va_scores, args.target_recall, args.min_precision)
        tuned_thr = thrs["best_f1_thr"]
        te_05 = summarize_scores(y_test, te_scores, threshold=0.5)
        te_tu = summarize_scores(y_test, te_scores, threshold=tuned_thr)
        se_pr = float(average_precision_score(y_test, se_scores))
        po_pr = float(average_precision_score(y_test, po_scores))
        lat = benchmark_single_row_latency_ms(lambda row: single_row_fn(model, row), X_test)
        size_mb = measure_model_size_mb(model, kind)

        entry = {
            "model": name,
            "train_pr_auc": round(tr_pr, 5),
            "overfit_gap": round(tr_pr - va_m["pr_auc"], 5),
            "val": va_m,
            "test_at_0.5": te_05,
            "test_at_tuned": te_tu,
            "thresholds": thrs,
            "seasonal_pr_auc": round(se_pr, 5),
            "drift_pr_auc_drop": round(te_05["pr_auc"] - se_pr, 5),
            "poisoned_pr_auc": round(po_pr, 5),
            "poison_pr_auc_drop": round(te_05["pr_auc"] - po_pr, 5),
            "train_sec": round(train_s, 2),
            "latency": lat,
            "size_mb": size_mb,
            "safe_export": safe_export,
        }
        models_out.append(entry)
        print(
            f"{name:34s} | Val={va_m['pr_auc']:.4f} Test={te_05['pr_auc']:.4f} "
            f"| F1@thr={te_tu['f1']:.3f} | p99={lat['p99_ms']:.2f}ms | {size_mb:.2f}MB "
            f"| drift={entry['drift_pr_auc_drop']:+.4f} | poison={entry['poison_pr_auc_drop']:+.4f}"
        )
        return model, te_scores, entry

    # 1. Dummy baseline
    evaluate_model(
        "1. Dummy (Majority)", "sklearn", "N/A",
        lambda X, y, _w, _d: DummyClassifier(strategy="most_frequent").fit(X, y),
        lambda m, X, _d: m.predict_proba(X)[:, 1],
        lambda m, r: m.predict_proba(r),
    )

    # 2. Logistic Regression (leak-free scaler pipeline)
    evaluate_model(
        "2. Logistic Regression (balanced)", "sklearn", "ONNX/skops",
        lambda X, y, _w, _d: Pipeline([
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(class_weight="balanced", max_iter=1000, random_state=args.seed)),
        ]).fit(X, y),
        lambda m, X, _d: m.predict_proba(X)[:, 1],
        lambda m, r: m.predict_proba(r),
    )

    # 3. Random Forest
    evaluate_model(
        "3. Random Forest (200 trees)", "sklearn", "ONNX/skops",
        lambda X, y, _w, _d: RandomForestClassifier(
            n_estimators=200, max_depth=12, class_weight="balanced_subsample",
            n_jobs=-1, random_state=args.seed,
        ).fit(X, y),
        lambda m, X, _d: m.predict_proba(X)[:, 1],
        lambda m, r: m.predict_proba(r),
    )

    # 4. HistGradientBoosting
    evaluate_model(
        "4. HistGradientBoosting", "sklearn", "ONNX/skops",
        lambda X, y, _w, _d: HistGradientBoostingClassifier(
            max_iter=200, max_depth=6, learning_rate=0.05,
            class_weight="balanced", random_state=args.seed,
        ).fit(X, y),
        lambda m, X, _d: m.predict_proba(X)[:, 1],
        lambda m, r: m.predict_proba(r),
    )

    # 5. LightGBM (capped weight to prevent gradient explosion)
    if lgb is not None:
        evaluate_model(
            "5. LightGBM (capped spw=25)", "lgb", "Native TXT/ONNX",
            lambda X, y, w, _d: lgb.LGBMClassifier(
                n_estimators=200, learning_rate=0.05, num_leaves=31, min_child_samples=50,
                subsample=0.8, colsample_bytree=0.8, scale_pos_weight=min(w, 25.0),
                random_state=args.seed, n_jobs=-1, verbose=-1,
            ).fit(X, y),
            lambda m, X, _d: m.predict_proba(X)[:, 1],
            lambda m, r: m.predict_proba(r),
        )

    # 6. XGBoost default (ChronosML params.yaml)
    p_def = dict(default_yaml)
    r_def = int(p_def.pop("n_estimators", 100))
    p_def["seed"] = args.seed
    bst_def, def_test_scores, def_entry = evaluate_model(
        "6. XGBoost (default params.yaml)", "xgb", "Native JSON (ChronosML)",
        lambda _X, _y, w, d: xgb.train({**p_def, "scale_pos_weight": w}, d, num_boost_round=r_def),
        lambda m, _X, d: np.asarray(m.predict(d), dtype=np.float64),
        lambda m, r: m.predict(xgb.DMatrix(r)),
    )

    # 7. XGBoost tuned (ChronosML params.tuned.yaml, full rounds matching train.py)
    p_tun = dict(tuned_yaml)
    r_tun = int(p_tun.pop("n_estimators", 300))
    p_tun["seed"] = args.seed
    bst_tun, tun_test_scores, tun_entry = evaluate_model(
        "7. XGBoost (tuned params.tuned.yaml)", "xgb", "Native JSON (ChronosML)",
        lambda _X, _y, w, d: xgb.train({**p_tun, "scale_pos_weight": w}, d, num_boost_round=r_tun),
        lambda m, _X, d: np.asarray(m.predict(d), dtype=np.float64),
        lambda m, r: m.predict(xgb.DMatrix(r)),
    )

    # Pick best ChronosML-ready XGBoost by Val PR-AUC for deep TreeSHAP / slice analysis
    if tun_entry["val"]["pr_auc"] >= def_entry["val"]["pr_auc"]:
        win_bst, win_scores, win_entry = bst_tun, tun_test_scores, tun_entry
        win_params, win_rounds = p_tun, r_tun
    else:
        win_bst, win_scores, win_entry = bst_def, def_test_scores, def_entry
        win_params, win_rounds = p_def, r_def

    cv_folds = run_timeseries_cv(X_train, y_train, win_params, win_rounds, n_splits=args.cv_splits)
    win_thr = win_entry["thresholds"]["best_f1_thr"]

    report = {
        "splits": {
            "train": {"rows": int(len(y_train)), "positives": int(y_train.sum())},
            "val": {"rows": int(len(y_val)), "positives": int(y_val.sum())},
            "test": {"rows": int(len(y_test)), "positives": int(y_test.sum())},
        },
        "poison_config": {"poison_rate": args.poison_rate, "n_flipped": n_flipped},
        "models": models_out,
        "timeseries_cv": cv_folds,
        "winner_test_evaluation": {
            "model": win_entry["model"],
            "size_mb": win_entry["size_mb"],
            "latency": win_entry["latency"],
            "tuned_threshold": win_thr,
            "at_0.5": win_entry["test_at_0.5"],
            "at_tuned": win_entry["test_at_tuned"],
            "error_analysis": error_and_slice_analysis(win_bst, X_test, y_test, win_scores, win_thr),
        },
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    write_markdown_report(out_dir / "benchmark_report.md", report)
    print(f"\nWrote {out_dir / 'benchmark_report.md'} and {out_dir / 'benchmark_report.json'}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 1 and os.environ.get("CHRONOSML_IDE_RUN") == "1":
        _root = Path(__file__).resolve().parent.parent.parent
        sys.exit(main([
            "--train", str(_root / "reports" / "time-split" / "train.csv"),
            "--val", str(_root / "reports" / "time-split" / "val.csv"),
            "--test", str(_root / "reports" / "time-split" / "test.csv"),
            "--out-dir", str(_root / "reports" / "senior-benchmark"),
        ]))
    sys.exit(main())
