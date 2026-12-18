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


def tcp_probes(config) -> Probes:
    """Default probes: a TCP connect to PostgreSQL and to the Kafka bootstrap servers."""
    return Probes(
        postgres=lambda: tcp_reachable("%s:%d" % (config.postgres_host, config.postgres_port)),
        redpanda=lambda: tcp_reachable(config.kafka_bootstrap_servers, 9092),
    )
