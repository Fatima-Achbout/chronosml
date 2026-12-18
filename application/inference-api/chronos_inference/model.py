"""Model backends (CONTRACT section 7).

`ModelBackend` is the only interface the HTTP layer knows. `FileModel` loads the
XGBoost JSON artifact at MODEL_PATH after verifying it with the vendored artifact
library. xgboost and numpy are imported lazily so the module imports on the host.
"""
import hashlib
import json
import os
import threading
from typing import Any, Callable, List, Optional, Sequence

try:  # Protocol is in typing since 3.8
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

from . import artifact


class ModelLoadError(Exception):
    """The artifact is missing, invalid or unsafe. Never contains secret values."""


class ModelBackend(Protocol):
    """What /predict needs from a model."""

    name: str
    version: str
    sha256: str

    def predict_proba(self, rows: Sequence[Sequence[float]]) -> List[float]:
        """Fraud probability (0..1) for each row, columns in MODEL_FEATURES order."""
        ...


def _xgboost_loader(model_bytes: bytes) -> Any:
    import xgboost as xgb  # lazy: only the service image has it

    booster = xgb.Booster()
    booster.load_model(bytearray(model_bytes))
    return booster


def _xgboost_predict(booster: Any, rows: Sequence[Sequence[float]]) -> List[float]:
    import numpy as np
    import xgboost as xgb

    matrix = xgb.DMatrix(np.asarray(rows, dtype=np.float64))
    return [float(v) for v in booster.predict(matrix)]


class FileModel:
    """XGBoost model read from MODEL_PATH (a `model.json` inside an artifact directory).

    Order of operations: refuse forbidden formats, verify the whole artifact
    directory (sha256, metadata, allowed files), re-check the digest of the exact
    bytes that are then parsed, and only then hand them to the loader.

    `loader(bytes) -> model` and `predictor(model, rows) -> list` are injectable so
    tests run without xgboost. `version` overrides the metadata.json version (registry loading).
    """

    def __init__(
        self,
        path: str,
        loader: Optional[Callable[[bytes], Any]] = None,
        predictor: Optional[Callable[[Any, Sequence[Sequence[float]]], List[float]]] = None,
        version: Optional[str] = None,
    ):
        path = str(path)
        base = os.path.basename(path)
        if base.lower().endswith(artifact.FORBIDDEN_EXTENSIONS):
            raise ModelLoadError("refusing to load %s: pickle/joblib and other binary formats are forbidden" % base)
        if base != artifact.MODEL_FILE:
            raise ModelLoadError("MODEL_PATH must point to a file named %s, got %s" % (artifact.MODEL_FILE, base))
        directory = os.path.dirname(path) or "."
        problems = artifact.verify_artifact(directory)
        if problems:
            raise ModelLoadError("artifact verification failed: " + "; ".join(problems))

        try:
            with open(path, "rb") as handle:
                data = handle.read()
            with open(os.path.join(directory, artifact.SHA_FILE), "r", encoding="utf-8") as handle:
                expected = handle.read().split()[0]
            with open(os.path.join(directory, artifact.METADATA_FILE), "r", encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError, IndexError) as exc:
            raise ModelLoadError("cannot read artifact files: %s" % type(exc).__name__)
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:  # the file changed between verification and read
            raise ModelLoadError("sha256 mismatch: model.json changed during loading")

        try:
            self._model = (loader or _xgboost_loader)(data)
        except Exception as exc:  # noqa: BLE001 - any parse failure means no model
            raise ModelLoadError("cannot parse model.json: %s" % type(exc).__name__)
        self._predictor = predictor or _xgboost_predict
        self._lock = threading.Lock()
        self.name = str(meta["model_name"])
        # `version` is the registry version when the artifact comes from MODEL_URI; it wins over metadata.json.
        self.version = str(version) if version else str(meta["version"])
        self.metadata_version = str(meta["version"])
        self.sha256 = digest

    def predict_proba(self, rows: Sequence[Sequence[float]]) -> List[float]:
        with self._lock:
            return list(self._predictor(self._model, rows))
