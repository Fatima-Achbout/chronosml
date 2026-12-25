"""Read-only queries on the `decisions` table (CONTRACT section 6).

Each query opens a short connection whose transactions are read-only, so this service cannot change
a decision even by mistake. Values are always sent as parameters, never written into the SQL text.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

PERIODS = {"5m": 300, "15m": 900, "1h": 3600, "24h": 86400, "7d": 604800}
REVIEW_SCORE = 0.1  # accepted transactions from this score deserve a look; chosen in data/KAGGLE.md
OUTCOMES = {
    "fraud": "decision = 'fraud'",
    "review": "decision = 'legit' AND fraud_score >= %s" % REVIEW_SCORE,
    "legit": "decision = 'legit'",
    "missed": "decision = 'legit' AND label = 1",
    "false_alarm": "decision = 'fraud' AND label = 0",
}
COLUMNS = ("transaction_id", "event_id", "features_ref", "fraud_score", "decision", "model_version", "label",
           "event_timestamp", "created_at")
_SELECT = "SELECT " + ", ".join(COLUMNS) + " FROM decisions"
_CURSOR = re.compile(r"^(\d{1,17})_([0-9a-f]{32})$")
_HEX = re.compile(r"^[0-9a-f]{1,32}$")
MAX_FLAGGED = 300
MAX_SAMPLED = 600
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SCORE_BINS = 20  # each bin covers 0.05
STEPS = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 21600)
MAX_BUCKETS = 48
COUNTS = ("total", "flagged", "labelled", "caught", "false_alarms", "missed", "review", "review_frauds")


class StoreError(Exception):
    """PostgreSQL did not answer. `slow` is True when the query was stopped by its time limit."""

    def __init__(self, message: str, slow: bool = False):
        super().__init__(message)
        self.slow = slow


class FilterError(ValueError):
    """A filter of the request is not valid."""


def id_range(prefix: str) -> Tuple[str, str]:
    """First and last UUID that start with `prefix`, so the search uses the primary key."""
    digits = prefix.strip().lower().replace("-", "")
    if not _HEX.match(digits):
        raise FilterError("q must be the start of a transaction ID (digits and letters a to f)")
    return str(uuid.UUID(digits.ljust(32, "0"))), str(uuid.UUID(digits.ljust(32, "f")))


def encode_cursor(created_at: datetime, transaction_id: Any) -> str:
    micros = (created_at - EPOCH) // timedelta(microseconds=1)
    return "%d_%s" % (micros, uuid.UUID(str(transaction_id)).hex)


def decode_cursor(value: str) -> Tuple[datetime, str]:
    match = _CURSOR.match(value)
    if not match:
        raise FilterError("before is not a valid page marker")
    return EPOCH + timedelta(microseconds=int(match.group(1))), str(uuid.UUID(match.group(2)))


def build_filter(period: str, outcome: str = "all", q: str = "", min_score: float = 0.0,
                 before: str = "") -> Tuple[str, Dict[str, Any]]:
    """WHERE clause and its parameters."""
    if period not in PERIODS:
        raise FilterError("period must be one of " + ", ".join(PERIODS))
    clauses = ["created_at > now() - make_interval(secs => %(seconds)s)"]
    params: Dict[str, Any] = {"seconds": PERIODS[period]}
    if outcome != "all":
        if outcome not in OUTCOMES:
            raise FilterError("outcome must be one of all, " + ", ".join(OUTCOMES))
        clauses.append(OUTCOMES[outcome])
    if q.strip():
        params["id_first"], params["id_last"] = id_range(q)
        clauses.append("transaction_id BETWEEN %(id_first)s AND %(id_last)s")
    if min_score > 0:
        params["min_score"] = min_score
        clauses.append("fraud_score >= %(min_score)s")
    if before:
        params["before_at"], params["before_id"] = decode_cursor(before)
        clauses.append("(created_at, transaction_id) < (%(before_at)s, %(before_id)s)")
    return " WHERE " + " AND ".join(clauses), params


def _iso(value: datetime) -> str:
    value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (value.microsecond // 1000)


def as_decision(row) -> Dict[str, Any]:
    item = dict(zip(COLUMNS, row))
    for name in ("transaction_id", "event_id"):
        item[name] = str(item[name])
    for name in ("event_timestamp", "created_at"):
        item[name] = _iso(item[name])
    return item


def _psycopg_connect(**kwargs):
    import psycopg  # lazy: only needed when a database is used

    return psycopg.connect(**kwargs)


class DecisionStore:
    def __init__(self, config, connect: Optional[Callable[..., Any]] = None):
        self._config = config
        self._connect = connect or _psycopg_connect

    def _query(self, sql: str, params: Optional[Dict[str, Any]] = None, timeout: float = 4.0) -> List[tuple]:
        cfg = self._config
        try:
            conn = self._connect(
                host=cfg.postgres_host, port=cfg.postgres_port, user=cfg.postgres_user,
                password=cfg.postgres_password, dbname=cfg.postgres_db, connect_timeout=3,
                options="-c default_transaction_read_only=on -c statement_timeout=%d" % int(timeout * 1000),
            )
            try:
                with conn.cursor() as cur:
                    cur.execute(sql, params or {})
                    return cur.fetchall()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - reported without the SQL text, values or credentials
            state = getattr(exc, "sqlstate", None)
            detail = type(exc).__name__ + (" (SQLSTATE %s)" % state if state else "")
            raise StoreError("database query failed: " + detail, slow=state == "57014") from None

    def ping(self) -> bool:
        return self._query("SELECT 1", timeout=2.0) == [(1,)]

    def live(self, period: str) -> Dict[str, Any]:
        """Totals of the period, its flagged transactions and an even sample of the others."""
        where, params = build_filter(period)
        total, flagged = self._query(
            "SELECT count(*), count(*) FILTER (WHERE decision = 'fraud') FROM decisions" + where, params)[0]
        alerts = self._query(
            _SELECT + where + " AND decision = 'fraud' ORDER BY created_at DESC, transaction_id DESC LIMIT %(limit)s",
            dict(params, limit=MAX_FLAGGED))
        # Transaction IDs are random, so their hash picks an even sample over the whole period.
        step = max(1, -(-(total - flagged) // MAX_SAMPLED))
        others = self._query(
            _SELECT + where + " AND decision = 'legit' AND abs(hashtext(transaction_id::text)::bigint) %% %(step)s = 0"
            " ORDER BY created_at DESC LIMIT %(limit)s", dict(params, step=step, limit=2 * MAX_SAMPLED))
        return {
            "total": total,
            "flagged": flagged,
            "sample_step": step,
            "alerts": [as_decision(r) for r in alerts],
            "others": [[_iso(r[8]), round(r[3], 4)] for r in others],
        }

    def decisions(self, period: str, outcome: str = "all", q: str = "", min_score: float = 0.0,
                  before: str = "", limit: int = 50) -> Dict[str, Any]:
        where, params = build_filter(period, outcome, q, min_score, before)
        rows = self._query(
            _SELECT + where + " ORDER BY created_at DESC, transaction_id DESC LIMIT %(limit)s",
            dict(params, limit=limit + 1), timeout=8.0)
        page = rows[:limit]
        cursor = encode_cursor(page[-1][8], page[-1][0]) if len(rows) > limit else None
        return {"items": [as_decision(r) for r in page], "next": cursor}

    def versions(self, period: str) -> List[Dict[str, Any]]:
        """Results of each model version. Precision and recall use the labelled transactions only."""
        where, params = build_filter(period)
        rows = self._query(
            "SELECT model_version, count(*), count(*) FILTER (WHERE decision = 'fraud'), count(label),"
            " count(*) FILTER (WHERE decision = 'fraud' AND label = 1),"
            " count(*) FILTER (WHERE decision = 'fraud' AND label = 0),"
            " count(*) FILTER (WHERE decision = 'legit' AND label = 1), max(created_at),"
            " count(*) FILTER (WHERE decision = 'legit' AND fraud_score >= %(review)s),"
            " count(*) FILTER (WHERE decision = 'legit' AND fraud_score >= %(review)s AND label = 1)"
            " FROM decisions" + where + " GROUP BY model_version ORDER BY max(created_at) DESC", dict(params, review=REVIEW_SCORE), timeout=8.0)
        result = []
        for version, total, flagged, labelled, caught, false_alarms, missed, last, review, review_frauds in rows:
            result.append({
                "model_version": version, "total": total, "flagged": flagged, "labelled": labelled,
                "caught": caught, "false_alarms": false_alarms, "missed": missed, "last_decision": _iso(last),
                "precision": caught / (caught + false_alarms) if caught + false_alarms else None,
                "recall": caught / (caught + missed) if caught + missed else None,
                "review": review,
                "recall_with_review": (caught + review_frauds) / (caught + missed) if caught + missed else None,
            })
        return result

    def stats(self, period: str, now: Optional[float] = None) -> Dict[str, Any]:
        """Counts over time, by model version and by score, for the charts. One scan of the period gives them all."""
        now = datetime.now(timezone.utc).timestamp() if now is None else now
        where, params = build_filter(period)
        first = self._query("SELECT min(created_at) FROM decisions" + where, params)[0][0]
        # A platform started ten minutes ago gets ten minutes of bars, even on the view of 24 hours.
        start = now - PERIODS[period] if first is None else max(now - PERIODS[period], min(now, first.timestamp()))
        step = next((s for s in STEPS if (now - start) / s <= MAX_BUCKETS - 1), STEPS[-1])
        origin = int(start // step) * step
        size = int((now - origin) // step) + 1
        rows = [] if first is None else self._query(
            "SELECT floor(extract(epoch FROM created_at) / %(step)s)::bigint, model_version,"
            " least(width_bucket(fraud_score, 0, 1, %(bins)s), %(bins)s), decision, label, fraud_score >= %(review)s,"
            " count(*), sum(extract(epoch FROM created_at - event_timestamp))::float8"
            " FROM decisions" + where + " GROUP BY 1, 2, 3, 4, 5, 6",
            dict(params, step=step, bins=SCORE_BINS, review=REVIEW_SCORE), timeout=8.0)
        buckets = {name: [0] * size for name in COUNTS}
        versions: Dict[str, List[int]] = {}
        scores = {name: [0] * SCORE_BINS for name in ("legit", "fraud", "unknown")}
        delay = 0.0
        for slot, version, score_bin, decision, label, high, count, waited in rows:
            k = min(size - 1, max(0, slot - origin // step))
            flagged, fraud = decision == "fraud", label == 1
            found = {"total": True, "flagged": flagged, "labelled": label is not None, "caught": flagged and fraud,
                     "false_alarms": flagged and label == 0, "missed": not flagged and fraud,
                     "review": not flagged and high, "review_frauds": not flagged and high and fraud}
            for name, counted in found.items():
                buckets[name][k] += count if counted else 0
            versions.setdefault(version, [0] * size)[k] += count
            scores["unknown" if label is None else "fraud" if fraud else "legit"][score_bin - 1] += count
            delay += max(0.0, waited or 0.0)
        totals = {name: sum(values) for name, values in buckets.items()}
        return {"now": now, "from": origin, "step": step, "buckets": buckets, "versions": versions, "scores": scores,
                "totals": totals, "delay": delay / totals["total"] if totals["total"] else None}
