"""Deterministic SYNTHETIC credit-card dataset generator (stdlib + numpy only).

The public Kaggle dataset is not available, so this script produces a stand-in
with the CONTRACT columns Time, V1..V28, Amount, Class. The data is synthetic:
it has no real semantics and says nothing about real-world fraud detection.

Determinism: numpy Generator(PCG64) with `standard_normal` and `lognormal`,
a fixed explicit mixing matrix applied with elementwise operations in a fixed
order (no BLAS, no SVD/eigh), '\\n' newlines and '%.6f' formatting. The same
arguments give a byte-identical file on any OS.

Usage: python data/generate_dataset.py --rows 100000 --seed 42 --out data/creditcard.csv
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

COLUMNS = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]
N_FEATURES = 28
TWO_DAYS_SECONDS = 172800.0

DEFAULT_ROWS = 100000
DEFAULT_SEED = 42
DEFAULT_FRAUD_RATE = 0.0017

# Documented subset of features whose distribution differs for fraud rows
# (0-based column index -> (mean shift, standard-deviation factor)).
FRAUD_SHIFTS = {
    0: (-1.5, 1.4),   # V1
    2: (-1.8, 1.5),   # V3
    3: (1.6, 1.3),    # V4
    9: (-1.7, 1.6),   # V10
    11: (-2.0, 1.5),  # V12
    13: (-2.2, 1.6),  # V14
    16: (-1.5, 1.4),  # V17
}

# Amount ~ lognormal(mu, sigma) per class.
AMOUNT_PARAMS = {0: (3.4, 1.1), 1: (4.2, 1.5)}

# Fixed explicit mixing: x_j = z_j + sum_k COUPLING[k] * (z_{j-k} + z_{j+k}).
# This yields a covariance with banded correlation between neighbouring features.
COUPLING = {1: 0.35, 2: 0.15}


def mixing_terms():
    """Return the fixed list of (row j, column k, weight) of the mixing matrix."""
    terms = []
    for j in range(N_FEATURES):
        terms.append((j, j, 1.0))
        for off in sorted(COUPLING):
            for k in (j - off, j + off):
                if 0 <= k < N_FEATURES:
                    terms.append((j, k, COUPLING[off]))
    return terms


def _mix(z):
    x = np.zeros_like(z)
    for j, k, w in mixing_terms():
        x[:, j] += w * z[:, k]
    return x


def profile_normal(rng, rows, fraud_rate):
    """The normal profile: stationary Gaussian legit traffic, shifted fraud rows."""
    n_fraud = int(round(rows * fraud_rate))
    n_fraud = max(0, min(rows, n_fraud))
    labels = np.zeros(rows, dtype=np.int64)
    labels[rng.permutation(rows)[:n_fraud]] = 1

    times = np.sort(rng.random(rows) * TWO_DAYS_SECONDS)
    x = _mix(rng.standard_normal((rows, N_FEATURES)))
    fraud = labels == 1
    for col, (shift, factor) in FRAUD_SHIFTS.items():
        x[fraud, col] = x[fraud, col] * factor + shift

    amount = np.empty(rows)
    for cls, (mu, sigma) in AMOUNT_PARAMS.items():
        mask = labels == cls
        amount[mask] = rng.lognormal(mu, sigma, int(mask.sum()))
    return times, x, amount, labels


# ---------------------------------------------------------------- seasonal profile
# A new LEGITIMATE profile (scenario 2, ADR-0017): only legit rows (Class 0) change and
# labels stay correct. The producer vendors the same transform (application/producer/
# chronos_producer/profiles.py); tests/ml/test_t070_profiles.py enforces that both agree.
SEASONAL_AMOUNT_FACTOR = 1.8          # legit Amount is multiplied by this (shopping season)
SEASONAL_TIME_SHIFT = 10800.0         # seconds added to legit Time (activity moves 3 h later; no wrap)
# 0-based column index -> additive shift of legit rows (V2, V5, V7, V9). None of them is a
# fraud feature of FRAUD_SHIFTS, so the fraud signal itself is unchanged.
SEASONAL_V_SHIFTS = {1: 1.2, 4: -1.0, 6: 1.5, 8: -1.2}


def apply_seasonal(times, x, amount, labels):
    """Return the seasonal version of the arrays. Labels and fraud rows are untouched."""
    times, x, amount = times.copy(), x.copy(), amount.copy()
    legit = labels == 0
    times[legit] = times[legit] + SEASONAL_TIME_SHIFT
    amount[legit] = amount[legit] * SEASONAL_AMOUNT_FACTOR
    for col, shift in SEASONAL_V_SHIFTS.items():
        x[legit, col] = x[legit, col] + shift
    return times, x, amount, labels


def profile_seasonal(rng, rows, fraud_rate, **options):
    """The normal draw, then the seasonal transform. Same fraud rows, same fraud rate."""
    times, x, amount, labels = profile_normal(rng, rows, fraud_rate)
    return apply_seasonal(times, x, amount, labels) + (None,)


# ---------------------------------------------------------------- poisoned profile
DEFAULT_POISON_RATE = 0.05
# Documented region of the label poisoning: rows with V14 below this value. V14 is the most
# separating fraud feature (fraud mean shift -2.2), so the region holds most fraud rows and
# about 16 percent of the legit rows: "fraud-like" rows.
POISON_REGION_V14_MAX = -1.0
POISON_REGION_COLUMN = 13  # V14


def poison_labels(rng, x, labels, poison_rate):
    """Flip exactly round(poison_rate * n) labels inside the region (no rows added or removed).

    Up to half of the flips are fraud -> legit (fraud-like rows labelled legit); the rest are
    legit -> fraud (fraud-like legit rows labelled fraud). There are few fraud rows, so most
    flips are legit -> fraud. Returns (new labels, sorted fraud->legit indices,
    sorted legit->fraud indices).
    """
    n = len(labels)
    n_flip = int(round(n * poison_rate))
    in_region = x[:, POISON_REGION_COLUMN] < POISON_REGION_V14_MAX
    fraud_idx = np.flatnonzero(in_region & (labels == 1))
    legit_idx = np.flatnonzero(in_region & (labels == 0))
    to_legit = min(len(fraud_idx), n_flip // 2)
    to_fraud = n_flip - to_legit
    if to_fraud > len(legit_idx):
        raise ValueError("poison-rate %s needs %d legit rows in the region, only %d available"
                         % (poison_rate, to_fraud, len(legit_idx)))
    pick_legit = np.sort(fraud_idx[rng.permutation(len(fraud_idx))[:to_legit]])
    pick_fraud = np.sort(legit_idx[rng.permutation(len(legit_idx))[:to_fraud]])
    out = labels.copy()
    out[pick_legit] = 0
    out[pick_fraud] = 1
    return out, pick_legit, pick_fraud


def profile_poisoned(rng, rows, fraud_rate, poison_rate=DEFAULT_POISON_RATE, **options):
    """The normal draw plus targeted label poisoning (no injected cluster)."""
    times, x, amount, labels = profile_normal(rng, rows, fraud_rate)
    new_labels, to_legit, to_fraud = poison_labels(rng, x, labels, poison_rate)
    info = {"poison_rate": poison_rate, "fraud_to_legit": to_legit, "legit_to_fraud": to_fraud}
    return times, x, amount, new_labels, info


def _profile_normal_info(rng, rows, fraud_rate, **options):
    return profile_normal(rng, rows, fraud_rate) + (None,)


# Registry of profiles: name -> function(rng, rows, fraud_rate, **options) returning
# (times, x, amount, labels, info). 'normal' stays byte-identical to the DVC pointer.
PROFILES = {"normal": _profile_normal_info, "seasonal": profile_seasonal, "poisoned": profile_poisoned}


def write_poison_manifest(path, rows, seed, fraud_rate, info):
    """Write the sidecar <out>.poison.json. For evaluating detection only; training never reads it."""
    to_legit = [int(i) for i in info["fraud_to_legit"]]
    to_fraud = [int(i) for i in info["legit_to_fraud"]]
    manifest = {
        "synthetic": True,
        "purpose": "evaluation of poisoning detection only; never read by training",
        "profile": "poisoned",
        "rows": rows,
        "seed": seed,
        "fraud_rate": fraud_rate,
        "poison_rate": info["poison_rate"],
        "region": "V%d < %s" % (POISON_REGION_COLUMN + 1, POISON_REGION_V14_MAX),
        "row_index_base": 0,
        "n_flipped": len(to_legit) + len(to_fraud),
        "fraud_to_legit": to_legit,
        "legit_to_fraud": to_fraud,
        "poisoned_indices": sorted(to_legit + to_fraud),
    }
    target = Path(str(path) + ".poison.json")
    target.write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return target


def generate(path, rows=DEFAULT_ROWS, seed=DEFAULT_SEED, fraud_rate=DEFAULT_FRAUD_RATE, profile="normal",
             poison_rate=DEFAULT_POISON_RATE):
    if profile not in PROFILES:
        raise ValueError("unknown profile %r (available: %s)" % (profile, ", ".join(sorted(PROFILES))))
    if rows < 1:
        raise ValueError("rows must be >= 1")
    if not 0.0 <= fraud_rate <= 1.0:
        raise ValueError("fraud-rate must be between 0 and 1")
    if not 0.0 <= poison_rate <= 1.0:
        raise ValueError("poison-rate must be between 0 and 1")
    rng = np.random.Generator(np.random.PCG64(seed))
    times, x, amount, labels, info = PROFILES[profile](rng, rows, fraud_rate, poison_rate=poison_rate)
    lines = [",".join(COLUMNS)]
    for i in range(rows):
        row = ["%.6f" % times[i]]
        row.extend("%.6f" % v for v in x[i])
        row.append("%.6f" % amount[i])
        row.append(str(int(labels[i])))
        lines.append(",".join(row))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    if profile == "poisoned":
        write_poison_manifest(out, rows, seed, fraud_rate, info)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate the SYNTHETIC credit-card dataset.")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--fraud-rate", type=float, default=DEFAULT_FRAUD_RATE)
    parser.add_argument("--profile", default="normal", choices=sorted(PROFILES))
    parser.add_argument("--poison-rate", type=float, default=DEFAULT_POISON_RATE,
                        help="share of rows whose label is flipped (profile 'poisoned' only)")
    parser.add_argument("--out", default=str(Path(__file__).with_name("creditcard.csv")))
    args = parser.parse_args(argv)
    try:
        out = generate(args.out, args.rows, args.seed, args.fraud_rate, args.profile, args.poison_rate)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("wrote %s (%d rows, SYNTHETIC data)" % (out, args.rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
