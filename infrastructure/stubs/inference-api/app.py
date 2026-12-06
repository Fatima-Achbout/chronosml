# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""inference-api STUB: HTTP on 8000 plus a Kafka consumer thread writing to PostgreSQL.

No XGBoost: scoring is a fixed logistic function (see inference_core.py).
"""
import json
import logging
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import inference_core as core

PORT = 8000
log = logging.getLogger("inference-api")


class State:
    def __init__(self, cfg):
        self.cfg = cfg
        self.metrics = core.Metrics(cfg["topic"], cfg["group"])

    def check_postgres(self):
        try:
            import psycopg2

            conn = psycopg2.connect(connect_timeout=2, **pg_kwargs(self.cfg))
            conn.close()
            return "ok"
        except Exception:  # noqa: BLE001
            return "fail"

    def check_redpanda(self):
        for server in self.cfg["bootstrap"].split(","):
            host, _, port = server.strip().rpartition(":")
            try:
                with socket.create_connection((host, int(port)), timeout=2):
                    return "ok"
            except (OSError, ValueError):
                continue
        return "fail"

    def checks(self):
        return {"model": "ok", "postgres": self.check_postgres(), "redpanda": self.check_redpanda()}


def pg_kwargs(cfg):
    return {"host": cfg["pg_host"], "port": cfg["pg_port"], "user": cfg["pg_user"],
            "password": cfg["pg_password"], "dbname": cfg["pg_db"]}


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Model-Version", core.MODEL_VERSION)
            self.end_headers()
            self.wfile.write(data)
            return code

        def _handle(self, method):
            start = time.perf_counter()
            path = self.path.split("?")[0]
            rid = core.new_request_id()
            status = 500
            try:
                status = self._route(method, path, rid)
            except Exception as exc:  # noqa: BLE001
                state.metrics.inc_error("internal")
                log.error("request %s failed: %s: %s", rid, type(exc).__name__, exc)
                try:
                    status = self._send(500, core.error_body("internal_error", "unexpected failure", rid))
                except OSError:
                    pass
            state.metrics.observe_http(method, path, status, time.perf_counter() - start)

        def _route(self, method, path, rid):
            if method == "GET" and path == "/health":
                return self._send(200, {"status": "ok"})
            if method == "GET" and path == "/ready":
                code, body = core.ready_body(state.checks())
                return self._send(code, body)
            if method == "GET" and path == "/metrics":
                return self._send(200, state.metrics.render(), "text/plain; version=0.0.4; charset=utf-8")
            if method == "POST" and path == "/predict":
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                t0 = time.perf_counter()
                code, body, decision = core.predict(raw, state.cfg["threshold"], rid)
                if decision is not None:
                    state.metrics.observe_inference(time.perf_counter() - t0, decision)
                elif code == 422 or code == 400:
                    state.metrics.inc_error("validation")
                return self._send(code, body)
            if path in core.KNOWN_PATHS:
                return self._send(405, core.error_body("invalid_request", "method not allowed", rid))
            return self._send(404, core.error_body("invalid_request", "unknown path", rid))

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def log_message(self, fmt, *args):
            log.debug("http " + fmt, *args)

    return Handler


def start_http(state):
    server = ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("http server listening on port %d", PORT)
    return server


def consumer_loop(state, stop):
    """Consume, validate, score, persist. Retries forever on dependency failures."""
    from kafka import KafkaConsumer, KafkaProducer
    import psycopg2

    cfg, metrics = state.cfg, state.metrics
    servers = [s.strip() for s in cfg["bootstrap"].split(",")]
    conn = None
    while not stop.is_set():
        consumer = dlq = None
        try:
            consumer = KafkaConsumer(
                cfg["topic"], bootstrap_servers=servers, group_id=cfg["group"],
                enable_auto_commit=False, auto_offset_reset="earliest",
            )
            dlq = KafkaProducer(bootstrap_servers=servers, acks=1, retries=5)
            log.info("consuming topic %s as group %s", cfg["topic"], cfg["group"])
            while not stop.is_set():
                batches = consumer.poll(timeout_ms=1000, max_records=100)
                for tp, messages in batches.items():
                    for msg in messages:
                        metrics.inc_consumed()
                        kind, payload = core.process_event(msg.value, msg.topic, msg.partition, msg.offset, cfg["threshold"])
                        if kind == "invalid":
                            metrics.inc_error("validation")
                            log.warning("invalid event at %s: %s", core.features_ref(msg.topic, msg.partition, msg.offset), payload)
                            dlq.send(
                                cfg["dlq_topic"], key=msg.key, value=msg.value,
                                headers=[("error", payload.encode("utf-8")), ("original_topic", msg.topic.encode("utf-8"))],
                            ).get(timeout=30)
                            continue
                        while not stop.is_set():
                            t0 = time.perf_counter()
                            try:
                                if conn is None or conn.closed:
                                    conn = psycopg2.connect(connect_timeout=3, **pg_kwargs(cfg))
                                    conn.autocommit = True
                                with conn.cursor() as cur:
                                    cur.execute(core.INSERT_SQL, payload)
                                metrics.observe_db_write(time.perf_counter() - t0)
                                break
                            except Exception as exc:  # noqa: BLE001
                                metrics.inc_error("db")
                                log.error("db write failed: %s: %s", type(exc).__name__, exc)
                                if conn is not None:
                                    try:
                                        conn.close()
                                    except Exception:  # noqa: BLE001
                                        pass
                                    conn = None
                                stop.wait(2)
                if batches:
                    dlq.flush(timeout=30)
                    consumer.commit()
                assigned = consumer.assignment()
                if assigned:
                    end = consumer.end_offsets(list(assigned))
                    metrics.set_lag(sum(max(0, end[tp] - consumer.position(tp)) for tp in assigned))
        except Exception as exc:  # noqa: BLE001
            metrics.inc_error("kafka")
            log.error("kafka loop error: %s: %s", type(exc).__name__, exc)
            stop.wait(5)
        finally:
            for client in (consumer, dlq):
                if client is not None:
                    try:
                        client.close(timeout=5) if client is dlq else client.close()
                    except Exception:  # noqa: BLE001
                        pass


def main():
    level_name = (os.environ.get("LOG_LEVEL") or "INFO").upper()
    logging.basicConfig(
        stream=sys.stdout, level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        cfg = core.load_env(os.environ)
    except core.ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    log.warning("STUB inference-api: model %s/%s sha256=%s (no XGBoost)", core.MODEL_NAME, core.MODEL_VERSION, core.MODEL_SHA256)
    state = State(cfg)
    stop = threading.Event()
    start_http(state)
    thread = threading.Thread(target=consumer_loop, args=(state, stop), daemon=True)
    thread.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        stop.set()
        return 0


if __name__ == "__main__":
    sys.exit(main())
