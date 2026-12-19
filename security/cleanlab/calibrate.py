"""Threshold calibration for the cleanlab gate (SYNTHETIC data only). Reproduces the calibration runs.

    python security/cleanlab/calibrate.py --seeds 1 2 3 4 5 --rows 20000

For every seed it generates, with data/generate_dataset.py, a clean 'normal' file and a 'poisoned'
file (--poison-rate, default 5 percent) in a temporary directory, runs the same analysis as
security/cleanlab_check.py (parameters from --config; the thresholds in it are NOT used) and prints
the measured issue fractions, overall and per class, plus the share of poisoned manifest rows that
were flagged. It prints the minimum and maximum of each measure per profile. It never writes inside
the repository and decides nothing: a person reads the table and sets thresholds.yaml
(see security/cleanlab/README.md).
"""
import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def measure(check, gen, columns, config, directory, profile, seed, rows, fraud_rate, poison_rate):
    path = Path(directory) / ("%s-%d.csv" % (profile, seed))
    gen.generate(path, rows=rows, seed=seed, fraud_rate=fraud_rate, profile=profile, poison_rate=poison_rate)
    analysis = check.analyse(str(path), columns, "Class", config)
    if analysis["schema_error_count"]:
        raise SystemExit("generated file failed schema validation: %s" % analysis["schema_errors"][:3])
    metrics = analysis["metrics"]
    row = {"profile": profile, "seed": seed, "issue_fraction": metrics["issue_fraction"],
           "class_0": metrics["per_class"]["0"]["issue_fraction"],
           "class_1": metrics["per_class"]["1"]["issue_fraction"], "manifest_flagged": None}
    manifest = Path(str(path) + ".poison.json")
    if manifest.is_file():
        poisoned = set(json.loads(manifest.read_text(encoding="utf-8"))["poisoned_indices"])
        flagged = poisoned & set(analysis["issue_indices"])
        row["manifest_flagged"] = len(flagged) / len(poisoned) if poisoned else None
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description="Calibration runs for the cleanlab gate (SYNTHETIC data).")
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--fraud-rate", type=float, default=None, help="default: the generator default")
    parser.add_argument("--poison-rate", type=float, default=None, help="default: the generator default (5 percent)")
    parser.add_argument("--config", default=str(ROOT / "security" / "cleanlab" / "thresholds.yaml"))
    parser.add_argument("--schema", default=str(ROOT / "data" / "schema.json"))
    args = parser.parse_args(argv)

    check = _load("cleanlab_check", ROOT / "security" / "cleanlab_check.py")
    gen = _load("generate_dataset", ROOT / "data" / "generate_dataset.py")
    fraud_rate = gen.DEFAULT_FRAUD_RATE if args.fraud_rate is None else args.fraud_rate
    poison_rate = gen.DEFAULT_POISON_RATE if args.poison_rate is None else args.poison_rate
    config = check.load_config(args.config)
    columns = check.load_schema(args.schema)

    print("SYNTHETIC data. rows=%d fraud_rate=%s poison_rate=%s seeds=%s" % (
        args.rows, fraud_rate, poison_rate, args.seeds))
    print("profile   seed  issue_fraction  class_0  class_1  manifest_rows_flagged")
    results = {"normal": [], "poisoned": []}
    with tempfile.TemporaryDirectory() as directory:
        for profile in ("normal", "poisoned"):
            for seed in args.seeds:
                row = measure(check, gen, columns, config, directory, profile, seed, args.rows,
                              fraud_rate, poison_rate)
                results[profile].append(row)
                flagged = "-" if row["manifest_flagged"] is None else "%.4f" % row["manifest_flagged"]
                print("%-9s %4d  %14.6f  %7.4f  %7.4f  %s" % (
                    profile, seed, row["issue_fraction"], row["class_0"], row["class_1"], flagged))
    for profile, rows in results.items():
        for key in ("issue_fraction", "class_0", "class_1"):
            values = [r[key] for r in rows]
            print("%-9s %-14s min=%.6f max=%.6f" % (profile, key, min(values), max(values)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
