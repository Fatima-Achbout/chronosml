"""HTTP side of the inference API on port 8000 (CONTRACT sections 2 and 4).

GET /health, GET /ready, POST /predict, GET /metrics. Dependencies (model backend,
dependency probes) are injected so every behaviour is testable with fakes.
"""
import contextlib
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import Depends, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Config
from .metrics import Metrics
from .model import ModelBackend
from .probes import Probes
from .schemas import FEATURE_NAMES, PredictRequest, PredictResponse, format_errors

PORT = 8000
METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
# Value of X-Model-Version while no model is loaded (there is no version to report).
NO_MODEL_VERSION = "none"
MAX_MESSAGES = 5

log = logging.getLogger("inference-api")


class NotReadyError(Exception):
    """Raised when a request needs a model and none is loaded."""


class _Errors:
    """Adapter: format_errors() only needs an object with .errors()."""

    def __init__(self, errors):
        self._errors = errors

    def errors(self):
        return self._errors


def _utc_ms(now: Optional[datetime] = None) -> str:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)


def _error(status: int, code: str, message: str, request: Request, headers: Optional[Dict[str, str]] = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", "unknown")}}
    return JSONResponse(body, status_code=status, headers=headers)


def _validation_messages(errors) -> list:
    messages = []
    for err in errors:
        loc = list(err.get("loc", ()))
        if loc and loc[0] == "body":
            loc = loc[1:]
        if not loc:
            if err.get("type") == "missing":
                messages.append("request body is missing")
            else:
                messages.append("request must be a JSON object")
            continue
        messages.extend(format_errors(_Errors([dict(err, loc=tuple(loc))])))
    return messages[:MAX_MESSAGES]


class ConsumerNotConfigured(NotImplementedError):
    """start_consumer=True was requested without a consumer_factory."""


def create_app(
    config: Config,
    backend: Optional[ModelBackend],
    probes: Probes,
    start_consumer: bool = False,
    consumer_factory: Optional[Callable[[Metrics, ModelBackend], Any]] = None,
) -> FastAPI:
    """Build the app.

    `backend` is None when no model could be loaded: /ready reports model "fail" and
    /predict answers 503 not_ready. With `start_consumer=True` the lifespan calls
    `consumer_factory(metrics, backend)` and runs the returned object (`start()` /
    `stop()`, see consumer.ConsumerRunner) in a background thread for the life of the app.
    """
    if start_consumer and consumer_factory is None:
        raise ConsumerNotConfigured("start_consumer=True needs a consumer_factory (chronos_inference.consumer.build_consumer)")

    metrics = Metrics(config.topic, config.consumer_group)
    if backend is not None:
        metrics.set_model(backend.name, backend.version, backend.sha256)
    model_version = backend.version if backend is not None else NO_MODEL_VERSION

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        runner = None
        if start_consumer and backend is not None:
            runner = consumer_factory(metrics, backend)
            runner.start()
            log.info("consumer thread started")
        elif start_consumer:
            log.warning("consumer not started: no model is loaded")
        try:
            yield
        finally:
            if runner is not None:
                await run_in_threadpool(runner.stop)

    app = FastAPI(title="ChronosML inference API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.metrics = metrics

    @app.middleware("http")
    async def instrument(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:8]
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - any unexpected failure is a clean 500
            metrics.inc_error("internal")
            log.error("request %s failed: %s", request.state.request_id, type(exc).__name__)
            response = _error(500, "internal_error", "unexpected failure", request)
        response.headers["X-Model-Version"] = model_version
        metrics.observe_http(request.method, request.url.path, response.status_code, time.perf_counter() - start)
        return response

    @app.exception_handler(RequestValidationError)
    async def on_validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        metrics.inc_error("validation")
        if any(err.get("type") == "json_invalid" for err in errors):
            return _error(400, "invalid_request", "malformed JSON in request body", request)
        return _error(422, "validation_error", "; ".join(_validation_messages(errors)), request)

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            message = "unknown path"
        elif exc.status_code == 405:
            message = "method not allowed"
        else:
            message = "request cannot be served"
        return _error(exc.status_code, "invalid_request", message, request, headers=getattr(exc, "headers", None))

    @app.exception_handler(NotReadyError)
    async def on_not_ready(request: Request, exc: NotReadyError):
        metrics.inc_error("model")
        return _error(503, "not_ready", "model is not loaded", request)

    def require_model() -> ModelBackend:
        if backend is None:
            raise NotReadyError()
        return backend

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> JSONResponse:
        checks = {
            "model": "ok" if backend is not None else "fail",
            "postgres": "ok" if _safe(probes.postgres) else "fail",
            "redpanda": "ok" if _safe(probes.redpanda) else "fail",
        }
        if backend is not None and all(value == "ok" for value in checks.values()):
            return JSONResponse(
                {"status": "ready", "model_version": backend.version, "model_name": backend.name, "checks": checks}
            )
        return JSONResponse({"status": "not_ready", "checks": checks}, status_code=503)

    @app.post("/predict")
    def predict(request: Request, body: PredictRequest, model: ModelBackend = Depends(require_model)) -> Any:
        row = [getattr(body.features, name) for name in FEATURE_NAMES] + [body.amount]
        started = time.perf_counter()
        try:
            score = float(model.predict_proba([row])[0])
            if not 0.0 <= score <= 1.0:  # also false for NaN
                raise ValueError("score outside [0, 1]")
        except Exception as exc:  # noqa: BLE001
            metrics.inc_error("model")
            log.error("request %s scoring failed: %s", request.state.request_id, type(exc).__name__)
            return _error(500, "internal_error", "scoring failed", request)
        elapsed = time.perf_counter() - started
        decision = "fraud" if score >= config.fraud_threshold else "legit"
        metrics.observe_inference(model.version, decision, elapsed)
        response = PredictResponse(
            transaction_id=body.transaction_id,
            fraud_score=score,
            decision=decision,
            threshold=config.fraud_threshold,
            model_version=model.version,
            scored_at=_utc_ms(),
        )
        return JSONResponse(response.model_dump())

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(content=metrics.render(), media_type=METRICS_CONTENT_TYPE)

    return app


def _safe(check) -> bool:
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 - a failing probe means the dependency is not ready
        return False
