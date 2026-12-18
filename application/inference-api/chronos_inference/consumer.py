"""Kafka consumer loop of the inference API (CONTRACT sections 4, 5 and 6).

Every message of TOPIC_TRANSACTIONS is decoded and validated with TransactionEventV1.
Invalid messages go unchanged to TOPIC_TRANSACTIONS_DLQ. Valid ones are scored and
written with an idempotent INSERT; offsets are committed only after the write, so
delivery is at-least-once and a redelivery inserts nothing new. The Kafka client is
imported lazily and sits behind MessageSource / DeadLetterSink, so the loop runs on
the host with fakes. Data is SYNTHETIC (demonstration only).
"""
import abc
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .db import DbError, DecisionRecord, DecisionRepository, PostgresDecisionRepository
from .schemas import FEATURE_NAMES, validate_event

log = logging.getLogger("inference-api")

POLL_TIMEOUT_SECONDS = 1.0
MAX_POLL_RECORDS = 100
LAG_INTERVAL_SECONDS = 5.0
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 10.0
MAX_ERROR_CHARS = 500
KAFKA_PROBE_TTL_SECONDS = 5.0


@dataclass(frozen=True)
class Message:
    topic: str
    partition: int
    offset: int
    key: Optional[bytes]
    value: bytes


class MessageSource(abc.ABC):
    @abc.abstractmethod
    def poll(self, timeout: float) -> List[Message]:
        """Fetch the next messages (possibly none), in order within each partition."""

    @abc.abstractmethod
    def commit(self, messages: Sequence[Message]) -> None:
        """Commit the offsets after the given messages (highest offset + 1 per partition)."""

    @abc.abstractmethod
    def lag(self) -> int:
        """Messages not yet consumed over the assigned partitions."""

    @abc.abstractmethod
    def close(self) -> None:
        """Leave the group and release resources."""


class DeadLetterSink(abc.ABC):
    @abc.abstractmethod
    def send(self, topic: str, value: bytes, key: Optional[bytes], headers: Sequence[Tuple[str, bytes]]) -> None:
        """Deliver one message synchronously; raise when it cannot be delivered."""

    @abc.abstractmethod
    def close(self) -> None:
        """Release resources."""


def compute_lag(end_offsets: Mapping[Any, int], positions: Mapping[Any, int]) -> int:
    """Sum over the assigned partitions of end offset minus consumer position (never negative)."""
    return sum(max(0, int(end) - int(positions[tp])) for tp, end in end_offsets.items() if tp in positions)


# ------------------------------------------------------------------ Kafka


def _kafka_types():
    from kafka.structs import OffsetAndMetadata, TopicPartition  # lazy: not installed on the test host

    def offset(value: int):
        try:
            return OffsetAndMetadata(value, "", -1)
        except TypeError:  # older kafka-python: (offset, metadata)
            return OffsetAndMetadata(value, "")

    return TopicPartition, offset


def _servers(bootstrap_servers: str) -> List[str]:
    return [s.strip() for s in bootstrap_servers.split(",") if s.strip()]


class KafkaMessageSource(MessageSource):
    """kafka-python consumer with manual commits. Connects on the first poll, so a
    broker that is down at start-up only delays the loop."""

    def __init__(self, bootstrap_servers: str, topic: str, group: str,
                 consumer_factory: Optional[Callable[[], Any]] = None, types: Optional[Tuple[Any, Callable]] = None):
        self._bootstrap, self._topic, self._group = bootstrap_servers, topic, group
        self._factory = consumer_factory or self._default_factory
        self._types = types
        self._consumer = None

    def _default_factory(self):
        from kafka import KafkaConsumer  # lazy

        return KafkaConsumer(
            self._topic,
            bootstrap_servers=_servers(self._bootstrap),
            group_id=self._group,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=MAX_POLL_RECORDS,
            key_deserializer=None,
            value_deserializer=None,
        )

    def _ensure(self):
        if self._consumer is None:
            self._consumer = self._factory()
        return self._consumer

    def _kafka_types(self):
        if self._types is None:
            self._types = _kafka_types()
        return self._types

    def poll(self, timeout: float) -> List[Message]:
        batches = self._ensure().poll(timeout_ms=int(timeout * 1000), max_records=MAX_POLL_RECORDS)
        out = []
        for records in batches.values():
            for record in records:
                out.append(Message(record.topic, record.partition, record.offset, record.key, record.value or b""))
        return out

    def commit(self, messages: Sequence[Message]) -> None:
        if not messages:
            return
        topic_partition, offset = self._kafka_types()
        highest: Dict[Tuple[str, int], int] = {}
        for m in messages:
            key = (m.topic, m.partition)
            highest[key] = max(highest.get(key, -1), m.offset)
        self._ensure().commit({topic_partition(t, p): offset(o + 1) for (t, p), o in highest.items()})

    def lag(self) -> int:
        consumer = self._ensure()
        assigned = list(consumer.assignment())
        if not assigned:
            return 0
        ends = consumer.end_offsets(assigned)
        positions = {tp: consumer.position(tp) for tp in assigned}
        return compute_lag(ends, positions)

    def close(self) -> None:
        consumer, self._consumer = self._consumer, None
        if consumer is not None:
            consumer.close()


class KafkaDeadLetterSink(DeadLetterSink):
    """kafka-python producer (acks=all); `send` waits for the broker acknowledgement."""

    def __init__(self, bootstrap_servers: str, producer_factory: Optional[Callable[[], Any]] = None,
                 timeout: float = 10.0):
        self._bootstrap, self._timeout = bootstrap_servers, timeout
        self._factory = producer_factory or self._default_factory
        self._producer = None

    def _default_factory(self):
        from kafka import KafkaProducer  # lazy

        return KafkaProducer(bootstrap_servers=_servers(self._bootstrap), acks="all", retries=5)

    def send(self, topic, value, key, headers):
        if self._producer is None:
            self._producer = self._factory()
        self._producer.send(topic, value=value, key=key, headers=list(headers)).get(timeout=self._timeout)

    def close(self) -> None:
        producer, self._producer = self._producer, None
        if producer is not None:
            producer.close(timeout=5)


def check_kafka(bootstrap_servers: str, timeout: float = 2.0, client_factory: Optional[Callable[..., Any]] = None) -> bool:
    """/ready probe: a cluster metadata request that must succeed within `timeout` seconds."""
    client = None
    try:
        if client_factory is None:
            from kafka import KafkaClient  # lazy

            client_factory = KafkaClient
        ms = int(timeout * 1000)
        client = client_factory(bootstrap_servers=_servers(bootstrap_servers), request_timeout_ms=ms,
                                api_version_auto_timeout_ms=ms)
        future = client.cluster.request_update()
        client.poll(timeout_ms=ms, future=future)
        return bool(future.succeeded() and client.cluster.brokers())
    except Exception as exc:  # noqa: BLE001 - any failure means not ready
        log.warning("redpanda probe failed: %s", type(exc).__name__)
        return False
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass


def cached(check: Callable[[], bool], ttl: float = KAFKA_PROBE_TTL_SECONDS,
           clock: Callable[[], float] = time.monotonic) -> Callable[[], bool]:
    """Reuse the last probe result for `ttl` seconds so frequent /ready calls stay cheap."""
    state: Dict[str, Any] = {"at": None, "value": False}
    lock = threading.Lock()

    def probe() -> bool:
        with lock:
            now = clock()
            if state["at"] is None or now - state["at"] >= ttl:
                state["value"] = bool(check())
                state["at"] = clock()
            return state["value"]

    return probe


# ------------------------------------------------------------------- loop


def _one_line(text: str) -> str:
    return " ".join(str(text).split())[:MAX_ERROR_CHARS]


def _parse_timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def decode_event(value: bytes):
    """Return (event, "") or (None, error message) for the raw message bytes."""
    try:
        obj = json.loads(value.decode("utf-8"))
    except UnicodeDecodeError:
        return None, "message is not valid UTF-8"
    except (ValueError, RecursionError):
        return None, "message is not valid JSON"
    return validate_event(obj)


class InferenceConsumer:
    """Poll, validate, score, insert, commit. `run` loops until `stop` is set."""

    def __init__(self, source: MessageSource, dlq: DeadLetterSink, repository: DecisionRepository, backend,
                 metrics, topic: str, dlq_topic: str, threshold: float,
                 stop: Optional[threading.Event] = None, clock: Callable[[], float] = time.monotonic,
                 poll_timeout: float = POLL_TIMEOUT_SECONDS, lag_interval: float = LAG_INTERVAL_SECONDS,
                 backoff_base: float = BACKOFF_BASE_SECONDS, backoff_max: float = BACKOFF_MAX_SECONDS):
        self.source, self.dlq, self.repository = source, dlq, repository
        self.backend, self.metrics = backend, metrics
        self.topic, self.dlq_topic, self.threshold = topic, dlq_topic, threshold
        self.stop = stop or threading.Event()
        self._clock = clock
        self._poll_timeout, self._lag_interval = poll_timeout, lag_interval
        self._backoff_base, self._backoff_max = backoff_base, backoff_max
        self._last_lag: Optional[float] = None
        self._failures = 0

    # -- control ----------------------------------------------------------
    def delay(self, attempt: int) -> float:
        """Exponential backoff, capped: base * 2**(attempt-1) up to backoff_max."""
        return min(self._backoff_max, self._backoff_base * (2 ** max(0, attempt - 1)))

    def run(self) -> None:
        log.info("consumer started: topic %s, dead-letter topic %s (synthetic data only)", self.topic, self.dlq_topic)
        try:
            while not self.stop.is_set():
                try:
                    self.run_once()
                except Exception as exc:  # noqa: BLE001 - the loop must survive anything
                    self.metrics.inc_error("internal")
                    log.error("consumer iteration failed: %s", type(exc).__name__)
                    self.stop.wait(self._backoff_max)
        finally:
            for closer in (self.source.close, self.dlq.close, self.repository.close):
                try:
                    closer()
                except Exception as exc:  # noqa: BLE001
                    log.warning("consumer cleanup failed: %s", type(exc).__name__)
            log.info("consumer stopped")

    def run_once(self) -> int:
        """One poll cycle. Returns the number of messages handled and committed (or attempted)."""
        try:
            messages = self.source.poll(self._poll_timeout)
        except Exception as exc:  # noqa: BLE001
            self._kafka_failed("poll", exc)
            return 0
        self._failures = 0
        done: List[Message] = []
        try:
            for message in messages:
                if not self._handle(message):
                    break  # stopping: this message was not handled, so it is not committed
                done.append(message)
        finally:
            if done:
                self._commit(done)
        self._refresh_lag()
        return len(done)

    def _kafka_failed(self, what: str, exc: BaseException) -> None:
        self.metrics.inc_error("kafka")
        self._failures += 1
        log.error("kafka %s failed: %s", what, type(exc).__name__)
        self.stop.wait(self.delay(self._failures))

    def _commit(self, done: Sequence[Message]) -> None:
        try:
            self.source.commit(done)
        except Exception as exc:  # noqa: BLE001 - redelivery is safe: the insert is idempotent
            self._kafka_failed("commit", exc)

    def _refresh_lag(self) -> None:
        now = self._clock()
        if self._last_lag is not None and now - self._last_lag < self._lag_interval:
            return
        self._last_lag = now
        try:
            self.metrics.set_lag(self.source.lag())
        except Exception as exc:  # noqa: BLE001
            self.metrics.inc_error("kafka")
            log.warning("consumer lag refresh failed: %s", type(exc).__name__)

    # -- one message ------------------------------------------------------
    def _handle(self, message: Message) -> bool:
        """True when the message is fully handled (inserted, duplicate or dead-lettered)."""
        event, error = decode_event(message.value)
        if event is None:
            self.metrics.inc_error("validation")
            handled = self._dead_letter(message, error)
        else:
            handled = self._process(message, event)
        if handled:
            self.metrics.inc_consumed()
        return handled

    def _process(self, message: Message, event) -> bool:
        try:
            row = [getattr(event.features, name) for name in FEATURE_NAMES] + [event.amount]
            started = time.perf_counter()
            score = float(self.backend.predict_proba([row])[0])
            if not 0.0 <= score <= 1.0:  # also false for NaN
                raise ValueError("score outside [0, 1]")
            elapsed = time.perf_counter() - started
            decision = "fraud" if score >= self.threshold else "legit"
            version = self.backend.version
        except Exception as exc:  # noqa: BLE001
            self.metrics.inc_error("model")
            log.error("scoring failed for offset %s: %s", message.offset, type(exc).__name__)
            return self._dead_letter(message, "scoring failed: %s" % type(exc).__name__)
        self.metrics.observe_inference(version, decision, elapsed)
        record = DecisionRecord(
            transaction_id=event.transaction_id,
            event_id=event.event_id,
            features_ref="kafka:%s:%d:%d" % (message.topic, message.partition, message.offset),
            fraud_score=score,
            decision=decision,
            model_version=version,
            label=event.label,
            event_timestamp=_parse_timestamp(event.event_timestamp),
        )
        return self._store(message, record)

    def _store(self, message: Message, record: DecisionRecord) -> bool:
        attempt = 0
        while not self.stop.is_set():
            started = time.perf_counter()
            try:
                inserted = self.repository.insert_decision(record)
            except Exception as exc:  # noqa: BLE001
                self.metrics.observe_db_write(time.perf_counter() - started)
                self.metrics.inc_error("db")
                if isinstance(exc, DbError) and exc.permanent:
                    log.error("database rejected offset %s: %s", message.offset, exc)
                    return self._dead_letter(message, "database rejected the decision: %s" % exc)
                attempt += 1
                wait = self.delay(attempt)
                log.error("database write failed (attempt %d, retry in %.1fs): %s", attempt, wait,
                          exc if isinstance(exc, DbError) else type(exc).__name__)
                self.stop.wait(wait)
                continue
            self.metrics.observe_db_write(time.perf_counter() - started)
            if not inserted:
                log.info("duplicate transaction at offset %s ignored", message.offset)
            return True
        return False

    def _dead_letter(self, message: Message, error: str) -> bool:
        headers = [("error", _one_line(error).encode("utf-8")), ("original_topic", message.topic.encode("utf-8"))]
        attempt = 0
        while not self.stop.is_set():
            try:
                self.dlq.send(self.dlq_topic, message.value, message.key, headers)
                return True
            except Exception as exc:  # noqa: BLE001
                self.metrics.inc_error("kafka")
                attempt += 1
                log.error("dead-letter delivery failed (attempt %d): %s", attempt, type(exc).__name__)
                self.stop.wait(self.delay(attempt))
        return False


class ConsumerRunner:
    """Runs an InferenceConsumer in a background thread (started by the app lifespan)."""

    def __init__(self, consumer: InferenceConsumer):
        self.consumer = consumer
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self.consumer.run, name="inference-consumer", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        self.consumer.stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                log.warning("consumer thread did not stop within %.0fs", timeout)

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()


def build_consumer(config, backend, metrics) -> ConsumerRunner:
    """Wire the Kafka source, dead-letter producer and PostgreSQL repository from the configuration.
    Nothing connects until the thread runs."""
    consumer = InferenceConsumer(
        source=KafkaMessageSource(config.kafka_bootstrap_servers, config.topic, config.consumer_group),
        dlq=KafkaDeadLetterSink(config.kafka_bootstrap_servers),
        repository=PostgresDecisionRepository.from_config(config),
        backend=backend,
        metrics=metrics,
        topic=config.topic,
        dlq_topic=config.dlq_topic,
        threshold=config.fraud_threshold,
    )
    return ConsumerRunner(consumer)
