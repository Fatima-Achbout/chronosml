"""T-047: synthetic dataset generator, schema, preparation and datasheet (SYNTHETIC data only)."""
import csv
import hashlib
import importlib.util
import json
import re
import time

import pytest

from tests._lib.paths import REPO_ROOT

DATA = REPO_ROOT / "data"
SAMPLE = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"
COLUMNS = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]


def _load(name):
    spec = importlib.util.spec_from_file_location("t047_" + name, DATA / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("generate_dataset")
prep = _load("prepare")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def default_csv(tmp_path_factory):
    path = tmp_path_factory.mktemp("t047") / "creditcard.csv"
    gen.generate(path)
    return path


def test_same_arguments_same_sha256(tmp_path):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    gen.generate(a, rows=2000, seed=7)
    gen.generate(b, rows=2000, seed=7)
    assert _sha(a) == _sha(b)
    gen.generate(tmp_path / "c.csv", rows=2000, seed=8)
    assert _sha(tmp_path / "c.csv") != _sha(a)


def test_cli_matches_function(tmp_path):
    out = tmp_path / "cli.csv"
    assert gen.main(["--rows", "500", "--seed", "3", "--fraud-rate", "0.05", "--out", str(out)]) == 0
    ref = tmp_path / "ref.csv"
    gen.generate(ref, rows=500, seed=3, fraud_rate=0.05)
    assert out.read_bytes() == ref.read_bytes()
    assert gen.main(["--rows", "10", "--fraud-rate", "2", "--out", str(tmp_path / "x.csv")]) == 2


def test_header_format_and_order(default_csv):
    data = default_csv.read_bytes()
    assert b"\r" not in data and data.endswith(b"\n")
    lines = data.decode("utf-8").split("\n")
    assert lines[0].split(",") == COLUMNS
    assert json.loads((DATA / "schema.json").read_text(encoding="utf-8"))["columns"][0]["name"] == "Time"
    assert [c["name"] for c in json.loads((DATA / "schema.json").read_text(encoding="utf-8"))["columns"]] == COLUMNS
    first = lines[1].split(",")
    assert len(first) == 31
    assert all(re.fullmatch(r"-?\d+\.\d{6}", v) for v in first[:30])
    assert first[30] in ("0", "1")


def test_time_increasing_over_two_days(default_csv):
    with open(default_csv, newline="") as f:
        reader = csv.reader(f)
        next(reader)
        times = [float(r[0]) for r in reader]
    assert times == sorted(times)
    assert times[0] >= 0 and times[-1] <= 172800
    assert times[-1] > 170000


def test_fraud_rate_within_20_percent(default_csv):
    rows, positives = prep.count_rows(default_csv)
    assert rows == 100000
    assert abs(positives / rows - 0.0017) <= 0.0017 * 0.2


def test_fraud_rows_differ_and_amounts_valid(default_csv):
    sums = {0: [0.0, 0], 1: [0.0, 0]}
    v14 = {0: 0.0, 1: 0.0}
    with open(default_csv, newline="") as f:
        reader = csv.reader(f)
        next(reader)
        for r in reader:
            cls = int(r[-1])
            sums[cls][0] += float(r[-2])
            sums[cls][1] += 1
            v14[cls] += float(r[14])
    assert v14[1] / sums[1][1] < v14[0] / sums[0][1] - 1.0
    assert sums[1][0] / sums[1][1] > sums[0][0] / sums[0][1]


def test_generated_file_validates(default_csv):
    assert prep.validate(default_csv) == []


def test_unknown_profile_rejected(tmp_path):
    with pytest.raises(ValueError):
        gen.generate(tmp_path / "x.csv", rows=10, profile="nope")
    assert "normal" in gen.PROFILES


def test_sample_fixture_passes_validate():
    assert prep.validate(SAMPLE) == []


def _good_row(cls="0"):
    return ["1.0"] + ["0.5"] * 28 + ["10.0", cls]


def _write(path, header, rows):
    path.write_text("\n".join(",".join(r) for r in [header] + rows) + "\n", encoding="utf-8", newline="")
    return path


def _with(row, index, value):
    row = list(row)
    row[index] = value
    return row


BAD_CASES = {
    "missing_column": (COLUMNS[:-1], [_good_row()[:-1]], "missing columns: Class"),
    "extra_column": (COLUMNS + ["Extra"], [_good_row() + ["1"]], "extra columns: Extra"),
    "out_of_order": ([COLUMNS[1], COLUMNS[0]] + COLUMNS[2:], [_good_row()], "out of order"),
    "non_numeric": (COLUMNS, [_with(_good_row(), 5, "abc")], "non-numeric"),
    "nan": (COLUMNS, [_with(_good_row(), 2, "nan")], "not finite"),
    "inf": (COLUMNS, [_with(_good_row(), 2, "inf")], "not finite"),
    "label_2": (COLUMNS, [_good_row("2")], "label must be 0 or 1"),
    "label_text": (COLUMNS, [_good_row("fraud")], "label must be 0 or 1"),
    "negative_amount": (COLUMNS, [_with(_good_row(), 29, "-1.0")], "negative amount"),
    "negative_time": (COLUMNS, [_with(_good_row(), 0, "-1.0")], "negative time"),
    "short_row": (COLUMNS, [_good_row()[:-2]], "expected 31 fields"),
}


@pytest.mark.parametrize("case", sorted(BAD_CASES))
def test_validate_rejects(tmp_path, case):
    header, rows, expected = BAD_CASES[case]
    errors = prep.validate(_write(tmp_path / "bad.csv", header, rows))
    assert errors, case
    assert any(expected in e for e in errors), errors


def test_validate_good_and_empty(tmp_path):
    assert prep.validate(_write(tmp_path / "ok.csv", COLUMNS, [_good_row(), _good_row("1")])) == []
    (tmp_path / "empty.csv").write_text("")
    assert prep.validate(tmp_path / "empty.csv")
    assert prep.validate(tmp_path / "missing.csv")


def test_split_stratified_and_reproducible(default_csv, tmp_path):
    rows, positives = prep.count_rows(default_csv)
    train, test = prep.split(default_csv, tmp_path / "s1", seed=42, test_fraction=0.2)
    t_rows, t_pos = prep.count_rows(test)
    r_rows, r_pos = prep.count_rows(train)
    assert t_rows + r_rows == rows and t_pos + r_pos == positives
    assert abs(t_pos - positives * 0.2) <= 1
    assert abs(r_pos - positives * 0.8) <= 1
    assert abs(t_rows - rows * 0.2) <= 2
    train2, test2 = prep.split(default_csv, tmp_path / "s2", seed=42, test_fraction=0.2)
    assert _sha(train) == _sha(train2) and _sha(test) == _sha(test2)
    train3, _ = prep.split(default_csv, tmp_path / "s3", seed=43, test_fraction=0.2)
    assert _sha(train3) != _sha(train)
    assert prep.validate(train) == [] and prep.validate(test) == []


def test_stats_cli_prints_json(default_csv, tmp_path, capsys):
    assert prep.main(["--input", str(default_csv), "--out-dir", str(tmp_path / "o"), "--stats"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert set(result) == {"rows", "positives", "negatives", "fraud_rate", "splits", "sha256"}
    assert set(result["splits"]) == {"train", "test"}
    assert set(result["sha256"]) == {"dataset", "train", "test"}
    assert prep.main(["--input", str(tmp_path / "nope.csv"), "--stats"]) == 1


def test_datasheet_statistics_match_recomputed(default_csv, tmp_path):
    result = prep.stats(default_csv, tmp_path / "o")
    expected = {
        "rows": result["rows"],
        "positives": result["positives"],
        "negatives": result["negatives"],
        "fraud_rate": result["fraud_rate"],
        "train_rows": result["splits"]["train"]["rows"],
        "train_positives": result["splits"]["train"]["positives"],
        "test_rows": result["splits"]["test"]["rows"],
        "test_positives": result["splits"]["test"]["positives"],
        "sha256_dataset": result["sha256"]["dataset"],
        "sha256_train": result["sha256"]["train"],
        "sha256_test": result["sha256"]["test"],
    }
    text = (DATA / "DATASET.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"^\| (\w+) \| ([^|]+?) \|$", text, re.M))
    for key, value in expected.items():
        assert key in table, key
        assert table[key] == str(value), (key, table[key], value)
    lowered = text.lower()
    for word in ("synthetic", "accuracy", "limits", "regenerate"):
        assert word in lowered


def test_generation_100000_rows_under_30_seconds(tmp_path):
    start = time.monotonic()
    gen.generate(tmp_path / "t.csv", rows=100000)
    assert time.monotonic() - start < 30


# ------------------------------------------------------------ quoted CSV (public dataset) and chronological split


def _timed_rows(n=100, frauds=(3, 40, 81, 97)):
    rows = []
    for i in range(n):
        row = _good_row("1" if i in frauds else "0")
        row[0] = str((i * 37) % n)  # not sorted by Time
        rows.append(row)
    return rows


def _write_quoted(path, header, rows):
    lines = [",".join('"%s"' % c for c in header)] + [",".join(r[:-1] + ['"%s"' % r[-1]]) for r in rows]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    return path


@pytest.mark.parametrize("mode", ["stratified", "time"])
def test_quoted_file_gives_the_same_split_as_the_plain_file(tmp_path, mode):
    rows = _timed_rows()
    plain = _write(tmp_path / "plain.csv", COLUMNS, rows)
    quoted = _write_quoted(tmp_path / "quoted.csv", COLUMNS, rows)
    assert prep.validate(quoted) == []
    assert prep.count_rows(quoted) == prep.count_rows(plain) == (100, 4)
    for a, b in zip(prep.split(plain, tmp_path / "p", split_mode=mode), prep.split(quoted, tmp_path / "q", split_mode=mode)):
        assert a.read_bytes() == b.read_bytes()
        assert a.read_text(encoding="utf-8").split("\n")[0] == ",".join(COLUMNS)


def test_time_split_never_trains_on_the_future(tmp_path):
    source = _write(tmp_path / "t.csv", COLUMNS, _timed_rows())
    train, test = prep.split(source, tmp_path / "o", split_mode="time", test_fraction=0.2, val_fraction=0.1)

    def times(path):
        return [float(l.split(",")[0]) for l in path.read_text(encoding="utf-8").splitlines()[1:]]

    parts = [times(train), times(tmp_path / "o" / "val.csv"), times(test)]
    assert [len(p) for p in parts] == [70, 10, 20]
    assert max(parts[0]) < min(parts[1]) and max(parts[1]) < min(parts[2])
    assert sorted(sum(parts, [])) == sorted(times(source))


def test_deduplicate_removes_only_exact_duplicates(tmp_path):
    rows = _timed_rows()
    source = _write(tmp_path / "d.csv", COLUMNS, rows + rows[:7])
    result = prep.stats(source, tmp_path / "o", split_mode="time", deduplicate=True)
    assert result["duplicates_removed"] == 7 and result["rows_after_dedup"] == 100
    assert sum(s["rows"] for s in result["splits"].values()) == 100


def test_unknown_split_mode_and_fractions_are_rejected(tmp_path):
    source = _write(tmp_path / "e.csv", COLUMNS, _timed_rows())
    for kwargs in ({"split_mode": "random"}, {"test_fraction": 0.6, "val_fraction": 0.4}):
        with pytest.raises(ValueError):
            prep.split(source, tmp_path / "o", **kwargs)
