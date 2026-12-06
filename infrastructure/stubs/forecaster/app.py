# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""Forecaster stub HTTP server on port 8002: /health, /ready, /metrics."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import forecaster_core as core

PORT = 8002


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            try:
                path = self.path.split("?", 1)[0]
                if path in ("/health", "/ready"):
                    status = "ok" if path == "/health" else "ready"
                    self._send(200, json.dumps({"status": status}), "application/json")
                elif path == "/metrics":
                    self._send(200, state.metrics_text(), "text/plain; version=0.0.4; charset=utf-8")
                else:
                    self._send(404, json.dumps({"error": {"code": "invalid_request", "message": "not found"}}),
                               "application/json")
            except Exception as exc:  # noqa: BLE001
                state.count_error()
                print("internal error: %s" % exc, file=sys.stderr, flush=True)
                self._send(500, json.dumps({"error": {"code": "internal", "message": "internal error"}}),
                           "application/json")

        def log_message(self, fmt, *args):
            print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    return Handler


def refresh_loop(state, stop):
    while not stop.wait(state.cfg["refresh"]):
        state.refresh()


def main():
    try:
        cfg = core.load_env(os.environ)
    except core.ConfigError as exc:
        print("configuration error: %s" % exc, file=sys.stderr, flush=True)
        return 2
    state = core.State(cfg)
    stop = threading.Event()
    threading.Thread(target=refresh_loop, args=(state, stop), daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(state))
    print("forecaster STUB mode=%s listening on %d" % (cfg["mode"], PORT), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
