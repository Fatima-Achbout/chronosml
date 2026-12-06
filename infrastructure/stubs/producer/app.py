# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""Producer STUB: publishes dataset rows (or JSONL events) to Kafka/Redpanda.

HTTP on 8001: /health, /ready, /metrics. No ML, no real banking data.
"""
import argparse
import csv
import json
import logging
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import producer_core as core

PORT = 8001
log = logging.getLogger("producer")


class State:
    def __init__(self, bootstrap, topic):
        self.bootstrap = bootstrap
        self.topic = topic
        self.lock = threading.Lock()
        self.published = {topic: 0}
        self.errors = {}

    def inc_published(self):
        with self.lock:
            self.published[self.topic] += 1

    def inc_error(self, etype):
        with self.lock:
            self.errors[etype] = self.errors.get(etype, 0) + 1

    def metrics(self):
        with self.lock:
            return core.render_metrics(dict(self.published), dict(self.errors))

    def broker_reachable(self):
        for server in self.bootstrap.split(","):
            host, _, port = server.strip().rpartition(":")
            try:
                with socket.create_connection((host, int(port)), timeout=2):
                    return True
            except (OSError, ValueError):
                continue
        return False


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                self._send(200, json.dumps({"status": "ok"}))
            elif path == "/ready":
                if state.broker_reachable():
                    self._send(200, json.dumps({"status": "ready", "checks": {"redpanda": "ok"}}))
                else:
                    self._send(503, json.dumps({"status": "not_ready", "checks": {"redpanda": "fail"}}))
            elif path == "/metrics":
                self._send(200, state.metrics(), "text/plain; version=0.0.4; charset=utf-8")
            else:
                self._send(404, json.dumps({"error": {"code": "not_found", "message": "unknown path", "request_id": "-"}}))

        def log_message(self, fmt, *args):
            log.debug("http " + fmt, *args)

    return Handler


def start_http(state):
    server = ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("http server listening on port %d", PORT)
    return server


def make_kafka_producer(bootstrap):
    from kafka import KafkaProducer

    return KafkaProducer(
        bootstrap_servers=[s.strip() for s in bootstrap.split(",")],
        key_serializer=lambda k: k.encode("utf-8"),
        value_serializer=lambda v: v if isinstance(v, bytes) else json.dumps(v).encode("utf-8"),
        acks=1,
        linger_ms=5,
        retries=5,
    )


def connect(bootstrap, state, stop):
    while not stop.is_set():
        try:
            return make_kafka_producer(bootstrap)
        except Exception as exc:  # noqa: BLE001
            state.inc_error("kafka")
            log.error("kafka connect failed: %s: %s", type(exc).__name__, exc)
            stop.wait(2)
    return None


def send(producer, state, key, value):
    def ok(_md):
        state.inc_published()

    def fail(exc):
        state.inc_error("kafka")
        log.error("publish failed: %s", exc)

    producer.send(state.topic, key=key, value=value).add_callback(ok).add_errback(fail)


def run_stream(cfg, state, stop):
    producer = connect(cfg["bootstrap"], state, stop)
    if producer is None:
        return 0
    interval = 1.0 / cfg["rate_eps"]
    next_at = time.monotonic()
    log.info("streaming %s to topic %s at %s events/s", cfg["dataset_path"], cfg["topic"], cfg["rate_eps"])
    try:
        while not stop.is_set():
            with open(cfg["dataset_path"], newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    if stop.is_set():
                        break
                    try:
                        event = core.row_to_event(row)
                    except (KeyError, ValueError) as exc:
                        state.inc_error("validation")
                        log.error("skipping invalid dataset row: %s", exc)
                        continue
                    try:
                        send(producer, state, event["transaction_id"], event)
                    except Exception as exc:  # noqa: BLE001
                        state.inc_error("kafka")
                        log.error("send failed: %s", exc)
                    next_at += interval
                    delay = next_at - time.monotonic()
                    if delay > 0:
                        stop.wait(delay)
                    elif delay < -1:
                        next_at = time.monotonic()
            log.info("dataset end reached, looping")
    finally:
        producer.flush(timeout=10)
        producer.close(timeout=10)
    return 0


def run_jsonl(path, cfg, state, stop):
    producer = connect(cfg["bootstrap"], state, stop)
    if producer is None:
        return 1
    count = 0
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                key = ""
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict) and isinstance(obj.get("transaction_id"), str):
                        key = obj["transaction_id"]
                except json.JSONDecodeError:
                    pass
                # published verbatim (even when invalid), used to exercise DLQ cases
                send(producer, state, key, line.encode("utf-8"))
                count += 1
        producer.flush(timeout=30)
    finally:
        producer.close(timeout=10)
    log.info("published %d events verbatim from %s", count, path)
    with state.lock:
        failed = state.errors.get("kafka", 0)
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="ChronosML producer STUB")
    parser.add_argument("--from-jsonl", metavar="FILE", help="publish the events of FILE verbatim once and exit")
    args = parser.parse_args(argv)
    required = core.JSONL_REQUIRED_ENV if args.from_jsonl else core.REQUIRED_ENV
    level_name = (os.environ.get("LOG_LEVEL") or "INFO").upper()
    logging.basicConfig(
        stream=sys.stdout, level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        cfg = core.load_env(os.environ, required)
    except core.ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    state = State(cfg["bootstrap"], cfg["topic"])
    stop = threading.Event()
    start_http(state)
    try:
        if args.from_jsonl:
            return run_jsonl(args.from_jsonl, cfg, state, stop)
        return run_stream(cfg, state, stop)
    except KeyboardInterrupt:
        stop.set()
        return 0
    except OSError as exc:
        log.error("fatal: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
