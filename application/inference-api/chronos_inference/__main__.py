"""Entry point: python -m chronos_inference."""
import logging
import os
import sys
from typing import Callable, Mapping, Optional, Sequence

from . import __version__, registry
from .api import PORT, create_app
from .config import Config, ConfigError, load_config
from .consumer import build_consumer
from .model import FileModel, ModelLoadError
from .probes import service_probes

log = logging.getLogger("inference-api")


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )


def _run_uvicorn(app, log_level: str) -> None:
    import uvicorn  # lazy: only the service needs the HTTP server

    uvicorn.run(app, host="0.0.0.0", port=PORT, log_config=None, access_log=False, log_level=log_level.lower())


def main(
    argv: Optional[Sequence[str]] = None,
    environ: Optional[Mapping[str, str]] = None,
    run: Optional[Callable[..., None]] = None,
    model_factory: Callable[[str], object] = FileModel,
    registry_loader: Callable[[Config], Callable[[], object]] = registry.build_loader,
) -> int:
    environ = os.environ if environ is None else environ
    _setup_logging(str(environ.get("LOG_LEVEL") or "INFO").strip().upper())
    try:
        cfg = load_config(environ)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    _setup_logging(cfg.log_level)
    log.info("chronos_inference %s starting (synthetic data only)", __version__)

    backend = None
    loader = None
    if cfg.model_uri:
        try:
            load = registry_loader(cfg)
        except ModelLoadError as exc:  # unusable MODEL_URI or MLFLOW_TRACKING_URI: a configuration error
            log.error("configuration error: %s", exc)
            return 2
        log.info("MODEL_URI is set: loading %s from the MLflow registry at %s", cfg.model_uri, registry.redact_url(cfg.mlflow_tracking_uri))
    else:
        load = None
        try:
            backend = model_factory(cfg.model_path)
            log.info("model %s version %s loaded (sha256 %s)", backend.name, backend.version, backend.sha256)
        except ModelLoadError as exc:
            log.error("model not loaded, /ready will report model=fail: %s", exc)
        except Exception as exc:  # noqa: BLE001 - any failure means no model
            log.error("model not loaded, /ready will report model=fail: %s", type(exc).__name__)

    app = create_app(
        cfg,
        backend,
        service_probes(cfg),
        start_consumer=backend is not None or load is not None,
        consumer_factory=lambda metrics, model: build_consumer(cfg, model, metrics),
    )
    if backend is None:
        app.state.metrics.inc_error("model")
    if load is not None:
        def loaded(model) -> None:
            if app.state.attach_model(model):
                log.info("model %s version %s loaded (sha256 %s)", model.name, model.version, model.sha256)

        loader = registry.RetryingLoader(load, loaded, on_error=lambda exc: app.state.metrics.inc_error("model"))
        loader.start()
    try:
        (run or _run_uvicorn)(app, cfg.log_level)
    finally:
        if loader is not None:
            loader.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
