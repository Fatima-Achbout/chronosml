"""Entry point: python -m chronos_forecaster (synthetic demo traffic only)."""
import logging
import os
import sys
import threading
from typing import Mapping, Optional

from . import __version__
from .app import PORT, create_app
from .config import ConfigError, load_config
from .metrics import ForecastState
from .service import Refresher, make_fetch, run_loop

log = logging.getLogger("forecaster")


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )


def main(environ: Optional[Mapping[str, str]] = None) -> int:
    environ = os.environ if environ is None else environ
    _setup_logging("INFO")
    try:
        cfg = load_config(environ)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    _setup_logging(cfg.log_level)

    log.info("chronos_forecaster %s starting (synthetic data only, vm=%s, refresh=%ss)",
             __version__, cfg.vm_url, cfg.refresh_seconds)
    state = ForecastState()
    refresher = Refresher(state, make_fetch(cfg), cfg.max_data_age_seconds)
    stop = threading.Event()
    worker = threading.Thread(target=run_loop, args=(refresher, cfg.refresh_seconds, stop),
                              name="refresh-loop", daemon=True)
    worker.start()
    try:
        import uvicorn  # lazy: only the service needs the HTTP server

        uvicorn.run(create_app(state), host="0.0.0.0", port=PORT, log_config=None, access_log=False,
                    log_level=cfg.log_level.lower())
    finally:
        stop.set()
        worker.join(timeout=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
