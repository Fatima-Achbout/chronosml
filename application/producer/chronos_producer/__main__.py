"""Entry point: python -m chronos_producer [--from-jsonl FILE]."""
import argparse
import logging
import os
import sys
import threading
from typing import Mapping, Optional, Sequence

from . import __version__
from .app import PORT, create_app
from .config import JSONL_REQUIRED_ENV, REQUIRED_ENV, ConfigError, load_config
from .dataset import DatasetError, validate_dataset
from .metrics import Metrics
from .publisher import KafkaPublisher, tcp_reachable
from .rate import ScheduleError, load_schedule
from .stream import publish_jsonl, run_worker

log = logging.getLogger("producer")


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )


def main(argv: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="chronos_producer", description="ChronosML transaction producer (synthetic data)")
    parser.add_argument("--from-jsonl", metavar="FILE", help="publish each line of FILE verbatim once and exit")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ

    _setup_logging(str(environ.get("LOG_LEVEL") or "INFO").strip().upper())
    try:
        cfg = load_config(environ, JSONL_REQUIRED_ENV if args.from_jsonl else REQUIRED_ENV)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    _setup_logging(cfg.log_level)
    metrics = Metrics(cfg.topic)

    if args.from_jsonl:
        try:
            publisher = KafkaPublisher(cfg.bootstrap_servers)
        except Exception as exc:  # noqa: BLE001
            log.error("cannot connect to the broker: %s", type(exc).__name__)
            return 1
        try:
            _, failures = publish_jsonl(args.from_jsonl, publisher, metrics, cfg.topic)
        except OSError as exc:
            log.error("cannot read %s: %s", args.from_jsonl, type(exc).__name__)
            return 1
        finally:
            publisher.close()
        return 1 if failures else 0

    log.info("chronos_producer %s starting (synthetic data only, profile %s)", __version__, cfg.profile)
    schedule = None
    if cfg.rate_schedule_path:
        try:
            schedule = load_schedule(cfg.rate_schedule_path)
        except ScheduleError as exc:
            log.error("configuration error: PRODUCER_RATE_SCHEDULE: %s", exc)
            return 2
    stop = threading.Event()

    def dataset_ok() -> bool:
        try:
            validate_dataset(cfg.dataset_path)
            return True
        except DatasetError:
            return False

    worker = threading.Thread(
        target=run_worker,
        args=(cfg.bootstrap_servers, cfg.topic, cfg.dataset_path, cfg.rate_eps, metrics, stop, KafkaPublisher),
        kwargs={"profile": cfg.profile, "schedule": schedule},
        name="stream-worker",
    )
    worker.start()
    try:
        import uvicorn  # lazy: only the service needs the HTTP server

        app = create_app(metrics, dataset_ok, lambda: tcp_reachable(cfg.bootstrap_servers))
        uvicorn.run(app, host="0.0.0.0", port=PORT, log_config=None, access_log=False,
                    log_level=cfg.log_level.lower())
    finally:
        stop.set()
        worker.join(timeout=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
