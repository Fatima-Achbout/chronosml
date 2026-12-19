"""Load the reference and current windows as numpy columns (stdlib and numpy only; host testable).

A table is a dict {column name: float64 array}. Missing, empty or unparseable cells become NaN.
Data is SYNTHETIC.
"""
import csv
import json
import math

import numpy as np

FEATURES = ["Time"] + ["V%d" % i for i in range(1, 29)]


class InputError(Exception):
    """The input cannot be read at all (missing file, no rows, no header)."""


class Table:
    def __init__(self, columns, n_rows, n_malformed=0, n_lines=None):
        self.columns = columns
        self.n_rows = n_rows
        self.n_malformed = n_malformed
        self.n_lines = n_lines if n_lines is not None else n_rows + n_malformed

    def take(self, index):
        """Return a new Table with the rows at `index` (array of positions)."""
        return Table({k: v[index] for k, v in self.columns.items()}, len(index),
                     self.n_malformed, self.n_lines)


def _to_float(value):
    if value is None:
        return math.nan
    if isinstance(value, bool):
        return math.nan
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return math.nan
    try:
        return float(text)
    except ValueError:
        return math.nan


def read_csv(path):
    try:
        with open(path, newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if not header:
                raise InputError("%s: empty file or no header" % path)
            header = [h.strip() for h in header]
            data = {name: [] for name in header}
            for row in reader:
                if not row:
                    continue
                for pos, name in enumerate(header):
                    data[name].append(_to_float(row[pos]) if pos < len(row) else math.nan)
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (path, exc)) from exc
    except UnicodeDecodeError as exc:
        raise InputError("%s is not UTF-8 text: %s" % (path, exc)) from exc
    n_rows = len(data[header[0]])
    return Table({k: np.asarray(v, dtype=np.float64) for k, v in data.items()}, n_rows)


def records_to_table(records, n_malformed=0):
    """Build a Table from transaction events (dicts, CONTRACT section 5); None = malformed record.

    Columns: Time and V1..V28 from `features`, Amount from `amount`, Class from `label` (NaN when
    label_available is false). A column that no record carries is absent (schema mismatch).
    """
    rows = []
    for record in records:
        if record is None:
            n_malformed += 1
            continue
        if not isinstance(record, dict):
            n_malformed += 1
            continue
        flat = {}
        features = record.get("features")
        if isinstance(features, dict):
            for key, value in features.items():
                flat[str(key)] = _to_float(value)
        if "amount" in record:
            flat["Amount"] = _to_float(record["amount"])
        if record.get("label_available") is True and "label" in record:
            flat["Class"] = _to_float(record["label"])
        elif "Class" not in flat:
            flat["__unlabelled__"] = math.nan
        rows.append(flat)
    names = []
    for flat in rows:
        for key in flat:
            if key != "__unlabelled__" and key not in names:
                names.append(key)
    if any("__unlabelled__" in flat for flat in rows) and "Class" not in names:
        # No row is labelled: keep the column so that the schema check passes and label rules skip.
        names.append("Class")
    columns = {
        name: np.asarray([flat.get(name, math.nan) for flat in rows], dtype=np.float64)
        for name in names
    }
    return Table(columns, len(rows), n_malformed, len(rows) + n_malformed)


def read_events(path):
    """Read a JSONL file of transaction events."""
    records = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except ValueError:
                    records.append(None)
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (path, exc)) from exc
    except UnicodeDecodeError as exc:
        raise InputError("%s is not UTF-8 text: %s" % (path, exc)) from exc
    return records_to_table(records)


def read_table(path):
    """CSV (header row) or events JSONL, chosen by the file extension."""
    lowered = str(path).lower()
    if lowered.endswith((".jsonl", ".ndjson", ".json")):
        table = read_events(path)
    else:
        table = read_csv(path)
    if table.n_rows == 0 and table.n_malformed == 0:
        raise InputError("%s has no data rows" % path)
    return table


def read_kafka_events(bootstrap, topic, n, timeout_s=30.0, consumer_factory=None):
    """Return a Table of the last `n` events of a Kafka topic (kafka-python imported lazily).

    `consumer_factory(bootstrap)` may inject a client (tests). Records are ordered by their offset
    within each partition and by event_timestamp across partitions.
    """
    if consumer_factory is None:
        try:
            from kafka import KafkaConsumer  # lazy: only needed with --from-kafka
        except ImportError as exc:
            raise InputError("--from-kafka needs the kafka-python package: %s" % exc) from exc

        def consumer_factory(servers):
            return KafkaConsumer(bootstrap_servers=servers.split(","), enable_auto_commit=False,
                                 group_id=None, consumer_timeout_ms=1000)
    import time

    try:
        consumer = consumer_factory(bootstrap)
    except Exception as exc:  # noqa: BLE001 - any client error is an input error
        raise InputError("cannot connect to Kafka %s: %s" % (bootstrap, exc)) from exc
    try:
        partitions = consumer.partitions_for_topic(topic)
        if not partitions:
            raise InputError("topic %s not found on %s" % (topic, bootstrap))
        from_kafka_partition = _topic_partition()
        tps = [from_kafka_partition(topic, p) for p in sorted(partitions)]
        consumer.assign(tps)
        ends = consumer.end_offsets(tps)
        begins = consumer.beginning_offsets(tps)
        wanted = {}
        for tp in tps:
            start = max(begins[tp], ends[tp] - n)
            wanted[tp] = ends[tp]
            consumer.seek(tp, start)
        raw = []
        pending = {tp for tp in tps if consumer.position(tp) < wanted[tp]}
        deadline = time.monotonic() + timeout_s
        while pending and time.monotonic() < deadline:
            batch = consumer.poll(timeout_ms=500)
            for tp, messages in batch.items():
                for message in messages:
                    if message.offset < wanted[tp]:
                        raw.append(message.value)
            pending = {tp for tp in pending if consumer.position(tp) < wanted[tp]}
        if pending:
            raise InputError("timeout reading the last %d events of %s" % (n, topic))
    finally:
        consumer.close()
    records = []
    for value in raw:
        try:
            records.append(json.loads(value.decode("utf-8") if isinstance(value, bytes) else value))
        except (ValueError, UnicodeDecodeError):
            records.append(None)
    records.sort(key=lambda r: r.get("event_timestamp", "") if isinstance(r, dict) else "")
    return records_to_table(records)


def _topic_partition():
    try:
        from kafka import TopicPartition
        return TopicPartition
    except ImportError:  # tests inject a fake consumer; use a plain tuple key then
        return lambda topic, partition: (topic, partition)


def tail(table, n):
    """The last `n` rows (the current window)."""
    if table.n_rows <= n:
        return table
    return table.take(np.arange(table.n_rows - n, table.n_rows))


def sample(table, n, seed):
    """A seeded random sample of `n` rows without replacement, in file order (the reference window)."""
    if table.n_rows <= n:
        return table
    rng = np.random.default_rng(seed)
    return table.take(np.sort(rng.choice(table.n_rows, size=n, replace=False)))
