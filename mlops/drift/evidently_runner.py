"""EvidentlyAI isolated from the decision logic (pandas and evidently are imported lazily).

Evidently only computes the per-column tests and renders report.html and report.json; the dataset
decision is made by policy.py. Data is SYNTHETIC.
"""
import os


def usable_columns(reference, current, wanted):
    """Split `wanted` into (tested, skipped): a column needs two finite values in both windows."""
    import numpy as np

    tested, skipped = [], []
    for name in wanted:
        ok = True
        for table in (reference, current):
            values = table.columns.get(name)
            if values is None or int(np.isfinite(values).sum()) < 2:
                ok = False
        (tested if ok else skipped).append(name)
    return tested, skipped


def _frame(table, columns):
    import numpy as np
    import pandas as pd

    data = {}
    for name in columns:
        values = table.columns[name].astype("float64", copy=True)
        values[np.isinf(values)] = np.nan  # non-finite values are a quality alert, not a drift signal
        data[name] = values
    return pd.DataFrame(data)


def run_report(reference, current, columns, p_value_threshold, out_dir):
    """Write report.html and report.json to `out_dir`; return {column: per-column result}.

    Each result: drift_detected, drift_score, stattest, threshold. Uses the Evidently default test of
    the column type (two-sample KS for numerical columns with at most 1000 rows).
    """
    from evidently.metrics import DataDriftTable
    from evidently.pipeline.column_mapping import ColumnMapping
    from evidently.report import Report

    ref_df = _frame(reference, columns)
    cur_df = _frame(current, columns)
    report = Report(metrics=[DataDriftTable(columns=list(columns), stattest_threshold=p_value_threshold)])
    report.run(reference_data=ref_df, current_data=cur_df,
               column_mapping=ColumnMapping(numerical_features=list(columns)))
    os.makedirs(out_dir, exist_ok=True)
    report.save_html(os.path.join(out_dir, "report.html"))
    report.save_json(os.path.join(out_dir, "report.json"))
    result = report.as_dict()["metrics"][0]["result"]["drift_by_columns"]
    return {
        name: {
            "drift_detected": bool(info["drift_detected"]),
            "drift_score": float(info["drift_score"]),
            "stattest": info.get("stattest_name"),
            "threshold": info.get("stattest_threshold"),
        }
        for name, info in result.items()
    }
