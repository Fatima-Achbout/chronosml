"""T-054: transaction producer service (application/producer, package chronos_producer)."""
import csv
import itertools
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from tests._lib import dockerfile_policy, images, tools
from tests._lib.event_schema import validate_event as stdlib_validate_event
from tests._lib.paths import REPO_ROOT

PRODUCER_DIR = REPO_ROOT / "application" / "producer"
SAMPLE_CSV = REPO_ROOT / "tests" / "fixtures" / "data" / "creditcard_sample.csv"
SAMPLE_JSONL = REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl"

sys.path.insert(0, str(PRODUCER_DIR))
from chronos_producer import app as app_module  # noqa: E402
from chronos_producer import config, dataset, events, metrics, publisher, rate, schemas, stream  # noqa: E402
from chronos_producer.__main__ import main  # noqa: E402

FULL_ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "host-secret-1.internal:9092",
    "TOPIC_TRANSACTIONS": "transactions",
    "PRODUCER_RATE_EPS": "50",
    "DATASET_PATH": "/data/dataset-secret-2.csv",
}


# ------------------------------------------------------------------ fakes


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds > 0
        self.now += seconds


class FakePublisher(publisher.Publisher):
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []
        self.flushed = False
        self.closed = False

    def send(self, topic, key, value, on_delivered, on_failed):
        self.sent.append((topic, key, value))
        if self.fail:
            on_failed(RuntimeError("broker down"))
        else:
            on_delivered()

    def flush(self, timeout=30.0):
        self.flushed = True

    def close(self):
        self.closed = True


def _sample_rows():
    with open(SAMPLE_CSV, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _run_stream(rows, pub, met, rate_eps=10.0, clock=None):
    clock = clock or FakeClock()
    sent = stream.stream(
        rows, pub, met, "transactions", rate.TokenBucket(rate_eps, clock=clock),
        threading.Event(), rng=random.Random(7), sleep=clock.sleep,
    )
    return sent, clock


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
    return str(path)


# ------------------------------------------------------------------ schemas


def test_schemas_copy_is_byte_identical():
    source = (REPO_ROOT / "application" / "schemas" / "chronosml_schemas.py").read_bytes()
    assert (PRODUCER_DIR / "chronos_producer" / "schemas.py").read_bytes() == source


# ------------------------------------------------------------------ events


def test_events_validate_against_transaction_event_v1():
    rows = _sample_rows()
    assert len(rows) > 10
    rng = random.Random(1)
    moment = datetime(2026, 12, 6, 10, 15, 30, 123456, tzinfo=timezone.utc)
    for row in rows:
        event = events.build_event(row, rng, lambda: moment)
        obj, error = schemas.validate_event(event)
        assert error == "" and obj is not None
        assert stdlib_validate_event(event) == []
        assert event["schema_version"] == 1
        assert event["source"] == "dataset"
        assert event["label_available"] is True
        assert event["label"] == int(float(row["Class"]))
        assert event["amount"] == float(row["Amount"])
        assert event["event_timestamp"] == "2026-12-06T10:15:30.123Z"
        assert set(event["features"]) == set(schemas.FEATURE_NAMES)
        assert uuid.UUID(event["event_id"]).version == 4
        assert uuid.UUID(event["transaction_id"]).version == 4
        assert event["event_id"] != event["transaction_id"]


def test_event_ids_come_from_the_injected_rng():
    row = _sample_rows()[0]
    a = events.build_event(row, random.Random(5))
    b = events.build_event(row, random.Random(5))
    c = events.build_event(row, random.Random(6))
    assert (a["event_id"], a["transaction_id"]) == (b["event_id"], b["transaction_id"])
    assert a["transaction_id"] != c["transaction_id"]


def test_fraud_rows_become_label_1_events():
    rows = _sample_rows()
    fraud = [r for r in rows if r["Class"] in ("1", "1.0")]
    assert fraud, "the sample must contain a fraud row"
    assert events.build_event(fraud[0], random.Random(1))["label"] == 1


@pytest.mark.parametrize("change", [{"Class": "2"}, {"Class": "abc"}, {"Amount": "x"}, {"V3": ""}, {"V1": "nan"}])
def test_invalid_rows_raise_event_error(change):
    row = dict(_sample_rows()[0], **change)
    with pytest.raises(events.EventError):
        events.build_event(row, random.Random(1))


# ------------------------------------------------------------------ rate limiter


@pytest.mark.parametrize("rate_eps", [10.0, 2.5, 0.5, 200.0])
def test_token_bucket_admits_rate_per_second_of_fake_time(rate_eps):
    clock = FakeClock()
    bucket = rate.TokenBucket(rate_eps, clock=clock)
    start, taken = clock.now, 0
    step = 1.0 / (rate_eps * 20)
    while clock.now - start < 20.0:
        if bucket.take() == 0.0:
            taken += 1
        clock.now += step
    assert abs(taken - 20.0 * rate_eps) <= 1.0 + 1e-9


@pytest.mark.parametrize("rate_eps,count", [(10.0, 50), (2.5, 10), (0.5, 4)])
def test_stream_publishes_n_events_in_n_over_rate_seconds(rate_eps, count):
    pub, met = FakePublisher(), metrics.Metrics("transactions")
    rows = itertools.islice(dataset.iter_rows(str(SAMPLE_CSV), loop=True), count)
    clock = FakeClock()
    start = clock.now
    sent, clock = _run_stream(rows, pub, met, rate_eps, clock)
    assert sent == count == len(pub.sent) == met.published("transactions")
    assert abs((clock.now - start) - count / rate_eps) <= 1.0 / rate_eps + 1e-9


def test_token_bucket_rejects_non_positive_rate():
    with pytest.raises(ValueError):
        rate.TokenBucket(0)


def test_stream_publishes_valid_events_with_transaction_id_key():
    pub, met = FakePublisher(), metrics.Metrics("transactions")
    rows = _sample_rows()
    _run_stream(iter(rows), pub, met, 100.0)
    assert len(pub.sent) == len(rows)
    for topic, key, value in pub.sent:
        assert topic == "transactions"
        event = json.loads(value.decode("utf-8"))
        assert key == event["transaction_id"]
        assert schemas.validate_event(event)[1] == ""


def test_dataset_loops_at_end_of_file():
    rows = _sample_rows()
    got = list(itertools.islice(dataset.iter_rows(str(SAMPLE_CSV), loop=True), len(rows) * 2 + 1))
    assert len(got) == len(rows) * 2 + 1
    assert got[0] == got[len(rows)] == got[2 * len(rows)]
    assert len(list(dataset.iter_rows(str(SAMPLE_CSV), loop=False))) == len(rows)


# ------------------------------------------------------------------ errors


def test_invalid_row_is_counted_and_skipped():
    rows = _sample_rows()
    bad_class = dict(rows[0], Class="2")
    bad_amount = dict(rows[1], Amount="not-a-number")
    pub, met = FakePublisher(), metrics.Metrics("transactions")
    sent, _ = _run_stream(iter([rows[2], bad_class, bad_amount, {"__malformed__": "3"}, rows[3]]), pub, met)
    assert sent == 2 and len(pub.sent) == 2
    assert met.errors("validation") == 3
    assert met.errors("kafka") == 0
    assert 'chronosml_errors_total{service="producer",type="validation"} 3' in met.render()


def test_delivery_failures_are_counted_as_kafka_errors():
    pub, met = FakePublisher(fail=True), metrics.Metrics("transactions")
    _run_stream(iter(_sample_rows()[:4]), pub, met)
    assert met.errors("kafka") == 4
    assert met.published("transactions") == 0


def test_send_exception_is_counted_as_kafka_error():
    class Exploding(FakePublisher):
        def send(self, *args, **kwargs):
            raise OSError("buffer full")

    met = metrics.Metrics("transactions")
    _run_stream(iter(_sample_rows()[:2]), Exploding(), met)
    assert met.errors("kafka") == 2


def test_bad_csv_header_is_rejected(tmp_path):
    header = list(dataset.EXPECTED_HEADER)
    for bad in (header[:-1], header[::-1], ["Time", "V2", "V1"] + header[3:], [h.lower() for h in header]):
        path = _write_csv(tmp_path / "bad.csv", bad, [["0"] * len(bad)])
        with pytest.raises(dataset.DatasetError):
            dataset.validate_dataset(path)
        with pytest.raises(dataset.DatasetError):
            next(dataset.iter_rows(path))


def test_missing_empty_and_headerless_datasets_are_rejected(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    only_header = _write_csv(tmp_path / "header.csv", dataset.EXPECTED_HEADER, [])
    for path in (str(tmp_path / "missing.csv"), str(empty), only_header):
        with pytest.raises(dataset.DatasetError):
            dataset.validate_dataset(path)
    with pytest.raises(dataset.DatasetError):
        next(dataset.iter_rows(only_header, loop=True))


def test_good_dataset_validates():
    dataset.validate_dataset(str(SAMPLE_CSV))


# ------------------------------------------------------------------ config


@pytest.mark.parametrize("name", sorted(FULL_ENV))
def test_missing_env_var_is_named_without_values(name):
    env = {k: v for k, v in FULL_ENV.items() if k != name}
    with pytest.raises(config.ConfigError) as exc:
        config.load_config(env)
    text = str(exc.value)
    assert name in text
    for value in FULL_ENV.values():
        assert value not in text


def test_all_missing_names_are_listed_together():
    with pytest.raises(config.ConfigError) as exc:
        config.load_config({"TOPIC_TRANSACTIONS": "topic-value-3"})
    text = str(exc.value)
    for name in ("KAFKA_BOOTSTRAP_SERVERS", "PRODUCER_RATE_EPS", "DATASET_PATH"):
        assert name in text
    assert "topic-value-3" not in text


def test_blank_value_counts_as_missing():
    with pytest.raises(config.ConfigError, match="TOPIC_TRANSACTIONS"):
        config.load_config(dict(FULL_ENV, TOPIC_TRANSACTIONS="  "))


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "inf", "nan"])
def test_invalid_rate_is_rejected_without_echoing_it(bad):
    with pytest.raises(config.ConfigError) as exc:
        config.load_config(dict(FULL_ENV, PRODUCER_RATE_EPS=bad))
    assert "PRODUCER_RATE_EPS" in str(exc.value)
    assert repr(bad) not in str(exc.value)


def test_fractional_rate_and_defaults():
    cfg = config.load_config(dict(FULL_ENV, PRODUCER_RATE_EPS="0.25"))
    assert cfg.rate_eps == 0.25 and cfg.log_level == "INFO" and cfg.topic == "transactions"


def test_jsonl_mode_needs_only_broker_and_topic():
    cfg = config.load_config(
        {k: FULL_ENV[k] for k in config.JSONL_REQUIRED_ENV}, config.JSONL_REQUIRED_ENV
    )
    assert cfg.rate_eps is None


def test_main_with_missing_env_exits_2_naming_every_variable(capsys):
    assert main([], {"LOG_LEVEL": "INFO"}) == 2
    out = capsys.readouterr().out
    for name in config.REQUIRED_ENV:
        assert name in out


def test_main_jsonl_with_missing_env_names_only_needed_variables(capsys):
    assert main(["--from-jsonl", str(SAMPLE_JSONL)], {"DATASET_PATH": "dataset-secret-4"}) == 2
    out = capsys.readouterr().out
    assert "KAFKA_BOOTSTRAP_SERVERS" in out and "TOPIC_TRANSACTIONS" in out
    assert "PRODUCER_RATE_EPS" not in out and "dataset-secret-4" not in out


# ------------------------------------------------------------------ metrics


def test_metrics_text_has_help_type_and_contract_names():
    met = metrics.Metrics("transactions")
    met.inc_published("transactions", 7)
    met.inc_error("kafka", 2)
    text = met.render()
    assert text.endswith("\n")
    assert "# HELP chronosml_events_published_total " in text
    assert "# TYPE chronosml_events_published_total counter" in text
    assert "# HELP chronosml_errors_total " in text
    assert "# TYPE chronosml_errors_total counter" in text
    assert 'chronosml_events_published_total{topic="transactions"} 7' in text
    assert 'chronosml_errors_total{service="producer",type="kafka"} 2' in text
    for kind in ("validation", "model", "db", "kafka", "internal"):
        assert 'chronosml_errors_total{service="producer",type="%s"}' % kind in text
    for line in text.splitlines():
        assert line.startswith("# ") or re.fullmatch(r'[a-z_]+\{[^}]*\} \d+', line), line


def test_unknown_error_type_is_rejected():
    with pytest.raises(ValueError):
        metrics.Metrics("t").inc_error("other")


# ------------------------------------------------------------------ JSONL replay


def test_publish_jsonl_is_verbatim_with_transaction_id_key(tmp_path):
    lines = SAMPLE_JSONL.read_text(encoding="utf-8").splitlines()
    path = tmp_path / "in.jsonl"
    path.write_text("\n".join(lines) + "\n\n{not json}\n", encoding="utf-8")
    pub, met = FakePublisher(), metrics.Metrics("transactions")
    total, failures = stream.publish_jsonl(str(path), pub, met, "transactions")
    assert (total, failures) == (len(lines) + 1, 0)
    assert pub.flushed
    for (topic, key, value), line in zip(pub.sent, lines):
        assert topic == "transactions"
        assert value == line.encode("utf-8")
        assert key == json.loads(line)["transaction_id"]
    assert pub.sent[-1][1:] == ("", b"{not json}")
    assert met.published("transactions") == total


def test_publish_jsonl_reports_failures(tmp_path):
    pub, met = FakePublisher(fail=True), metrics.Metrics("transactions")
    total, failures = stream.publish_jsonl(str(SAMPLE_JSONL), pub, met, "transactions")
    assert total == failures > 0
    assert met.errors("kafka") == failures


# ------------------------------------------------------------------ HTTP


def _client(dataset_ok=True, broker_ok=True):
    met = metrics.Metrics("transactions")
    return TestClient(app_module.create_app(met, lambda: dataset_ok, lambda: broker_ok)), met


def test_health_is_200_without_dependency_checks():
    def boom():
        raise AssertionError("health must not check dependencies")

    client = TestClient(app_module.create_app(metrics.Metrics("t"), boom, boom))
    res = client.get("/health")
    assert res.status_code == 200 and res.json() == {"status": "ok"}


def test_ready_is_503_with_an_unreachable_fake_broker():
    client, _ = _client(dataset_ok=True, broker_ok=False)
    res = client.get("/ready")
    assert res.status_code == 503
    assert res.json() == {"status": "not_ready", "checks": {"dataset": "ok", "redpanda": "fail"}}


def test_ready_is_503_when_the_dataset_is_unreadable_or_a_check_raises():
    client, _ = _client(dataset_ok=False, broker_ok=True)
    res = client.get("/ready")
    assert res.status_code == 503 and res.json()["checks"]["dataset"] == "fail"

    def boom():
        raise OSError("down")

    client = TestClient(app_module.create_app(metrics.Metrics("t"), lambda: True, boom))
    assert client.get("/ready").status_code == 503


def test_ready_is_200_when_dataset_and_broker_are_ok():
    client, _ = _client()
    res = client.get("/ready")
    assert res.status_code == 200
    assert res.json() == {"status": "ready", "checks": {"dataset": "ok", "redpanda": "ok"}}


def test_metrics_endpoint_serves_prometheus_text():
    client, met = _client()
    met.inc_published("transactions", 3)
    res = client.get("/metrics")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    assert 'chronosml_events_published_total{topic="transactions"} 3' in res.text


def test_tcp_reachable_is_false_for_an_unresolvable_broker():
    assert publisher.tcp_reachable("unreachable-broker.invalid:9092", timeout=1.0) is False
    assert publisher.tcp_reachable("not-a-server-list", timeout=1.0) is False


# ------------------------------------------------------------------ files


def test_requirements_are_pinned_and_files_present():
    lines = [l.strip() for l in (PRODUCER_DIR / "requirements.txt").read_text().splitlines() if l.strip()]
    assert any(l.startswith("kafka-python==") for l in lines)
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][A-Za-z0-9.\-]*", line), line
    assert (PRODUCER_DIR / ".dockerignore").is_file()
    assert (PRODUCER_DIR / "README.md").is_file()
    assert dockerfile_policy.check(PRODUCER_DIR / "Dockerfile") == []


# ------------------------------------------------------------------ live (Docker)


@pytest.fixture(scope="module")
def image():
    tools.require_docker()
    tag = images.build_image(PRODUCER_DIR, "producer")
    try:
        yield tag
    finally:
        tools.run(["docker", "rmi", "-f", tag], timeout=120)


@pytest.mark.live
def test_docker_build_passes_the_dockerfile_policy(image):
    assert dockerfile_policy.check(PRODUCER_DIR / "Dockerfile") == []
    res = tools.run(["docker", "run", "--rm", "--entrypoint", "python", image, "-c",
                     "import os,kafka,fastapi;print(os.getuid())"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "10001"


@pytest.mark.live
def test_container_read_only_with_unreachable_broker_is_alive_but_not_ready(image):
    port = images.free_port()
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    sample = SAMPLE_CSV.as_posix()
    cmd = [
        "docker", "run", "-d", "--label", images.TEST_LABEL, "--name", name,
        "--read-only", "--tmpfs", "/tmp", "-p", f"127.0.0.1:{port}:8001",
        "-v", f"{sample}:/data/creditcard.csv:ro",
        "-e", "KAFKA_BOOTSTRAP_SERVERS=unreachable-broker.invalid:9092",
        "-e", "TOPIC_TRANSACTIONS=transactions", "-e", "PRODUCER_RATE_EPS=5",
        "-e", "DATASET_PATH=/data/creditcard.csv", image,
    ]
    try:
        res = tools.run(cmd, timeout=300)
        assert res.returncode == 0, res.stderr
        assert images.wait_http(f"http://127.0.0.1:{port}/health", timeout=60) == 200
        body = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and body is None:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=10)
                pytest.fail("/ready must not be 200 with an unreachable broker")
            except urllib.error.HTTPError as exc:
                assert exc.code == 503
                body = json.loads(exc.read())
            except (urllib.error.URLError, OSError):
                time.sleep(0.5)
        assert body == {"status": "not_ready", "checks": {"dataset": "ok", "redpanda": "fail"}}
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=10) as resp:
            text = resp.read().decode("utf-8")
        assert 'chronosml_errors_total{service="producer",type="kafka"}' in text
        state = tools.run(["docker", "inspect", "-f", "{{.State.Running}}", name])
        assert state.stdout.strip() == "true", tools.run(["docker", "logs", name]).stdout
    finally:
        tools.run(["docker", "rm", "-f", "-v", name], timeout=120)


@pytest.mark.live
def test_from_jsonl_publishes_every_line_to_redpanda(image):
    expected = {}
    for line in SAMPLE_JSONL.read_text(encoding="utf-8").splitlines():
        if line.strip():
            expected[json.loads(line)["transaction_id"]] = json.loads(line)
    assert expected
    rp_name = f"chronosml-test-rp-{uuid.uuid4().hex[:10]}"
    with images.network() as net:
        with images.container(
            tools.PINNED_IMAGES["redpanda"],
            args=["redpanda", "start", "--mode=dev-container", "--smp=1", "--memory=768M",
                  "--reserve-memory=0M", "--overprovisioned", "--node-id=0",
                  "--kafka-addr=internal://0.0.0.0:9092",
                  f"--advertise-kafka-addr=internal://{rp_name}:9092"],
            network=net, name=rp_name,
        ) as rp:
            deadline = time.monotonic() + 120
            while True:
                health = rp.exec(["rpk", "cluster", "health"])
                if re.search(r"Healthy:\s+true", health.stdout or ""):
                    break
                assert time.monotonic() < deadline, "redpanda not healthy:\n" + rp.logs()[-2000:]
                time.sleep(2)
            created = rp.exec(["rpk", "topic", "create", "transactions", "-p", "3"])
            assert created.returncode == 0, created.stdout + created.stderr

            with images.container(
                image, args=["--from-jsonl", "/in/sample.jsonl"],
                env={"KAFKA_BOOTSTRAP_SERVERS": f"{rp_name}:9092", "TOPIC_TRANSACTIONS": "transactions"},
                mounts=[(SAMPLE_JSONL, "/in/sample.jsonl")], network=net, read_only=True,
            ) as producer:
                code = producer.wait(timeout=180)
                assert code == 0, producer.logs()[-3000:]

            consumed = rp.exec(
                ["rpk", "topic", "consume", "transactions", "--offset", "start",
                 "-n", str(len(expected)), "-f", "%k|%v\\n"], timeout=90,
            )
            assert consumed.returncode == 0, consumed.stdout + consumed.stderr
            got = {}
            for line in consumed.stdout.splitlines():
                if "|" not in line:
                    continue
                key, _, value = line.partition("|")
                payload = json.loads(value)
                assert key == payload["transaction_id"]
                assert stdlib_validate_event(payload) == []
                got[key] = payload
            assert got == expected
