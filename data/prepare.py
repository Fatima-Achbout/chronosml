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


def _load_body(path, deduplicate=False):
    """Read CSV into (header, rows, duplicates_removed)."""
    with open(path, newline="", encoding="utf-8") as f:
        lines = f.read().split("\n")
    header = lines[0]
    raw_body = [x for x in lines[1:] if x]
    if not deduplicate:
        return header, raw_body, 0
    seen = set()
    body = []
    dups = 0
    for row in raw_body:
        if row in seen:
            dups += 1
        else:
            seen.add(row)
            body.append(row)
    return header, body, dups


def split(path, out_dir, seed=42, test_fraction=0.2, split_mode="stratified", val_fraction=0.0, deduplicate=False):
    """Split by Class (stratified) or chronologically by Time into train/(val)/test CSVs."""
    if not 0.0 < test_fraction < 1.0:
        raise ValueError("test-fraction must be strictly between 0 and 1")
    if not 0.0 <= val_fraction < 1.0 or (test_fraction + val_fraction) >= 1.0:
        raise ValueError("val-fraction must be in [0, 1) and test + val < 1")
    header, body, _ = _load_body(path, deduplicate=deduplicate)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if split_mode == "time":
        # Stable chronological sort by Time (column 0) so future rows never leak into train.
        ordered = sorted(body, key=lambda line: float(line.split(",", 1)[0]))
        n = len(ordered)
        n_test = int(round(n * test_fraction))
        n_val = int(round(n * val_fraction))
        n_train = n - n_val - n_test
        if n_train < 1 or n_test < 1:
            raise ValueError("not enough rows for chronological split")
        train_lines = [header] + ordered[:n_train]
        val_lines = [header] + ordered[n_train : n_train + n_val] if n_val > 0 else None
        test_lines = [header] + ordered[n_train + n_val :]
    elif split_mode == "stratified":
        by_class = {"0": [], "1": []}
        for idx, line in enumerate(body):
            by_class[line.rsplit(",", 1)[1]].append(idx)
        rng = random.Random(seed)
        val_idx, test_idx = set(), set()
        for label in ("0", "1"):
            idxs = by_class[label]
            rng.shuffle(idxs)
            k_test = int(round(len(idxs) * test_fraction))
            k_val = int(round(len(idxs) * val_fraction))
            test_idx.update(idxs[:k_test])
            val_idx.update(idxs[k_test : k_test + k_val])
        train_lines = [header] + [l for i, l in enumerate(body) if i not in test_idx and i not in val_idx]
        val_lines = ([header] + [l for i, l in enumerate(body) if i in val_idx]) if val_fraction > 0 else None
        test_lines = [header] + [l for i, l in enumerate(body) if i in test_idx]
    else:
        raise ValueError("unsupported split-mode: %s" % split_mode)
    train, test = out / "train.csv", out / "test.csv"
    train.write_bytes(("\n".join(train_lines) + "\n").encode("utf-8"))
    test.write_bytes(("\n".join(test_lines) + "\n").encode("utf-8"))
    if val_lines is not None:
        val = out / "val.csv"
        val.write_bytes(("\n".join(val_lines) + "\n").encode("utf-8"))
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


def stats(path, out_dir, seed=42, test_fraction=0.2, split_mode="stratified", val_fraction=0.0, deduplicate=False):
    _, body, dups = _load_body(path, deduplicate=deduplicate)
    train, test = split(
        path, out_dir, seed, test_fraction,
        split_mode=split_mode, val_fraction=val_fraction, deduplicate=deduplicate,
    )
    rows, pos = count_rows(path)
    result = {
        "rows": rows,
        "positives": pos,
        "negatives": rows - pos,
        "fraud_rate": round(pos / rows, 6) if rows else 0.0,
        "splits": {},
        "sha256": {"dataset": sha256_file(path)},
    }
    if deduplicate:
        result["duplicates_removed"] = dups
        result["rows_after_dedup"] = len(body)
    if split_mode != "stratified":
        result["split_mode"] = split_mode
    pairs = [("train", train)]
    val_path = Path(out_dir) / "val.csv"
    if val_fraction > 0 and val_path.exists():
        pairs.append(("val", val_path))
    pairs.append(("test", test))
    for name, p in pairs:
        r, q = count_rows(p)
        result["splits"][name] = {"rows": r, "positives": q, "negatives": r - q}
        result["sha256"][name] = sha256_file(p)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate, split and describe the credit-card dataset.")
    parser.add_argument("--input", default=str(Path(__file__).with_name("creditcard.csv")))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--test-fraction", type=float, default=0.2)
    parser.add_argument("--val-fraction", type=float, default=0.0, help="optional validation split fraction (e.g. 0.15)")
    parser.add_argument("--split-mode", choices=("stratified", "time"), default="stratified",
                        help="stratified (default) or chronological by Time (prevents temporal leakage)")
    parser.add_argument("--deduplicate", action="store_true", help="remove exact duplicate rows before splitting")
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
                result = stats(
                    args.input, tmp, args.seed, args.test_fraction,
                    split_mode=args.split_mode, val_fraction=args.val_fraction, deduplicate=args.deduplicate,
                )
        elif args.stats:
            result = stats(
                args.input, args.out_dir, args.seed, args.test_fraction,
                split_mode=args.split_mode, val_fraction=args.val_fraction, deduplicate=args.deduplicate,
            )
        else:
            train, test = split(
                args.input, args.out_dir, args.seed, args.test_fraction,
                split_mode=args.split_mode, val_fraction=args.val_fraction, deduplicate=args.deduplicate,
            )
            val_msg = " and %s" % (Path(args.out_dir) / "val.csv") if args.val_fraction > 0 else ""
            print("wrote %s%s and %s" % (train, val_msg, test))
            return 0
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    import os

    if len(sys.argv) == 1 and os.environ.get("CHRONOSML_IDE_RUN") == "1":
        _root = Path(__file__).resolve().parent.parent
        sys.exit(main([
            "--input", str(_root / "data" / "creditcard.csv"),
            "--out-dir", str(_root / "reports" / "time-split"),
            "--split-mode", "time",
            "--deduplicate",
            "--val-fraction", "0.15",
            "--test-fraction", "0.15",
            "--stats",
        ]))
    sys.exit(main())
