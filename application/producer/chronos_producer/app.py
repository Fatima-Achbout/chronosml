"""HTTP side on port 8001: /health, /ready, /metrics (CONTRACT sections 1, 4, 8)."""
from typing import Callable, Dict

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from .metrics import Metrics

PORT = 8001
METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def create_app(
    metrics: Metrics,
    dataset_check: Callable[[], bool],
    broker_check: Callable[[], bool],
) -> FastAPI:
    """Build the app. The checks are injected so tests can use fakes."""
    app = FastAPI(title="ChronosML producer", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> JSONResponse:
        checks = {
            "dataset": "ok" if _safe(dataset_check) else "fail",
            "redpanda": "ok" if _safe(broker_check) else "fail",
        }
        if all(value == "ok" for value in checks.values()):
            return JSONResponse({"status": "ready", "checks": checks})
        return JSONResponse({"status": "not_ready", "checks": checks}, status_code=503)

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(content=metrics.render(), media_type=METRICS_CONTENT_TYPE)

    return app


def _safe(check: Callable[[], bool]) -> bool:
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 - a failing check means not ready
        return False
