"""Validation, stratified split and statistics of the SYNTHETIC credit-card dataset.

Usage:
  python data/prepare.py --input data/creditcard.csv --out-dir data/prepared
  python data/prepare.py --input data/creditcard.csv --out-dir data/prepared --stats
  python data/prepare.py --input data/creditcard.csv --validate-only
"""
import argparse
import csv
import hashlib
import json
import math
import random
import sys
import tempfile
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.json")
MAX_ERRORS = 50


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate(path):
    """Return a list of readable error strings (empty list means valid)."""
    schema = load_schema()
    columns = [c["name"] for c in schema["columns"]]
    errors = []
    try:
        handle = open(path, newline="", encoding="utf-8")
    except OSError as exc:
        return ["cannot read file: %s" % exc]
    with handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            return ["file is empty (no header)"]
        missing = [c for c in columns if c not in header]
        extra = [c for c in header if c not in columns]
        if missing:
            errors.append("missing columns: %s" % ", ".join(missing))
        if extra:
            errors.append("extra columns: %s" % ", ".join(extra))
        if not missing and not extra and header != columns:
            errors.append("columns out of order: expected %s" % ",".join(columns))
        if errors:
            return errors
        for line_no, row in enumerate(reader, start=2):
            if len(errors) >= MAX_ERRORS:
                errors.append("too many errors, stopping")
                break
            if len(row) != len(columns):
                errors.append("line %d: expected %d fields, got %d" % (line_no, len(columns), len(row)))
                continue
            for name, text in zip(columns, row):
                err = _check_value(name, text)
                if err:
                    errors.append("line %d: column %s: %s" % (line_no, name, err))
    return errors


def _check_value(name, text):
    if name == "Class":
        if text not in ("0", "1"):
            return "label must be 0 or 1, got %r" % text
        return None
    try:
        value = float(text)
    except ValueError:
        return "non-numeric value %r" % text
    if math.isnan(value) or math.isinf(value):
        return "value %r is not finite" % text
    if name == "Amount" and value < 0:
        return "negative amount %r" % text
    if name == "Time" and value < 0:
        return "negative time %r" % text
    return None


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split(path, out_dir, seed=42, test_fraction=0.2):
    """Stratified split by Class into out_dir/train.csv and out_dir/test.csv."""
    if not 0.0 < test_fraction < 1.0:
        raise ValueError("test-fraction must be strictly between 0 and 1")
    with open(path, newline="", encoding="utf-8") as f:
        lines = f.read().split("\n")
    header, body = lines[0], [x for x in lines[1:] if x]
    by_class = {"0": [], "1": []}
    for idx, line in enumerate(body):
        by_class[line.rsplit(",", 1)[1]].append(idx)
    rng = random.Random(seed)
    test_idx = set()
    for label in ("0", "1"):
        idxs = by_class[label]
        rng.shuffle(idxs)
        test_idx.update(idxs[: int(round(len(idxs) * test_fraction))])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    train_lines = [header] + [l for i, l in enumerate(body) if i not in test_idx]
    test_lines = [header] + [l for i, l in enumerate(body) if i in test_idx]
    train, test = out / "train.csv", out / "test.csv"
    train.write_bytes(("\n".join(train_lines) + "\n").encode("utf-8"))
    test.write_bytes(("\n".join(test_lines) + "\n").encode("utf-8"))
    return train, test


def count_rows(path):
    rows = positives = 0
    with open(path, newline="", encoding="utf-8") as f:
        next(f, None)
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            rows += 1
            positives += line.rsplit(",", 1)[1] == "1"
    return rows, positives


def stats(path, out_dir, seed=42, test_fraction=0.2):
    train, test = split(path, out_dir, seed, test_fraction)
    rows, pos = count_rows(path)
    result = {
        "rows": rows,
        "positives": pos,
        "negatives": rows - pos,
        "fraud_rate": round(pos / rows, 6) if rows else 0.0,
        "splits": {},
        "sha256": {"dataset": sha256_file(path)},
    }
    for name, p in (("train", train), ("test", test)):
        r, q = count_rows(p)
        result["splits"][name] = {"rows": r, "positives": q, "negatives": r - q}
        result["sha256"][name] = sha256_file(p)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate, split and describe the SYNTHETIC dataset.")
    parser.add_argument("--input", default=str(Path(__file__).with_name("creditcard.csv")))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--test-fraction", type=float, default=0.2)
    parser.add_argument("--stats", action="store_true", help="print JSON statistics")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args(argv)

    errors = validate(args.input)
    if errors:
        for e in errors:
            print("invalid: %s" % e, file=sys.stderr)
        return 1
    if args.validate_only:
        print("valid: %s" % args.input)
        return 0
    try:
        if args.out_dir is None:
            if not args.stats:
                print("error: --out-dir is required", file=sys.stderr)
                return 2
            with tempfile.TemporaryDirectory() as tmp:
                result = stats(args.input, tmp, args.seed, args.test_fraction)
        elif args.stats:
            result = stats(args.input, args.out_dir, args.seed, args.test_fraction)
        else:
            train, test = split(args.input, args.out_dir, args.seed, args.test_fraction)
            print("wrote %s and %s" % (train, test))
            return 0
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
