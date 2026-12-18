"""Publisher interface and the Kafka implementation (client imported lazily)."""
import abc
import socket
from typing import Callable, Optional

OnDelivered = Callable[[], None]
OnFailed = Callable[[BaseException], None]


class Publisher(abc.ABC):
    """Asynchronous publisher: delivery is reported through the callbacks."""

    @abc.abstractmethod
    def send(self, topic: str, key: Optional[str], value: bytes,
             on_delivered: OnDelivered, on_failed: OnFailed) -> None:
        """Queue one message. Exactly one callback fires per message."""

    @abc.abstractmethod
    def flush(self, timeout: float = 30.0) -> None:
        """Wait until queued messages are delivered or failed."""

    @abc.abstractmethod
    def close(self) -> None:
        """Release resources."""


def tcp_reachable(bootstrap_servers: str, timeout: float = 2.0) -> bool:
    """True if any host:port of the comma separated list accepts a TCP connection."""
    for server in bootstrap_servers.split(","):
        host, _, port = server.strip().rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except (OSError, ValueError):
            continue
    return False


class KafkaPublisher(Publisher):
    """kafka-python producer: key transaction_id, acks=all, values are bytes (JSON UTF-8)."""

    def __init__(self, bootstrap_servers: str):
        from kafka import KafkaProducer  # lazy: not installed on the test host

        self._producer = KafkaProducer(
            bootstrap_servers=[s.strip() for s in bootstrap_servers.split(",") if s.strip()],
            acks="all",
            retries=5,
            linger_ms=5,
            key_serializer=lambda key: key.encode("utf-8") if key is not None else None,
            value_serializer=lambda value: value,
        )

    def send(self, topic, key, value, on_delivered, on_failed):
        future = self._producer.send(topic, key=key, value=value)
        future.add_callback(lambda _metadata: on_delivered())
        future.add_errback(on_failed)

    def flush(self, timeout=30.0):
        self._producer.flush(timeout=timeout)

    def close(self):
        self._producer.close(timeout=10)
