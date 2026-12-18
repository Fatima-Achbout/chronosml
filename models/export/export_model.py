"""Export a registered ChronosML model from MLflow to a directory (CONTRACT section 7). SYNTHETIC data only.

    python export_model.py --tracking-uri http://mlflow:5000 --alias champion --out /out
    python export_model.py --tracking-uri http://mlflow:5000 --version 2 --out /out --layout artifact

Resolves the version through the MLflow REST API, downloads the `model/` artifact files through the
tracking server artifact proxy, verifies them with chronosml_artifact.verify_artifact in a temporary
directory and only then writes the output. Python standard library only (no mlflow package), so it runs in
any Python 3.9+ image. Exit 0 on success, 1 on any failure (one `ERROR:` line on stderr), 2 on usage errors.

Layouts:
  release   chronosml-fraud-v<version>.json, chronosml-fraud-v<version>.json.sha256 and metadata.json
            (release assets; use one directory per version). Signature files, if any, are renamed alike.
  artifact  model.json, model.json.sha256, metadata.json (and signature files): a directory that passes
            `chronosml_artifact.py verify` and can be the Compose `models` volume (MODEL_PATH=/models/model.json).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
for _candidate in (os.path.join(_HERE, "..", "artifact"), _HERE):
    if os.path.isfile(os.path.join(_candidate, "chronosml_artifact.py")) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)
import chronosml_artifact as art  # noqa: E402

API = "/api/2.0/mlflow/"
ARTIFACT_PATH = "model"
TIMEOUT_SECONDS = 30
MAX_FILE_BYTES = 128 * 1024 * 1024
LAYOUTS = ("release", "artifact")

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")
_RUN_SOURCE = re.compile(r"^runs:/([0-9A-Za-z_-]+)/(.+)$")


class ExportError(Exception):
    """The export failed; the message is safe to print (no credentials)."""


def _redact(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = "%s:%d" % (host, parts.port)
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def http_fetch(base_url, timeout=TIMEOUT_SECONDS):
    """Return fetch(path, params) -> (status, bytes) using urllib (no redirects to other schemes)."""
    parts = urllib.parse.urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ExportError("tracking URI must be an http(s) URL")
    base = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
    where = _redact(base_url)

    def fetch(path, params):
        url = base + path + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = resp.read(MAX_FILE_BYTES + 1)
                return resp.status, data
        except urllib.error.HTTPError as exc:
            return exc.code, b""
        except (urllib.error.URLError, OSError) as exc:
            raise ExportError("MLflow unreachable at %s (%s)" % (where, type(exc).__name__))

    return fetch


def _json(fetch, path, params, what):
    status, body = fetch(path, params)
    if status != 200:
        raise ExportError("%s: MLflow answered HTTP %d" % (what, status))
    try:
        doc = json.loads(body.decode("utf-8"))
    except ValueError:
        raise ExportError("%s: MLflow answered invalid JSON" % what)
    if not isinstance(doc, dict):
        raise ExportError("%s: unexpected answer" % what)
    return doc


def resolve(fetch, name, version=None, alias=None):
    """Return (version, run_id, artifact_path) of a registered version or alias."""
    if (version is None) == (alias is None):
        raise ExportError("give exactly one of a version or an alias")
    if alias is not None:
        what = "alias '%s' of %s" % (alias, name)
        doc = _json(fetch, API + "registered-models/alias", {"name": name, "alias": alias}, what)
    else:
        what = "%s version %s" % (name, version)
        doc = _json(fetch, API + "model-versions/get", {"name": name, "version": str(version)}, what)
    mv = doc.get("model_version")
    if not isinstance(mv, dict):
        raise ExportError("%s: no model_version in the answer" % what)
    found = str(mv.get("version", ""))
    if not (found.isascii() and found.isdigit()):
        raise ExportError("%s: non-numeric version" % what)
    if version is not None and found != str(version):
        raise ExportError("%s: the registry returned version %s" % (what, found))
    run_id, path = str(mv.get("run_id") or ""), ARTIFACT_PATH
    match = _RUN_SOURCE.match(str(mv.get("source") or ""))
    if match:
        run_id, path = match.group(1), match.group(2).strip("/")
    if not run_id or not _SAFE.match(run_id) or ".." in path.split("/"):
        raise ExportError("%s: the version has no usable artifact source" % what)
    return found, run_id, path


def download(fetch, run_id, path, target_dir):
    """Download every file of the run's artifact folder into target_dir; return the names."""
    doc = _json(fetch, API + "artifacts/list", {"run_id": run_id, "path": path}, "artifact listing")
    names = []
    for item in doc.get("files") or []:
        if not isinstance(item, dict) or item.get("is_dir"):
            raise ExportError("the artifact folder holds a sub-directory or an invalid entry")
        name = str(item.get("path", "")).rsplit("/", 1)[-1]
        if not _SAFE.match(name) or name in (".", ".."):
            raise ExportError("the artifact folder holds a file with an unsafe name")
        names.append(name)
    if not names:
        raise ExportError("no artifact files found")
    for name in names:
        status, data = fetch("/get-artifact", {"run_id": run_id, "path": "%s/%s" % (path, name)})
        if status != 200:
            raise ExportError("artifact %s: MLflow answered HTTP %d" % (name, status))
        if len(data) > MAX_FILE_BYTES:
            raise ExportError("artifact %s is larger than %d bytes" % (name, MAX_FILE_BYTES))
        with open(os.path.join(target_dir, name), "wb") as handle:
            handle.write(data)
    return names


def export_version(fetch, out_dir, name=art.MODEL_NAME, version=None, alias=None, layout="release"):
    """Download, verify and write a model version. Returns {'version', 'sha256', 'files'}."""
    if layout not in LAYOUTS:
        raise ExportError("layout must be one of: " + ", ".join(LAYOUTS))
    found, run_id, path = resolve(fetch, name, version, alias)
    staging = tempfile.mkdtemp(prefix="chronosml-export-")
    try:
        download(fetch, run_id, path, staging)
        problems = art.verify_artifact(staging)
        if problems:
            raise ExportError("artifact verification failed: " + "; ".join(problems))
        with open(os.path.join(staging, art.METADATA_FILE), "r", encoding="utf-8") as handle:
            meta_version = str(json.load(handle)["version"])
        if meta_version != found:
            raise ExportError("metadata.json says version %s but the registry says %s" % (meta_version, found))
        with open(os.path.join(staging, art.MODEL_FILE), "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()

        os.makedirs(out_dir, exist_ok=True)
        written = []
        for entry in sorted(os.listdir(staging)):
            target = entry
            if layout == "release" and entry != art.METADATA_FILE:
                target = art.export_name(found) + entry[len(art.MODEL_FILE):]
            with open(os.path.join(staging, entry), "rb") as handle:
                data = handle.read()
            if layout == "release" and entry == art.SHA_FILE:
                data = ("%s  %s\n" % (digest, art.export_name(found))).encode("utf-8")
            with open(os.path.join(out_dir, target), "wb") as handle:
                handle.write(data)
            written.append(target)
        return {"version": found, "sha256": digest, "files": written}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main(argv=None, fetch_factory=http_fetch):
    parser = argparse.ArgumentParser(description="Export a registered chronosml-fraud model version (synthetic data only).")
    parser.add_argument("--tracking-uri", default=os.environ.get("MLFLOW_TRACKING_URI", ""))
    parser.add_argument("--name", default=art.MODEL_NAME)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--version", help="registered model version (integer)")
    which.add_argument("--alias", help="registered model alias, for example champion")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--layout", choices=LAYOUTS, default="release")
    args = parser.parse_args(argv)
    if not args.tracking_uri:
        parser.error("--tracking-uri or MLFLOW_TRACKING_URI is required")
    if args.version is not None and not (args.version.isascii() and args.version.isdigit()):
        parser.error("--version must be a non-negative integer")
    try:
        result = export_version(fetch_factory(args.tracking_uri), args.out, args.name, args.version, args.alias, args.layout)
    except ExportError as exc:
        sys.stderr.write("ERROR: %s\n" % exc)
        return 1
    sys.stdout.write(json.dumps({"model_version": result["version"], "model_sha256": result["sha256"],
                                 "files": result["files"]}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
