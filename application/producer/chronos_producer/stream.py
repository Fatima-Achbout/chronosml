"""Publishing loops: rate limited dataset stream, one-shot JSONL replay, worker with reconnect."""
import json
import logging
import random
import threading
from datetime import datetime
from typing import Callable, Iterable, Mapping, Optional, Tuple

from .dataset import DatasetError, iter_rows
from .events import EventError, build_event
from .metrics import Metrics
from .profiles import PROFILE_NORMAL, SOURCES, transform_for
from .publisher import Publisher
from .rate import RateSchedule, ScheduledBucket, TokenBucket

log = logging.getLogger("producer")

CONNECT_RETRY_SECONDS = 2.0
DATASET_RETRY_SECONDS = 5.0


def encode_event(event: Mapping[str, object]) -> bytes:
    return json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _send(publisher: Publisher, metrics: Metrics, topic: str, key: Optional[str], value: bytes,
          counter: Optional[list] = None) -> None:
    def delivered() -> None:
        metrics.inc_published(topic)

    def failed(exc: BaseException) -> None:
        metrics.inc_error("kafka")
        if counter is not None:
            counter.append(1)
        log.error("delivery failed: %s", type(exc).__name__)

    try:
        publisher.send(topic, key, value, delivered, failed)
    except Exception as exc:  # noqa: BLE001 - any client failure is a kafka error
        failed(exc)


def stream(
    rows: Iterable[Mapping[str, str]],
    publisher: Publisher,
    metrics: Metrics,
    topic: str,
    bucket: TokenBucket,
    stop: threading.Event,
    rng: Optional[random.Random] = None,
    now: Optional[Callable[[], datetime]] = None,
    sleep: Optional[Callable[[float], object]] = None,
    transform: Optional[Callable[[Mapping[str, str]], Mapping[str, str]]] = None,
    source: str = "dataset",
) -> int:
    """Publish the events of `rows` at the bucket rate until `rows` ends or `stop` is set.

    `transform` (profile drift-injection) is applied to each row before the event is built and
    `source` is the event source. Invalid rows increment chronosml_errors_total{type="validation"}
    and are skipped. Returns the number of events handed to the publisher.
    """
    sleep = sleep or stop.wait
    sent = 0
    for row in rows:
        if stop.is_set():
            break
        try:
            event = build_event(transform(row) if transform else row, rng, now, source)
        except EventError as exc:
            metrics.inc_error("validation")
            log.warning("skipping invalid dataset row: %s", exc)
            continue
        bucket.acquire(sleep)
        if stop.is_set():
            break
        _send(publisher, metrics, topic, str(event["transaction_id"]), encode_event(event))
        sent += 1
    return sent


def publish_jsonl(path: str, publisher: Publisher, metrics: Metrics, topic: str,
                  timeout: float = 30.0) -> Tuple[int, int]:
    """Publish every non-blank line of `path` verbatim once. Returns (lines, failures).

    The key is the transaction_id of the line, or an empty string when the line has none.
    Invalid events are published too (used to exercise the dead-letter path).
    """
    failures: list = []
    lines = 0
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            key = ""
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and isinstance(obj.get("transaction_id"), str):
                    key = obj["transaction_id"]
            except ValueError:
                pass
            _send(publisher, metrics, topic, key, line.encode("utf-8"), failures)
            lines += 1
    publisher.flush(timeout=timeout)
    log.info("published %d line(s) verbatim, %d failed", lines, len(failures))
    return lines, len(failures)


def run_worker(
    bootstrap_servers: str,
    topic: str,
    dataset_path: str,
    rate_eps: float,
    metrics: Metrics,
    stop: threading.Event,
    publisher_factory: Callable[[str], Publisher],
    rng: Optional[random.Random] = None,
    profile: str = PROFILE_NORMAL,
    schedule: Optional[RateSchedule] = None,
) -> None:
    """Connect (retrying), then stream the dataset in a loop until `stop` is set."""
    transform = transform_for(profile)
    source = SOURCES[profile]
    while not stop.is_set():
        try:
            publisher = publisher_factory(bootstrap_servers)
        except Exception as exc:  # noqa: BLE001
            metrics.inc_error("kafka")
            log.error("cannot connect to the broker: %s", type(exc).__name__)
            stop.wait(CONNECT_RETRY_SECONDS)
            continue
        try:
            log.info("streaming to topic %s at %s events/s (profile %s%s)", topic, rate_eps, profile,
                     ", rate schedule" if schedule else "")
            bucket = ScheduledBucket(schedule, rate_eps) if schedule else TokenBucket(rate_eps)
            stream(iter_rows(dataset_path, loop=True), publisher, metrics, topic,
                   bucket, stop, rng, transform=transform, source=source)
        except DatasetError as exc:
            metrics.inc_error("internal")
            log.error("dataset error: %s", exc)
            stop.wait(DATASET_RETRY_SECONDS)
        finally:
            try:
                publisher.flush(timeout=10)
            except Exception as exc:  # noqa: BLE001
                log.error("flush failed: %s", type(exc).__name__)
            publisher.close()
