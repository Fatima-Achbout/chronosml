"""T-056: inference consumer (Kafka loop, DLQ, idempotent PostgreSQL insert, lag metric).

Host tests drive the real consumer loop with a fake Kafka source, dead-letter sink and
database. The live test runs the real db.py against PINNED_IMAGES['postgres'] with
application/db/init.sql. Data is SYNTHETIC.
"""
import json
import secrets
import sys
import threading
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tests._lib import dockerfile_policy, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker

API_DIR = REPO_ROOT / "application" / "inference-api"
EVENTS = REPO_ROOT / "tests" / "fixtures" / "events"
INIT_SQL = REPO_ROOT / "application" / "db" / "init.sql"

sys.path.insert(0, str(API_DIR))
from chronos_inference import config as config_mod, consumer as consumer_mod, db as db_mod  # noqa: E402
from chronos_inference.api import ConsumerNotConfigured, create_app  # noqa: E402
from chronos_inference.metrics import Metrics  # noqa: E402
from chronos_inference.probes import Probes  # noqa: E402

ENV = {
    "KAFKA_BOOTSTRAP_SERVERS": "redpanda:9092",
    "TOPIC_TRANSACTIONS": "transactions",
    "TOPIC_TRANSACTIONS_DLQ": "transactions.dlq",
    "KAFKA_CONSUMER_GROUP": "inference-api",
    "POSTGRES_HOST": "postgres",
    "POSTGRES_PORT": "5432",
    "POSTGRES_USER": "chronos",
    "POSTGRES_PASSWORD": "dev-placeholder",
    "POSTGRES_DB": "chronosml",
    "MODEL_PATH": "/models/model.json",
}
TOPIC, DLQ_TOPIC = "transactions", "transactions.dlq"


def valid_bytes(name):
    return (EVENTS / "valid" / name).read_bytes()


def invalid_files():
    return sorted(p for p in (EVENTS / "invalid").glob("*.json") if p.name != "expected.json")


# ------------------------------------------------------------------ fakes


class FakeBackend:
    name, version, sha256 = "chronosml-fraud", "7", "a" * 64

    def __init__(self, score=0.9, error=None):
        self.score, self.error = score, error

    def predict_proba(self, rows):
        if self.error:
            raise self.error
        return [self.score for _ in rows]


class FakeStop:
    """Event-like object whose wait() records the requested delay and returns immediately."""

    def __init__(self):
        self.delays, self._set = [], False

    def is_set(self):
        return self._set

    def set(self):
        self._set = True

    def wait(self, timeout=None):
        self.delays.append(timeout)
        return self._set


class Log:
    def __init__(self):
        self.items = []

    def add(self, *item):
        self.items.append(item)


class FakeSource(consumer_mod.MessageSource):
    def __init__(self, log, batches, lag=0):
        self.log, self.batches, self._lag, self.closed = log, list(batches), lag, False
        self.commit_error = None

    def poll(self, timeout):
        return self.batches.pop(0) if self.batches else []

    def commit(self, messages):
        if self.commit_error:
            raise self.commit_error
        self.log.add("commit", [m.offset for m in messages])

    def lag(self):
        return self._lag

    def close(self):
        self.closed = True


class FakeDlq(consumer_mod.DeadLetterSink):
    def __init__(self, log, failures=0):
        self.log, self.sent, self.failures = log, [], failures

    def send(self, topic, value, key, headers):
        if self.failures:
            self.failures -= 1
            raise RuntimeError("broker down")
        self.sent.append((topic, value, dict(headers)))
        self.log.add("dlq", topic)

    def close(self):
        pass


class FakeRepo(db_mod.DecisionRepository):
    """Mimics ON CONFLICT (transaction_id) DO NOTHING."""

    def __init__(self, log, errors=()):
        self.log, self.rows, self.errors, self.attempts = log, {}, list(errors), 0

    def insert_decision(self, record):
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)
        self.log.add("write", record.transaction_id)
        if record.transaction_id in self.rows:
            return False
        self.rows[record.transaction_id] = record
        return True

    def close(self):
        pass


def msg(offset, value, partition=0, topic=TOPIC, key=None):
    return consumer_mod.Message(topic, partition, offset, key, value)


def build(batches, errors=(), backend=None, dlq_failures=0, stop=None, lag=0, **kw):
    log = Log()
    source, dlq, repo = FakeSource(log, batches, lag), FakeDlq(log, dlq_failures), FakeRepo(log, errors)
    metrics = Metrics(TOPIC, "inference-api")
    consumer = consumer_mod.InferenceConsumer(
        source, dlq, repo, backend or FakeBackend(), metrics, TOPIC, DLQ_TOPIC, 0.5,
        stop=stop or FakeStop(), **kw
    )
    return consumer, source, dlq, repo, metrics, log


# ----------------------------------------------------------- routing


def test_valid_and_invalid_fixtures_are_routed_correctly():
    valid = {n: valid_bytes(n) for n in ("fraud_labelled.json", "legit_labelled.json", "unlabelled.json")}
    bad = {p.name: p.read_bytes() for p in invalid_files()}
    bad.update({"not_json": b"this is not json", "not_utf8": b"\xff\xfe\x00", "array": b"[1, 2]"})
    batch = [msg(i, v, key=b"k") for i, v in enumerate(list(valid.values()) + list(bad.values()))]
    consumer, source, dlq, repo, metrics, log = build([batch])

    assert consumer.run_once() == len(batch)

    assert len(repo.rows) == len(valid)
    assert [s[1] for s in dlq.sent] == list(bad.values())  # original bytes, unchanged
    for topic, value, headers in dlq.sent:
        assert topic == DLQ_TOPIC
        assert headers["original_topic"] == TOPIC.encode()
        assert headers["error"] and b"\n" not in headers["error"]
    by_value = {s[1]: s[2]["error"].decode() for s in dlq.sent}
    assert "schema_version" in by_value[bad["schema_version_2.json"]]
    assert "V3" in by_value[bad["missing_v3.json"]]
    assert "JSON" in by_value[bad["not_json"]]
    assert metrics.errors("validation") == len(bad)
    text = metrics.render()
    assert 'chronosml_errors_total{service="inference-api",type="validation"} %d' % len(bad) in text
    assert 'chronosml_events_consumed_total{topic="transactions"} %d' % len(batch) in text


def test_stored_row_content():
    consumer, _, _, repo, metrics, _ = build(
        [[msg(18453, valid_bytes("fraud_labelled.json"), partition=2), msg(18454, valid_bytes("unlabelled.json"), partition=2)]]
    )
    consumer.run_once()
    fraud = repo.rows["7c9e6679-7425-40de-944b-e07fc1f90ae1"]
    assert fraud.features_ref == "kafka:transactions:2:18453"
    assert fraud.label == 1 and fraud.decision == "fraud" and fraud.fraud_score == 0.9
    assert fraud.model_version == "7" and fraud.event_id == "0f8fad5b-d9cb-469f-a165-708677289501"
    assert fraud.event_timestamp.isoformat() == "2026-12-06T10:15:30.101000+00:00"
    unlabelled = [r for r in repo.rows.values() if r.label is None]
    assert len(unlabelled) == 1 and unlabelled[0].features_ref == "kafka:transactions:2:18454"
    assert 'chronosml_predictions_total{decision="fraud",model_version="7"} 2' in metrics.render()


def test_decision_uses_threshold_boundary_as_fraud():
    consumer, _, _, repo, _, _ = build([[msg(0, valid_bytes("legit_labelled.json"))]], backend=FakeBackend(score=0.5))
    consumer.run_once()
    assert next(iter(repo.rows.values())).decision == "fraud"
    consumer, _, _, repo, _, _ = build([[msg(0, valid_bytes("legit_labelled.json"))]], backend=FakeBackend(score=0.49))
    consumer.run_once()
    assert next(iter(repo.rows.values())).decision == "legit"


def test_duplicate_transaction_id_is_written_once():
    payload = valid_bytes("fraud_labelled.json")
    consumer, _, dlq, repo, metrics, log = build([[msg(1, payload)], [msg(2, payload), msg(3, payload)]])
    consumer.run_once()
    consumer.run_once()
    assert len(repo.rows) == 1
    assert repo.attempts == 3  # redelivered messages still reach the idempotent insert
    assert next(iter(repo.rows.values())).features_ref == "kafka:transactions:0:1"
    assert dlq.sent == []
    assert metrics.errors("db") == 0
    assert 'chronosml_events_consumed_total{topic="transactions"} 3' in metrics.render()


def test_scoring_failure_goes_to_dlq_and_loop_continues():
    batch = [msg(0, valid_bytes("fraud_labelled.json")), msg(1, valid_bytes("legit_labelled.json"))]
    consumer, _, dlq, repo, metrics, log = build([batch], backend=FakeBackend(error=RuntimeError("boom")))
    assert consumer.run_once() == 2
    assert repo.rows == {} and len(dlq.sent) == 2
    assert dlq.sent[0][2]["error"].startswith(b"scoring failed")
    assert metrics.errors("model") == 2
    assert ("commit", [0, 1]) in log.items


def test_nan_score_is_not_stored():
    consumer, _, dlq, repo, metrics, _ = build([[msg(0, valid_bytes("fraud_labelled.json"))]], backend=FakeBackend(score=float("nan")))
    consumer.run_once()
    assert repo.rows == {} and len(dlq.sent) == 1 and metrics.errors("model") == 1


# ------------------------------------------------------ offsets, retries


def test_offsets_are_committed_only_after_a_successful_write():
    errors = [db_mod.DbError("database write failed: OperationalError")] * 2
    batch = [msg(10, valid_bytes("fraud_labelled.json")), msg(11, valid_bytes("legit_labelled.json"))]
    consumer, source, dlq, repo, metrics, log = build([batch], errors=errors, backoff_base=1.0, backoff_max=3.0)

    assert consumer.run_once() == 2

    kinds = [item[0] for item in log.items]
    assert kinds == ["write", "write", "commit"]  # two failed attempts wrote nothing; commit is last
    assert log.items[-1] == ("commit", [10, 11])
    assert repo.attempts == 4 and len(repo.rows) == 2
    assert metrics.errors("db") == 2
    assert consumer.stop.delays == [1.0, 2.0]  # exponential backoff
    assert 'chronosml_db_write_duration_seconds_count 4' in metrics.render()


def test_backoff_is_bounded():
    consumer, *_ = build([])
    delays = [consumer.delay(n) for n in range(1, 12)]
    assert delays[0] == 0.5 and max(delays) == 10.0 and delays == sorted(delays)


def test_nothing_is_committed_when_stopping_during_a_db_outage():
    stop = FakeStop()
    error = db_mod.DbError("database write failed: OperationalError")
    consumer, source, _, repo, metrics, log = build([[msg(5, valid_bytes("fraud_labelled.json"))]], errors=[error] * 50, stop=stop)
    original_wait = stop.wait

    def wait(timeout=None):
        original_wait(timeout)
        if len(stop.delays) == 3:
            stop.set()
        return stop.is_set()

    stop.wait = wait
    assert consumer.run_once() == 0
    assert [i for i in log.items if i[0] == "commit"] == []
    assert repo.rows == {} and metrics.errors("db") == 3


def test_permanent_database_error_is_counted_dead_lettered_and_does_not_block():
    errors = [db_mod.DbError("database write failed: CheckViolation (SQLSTATE 23514)", permanent=True)]
    batch = [msg(0, valid_bytes("fraud_labelled.json")), msg(1, valid_bytes("legit_labelled.json"))]
    consumer, _, dlq, repo, metrics, log = build([batch], errors=errors)
    assert consumer.run_once() == 2
    assert len(repo.rows) == 1 and len(dlq.sent) == 1
    assert dlq.sent[0][2]["error"].startswith(b"database rejected the decision")
    assert metrics.errors("db") == 1
    assert consumer.stop.delays == []  # no retry for a permanent error


def test_dlq_failure_is_retried_and_counted_before_commit():
    consumer, _, dlq, _, metrics, log = build([[msg(3, b"garbage")]], dlq_failures=2)
    assert consumer.run_once() == 1
    assert metrics.errors("kafka") == 2 and metrics.errors("validation") == 1
    assert [i[0] for i in log.items] == ["dlq", "commit"]


def test_poll_and_commit_failures_are_counted_and_the_loop_survives():
    consumer, source, _, _, metrics, log = build([[msg(0, valid_bytes("fraud_labelled.json"))]])
    source.commit_error = RuntimeError("commit failed")
    assert consumer.run_once() == 1
    assert metrics.errors("kafka") == 1

    def broken_poll(timeout):
        raise RuntimeError("poll failed")

    source.poll = broken_poll
    assert consumer.run_once() == 0
    assert metrics.errors("kafka") == 2


# ------------------------------------------------------------------ lag


def test_compute_lag_sums_partitions_and_never_goes_negative():
    ends = {("t", 0): 100, ("t", 1): 50, ("t", 2): 10}
    positions = {("t", 0): 90, ("t", 1): 50, ("t", 2): 12}
    assert consumer_mod.compute_lag(ends, positions) == 10
    assert consumer_mod.compute_lag({}, {}) == 0


class FakeKafkaConsumer:
    def __init__(self):
        self.assigned = {("transactions", 0), ("transactions", 1)}
        self.committed = []
        self.closed = False

    def assignment(self):
        return self.assigned

    def end_offsets(self, partitions):
        return {tp: {0: 120, 1: 40}[tp[1]] for tp in partitions}

    def position(self, tp):
        return {0: 100, 1: 40}[tp[1]]

    def poll(self, timeout_ms, max_records):
        Record = type("Record", (), {})
        records = []
        for offset in (4, 5):
            r = Record()
            r.topic, r.partition, r.offset, r.key, r.value = "transactions", 1, offset, b"k", b"{}"
            records.append(r)
        return {("transactions", 1): records}

    def commit(self, offsets):
        self.committed.append(offsets)

    def close(self):
        self.closed = True


def test_kafka_source_lag_poll_and_commit_with_a_fake_client():
    fake = FakeKafkaConsumer()
    source = consumer_mod.KafkaMessageSource(
        "redpanda:9092", TOPIC, "inference-api", consumer_factory=lambda: fake,
        types=(lambda t, p: (t, p), lambda o: ("offset", o)),
    )
    assert source.lag() == 20
    messages = source.poll(0.1)
    assert [m.offset for m in messages] == [4, 5] and messages[0].value == b"{}"
    source.commit(messages + [msg(9, b"x", partition=0)])
    assert fake.committed == [{("transactions", 1): ("offset", 6), ("transactions", 0): ("offset", 10)}]
    source.close()
    assert fake.closed


def test_lag_metric_is_refreshed_periodically():
    now = [100.0]
    consumer, source, _, _, metrics, _ = build([], lag=7, clock=lambda: now[0], lag_interval=5.0)
    consumer.run_once()
    assert 'chronosml_consumer_lag{topic="transactions",group="inference-api"} 7' in metrics.render()
    source._lag = 3
    now[0] += 2
    consumer.run_once()
    assert 'chronosml_consumer_lag{topic="transactions",group="inference-api"} 7' in metrics.render()
    now[0] += 4
    consumer.run_once()
    assert 'chronosml_consumer_lag{topic="transactions",group="inference-api"} 3' in metrics.render()


def test_lag_refresh_failure_is_counted():
    consumer, source, _, _, metrics, _ = build([])
    source.lag = lambda: (_ for _ in ()).throw(RuntimeError("no metadata"))
    consumer.run_once()
    assert metrics.errors("kafka") == 1


# ------------------------------------------------------------------- SQL


def test_sql_is_parameterised_and_idempotent():
    sql = db_mod.INSERT_DECISION_SQL
    assert "ON CONFLICT (transaction_id) DO NOTHING" in sql
    assert sql.startswith("INSERT INTO decisions")
    for column in ("transaction_id", "event_id", "features_ref", "fraud_score", "decision", "model_version", "label", "event_timestamp"):
        assert "%%(%s)s" % column in sql
    source = (API_DIR / "chronos_inference" / "db.py").read_text(encoding="utf-8")
    assert 'f"INSERT' not in source and ".format(" not in source and "% record" not in source


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.rowcount = conn, 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if self.conn.error:
            raise self.conn.error
        self.conn.executed.append((sql, params))
        if params is None:  # SELECT 1
            return
        self.rowcount = 0 if params["transaction_id"] in self.conn.seen else 1
        self.conn.seen.add(params["transaction_id"])

    def fetchone(self):
        return (1,)


class FakeConn:
    def __init__(self, error=None):
        self.executed, self.seen, self.commits, self.rollbacks, self.closed, self.error = [], set(), 0, 0, False, error

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def sample_record(**kw):
    consumer, _, _, repo, _, _ = build([[msg(1, valid_bytes("fraud_labelled.json"))]])
    consumer.run_once()
    record = next(iter(repo.rows.values()))
    return replace(record, **kw)


def test_repository_executes_the_parameterised_statement_with_a_hostile_value():
    conn = FakeConn()
    repo = db_mod.PostgresDecisionRepository(lambda: conn)
    hostile = "x'); DROP TABLE decisions; --"
    record = sample_record(model_version=hostile)
    assert repo.insert_decision(record) is True
    assert repo.insert_decision(record) is False  # rowcount 0: duplicate
    sql, params = conn.executed[0]
    assert sql == db_mod.INSERT_DECISION_SQL and hostile not in sql
    assert params["model_version"] == hostile and params["transaction_id"] == record.transaction_id
    assert conn.commits == 2


def test_repository_classifies_errors_and_reconnects():
    import psycopg

    conns = [FakeConn(error=psycopg.OperationalError("server closed the connection")), FakeConn()]
    repo = db_mod.PostgresDecisionRepository(lambda: conns.pop(0))
    with pytest.raises(db_mod.DbError) as exc:
        repo.insert_decision(sample_record())
    assert exc.value.permanent is False and "OperationalError" in str(exc.value)
    assert "server closed" not in str(exc.value)
    assert repo.insert_decision(sample_record()) is True  # new connection

    bad = FakeConn(error=psycopg.errors.CheckViolation("row violates check constraint"))
    repo = db_mod.PostgresDecisionRepository(lambda: bad)
    with pytest.raises(db_mod.DbError) as exc:
        repo.insert_decision(sample_record())
    assert exc.value.permanent is True and bad.rollbacks == 1 and not bad.closed


def test_ping_postgres_runs_select_1_with_a_timeout():
    seen, conns = {}, []

    def connect(**kwargs):
        seen.update(kwargs)
        conns.append(FakeConn())
        return conns[0]

    cfg = config_mod.load_config(ENV)
    assert db_mod.ping_postgres(cfg, timeout=1.5, connect=connect) is True
    assert conns[0].executed == [("SELECT 1", None)] and conns[0].closed
    assert seen["connect_timeout"] == 2 and "statement_timeout=1500" in seen["options"]

    def refuse(**kwargs):
        raise OSError("refused")

    assert db_mod.ping_postgres(cfg, connect=refuse) is False


def test_check_kafka_requests_metadata_with_a_timeout():
    class Future:
        def __init__(self, ok):
            self.ok = ok

        def succeeded(self):
            return self.ok

    class Cluster:
        def __init__(self, ok):
            self.ok = ok

        def request_update(self):
            return Future(self.ok)

        def brokers(self):
            return [object()] if self.ok else []

    class Client:
        instances = []

        def __init__(self, ok=True, **kwargs):
            self.kwargs, self.cluster, self.closed, self.polled = kwargs, Cluster(ok), False, None
            Client.instances.append(self)

        def poll(self, timeout_ms, future):
            self.polled = timeout_ms

        def close(self):
            self.closed = True

    assert consumer_mod.check_kafka("a:9092, b:9092", 1.5, client_factory=Client) is True
    client = Client.instances[-1]
    assert client.kwargs["bootstrap_servers"] == ["a:9092", "b:9092"] and client.kwargs["request_timeout_ms"] == 1500
    assert client.polled == 1500 and client.closed
    assert consumer_mod.check_kafka("a:9092", 1, client_factory=lambda **kw: Client(ok=False, **kw)) is False

    def broken(**kwargs):
        raise OSError("no brokers")

    assert consumer_mod.check_kafka("a:9092", 1, client_factory=broken) is False


def test_probe_cache_reuses_result_within_ttl():
    calls, now = [], [0.0]
    probe = consumer_mod.cached(lambda: calls.append(1) or True, ttl=5.0, clock=lambda: now[0])
    assert probe() and probe() and len(calls) == 1
    now[0] = 6.0
    assert probe() and len(calls) == 2


# ------------------------------------------------------ threads and app


def test_runner_processes_in_a_thread_and_stops_cleanly():
    log = Log()
    source = FakeSource(log, [[msg(0, valid_bytes("fraud_labelled.json"))]])
    stop = threading.Event()
    metrics = Metrics(TOPIC, "inference-api")
    repo = FakeRepo(log)
    consumer = consumer_mod.InferenceConsumer(
        source, FakeDlq(log), repo, FakeBackend(), metrics, TOPIC, DLQ_TOPIC, 0.5, stop=stop, poll_timeout=0.01
    )
    runner = consumer_mod.ConsumerRunner(consumer)
    runner.start()
    deadline = time.monotonic() + 5
    while not repo.rows and time.monotonic() < deadline:
        time.sleep(0.01)
    assert runner.alive
    runner.stop(timeout=5)
    assert len(repo.rows) == 1 and not runner.alive and source.closed
    assert ("commit", [0]) in log.items


def test_app_lifespan_starts_and_stops_the_consumer():
    cfg = config_mod.load_config(ENV)
    probes = Probes(postgres=lambda: True, redpanda=lambda: True)
    events, built = [], {}

    class Runner:
        def start(self):
            events.append("start")

        def stop(self):
            events.append("stop")

    def factory(metrics, backend):
        built.update(metrics=metrics, backend=backend)
        return Runner()

    backend = FakeBackend()
    app = create_app(cfg, backend, probes, start_consumer=True, consumer_factory=factory)
    assert events == []  # nothing runs before the lifespan
    with TestClient(app) as client:
        assert events == ["start"] and built["backend"] is backend and built["metrics"] is app.state.metrics
        assert client.get("/health").status_code == 200
    assert events == ["start", "stop"]

    idle = create_app(cfg, backend, probes, consumer_factory=factory)
    with TestClient(idle):
        pass
    assert events == ["start", "stop"]  # start_consumer=False: factory unused

    with pytest.raises(ConsumerNotConfigured):
        create_app(cfg, backend, probes, start_consumer=True)


def test_app_without_a_model_does_not_start_the_consumer():
    cfg = config_mod.load_config(ENV)
    probes = Probes(postgres=lambda: True, redpanda=lambda: True)
    app = create_app(cfg, None, probes, start_consumer=True, consumer_factory=lambda m, b: pytest.fail("must not start"))
    with TestClient(app):
        pass


def test_build_consumer_does_not_connect_and_uses_the_configuration():
    cfg = config_mod.load_config(ENV)
    runner = consumer_mod.build_consumer(cfg, FakeBackend(), Metrics(TOPIC, "inference-api"))
    c = runner.consumer
    assert (c.topic, c.dlq_topic, c.threshold) == (TOPIC, DLQ_TOPIC, 0.5)
    assert isinstance(c.source, consumer_mod.KafkaMessageSource) and isinstance(c.repository, db_mod.PostgresDecisionRepository)
    assert not runner.alive


# ------------------------------------------------------ repository files


def test_requirements_pin_the_clients_and_files_follow_policy():
    lines = [ln for ln in (API_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert all("==" in ln for ln in lines)
    names = {ln.split("==")[0].split("[")[0] for ln in lines}
    assert {"kafka-python", "psycopg"} <= names
    assert dockerfile_policy.check(API_DIR / "Dockerfile") == []
    readme = (API_DIR / "README.md").read_text(encoding="utf-8")
    assert "consumer.py" in readme and "ON CONFLICT" in readme and "SYNTHETIC" in readme


# ------------------------------------------------------------------- live


def _wait_for_postgres(kwargs, timeout=90):
    import psycopg

    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(**kwargs) as conn:
                if conn.execute("SELECT to_regclass('public.decisions')").fetchone()[0]:
                    return
        except psycopg.Error as exc:
            last = exc
        time.sleep(0.5)
    pytest.fail("postgres not ready with init.sql after %ss: %r" % (timeout, last))


class CorruptingRepo(db_mod.DecisionRepository):
    """Wraps the real repository and breaks one record (NOT NULL features_ref) on its way to PostgreSQL."""

    def __init__(self, inner, bad_transaction_id):
        self.inner, self.bad = inner, bad_transaction_id

    def insert_decision(self, record):
        if record.transaction_id == self.bad:
            record = replace(record, features_ref=None)
        return self.inner.insert_decision(record)

    def close(self):
        self.inner.close()


@pytest.mark.live
def test_live_postgres_insert_duplicate_and_constraint_error():
    import psycopg

    require_docker()
    password = secrets.token_hex(8)
    port = images.free_port()
    env = {"POSTGRES_USER": "chronos", "POSTGRES_PASSWORD": password, "POSTGRES_DB": "chronosml"}
    cfg = config_mod.load_config(dict(
        ENV, POSTGRES_HOST="127.0.0.1", POSTGRES_PORT=str(port), POSTGRES_PASSWORD=password,
    ))
    kwargs = db_mod.connect_kwargs(cfg)
    with images.container(
        PINNED_IMAGES["postgres"], env=env, mounts=[(INIT_SQL, "/docker-entrypoint-initdb.d/01-init.sql", "ro")],
        ports={5432: port},
    ):
        _wait_for_postgres(kwargs)
        assert db_mod.ping_postgres(cfg, timeout=5) is True
        repo = db_mod.PostgresDecisionRepository.from_config(cfg)
        first = sample_record()
        assert repo.insert_decision(first) is True
        assert repo.insert_decision(replace(first, fraud_score=0.1, features_ref="kafka:transactions:0:99")) is False

        with psycopg.connect(**kwargs) as conn:
            rows = conn.execute("SELECT transaction_id::text, features_ref, fraud_score, decision, label, model_version FROM decisions").fetchall()
        assert rows == [(first.transaction_id, first.features_ref, first.fraud_score, first.decision, 1, "7")]

        # Consumer loop with the real repository: one record violates NOT NULL, the loop goes on.
        bad_id = "7c9e6679-7425-40de-944b-e07fc1f90ae1"
        assert first.transaction_id == bad_id
        legit = valid_bytes("legit_labelled.json")
        legit_id = json.loads(legit)["transaction_id"]
        unlabelled = valid_bytes("unlabelled.json")
        unlabelled_id = json.loads(unlabelled)["transaction_id"]
        corrupt_id = "11111111-2222-4333-8444-555555555555"
        broken = json.loads(valid_bytes("fraud_labelled.json"))
        broken.update(transaction_id=corrupt_id, event_id="22222222-3333-4444-8555-666666666666")
        batch = [
            msg(0, valid_bytes("fraud_labelled.json")),  # duplicate of `first`
            msg(1, json.dumps(broken).encode()),         # rejected by a NOT NULL constraint
            msg(2, legit),
            msg(3, unlabelled),
        ]
        consumer, source, dlq, _, metrics, log = build([batch])
        consumer.repository = CorruptingRepo(repo, corrupt_id)
        assert consumer.run_once() == 4
        assert log.items[-1] == ("commit", [0, 1, 2, 3])
        assert metrics.errors("db") == 1
        assert len(dlq.sent) == 1 and dlq.sent[0][1] == json.dumps(broken).encode()
        assert dlq.sent[0][2]["error"].startswith(b"database rejected the decision")
        assert b"NotNullViolation" in dlq.sent[0][2]["error"]
        # the connection is still usable after the failed statement
        with psycopg.connect(**kwargs) as conn:
            stored = {r[0] for r in conn.execute("SELECT transaction_id::text FROM decisions").fetchall()}
        assert stored == {bad_id, legit_id, unlabelled_id}
        text = metrics.render()
        assert 'chronosml_errors_total{service="inference-api",type="db"} 1' in text
        assert "chronosml_db_write_duration_seconds_count 4" in text
        repo.close()



def test_main_wires_the_real_build_consumer_through_the_lifespan(monkeypatch):
    from chronos_inference import __main__ as main_mod

    log = Log()
    made = {}

    def source(*args):
        made["source"] = FakeSource(log, [])
        return made["source"]

    class Repo:
        @staticmethod
        def from_config(config):
            made["repo_config"] = config
            return FakeRepo(log)

    monkeypatch.setattr(consumer_mod, "KafkaMessageSource", source)
    monkeypatch.setattr(consumer_mod, "KafkaDeadLetterSink", lambda *a: FakeDlq(log))
    monkeypatch.setattr(consumer_mod, "PostgresDecisionRepository", Repo)
    started, stopped = [], []
    real_start, real_stop = consumer_mod.ConsumerRunner.start, consumer_mod.ConsumerRunner.stop
    monkeypatch.setattr(consumer_mod.ConsumerRunner, "start", lambda self: (started.append(self), real_start(self)))
    monkeypatch.setattr(consumer_mod.ConsumerRunner, "stop", lambda self, *a, **k: (stopped.append(self), real_stop(self, *a, **k)))

    def run(app, log_level):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert len(started) == 1 and stopped == []

    backend = FakeBackend()
    assert main_mod.main(environ=ENV, model_factory=lambda path: backend, run=run) == 0
    assert len(started) == 1 and stopped == started
    runner = started[0]
    assert isinstance(runner, consumer_mod.ConsumerRunner) and not runner.alive
    assert runner.consumer.backend is backend and runner.consumer.topic == TOPIC
    assert made["repo_config"].postgres_host == "postgres" and made["source"].closed
