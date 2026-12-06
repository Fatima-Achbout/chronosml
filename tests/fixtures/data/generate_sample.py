"""STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10).

Generates a small SYNTHETIC credit-card-like CSV (seed 42, stdlib only).
It is NOT the Kaggle dataset and contains no real or personal data.

Usage: python generate_sample.py [output.csv]
"""
import random
import sys
from pathlib import Path

SEED = 42
ROWS = 200
FRAUD_ROWS = 4  # 2 percent of 200
COLUMNS = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]


def generate(path):
    rng = random.Random(SEED)
    fraud_idx = set(rng.sample(range(ROWS), FRAUD_ROWS))
    lines = [",".join(COLUMNS)]
    for i in range(ROWS):
        is_fraud = i in fraud_idx
        row = ["%.1f" % (i * 10.0 + rng.random() * 9)]
        for k in range(28):
            shift = -2.0 if is_fraud and k < 5 else 0.0
            row.append("%.6f" % (rng.gauss(shift, 1.0)))
        row.append("%.2f" % (rng.uniform(1, 500)))
        row.append("1" if is_fraud else "0")
        lines.append(",".join(row))
    Path(path).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("creditcard_sample.csv")
    generate(target)
