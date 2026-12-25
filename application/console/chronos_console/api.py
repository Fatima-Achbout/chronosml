"""HTTP side of the console on port 8080: the interface files and a small read-only JSON API."""
import csv
import io
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Literal, Optional, Tuple

from fastapi import FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Config
from .monitoring import RANGES, Inference, InferenceError, Monitoring, MonitoringError
from .store import COLUMNS, REVIEW_SCORE, DecisionStore, FilterError, StoreError

PORT = 8080
MAX_BODY_BYTES = 64 * 1024
MAX_EXPORT_ROWS = 10000
STATIC = Path(__file__).parent / "static"
MODULES = ("app", "core", "i18n", "charts", "scene", "three", "overview", "fraud", "learning", "infrastructure", "demos", "tools")
FILES = {"app.css": "text/css", "inter.woff2": "font/woff2", "icon.svg": "image/svg+xml",
         **{name + ".js": "text/javascript" for name in MODULES},
         **{name + ".json": "application/json" for name in ("proofs", "samples")},
         **{"shot-%s.webp" % name: "image/webp" for name in ("grafana", "scaling", "mlflow", "prefect")}}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';"
                               " font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
ERROR_TYPES = ("validation", "db", "metrics", "inference", "internal")
LivePeriod = Literal["5m", "15m", "1h"]
Period = Literal["5m", "15m", "1h", "24h", "7d"]

log = logging.getLogger("console")


class Cache:
    """Keeps an answer for a few seconds, so ten open tabs cost the database the same as one."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._items: Dict[Any, Tuple[float, Any]] = {}
        self._locks: Dict[Any, threading.Lock] = {}

    def get(self, key: Any, ttl: float, load: Callable[[], Any]) -> Any:
        with self._lock:
            key_lock = self._locks.setdefault(key, threading.Lock())
        with key_lock:
            stored = self._items.get(key)
            if stored and self._clock() - stored[0] < ttl:
                return stored[1]
            value = load()
            self._items[key] = (self._clock(), value)
            return value


def create_app(config: Config, store: Optional[DecisionStore] = None, monitoring: Optional[Monitoring] = None,
               inference: Optional[Inference] = None) -> FastAPI:
    store = store or DecisionStore(config)
    monitoring = monitoring or Monitoring(config.vm_url)
    inference = inference or Inference(config.inference_url)
    cache = Cache()  # keys come from fixed lists only, so it cannot grow
    errors = {name: 0 for name in ERROR_TYPES}
    errors_lock = threading.Lock()

    app = FastAPI(title="ChronosML console", docs_url=None, redoc_url=None, openapi_url=None)

    def count(kind: str) -> None:
        with errors_lock:
            errors[kind] += 1

    def error(status: int, code: str, message: str, request: Request) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "unknown")
        return JSONResponse({"error": {"code": code, "message": message, "request_id": request_id}}, status_code=status)

    @app.middleware("http")
    async def instrument(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:8]
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - any unexpected failure is a clean 500
            count("internal")
            log.error("request %s failed: %s", request.state.request_id, type(exc).__name__)
            response = error(500, "internal_error", "unexpected failure", request)
        response.headers.update(SECURITY_HEADERS)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        count("validation")
        names = sorted({str(e["loc"][-1]) for e in exc.errors()})
        return error(422, "validation_error", "invalid parameter: " + ", ".join(names), request)

    @app.exception_handler(FilterError)
    async def on_filter(request: Request, exc: FilterError):
        count("validation")
        return error(422, "validation_error", str(exc), request)

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        message = {404: "unknown path", 405: "method not allowed"}.get(exc.status_code, "request cannot be served")
        return error(exc.status_code, "invalid_request", message, request)

    @app.exception_handler(StoreError)
    async def on_store(request: Request, exc: StoreError):
        count("db")
        log.warning("%s", exc)
        if exc.slow:
            return error(503, "too_slow", "the database took too long, choose a shorter period", request)
        return error(503, "database_unavailable", "the decision database does not answer", request)

    @app.exception_handler(MonitoringError)
    async def on_monitoring(request: Request, exc: MonitoringError):
        count("metrics")
        log.warning("%s", exc)
        return error(503, "metrics_unavailable", "the metrics database does not answer", request)

    @app.exception_handler(InferenceError)
    async def on_inference(request: Request, exc: InferenceError):
        count("inference")
        log.warning("%s", exc)
        return error(503, "inference_unavailable", "the scoring service does not answer", request)

    # ------------------------------------------------------------ operations
    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> Dict[str, str]:
        # The console stays useful, and must stay reachable, when a dependency is down: it is where that is shown.
        return {"status": "ready"}

    @app.get("/metrics")
    def metrics() -> Response:
        lines = ["# HELP chronosml_errors_total Errors by service and type.", "# TYPE chronosml_errors_total counter"]
        with errors_lock:
            lines += ['chronosml_errors_total{service="console",type="%s"} %d' % item for item in errors.items()]
        return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8")

    # ------------------------------------------------------------- interface
    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/static/{name}")
    def static(name: str) -> FileResponse:
        if name not in FILES:
            raise StarletteHTTPException(404)
        return FileResponse(STATIC / name, media_type=FILES[name], headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ data
    def load_status() -> Dict[str, Any]:
        """State of the platform. A part that does not answer is null, the others are still given."""
        result: Dict[str, Any] = {"inference": inference.ready(), "now": None, "services": None, "alerts": None,
                                  "database": True}
        try:
            result.update(now=monitoring.current(), services=monitoring.services(), alerts=monitoring.alerts())
        except MonitoringError as exc:
            count("metrics")
            log.warning("%s", exc)
        try:
            store.ping()
        except StoreError as exc:
            count("db")
            log.warning("%s", exc)
            result["database"] = False
        return result

    @app.get("/api/settings")
    def settings() -> Dict[str, Any]:
        return {"threshold": config.fraud_threshold, "review_score": REVIEW_SCORE, "links": config.links}

    @app.get("/api/status")
    def status() -> Dict[str, Any]:
        return cache.get("status", 3, load_status)

    @app.get("/api/live")
    def live(period: LivePeriod = "15m") -> Dict[str, Any]:
        return cache.get(("live", period), 3, lambda: store.live(period))

    @app.get("/api/series")
    def series(period: Period = "15m") -> Dict[str, Any]:
        def load():
            now = time.time()
            return {"now": now, "seconds": RANGES[period][0], "step": RANGES[period][1],
                    "series": monitoring.series(period, now)}

        return cache.get(("series", period), 4, load)

    @app.get("/api/stats")
    def stats(period: Period = "1h") -> Dict[str, Any]:
        return cache.get(("stats", period), 30 if period in ("24h", "7d") else 4, lambda: store.stats(period))

    @app.get("/api/history")
    def history(period: Period = "1h") -> Dict[str, Any]:
        return cache.get(("history", period), 10, lambda: monitoring.history(period, time.time()))

    @app.get("/api/decisions")
    def decisions(period: Period = "24h", outcome: str = "all", q: str = Query("", max_length=36),
                  min_score: float = Query(0.0, ge=0, le=1), before: str = Query("", max_length=64),
                  limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
        return store.decisions(period, outcome, q, min_score, before, limit)

    @app.get("/api/decisions.csv")
    def export(period: Period = "24h", outcome: str = "all", q: str = Query("", max_length=36),
               min_score: float = Query(0.0, ge=0, le=1)) -> Response:
        rows = store.decisions(period, outcome, q, min_score, "", MAX_EXPORT_ROWS)["items"]
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="chronosml-decisions.csv"'})

    @app.get("/api/model")
    def model(period: Period = "24h") -> Dict[str, Any]:
        def quality():
            try:
                return monitoring.quality()
            except MonitoringError as exc:
                count("metrics")
                log.warning("%s", exc)
                return None

        return {"versions": cache.get(("versions", period), 15, lambda: store.versions(period)),
                "quality": cache.get("quality", 15, quality)}

    @app.post("/api/score")
    async def score(request: Request) -> JSONResponse:
        # A page of another site cannot send this content type without a CORS permission, which is never given.
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return error(415, "invalid_request", "content-type must be application/json", request)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY_BYTES:
                return error(413, "invalid_request", "request body is too large", request)
        code, answer, milliseconds = await run_in_threadpool(inference.predict, bytes(body))
        if code == 200:
            answer = dict(answer, milliseconds=round(milliseconds, 1))
        return JSONResponse(answer, status_code=code)

    return app
