"""Entry point: python -m chronos_console."""
import logging
import os
import sys
from typing import Callable, Mapping, Optional

from . import __version__
from .api import PORT, create_app
from .config import ConfigError, load_config

log = logging.getLogger("console")


def _setup_logging(level: str) -> None:
    logging.basicConfig(stream=sys.stdout, level=getattr(logging, level, logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per metrics query otherwise


def _run_uvicorn(app, log_level: str) -> None:
    import uvicorn  # lazy: only the service needs the HTTP server

    uvicorn.run(app, host="0.0.0.0", port=PORT, log_config=None, access_log=False, log_level=log_level.lower())


def main(environ: Optional[Mapping[str, str]] = None, run: Optional[Callable[..., None]] = None) -> int:
    environ = os.environ if environ is None else environ
    _setup_logging("INFO")
    try:
        cfg = load_config(environ)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    _setup_logging(cfg.log_level)
    log.info("chronos_console %s starting (synthetic data only)", __version__)
    (run or _run_uvicorn)(create_app(cfg), cfg.log_level)
    return 0


if __name__ == "__main__":
    sys.exit(main())
