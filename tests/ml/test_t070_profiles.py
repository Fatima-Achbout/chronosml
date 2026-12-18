"""T-070: drift-injection and poisoned-data profiles (generator and producer, ADR-0017). SYNTHETIC data only.

Documented thresholds (data/DATASET.md):
- seasonal: legit mean of each shifted feature (V2, V5, V7, V9) moves by at least 0.9 (the shifts
  are 1.2, -1.0, 1.5, -1.2); legit Amount mean grows by a factor above 1.5; the fraud rate and
  the labels are unchanged.
- poisoned: exactly round(poison_rate * rows) labels flip, all listed in the sidecar manifest.
"""
import csv
import hashlib
import importlib.util
import json
import random
import re
import sys
import threading
from datetime import datetime, timezone

import numpy as np
import pytest

from tests._lib.event_schema import validate_event as stdlib_validate_event
from tests._lib.paths import REPO_ROOT

DATA = REPO_ROOT / "data"
PRODUCER_DIR = REPO_ROOT / "application" / "producer"
SAMPLE_CSV = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"

sys.path.insert(0, str(PRODUCER_DIR))
from chronos_producer import config, events, metrics, profiles, publisher, rate, schemas, stream  # noqa: E402
from chronos_producer.__main__ import main as producer_main  # noqa: E402


def _load_generator():
    spec = importlib.util.spec_from_file_location("t070_generate", DATA / "generate_dataset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load_generator()

ROWS = 20000
SEED = 11
FRAUD_RATE = 0.01
SHIFTED = {"V2": 1, "V5": 4, "V7": 6, "V9": 8}  # name -> 0-based feature column
MEAN_SHIFT_THRESHOLD = 0.9
AMOUNT_RATIO_THRESHOLD = 1.5


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _table(path):
    """Return the numeric array (rows x 31) of a generated CSV."""
    return np.loadtxt(path, delimiter=",", skiprows=1)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    base = tmp_path_factory.mktemp("t070")
    out = {}
    for profile in ("normal", "seasonal", "poisoned"):
        path = base / (profile + ".csv")
        gen.generate(path, rows=ROWS, seed=SEED, fraud_rate=FRAUD_RATE, profile=profile)
        out[profile] = path
    return out


# ------------------------------------------------------------------ determinism


@pytest.mark.parametrize("profile", ["normal", "seasonal", "poisoned"])
def test_every_profile_is_deterministic(tmp_path, profile):
    a, b, c = tmp_path / "a.csv", tmp_path / "b.csv", tmp_path / "c.csv"
    gen.generate(a, rows=3000, seed=5, fraud_rate=0.02, profile=profile)
    gen.generate(b, rows=3000, seed=5, fraud_rate=0.02, profile=profile)
    gen.generate(c, rows=3000, seed=6, fraud_rate=0.02, profile=profile)
    assert _sha(a) == _sha(b) != _sha(c)
    if profile == "poisoned":
        assert (tmp_path / "a.csv.poison.json").read_bytes() == (tmp_path / "b.csv.poison.json").read_bytes()
    else:
        assert not (tmp_path / "a.csv.poison.json").exists()


def test_profile_registry_and_cli(tmp_path):
    assert {"normal", "seasonal", "poisoned"} <= set(gen.PROFILES)
    out = tmp_path / "cli.csv"
    assert gen.main(["--rows", "2000", "--seed", "3", "--fraud-rate", "0.02", "--profile", "poisoned",
                     "--poison-rate", "0.1", "--out", str(out)]) == 0
    ref = tmp_path / "ref.csv"
    gen.generate(ref, rows=2000, seed=3, fraud_rate=0.02, profile="poisoned", poison_rate=0.1)
    assert out.read_bytes() == ref.read_bytes()
    assert json.loads((tmp_path / "cli.csv.poison.json").read_text())["n_flipped"] == 200
    assert gen.main(["--rows", "100", "--profile", "poisoned", "--poison-rate", "2",
                     "--out", str(tmp_path / "x.csv")]) == 2
    assert gen.main(["--rows", "100", "--fraud-rate", "0.0", "--profile", "poisoned", "--poison-rate", "0.9",
                     "--out", str(tmp_path / "y.csv")]) == 2  # region too small for that many flips


# ------------------------------------------------------------------ normal stays identical


def test_normal_md5_equals_the_dvc_pointer(tmp_path):
    pointer = (DATA / "creditcard.csv.dvc").read_text(encoding="utf-8")
    expected = re.search(r"md5:\s*([0-9a-f]{32})", pointer).group(1)
    out = tmp_path / "creditcard.csv"
    gen.generate(out)
    assert hashlib.md5(out.read_bytes()).hexdigest() == expected


# ------------------------------------------------------------------ seasonal


def test_seasonal_keeps_labels_and_fraud_rate(files):
    normal, seasonal = _table(files["normal"]), _table(files["seasonal"])
    assert normal.shape == seasonal.shape
    assert np.array_equal(normal[:, -1], seasonal[:, -1])  # labels stay correct
    rate_n, rate_s = normal[:, -1].mean(), seasonal[:, -1].mean()
    assert rate_n > 0 and abs(rate_s - rate_n) <= 0.2 * rate_n
    fraud = normal[:, -1] == 1
    assert np.array_equal(normal[fraud], seasonal[fraud])  # fraud rows are untouched


def test_seasonal_shifts_the_documented_features(files):
    normal, seasonal = _table(files["normal"]), _table(files["seasonal"])
    legit = normal[:, -1] == 0
    for name, col in SHIFTED.items():
        diff = seasonal[legit, 1 + col].mean() - normal[legit, 1 + col].mean()
        assert abs(diff) > MEAN_SHIFT_THRESHOLD, (name, diff)
    ratio = seasonal[legit, 29].mean() / normal[legit, 29].mean()
    assert ratio > AMOUNT_RATIO_THRESHOLD, ratio
    time_diff = seasonal[legit, 0].mean() - normal[legit, 0].mean()
    assert abs(time_diff - gen.SEASONAL_TIME_SHIFT) < 1.0
    others = [1 + c for c in range(28) if c not in SHIFTED.values()]
    assert np.allclose(normal[legit][:, others], seasonal[legit][:, others])
    assert not np.array_equal(normal[:, 0], seasonal[:, 0])


# ------------------------------------------------------------------ poisoned


def test_poisoned_flips_exactly_the_listed_labels(files):
    normal, poisoned = _table(files["normal"]), _table(files["poisoned"])
    manifest = json.loads((files["poisoned"].parent / "poisoned.csv.poison.json").read_text())
    n_flip = round(gen.DEFAULT_POISON_RATE * ROWS)
    assert manifest["n_flipped"] == n_flip == 1000
    assert normal.shape == poisoned.shape  # no row added or removed
    changed = np.flatnonzero(normal[:, -1] != poisoned[:, -1])
    assert len(changed) == n_flip
    assert changed.tolist() == manifest["poisoned_indices"]
    assert sorted(manifest["fraud_to_legit"] + manifest["legit_to_fraud"]) == manifest["poisoned_indices"]
    # every other row (and every feature of every row) equals the normal profile
    assert np.array_equal(normal[:, :-1], poisoned[:, :-1])
    keep = np.ones(ROWS, dtype=bool)
    keep[changed] = False
    assert np.array_equal(normal[keep], poisoned[keep])
    # direction and region
    for i in manifest["fraud_to_legit"]:
        assert normal[i, -1] == 1 and poisoned[i, -1] == 0
    for i in manifest["legit_to_fraud"]:
        assert normal[i, -1] == 0 and poisoned[i, -1] == 1
    assert manifest["fraud_to_legit"] and manifest["legit_to_fraud"]
    assert (normal[changed, 14] < gen.POISON_REGION_V14_MAX).all()  # column 14 is V14
    assert manifest["synthetic"] is True and manifest["row_index_base"] == 0


@pytest.mark.parametrize("poison_rate", [0.0, 0.013, 0.1])
def test_poison_rate_controls_the_flip_count(tmp_path, poison_rate):
    rows = 7001
    path = tmp_path / "p.csv"
    gen.generate(path, rows=rows, seed=2, fraud_rate=0.02, profile="poisoned", poison_rate=poison_rate)
    ref = tmp_path / "n.csv"
    gen.generate(ref, rows=rows, seed=2, fraud_rate=0.02, profile="normal")
    changed = np.flatnonzero(_table(ref)[:, -1] != _table(path)[:, -1])
    manifest = json.loads((tmp_path / "p.csv.poison.json").read_text())
    assert len(changed) == manifest["n_flipped"] == round(rows * poison_rate)
    assert changed.tolist() == manifest["poisoned_indices"]


def test_poisoned_writes_no_cluster_and_manifest_is_sidecar_only(files):
    normal, poisoned = _table(files["normal"]), _table(files["poisoned"])
    assert np.array_equal(normal[:, :-1], poisoned[:, :-1])  # no injected or modified feature
    sidecars = sorted(p.name for p in files["poisoned"].parent.glob("*.poison.json"))
    assert sidecars == ["poisoned.csv.poison.json"]


# ------------------------------------------------------------------ producer: transform identity


def test_vendored_constants_match_the_generator():
    assert profiles.SEASONAL_AMOUNT_FACTOR == gen.SEASONAL_AMOUNT_FACTOR
    assert profiles.SEASONAL_TIME_SHIFT == gen.SEASONAL_TIME_SHIFT
    assert {int(k[1:]) - 1: v for k, v in profiles.SEASONAL_V_SHIFTS.items()} == gen.SEASONAL_V_SHIFTS


def test_producer_transform_equals_the_generator_seasonal_profile(tmp_path):
    normal, seasonal = tmp_path / "n.csv", tmp_path / "s.csv"
    gen.generate(normal, rows=3000, seed=4, fraud_rate=0.05, profile="normal")
    gen.generate(seasonal, rows=3000, seed=4, fraud_rate=0.05, profile="seasonal")
    with open(normal, newline="") as fn, open(seasonal, newline="") as fs:
        rows_n, rows_s = list(csv.DictReader(fn)), list(csv.DictReader(fs))
    assert len(rows_n) == len(rows_s) == 3000
    assert any(r["Class"] == "1" for r in rows_n)
    for row_n, row_s in zip(rows_n, rows_s):
        out = profiles.seasonal_row(row_n)
        assert out["Class"] == row_s["Class"]
        for key, value in row_s.items():
            # the generator rounds once, the producer rounds the already rounded input again
            assert abs(float(out[key]) - float(value)) <= 3e-6, key


def test_seasonal_row_edge_cases():
    row = {"Time": "1.0", **{"V%d" % i: "0.5" for i in range(1, 29)}, "Amount": "10.0", "Class": "0"}
    assert profiles.seasonal_row(row)["Amount"] == "18.000000"
    fraud = dict(row, Class="1")
    assert profiles.seasonal_row(fraud) == fraud
    bad = dict(row, V5="abc")
    assert profiles.seasonal_row(bad) == bad
    assert profiles.seasonal_row({"__malformed__": "3"}) == {"__malformed__": "3"}
    assert profiles.transform_for("normal") is None
    assert profiles.transform_for("drift-injection") is profiles.seasonal_row
    assert profiles.SOURCES == {"normal": "dataset", "drift-injection": "drift-injection"}


# ------------------------------------------------------------------ producer: config


ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "redpanda:9092",
    "TOPIC_TRANSACTIONS": "transactions",
    "PRODUCER_RATE_EPS": "50",
    "DATASET_PATH": "/data/creditcard.csv",
}


def test_profile_and_schedule_config():
    cfg = config.load_config(ENV)
    assert cfg.profile == "normal" and cfg.rate_schedule_path is None
    cfg = config.load_config(dict(ENV, PRODUCER_PROFILE="drift-injection", PRODUCER_RATE_SCHEDULE="/s.csv"))
    assert cfg.profile == "drift-injection" and cfg.rate_schedule_path == "/s.csv"
    assert config.load_config(dict(ENV, PRODUCER_PROFILE="  ")).profile == "normal"
    with pytest.raises(config.ConfigError) as exc:
        config.load_config(dict(ENV, PRODUCER_PROFILE="chaos-monkey"))
    assert "PRODUCER_PROFILE" in str(exc.value) and "chaos-monkey" not in str(exc.value)


def test_main_rejects_a_bad_rate_schedule(tmp_path, capsys):
    env = dict(ENV, PRODUCER_RATE_SCHEDULE=str(tmp_path / "missing.csv"))
    assert producer_main([], env) == 2
    assert "PRODUCER_RATE_SCHEDULE" in capsys.readouterr().out
    bad = tmp_path / "bad.csv"
    bad.write_text("offset_seconds,rate\n0,abc\n", encoding="utf-8")
    assert producer_main([], dict(ENV, PRODUCER_RATE_SCHEDULE=str(bad))) == 2
    assert producer_main([], dict(ENV, PRODUCER_PROFILE="nope")) == 2


# ------------------------------------------------------------------ producer: rate schedule (fake clock)


class FakeClock:
    def __init__(self):
        self.now = 500.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds > 0
        self.now += seconds


def _write_schedule(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_schedule_is_a_step_function():
    schedule = rate.RateSchedule([(0, 10), (30, 100), (60, 10)])
    assert [schedule.rate_at(t, 5) for t in (0, 29.9, 30, 59.9, 60, 1000)] == [10, 10, 100, 100, 10, 10]
    late = rate.RateSchedule([(20, 100)])
    assert late.rate_at(5, 7) == 7 and late.rate_at(20, 7) == 100  # base rate before the first offset
    assert late.next_change(5) == 15 and late.next_change(20) is None


@pytest.mark.parametrize("text", [
    "", "offset_seconds,rate\n", "a,b\n0,1\n", "offset_seconds,rate\n0,1,2\n",
    "offset_seconds,rate\n0,0\n", "offset_seconds,rate\n-1,5\n", "offset_seconds,rate\n10,5\n10,6\n",
    "offset_seconds,rate\n0,nan\n", "offset_seconds,rate\n0,inf\n", "offset_seconds,rate\n5,5\n1,5\n",
])
def test_invalid_schedule_files_are_rejected(tmp_path, text):
    with pytest.raises(rate.ScheduleError):
        rate.load_schedule(_write_schedule(tmp_path / "s.csv", text))


def test_missing_schedule_file_is_rejected(tmp_path):
    with pytest.raises(rate.ScheduleError):
        rate.load_schedule(str(tmp_path / "nope.csv"))


def test_baseline_then_spike_then_baseline_with_a_fake_clock(tmp_path):
    path = _write_schedule(tmp_path / "s.csv", "offset_seconds,rate\n0,10\n10,100\n20,10\n")
    clock = FakeClock()
    bucket = rate.ScheduledBucket(rate.load_schedule(path), 1.0, clock=clock)
    start, stamps = clock.now, []
    while clock.now - start < 30.0:
        bucket.acquire(clock.sleep)
        stamps.append(clock.now - start)
    stamps = [s for s in stamps if s < 30.0]
    counts = [sum(1 for s in stamps if lo <= s < lo + 10) for lo in (0, 10, 20)]
    assert abs(counts[0] - 100) <= 3 and abs(counts[2] - 100) <= 3, counts
    assert abs(counts[1] - 1000) <= 5, counts


def test_slow_rate_does_not_delay_the_spike(tmp_path):
    # 0.1 events/s would sleep 10 s per event, but the spike at offset 5 must start on time.
    path = _write_schedule(tmp_path / "s.csv", "offset_seconds,rate\n0,0.1\n5,50\n")
    clock = FakeClock()
    bucket = rate.ScheduledBucket(rate.load_schedule(path), 1.0, clock=clock)
    start, stamps = clock.now, []
    while clock.now - start < 8.0:
        bucket.acquire(clock.sleep)
        stamps.append(clock.now - start)
    first_after_spike = min(s for s in stamps if s > 5.0)
    assert first_after_spike < 5.1
    assert sum(1 for s in stamps if 5.0 <= s < 8.0) >= 140


def test_base_rate_applies_without_a_schedule_row_at_zero(tmp_path):
    path = _write_schedule(tmp_path / "s.csv", "offset_seconds,rate\n10,100\n")
    clock = FakeClock()
    bucket = rate.ScheduledBucket(rate.load_schedule(path), 2.0, clock=clock)
    assert bucket.current_rate() == 2.0
    clock.now += 10
    assert bucket.current_rate() == 100.0


# ------------------------------------------------------------------ producer: drift-injection events


class FakePublisher(publisher.Publisher):
    def __init__(self, stop=None, limit=None):
        self.sent, self.stop, self.limit = [], stop, limit

    def send(self, topic, key, value, on_delivered, on_failed):
        self.sent.append((topic, key, json.loads(value.decode("utf-8"))))
        on_delivered()
        if self.stop is not None and len(self.sent) >= self.limit:
            self.stop.set()

    def flush(self, timeout=30.0):
        pass

    def close(self):
        pass


def _csv_rows():
    with open(SAMPLE_CSV, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _stream(profile, rows):
    pub, met, clock = FakePublisher(), metrics.Metrics("transactions"), FakeClock()
    moment = datetime(2026, 12, 6, 10, 15, 30, 123000, tzinfo=timezone.utc)
    sent = stream.stream(
        iter(rows), pub, met, "transactions", rate.TokenBucket(1000.0, clock=clock), threading.Event(),
        rng=random.Random(3), now=lambda: moment, sleep=clock.sleep,
        transform=profiles.transform_for(profile), source=profiles.SOURCES[profile],
    )
    assert sent == len(rows)
    return [event for _, _, event in pub.sent], met


def test_drift_injection_events_validate_against_schema_v1():
    rows = _csv_rows()
    assert any(r["Class"] in ("1", "1.0") for r in rows) and any(r["Class"] in ("0", "0.0") for r in rows)
    emitted, met = _stream("drift-injection", rows)
    assert met.errors("validation") == 0
    for row, event in zip(rows, emitted):
        obj, error = schemas.validate_event(event)
        assert error == "" and obj is not None
        assert stdlib_validate_event(event) == []
        assert event["source"] == "drift-injection"
        assert event["label"] == int(float(row["Class"])) and event["label_available"] is True
        if float(row["Class"]) == 0.0:
            assert event["amount"] == pytest.approx(float(row["Amount"]) * 1.8, abs=1e-5)
            assert event["features"]["V7"] == pytest.approx(float(row["V7"]) + 1.5, abs=1e-5)
            assert event["features"]["Time"] == pytest.approx(float(row["Time"]) + 10800.0, abs=1e-5)
        else:
            assert event["amount"] == pytest.approx(float(row["Amount"]), abs=1e-9)
            assert event["features"]["V7"] == pytest.approx(float(row["V7"]), abs=1e-9)


def test_normal_profile_events_keep_source_dataset_and_values():
    rows = _csv_rows()
    emitted, _ = _stream("normal", rows)
    for row, event in zip(rows, emitted):
        assert event["source"] == "dataset"
        assert event["amount"] == float(row["Amount"])


def test_drift_injection_counts_malformed_rows_as_validation_errors():
    rows = _csv_rows()[:2]
    pub, met, clock = FakePublisher(), metrics.Metrics("transactions"), FakeClock()
    stream.stream(iter(rows + [{"__malformed__": "3"}, dict(rows[0], Amount="x")]), pub, met, "transactions",
                  rate.TokenBucket(1000.0, clock=clock), threading.Event(), rng=random.Random(1),
                  sleep=clock.sleep, transform=profiles.seasonal_row, source="drift-injection")
    assert len(pub.sent) == 2 and met.errors("validation") == 2


def test_run_worker_uses_the_profile_and_the_schedule(tmp_path):
    schedule = rate.load_schedule(_write_schedule(tmp_path / "s.csv", "offset_seconds,rate\n0,100000\n"))
    stop = threading.Event()
    pub = FakePublisher(stop=stop, limit=12)
    stream.run_worker("broker:9092", "transactions", str(SAMPLE_CSV), 1.0, metrics.Metrics("transactions"),
                      stop, lambda servers: pub, random.Random(2), profile="drift-injection", schedule=schedule)
    assert len(pub.sent) >= 12
    assert {event["source"] for _, _, event in pub.sent} == {"drift-injection"}
    assert all(schemas.validate_event(event)[1] == "" for _, _, event in pub.sent)


def test_build_event_source_defaults_to_dataset():
    assert events.build_event(_csv_rows()[0], random.Random(1))["source"] == "dataset"
