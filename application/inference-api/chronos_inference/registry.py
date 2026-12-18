"""Model loading from the MLflow registry (CONTRACT section 7), without the mlflow package.

MODEL_URI is `models:/chronosml-fraud@<alias>` or `models:/chronosml-fraud/<version>`. The registry is
read through the MLflow REST API with httpx (alias lookup, model version, artifact listing) and the
files are downloaded through the tracking server artifact proxy (`/get-artifact`), so the service needs
no MinIO credentials. Files go to a fresh directory under the temp dir (/tmp, the only writable path of
the read-only container), are verified by `FileModel` (sha256, metadata, allowed files) and the directory
is removed afterwards. Nothing unverified is ever returned. Messages never contain credentials.
"""
import logging
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from . import artifact
from .model import FileModel, ModelBackend, ModelLoadError

log = logging.getLogger("inference-api")

API = "/api/2.0/mlflow/"
ARTIFACT_PATH = "model"  # folder of the run that holds the artifact (CONTRACT section 7)
HTTP_TIMEOUT_SECONDS = 10.0
MAX_FILE_BYTES = 128 * 1024 * 1024
INITIAL_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 30.0

_NAME = r"[A-Za-z0-9._-]+"
_BY_ALIAS = re.compile(r"^models:/(%s)@(%s)$" % (_NAME, _NAME))
_BY_VERSION = re.compile(r"^models:/(%s)/([0-9]+)$" % _NAME)
_RUN_SOURCE = re.compile(r"^runs:/([0-9A-Za-z_-]+)/(.+)$")
_SAFE_FILE = re.compile(r"^[A-Za-z0-9._-]+$")


class RegistryError(ModelLoadError):
    """The registry could not be read or answered something unusable."""


@dataclass(frozen=True)
class ModelUri:
    name: str
    alias: Optional[str] = None
    version: Optional[str] = None


@dataclass(frozen=True)
class RegisteredVersion:
    name: str
    version: str
    run_id: str
    path: str  # artifact folder inside the run


def parse_model_uri(uri: str) -> ModelUri:
    """`models:/<name>@<alias>` or `models:/<name>/<version>`; anything else is an error."""
    text = (uri or "").strip()
    match = _BY_ALIAS.match(text)
    if match:
        return ModelUri(name=match.group(1), alias=match.group(2))
    match = _BY_VERSION.match(text)
    if match:
        return ModelUri(name=match.group(1), version=str(int(match.group(2))))
    raise RegistryError("MODEL_URI must be models:/<name>@<alias> or models:/<name>/<version>")


def redact_url(url: str) -> str:
    """The URL without credentials, query or fragment (safe to log)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = "%s:%d" % (host, parts.port)
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


class RegistryClient:
    """Minimal MLflow REST reader. `client` (an httpx.Client with base_url) is injectable for tests."""

    def __init__(self, tracking_uri: str, client: Optional[httpx.Client] = None, timeout: float = HTTP_TIMEOUT_SECONDS):
        parts = urlsplit((tracking_uri or "").strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise RegistryError("MLFLOW_TRACKING_URI must be an http(s) URL")
        self.where = redact_url(tracking_uri)
        if client is None:
            base = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
            client = httpx.Client(base_url=base, timeout=timeout, follow_redirects=False)
        self._http = client

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, params: Dict[str, str]) -> Dict[str, Any]:
        try:
            response = self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise RegistryError("MLflow unreachable at %s (%s)" % (self.where, type(exc).__name__))
        if response.status_code != 200:
            raise RegistryError("MLflow answered HTTP %d for %s" % (response.status_code, path))
        try:
            body = response.json()
        except ValueError:
            raise RegistryError("MLflow answered invalid JSON for %s" % path)
        if not isinstance(body, dict):
            raise RegistryError("MLflow answered an unexpected body for %s" % path)
        return body

    def resolve(self, uri: ModelUri) -> RegisteredVersion:
        """The registered version behind an alias or an explicit version."""
        if uri.alias is not None:
            body = self._get(API + "registered-models/alias", {"name": uri.name, "alias": uri.alias})
            what = "alias '%s' of %s" % (uri.alias, uri.name)
        else:
            body = self._get(API + "model-versions/get", {"name": uri.name, "version": str(uri.version)})
            what = "%s version %s" % (uri.name, uri.version)
        doc = body.get("model_version")
        if not isinstance(doc, dict):
            raise RegistryError("%s: no model_version in the answer" % what)
        version = str(doc.get("version", ""))
        if not version.isascii() or not version.isdigit():
            raise RegistryError("%s: the registry returned a non-numeric version" % what)
        if uri.version is not None and version != uri.version:
            raise RegistryError("%s: the registry returned version %s" % (what, version))
        run_id, path = str(doc.get("run_id") or ""), ARTIFACT_PATH
        match = _RUN_SOURCE.match(str(doc.get("source") or ""))
        if match:
            run_id, path = match.group(1), match.group(2).strip("/")
        if not run_id or not _SAFE_FILE.match(run_id) or ".." in path.split("/"):
            raise RegistryError("%s: the version has no usable artifact source" % what)
        return RegisteredVersion(name=uri.name, version=version, run_id=run_id, path=path)

    def list_files(self, found: RegisteredVersion) -> list:
        body = self._get(API + "artifacts/list", {"run_id": found.run_id, "path": found.path})
        names = []
        for item in body.get("files") or []:
            if not isinstance(item, dict) or item.get("is_dir"):
                raise RegistryError("the artifact folder holds a sub-directory or an invalid entry")
            name = str(item.get("path", "")).rsplit("/", 1)[-1]
            if not _SAFE_FILE.match(name) or name in (".", ".."):
                raise RegistryError("the artifact folder holds a file with an unsafe name")
            names.append(name)
        if not names:
            raise RegistryError("no artifact files found for version %s" % found.version)
        return names

    def download(self, found: RegisteredVersion, name: str, target: str) -> None:
        """Stream one artifact file to `target`, at most MAX_FILE_BYTES."""
        params = {"run_id": found.run_id, "path": "%s/%s" % (found.path, name)}
        try:
            with self._http.stream("GET", "/get-artifact", params=params) as response:
                if response.status_code != 200:
                    raise RegistryError("MLflow answered HTTP %d for artifact %s" % (response.status_code, name))
                size = 0
                with open(target, "wb") as handle:
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise RegistryError("artifact %s is larger than %d bytes" % (name, MAX_FILE_BYTES))
                        handle.write(chunk)
        except httpx.HTTPError as exc:
            raise RegistryError("MLflow unreachable at %s (%s)" % (self.where, type(exc).__name__))
        except OSError as exc:
            raise RegistryError("cannot write artifact %s: %s" % (name, type(exc).__name__))


def load_from_registry(client: RegistryClient, uri: ModelUri, **model_kwargs: Any) -> ModelBackend:
    """Resolve, download into a temp directory, verify and load. The registered version is the model version."""
    found = client.resolve(uri)
    work = tempfile.mkdtemp(prefix="chronosml-model-")
    try:
        for name in client.list_files(found):
            client.download(found, name, os.path.join(work, name))
        backend = FileModel(os.path.join(work, artifact.MODEL_FILE), version=found.version, **model_kwargs)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    meta_version = _metadata_version(backend)
    if meta_version and meta_version != backend.version:
        log.warning("metadata.json says version %s, the registry says %s: using the registry version", meta_version, backend.version)
    return backend


def _metadata_version(backend: ModelBackend) -> str:
    return str(getattr(backend, "metadata_version", "") or "")


def build_loader(config, http_client: Optional[httpx.Client] = None, **model_kwargs: Any) -> Callable[[], ModelBackend]:
    """`load()` for the configured MODEL_URI. Raises RegistryError when MODEL_URI or the tracking URI is unusable."""
    uri = parse_model_uri(config.model_uri)
    if not config.mlflow_tracking_uri:
        raise RegistryError("MLFLOW_TRACKING_URI is required when MODEL_URI is set")
    client = RegistryClient(config.mlflow_tracking_uri, http_client)

    def load() -> ModelBackend:
        return load_from_registry(client, uri, **model_kwargs)

    return load


def describe(exc: BaseException) -> str:
    """A log-safe reason: our own messages are written without secrets, others show only the type."""
    return str(exc) if isinstance(exc, ModelLoadError) else type(exc).__name__


class RetryingLoader:
    """Calls `load()` in a background thread until it works, with exponential backoff (1 s doubling, 30 s cap).

    `on_loaded(backend)` runs once. `on_error(exc)` runs after every failed attempt. The service stays up and
    answers /ready 503 meanwhile; `stop()` ends the loop.
    """

    def __init__(
        self,
        load: Callable[[], ModelBackend],
        on_loaded: Callable[[ModelBackend], None],
        on_error: Optional[Callable[[BaseException], None]] = None,
        initial_delay: float = INITIAL_DELAY_SECONDS,
        max_delay: float = MAX_DELAY_SECONDS,
    ):
        self._load, self._on_loaded, self._on_error = load, on_loaded, on_error
        self._initial, self._max = initial_delay, max_delay
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.attempts = 0

    def run(self) -> None:
        delay = self._initial
        while not self._stop.is_set():
            self.attempts += 1
            try:
                backend = self._load()
            except Exception as exc:  # noqa: BLE001 - any failure means no model yet
                if self._on_error is not None:
                    self._on_error(exc)
                log.warning("model not loaded (attempt %d), /ready stays not_ready, retrying in %.1fs: %s",
                            self.attempts, delay, describe(exc))
                if self._stop.wait(delay):
                    return
                delay = min(delay * 2, self._max)
                continue
            self._on_loaded(backend)
            return

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="model-loader", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
