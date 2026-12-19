"""Rolling-origin replay driver. It runs INSIDE the forecaster image (application/forecaster).

`scenario3_forecast.py` starts the image with this folder mounted read-only at /demo and sends one
JSON document on stdin:

    {"values": [...], "step_seconds": 30, "horizon_seconds": 300, "origin_indices": [9, 10, ...]}

For each origin index `i` the forecaster core (`chronos_forecaster.models.select`, the function the
service runs) gets `values[:i + 1]` only, never a later sample. One JSON document is printed on the
last line of stdout:

    {"forecasts": [{"index": i, "value": v, "model": "...", "reason": "...", "error": null}, ...],
     "runtime": {"module_file": "/app/chronos_forecaster/__init__.py", ...}}

`runtime` proves which code produced the numbers (the image copy, not host code). The data is the
SYNTHETIC demo profile. The module has no third-party import at load time, so the pure function can be
tested on the host with a fake `forecast`.
"""
import json
import os
import platform
import sys


def replay(values, step_seconds, horizon_seconds, origin_indices, forecast):
    """Return one record per origin. A failing forecast is recorded with value None, never hidden."""
    out = []
    for idx in origin_indices:
        idx = int(idx)
        if idx < 0 or idx >= len(values):
            raise ValueError("origin index %d outside the series (length %d)" % (idx, len(values)))
        window = list(values[: idx + 1])
        try:
            res = forecast(window, step_seconds=step_seconds, horizon_seconds=horizon_seconds)
            out.append({"index": idx, "value": float(res.value), "model": str(res.model),
                        "reason": str(getattr(res, "reason", "") or ""), "error": None})
        except Exception as exc:  # noqa: BLE001 - a failed origin is a result, reported as such
            out.append({"index": idx, "value": None, "model": None, "reason": "",
                        "error": "%s: %s" % (type(exc).__name__, exc)})
    return out


def _version(module_name):
    try:
        module = __import__(module_name)
        return str(getattr(module, "__version__", "unknown"))
    except ImportError:
        return None


def runtime_info(models_module):
    package = sys.modules.get(models_module.__package__ or "chronos_forecaster")
    return {
        "module_file": getattr(package, "__file__", None),
        "python": platform.python_version(),
        "numpy": _version("numpy"),
        "statsmodels": _version("statsmodels"),
        "uid": os.getuid() if hasattr(os, "getuid") else None,
    }


def main(stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    sys.path.insert(0, os.environ.get("CHRONOS_FORECASTER_PATH", "/app"))
    from chronos_forecaster import models  # noqa: PLC0415 - image code, imported lazily

    request = json.load(stdin)
    forecasts = replay(request["values"], request["step_seconds"], request["horizon_seconds"],
                       request["origin_indices"], models.select)
    stdout.write(json.dumps({"forecasts": forecasts, "runtime": runtime_info(models)}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
