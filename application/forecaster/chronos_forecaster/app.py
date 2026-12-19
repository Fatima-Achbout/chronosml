"""HTTP side on port 8002: /health, /ready, /metrics (CONTRACT sections 1, 4, 8)."""
from typing import Dict

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from .metrics import ForecastState

PORT = 8002
METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def create_app(state: ForecastState) -> FastAPI:
    app = FastAPI(title="ChronosML forecaster", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> JSONResponse:
        checks = {
            "victoriametrics": "ok" if state.vm_answered else "fail",
            "forecast": "ok" if state.timestamp is not None else "fail",
        }
        if all(value == "ok" for value in checks.values()):
            return JSONResponse({"status": "ready", "checks": checks})
        return JSONResponse({"status": "not_ready", "checks": checks}, status_code=503)

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(content=state.render(), media_type=METRICS_CONTENT_TYPE)

    return app
