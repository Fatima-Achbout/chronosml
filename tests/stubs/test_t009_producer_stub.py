"""T-009: producer STUB (infrastructure/stubs/producer) honours CONTRACT sections 3, 4, 5, 8."""
import csv
import re
import sys
import uuid

import pytest

from tests._lib import tools
from tests._lib.event_schema import validate_event
from tests._lib.paths import REPO_ROOT

STUB_DIR = REPO_ROOT / "infrastructure" / "stubs" / "producer"
SAMPLE_CSV = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"
IMAGE = "chronosml/producer-stub:test"

sys.path.insert(0, str(STUB_DIR))
import producer_core  # noqa: E402

FULL_ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "redpanda:9092",
    "TOPIC_TRANSACTIONS": "transactions",
    "DATASET_PATH": "/data/creditcard.csv",
    "PRODUCER_RATE_EPS": "50",
}


def _rows():
    with open(SAMPLE_CSV, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_stub_files_are_labelled_and_present():
    for name in ("producer_core.py", "app.py", "Dockerfile"):
        first = (STUB_DIR / name).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)"), name
    assert (STUB_DIR / ".dockerignore").is_file()
    readme = (REPO_ROOT / "infrastructure" / "stubs" / "README.md").read_text(encoding="utf-8")
    assert "producer" in readme and "no real ML" in readme and "removed when" in readme


def test_requirements_are_pinned():
    lines = [l.strip() for l in (STUB_DIR / "requirements.txt").read_text().splitlines() if l.strip()]
    assert lines
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][A-Za-z0-9.\-]*", line), line


def test_row_to_event_valid_for_every_sample_row():
    rows = _rows()
    assert len(rows) > 10
    for row in rows:
        event = producer_core.row_to_event(row)
        assert validate_event(event) == [], event
        assert event["schema_version"] == 1
        assert event["source"] == "dataset"
        assert event["label_available"] is True
        assert event["label"] == int(float(row["Class"]))
        assert event["amount"] == float(row["Amount"])
        assert event["features"]["Time"] == float(row["Time"])
        assert event["features"]["V28"] == float(row["V28"])
        assert "Amount" not in event["features"] and "Class" not in event["features"]


def test_row_to_event_ids_are_fresh_uuid4():
    row = _rows()[0]
    a, b = producer_core.row_to_event(row), producer_core.row_to_event(row)
    for key in ("event_id", "transaction_id"):
        assert uuid.UUID(a[key]).version == 4
        assert a[key] != b[key]
    assert a["event_id"] != a["transaction_id"]


def test_row_to_event_timestamp_is_utc_milliseconds():
    from datetime import datetime, timezone

    ts = datetime(2026, 12, 6, 10, 15, 30, 123456, tzinfo=timezone.utc)
    assert producer_core.row_to_event(_rows()[0], now=ts)["event_timestamp"] == "2026-12-06T10:15:30.123Z"


def test_row_to_event_rejects_bad_class():
    row = dict(_rows()[0], Class="2")
    with pytest.raises(ValueError):
        producer_core.row_to_event(row)


@pytest.mark.parametrize("name", sorted(FULL_ENV))
def test_missing_env_var_is_named(name):
    env = {k: v for k, v in FULL_ENV.items() if k != name}
    with pytest.raises(producer_core.ConfigError) as exc:
        producer_core.load_env(env)
    assert name in str(exc.value)


def test_empty_env_var_counts_as_missing():
    with pytest.raises(producer_core.ConfigError, match="TOPIC_TRANSACTIONS"):
        producer_core.load_env(dict(FULL_ENV, TOPIC_TRANSACTIONS="  "))


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "inf"])
def test_invalid_rate_rejected(bad):
    with pytest.raises(producer_core.ConfigError, match="PRODUCER_RATE_EPS"):
        producer_core.load_env(dict(FULL_ENV, PRODUCER_RATE_EPS=bad))


def test_valid_env_loads():
    cfg = producer_core.load_env(FULL_ENV)
    assert cfg["rate_eps"] == 50.0 and cfg["topic"] == "transactions"


def test_jsonl_mode_does_not_need_dataset_vars():
    cfg = producer_core.load_env(
        {k: FULL_ENV[k] for k in producer_core.JSONL_REQUIRED_ENV}, producer_core.JSONL_REQUIRED_ENV
    )
    assert cfg["topic"] == "transactions"


def test_metrics_text_names_and_types():
    text = producer_core.render_metrics({"transactions": 7}, {"kafka": 2})
    assert "# TYPE chronosml_events_published_total counter" in text
    assert "# TYPE chronosml_errors_total counter" in text
    assert 'chronosml_events_published_total{topic="transactions"} 7' in text
    assert 'chronosml_errors_total{service="producer",type="kafka"} 2' in text
    assert 'chronosml_errors_total{service="producer",type="validation"} 0' in text
    assert text.endswith("\n")


@pytest.fixture(scope="module")
def image():
    tools.require_docker()
    res = tools.run(["docker", "build", "-t", IMAGE, str(STUB_DIR)], timeout=900)
    try:
        assert res.returncode == 0, res.stdout + res.stderr
        yield IMAGE
    finally:
        tools.run(["docker", "rmi", "-f", IMAGE], timeout=120)


@pytest.mark.live
def test_image_runs_as_uid_10001(image):
    res = tools.run(
        ["docker", "run", "--rm", "--entrypoint", "python", image, "-c", "import os;print(os.getuid())"]
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "10001"


@pytest.mark.live
def test_image_without_env_fails_naming_variables(image):
    res = tools.run(["docker", "run", "--rm", "--read-only", "--tmpfs", "/tmp", image])
    out = res.stdout + res.stderr
    assert res.returncode != 0
    for name in producer_core.REQUIRED_ENV:
        assert name in out, out


@pytest.mark.live
def test_image_without_one_env_names_it(image):
    args = ["docker", "run", "--rm", "--read-only", "--tmpfs", "/tmp"]
    for k, v in FULL_ENV.items():
        if k != "DATASET_PATH":
            args += ["-e", f"{k}={v}"]
    res = tools.run(args + [image])
    out = res.stdout + res.stderr
    assert res.returncode != 0
    assert "DATASET_PATH" in out
    assert "KAFKA_BOOTSTRAP_SERVERS" not in out


@pytest.mark.live
def test_image_has_kafka_client_and_no_latest_base(image):
    res = tools.run(["docker", "run", "--rm", "--entrypoint", "python", image, "-c", "import kafka;print(kafka.__version__)"])
    assert res.returncode == 0, res.stderr
    base = [l for l in (STUB_DIR / "Dockerfile").read_text().splitlines() if l.startswith("FROM ")]
    assert base and ":latest" not in base[0] and ":" in base[0]
