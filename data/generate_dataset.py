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


# Registry of profiles. Later tasks add entries without changing 'normal'.
PROFILES = {"normal": profile_normal}


def generate(path, rows=DEFAULT_ROWS, seed=DEFAULT_SEED, fraud_rate=DEFAULT_FRAUD_RATE, profile="normal"):
    if profile not in PROFILES:
        raise ValueError("unknown profile %r (available: %s)" % (profile, ", ".join(sorted(PROFILES))))
    if rows < 1:
        raise ValueError("rows must be >= 1")
    if not 0.0 <= fraud_rate <= 1.0:
        raise ValueError("fraud-rate must be between 0 and 1")
    rng = np.random.Generator(np.random.PCG64(seed))
    times, x, amount, labels = PROFILES[profile](rng, rows, fraud_rate)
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
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate the SYNTHETIC credit-card dataset.")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--fraud-rate", type=float, default=DEFAULT_FRAUD_RATE)
    parser.add_argument("--profile", default="normal", choices=sorted(PROFILES))
    parser.add_argument("--out", default=str(Path(__file__).with_name("creditcard.csv")))
    args = parser.parse_args(argv)
    try:
        out = generate(args.out, args.rows, args.seed, args.fraud_rate, args.profile)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("wrote %s (%d rows, SYNTHETIC data)" % (out, args.rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
