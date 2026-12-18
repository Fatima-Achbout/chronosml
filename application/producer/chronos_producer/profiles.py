"""Producer traffic profiles (ADR-0017): `normal` and `drift-injection` (synthetic data only).

`drift-injection` applies, on the fly, the seasonal transform of data/generate_dataset.py
(profile `seasonal`) to the rows of the normal dataset. The constants and the function below are a
vendored copy of that transform; tests/ml/test_t070_profiles.py enforces that both give the same
values. Only legit rows (Class 0) change, labels stay correct.
"""
from typing import Dict, Mapping

PROFILE_NORMAL = "normal"
PROFILE_DRIFT = "drift-injection"
PROFILES = (PROFILE_NORMAL, PROFILE_DRIFT)
# Event `source` value of each profile (CONTRACT section 5).
SOURCES = {PROFILE_NORMAL: "dataset", PROFILE_DRIFT: "drift-injection"}

# Vendored from data/generate_dataset.py. Keep identical.
SEASONAL_AMOUNT_FACTOR = 1.8
SEASONAL_TIME_SHIFT = 10800.0
SEASONAL_V_SHIFTS = {"V2": 1.2, "V5": -1.0, "V7": 1.5, "V9": -1.2}


def seasonal_row(row: Mapping[str, str]) -> Dict[str, str]:
    """Return the seasonal version of one dataset row (strings in, strings out, 6 decimals).

    A fraud row, a malformed row or a row with a non-numeric cell is returned unchanged: the
    latter two are then counted as validation errors by the event builder.
    """
    out = dict(row)
    try:
        if float(row["Class"]) != 0.0:
            return out
        out["Time"] = "%.6f" % (float(row["Time"]) + SEASONAL_TIME_SHIFT)
        out["Amount"] = "%.6f" % (float(row["Amount"]) * SEASONAL_AMOUNT_FACTOR)
        for name, shift in SEASONAL_V_SHIFTS.items():
            out[name] = "%.6f" % (float(row[name]) + shift)
    except (KeyError, TypeError, ValueError):
        return dict(row)
    return out


def transform_for(profile: str):
    """The row transform of `profile` (None for the normal profile)."""
    if profile == PROFILE_DRIFT:
        return seasonal_row
    return None
