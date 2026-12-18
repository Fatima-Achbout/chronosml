"""Dependency probes for GET /ready (CONTRACT section 2). Standard library only."""
import socket
from dataclasses import dataclass
from typing import Callable


def tcp_reachable(address: str, default_port: int = 0, timeout: float = 2.0) -> bool:
    """True when a TCP connection to any `host[:port]` of a comma separated list works."""
    for item in address.split(","):
        host, sep, port = item.strip().rpartition(":")
        if not sep:
            host, port = item.strip(), str(default_port)
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except (OSError, ValueError):
            continue
    return False


@dataclass(frozen=True)
class Probes:
    """Injectable dependency checks. Each returns True when the dependency is reachable."""

    postgres: Callable[[], bool]
    redpanda: Callable[[], bool]


PROBE_TIMEOUT_SECONDS = 2.0


def service_probes(config, timeout: float = PROBE_TIMEOUT_SECONDS) -> Probes:
    """Production probes: PostgreSQL `SELECT 1` and a Redpanda metadata request, both with a timeout.

    The database and Kafka clients are imported lazily by the probe functions.
    """

    def postgres() -> bool:
        from .db import ping_postgres

        return ping_postgres(config, timeout)

    def redpanda() -> bool:
        from .consumer import check_kafka

        return check_kafka(config.kafka_bootstrap_servers, timeout)

    from .consumer import cached

    return Probes(postgres=postgres, redpanda=cached(redpanda))


def tcp_probes(config) -> Probes:
    """Default probes: a TCP connect to PostgreSQL and to the Kafka bootstrap servers."""
    return Probes(
        postgres=lambda: tcp_reachable("%s:%d" % (config.postgres_host, config.postgres_port)),
        redpanda=lambda: tcp_reachable(config.kafka_bootstrap_servers, 9092),
    )
