"""Repository layer for the `decisions` table (CONTRACT section 6).

Writes use one parameterised statement, `INSERT ... ON CONFLICT (transaction_id) DO
NOTHING`, so a redelivered Kafka message never creates a second row. psycopg 3 is
imported lazily and the connection factory is injectable, so the logic runs on the
host with fakes. Data is SYNTHETIC (demonstration only).
"""
import abc
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("inference-api")

# Only %(name)s placeholders: psycopg sends the values separately from the SQL text.
INSERT_DECISION_SQL = (
    "INSERT INTO decisions "
    "(transaction_id, event_id, features_ref, fraud_score, decision, model_version, label, event_timestamp) "
    "VALUES (%(transaction_id)s, %(event_id)s, %(features_ref)s, %(fraud_score)s, %(decision)s, "
    "%(model_version)s, %(label)s, %(event_timestamp)s) "
    "ON CONFLICT (transaction_id) DO NOTHING"
)
PING_SQL = "SELECT 1"
CONNECT_TIMEOUT_SECONDS = 5


class DbError(Exception):
    """A database write failed.

    `permanent` is True for errors a retry cannot fix (constraint or data errors);
    False for connection and server errors. The message never contains values.
    """

    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class DecisionRecord:
    transaction_id: str
    event_id: str
    features_ref: str  # 'kafka:<topic>:<partition>:<offset>'
    fraud_score: float
    decision: str
    model_version: str
    label: Optional[int]
    event_timestamp: datetime  # timezone aware (UTC)

    def params(self) -> Dict[str, Any]:
        return {
            "transaction_id": self.transaction_id,
            "event_id": self.event_id,
            "features_ref": self.features_ref,
            "fraud_score": self.fraud_score,
            "decision": self.decision,
            "model_version": self.model_version,
            "label": self.label,
            "event_timestamp": self.event_timestamp,
        }


class DecisionRepository(abc.ABC):
    @abc.abstractmethod
    def insert_decision(self, record: DecisionRecord) -> bool:
        """Insert one decision. True when a row was written, False when the
        transaction_id already existed. Raises DbError on failure."""

    @abc.abstractmethod
    def close(self) -> None:
        """Release the connection."""


def connect_kwargs(config) -> Dict[str, Any]:
    """Keyword arguments for psycopg.connect (no connection string, so no quoting issues)."""
    return {
        "host": config.postgres_host,
        "port": config.postgres_port,
        "user": config.postgres_user,
        "password": config.postgres_password,
        "dbname": config.postgres_db,
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
    }


def _psycopg_connect(**kwargs):
    import psycopg  # lazy: only needed when a database is used

    return psycopg.connect(**kwargs)


def _describe(exc: BaseException) -> str:
    """Class name and SQLSTATE only: no SQL text, no values, no credentials."""
    state = getattr(exc, "sqlstate", None)
    return "%s%s" % (type(exc).__name__, " (SQLSTATE %s)" % state if state else "")


def _is_permanent(exc: BaseException) -> bool:
    try:
        import psycopg
    except ImportError:  # pragma: no cover - psycopg is a runtime requirement
        return False
    return isinstance(exc, (psycopg.IntegrityError, psycopg.DataError))


class PostgresDecisionRepository(DecisionRepository):
    """Single-connection repository, used by the consumer thread only.

    The connection is opened on first use and reopened after a connection failure.
    """

    def __init__(self, connect: Callable[[], Any]):
        self._connect = connect
        self._conn = None

    @classmethod
    def from_config(cls, config, connect: Optional[Callable[..., Any]] = None) -> "PostgresDecisionRepository":
        kwargs = connect_kwargs(config)
        opener = connect or _psycopg_connect
        return cls(lambda: opener(**kwargs))

    def insert_decision(self, record: DecisionRecord) -> bool:
        try:
            if self._conn is None:
                self._conn = self._connect()
            with self._conn.cursor() as cur:
                cur.execute(INSERT_DECISION_SQL, record.params())
                inserted = cur.rowcount == 1
            self._conn.commit()
            return inserted
        except Exception as exc:  # noqa: BLE001 - classified below
            permanent = _is_permanent(exc)
            self._reset(keep=permanent)
            raise DbError("database write failed: " + _describe(exc), permanent=permanent) from None

    def _reset(self, keep: bool) -> None:
        conn = self._conn
        if conn is None:
            return
        try:
            conn.rollback()
            if keep:
                return
        except Exception:  # noqa: BLE001 - a broken connection is dropped below
            pass
        self._conn = None
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def ping_postgres(config, timeout: float = 2.0, connect: Optional[Callable[..., Any]] = None) -> bool:
    """/ready probe: open a short-lived connection and run `SELECT 1` within `timeout` seconds."""
    kwargs = connect_kwargs(config)
    kwargs["connect_timeout"] = max(1, int(round(timeout)))
    kwargs["options"] = "-c statement_timeout=%d" % int(timeout * 1000)
    try:
        conn = (connect or _psycopg_connect)(**kwargs)
        try:
            with conn.cursor() as cur:
                cur.execute(PING_SQL)
                row = cur.fetchone()
            return row is not None and row[0] == 1
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - any failure means not ready
        log.warning("postgres probe failed: %s", _describe(exc))
        return False
