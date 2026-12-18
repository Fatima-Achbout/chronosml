"""ChronosML model artifact format (CONTRACT section 7). Python stdlib only.

Services may vendor a byte-identical copy of this file. See ARTIFACT.md.

CLI: python chronosml_artifact.py verify <dir>   (exit 0 valid, 1 invalid, 2 usage)
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime

MODEL_NAME = "chronosml-fraud"
MODEL_FEATURES = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount"]

MODEL_FILE = "model.json"
SHA_FILE = "model.json.sha256"
METADATA_FILE = "metadata.json"
SIGNATURE_FILES = ("model.json.sig", "model.json.bundle", "model.json.pem")
REQUIRED_FILES = (MODEL_FILE, SHA_FILE, METADATA_FILE)
ALLOWED_FILES = REQUIRED_FILES + SIGNATURE_FILES
FORBIDDEN_EXTENSIONS = (
    ".pkl", ".pickle", ".joblib", ".dill", ".pt", ".pth", ".h5", ".keras",
    ".sav", ".npy", ".npz", ".zip", ".tar", ".gz",
)
METADATA_KEYS = ("model_name", "version", "train_date", "metrics", "feature_names", "data_version")

_SHA_LINE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")


def export_name(version):
    """Exported file name for a version: chronosml-fraud-v<version>.json."""
    return "%s-v%s.json" % (MODEL_NAME, version)


def _version_str(version):
    if isinstance(version, bool):
        raise ValueError("version must be a non-negative integer or digit string")
    if isinstance(version, int) and version >= 0:
        return str(version)
    if isinstance(version, str) and version.isascii() and version.isdigit():
        return version
    raise ValueError("version must be a non-negative integer or digit string, got %r" % (version,))


def _write_lf(path, text):
    with open(path, "wb") as handle:
        handle.write(text.encode("utf-8"))


def write_artifact(out_dir, model_json_bytes, metadata):
    """Write model.json, model.json.sha256 and metadata.json into out_dir.

    metadata needs: version, train_date (ISO UTC), metrics (dict), data_version.
    model_name and feature_names default to the contract values.
    Returns the metadata dict that was written.
    """
    if not isinstance(model_json_bytes, (bytes, bytearray)):
        raise TypeError("model_json_bytes must be bytes")
    meta = dict(metadata)
    meta.setdefault("model_name", MODEL_NAME)
    meta.setdefault("feature_names", list(MODEL_FEATURES))
    meta["version"] = _version_str(meta.get("version"))
    missing = [k for k in METADATA_KEYS if k not in meta]
    if missing:
        raise ValueError("missing metadata keys: " + ", ".join(missing))
    os.makedirs(out_dir, exist_ok=True)
    data = bytes(model_json_bytes)
    with open(os.path.join(out_dir, MODEL_FILE), "wb") as handle:
        handle.write(data)
    digest = hashlib.sha256(data).hexdigest()
    _write_lf(os.path.join(out_dir, SHA_FILE), "%s  %s\n" % (digest, MODEL_FILE))
    _write_lf(
        os.path.join(out_dir, METADATA_FILE),
        json.dumps(meta, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
    )
    return meta


def _parse_utc(value):
    if not isinstance(value, str):
        return False
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0


def _check_metadata(path, problems):
    try:
        with open(path, "rb") as handle:
            meta = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        problems.append("metadata.json is not valid JSON: %s" % exc)
        return
    if not isinstance(meta, dict):
        problems.append("metadata.json must be a JSON object")
        return
    for key in METADATA_KEYS:
        if key not in meta:
            problems.append("metadata.json missing key: %s" % key)
    if "model_name" in meta and meta["model_name"] != MODEL_NAME:
        problems.append("metadata.json model_name must be %s, got %r" % (MODEL_NAME, meta["model_name"]))
    if "version" in meta:
        try:
            _version_str(meta["version"])
        except ValueError:
            problems.append("metadata.json version must be a non-negative integer, got %r" % (meta["version"],))
    if "train_date" in meta and not _parse_utc(meta["train_date"]):
        problems.append("metadata.json train_date must be an ISO 8601 UTC timestamp, got %r" % (meta["train_date"],))
    if "metrics" in meta and not isinstance(meta["metrics"], dict):
        problems.append("metadata.json metrics must be an object")
    if "feature_names" in meta and meta["feature_names"] != MODEL_FEATURES:
        problems.append("metadata.json feature_names must equal MODEL_FEATURES (same names, same order)")
    if "data_version" in meta and not (isinstance(meta["data_version"], str) and meta["data_version"]):
        problems.append("metadata.json data_version must be a non-empty string")


def _check_sha(directory, model_bytes, problems):
    try:
        with open(os.path.join(directory, SHA_FILE), "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        problems.append("cannot read %s: %s" % (SHA_FILE, exc))
        return
    lines = raw.decode("utf-8", "replace").split("\n")
    if len(lines) != 2 or lines[1] != "" or "\r" in lines[0]:
        problems.append("model.json.sha256 must be exactly one LF-terminated line")
        return
    match = _SHA_LINE.match(lines[0])
    if not match:
        problems.append("model.json.sha256 format invalid, expected '<64 hex>  model.json'")
        return
    if match.group(2) != MODEL_FILE:
        problems.append("model.json.sha256 must reference model.json, got %r" % match.group(2))
    if model_bytes is not None and match.group(1) != hashlib.sha256(model_bytes).hexdigest():
        problems.append("sha256 mismatch: model.json does not match model.json.sha256")


def verify_artifact(directory):
    """Return a list of problems (empty list means the artifact is valid)."""
    directory = str(directory)
    problems = []
    if not os.path.isdir(directory):
        return ["not a directory: %s" % directory]
    names = sorted(os.listdir(directory))
    for name in names:
        full = os.path.join(directory, name)
        if name.lower().endswith(FORBIDDEN_EXTENSIONS):
            problems.append("forbidden file extension: %s" % name)
        elif name not in ALLOWED_FILES:
            problems.append("unexpected file: %s" % name)
        elif not os.path.isfile(full):
            problems.append("not a regular file: %s" % name)
    for name in REQUIRED_FILES:
        if name not in names:
            problems.append("missing file: %s" % name)

    model_bytes = None
    model_path = os.path.join(directory, MODEL_FILE)
    if MODEL_FILE in names and os.path.isfile(model_path):
        with open(model_path, "rb") as handle:
            model_bytes = handle.read()
        try:
            doc = json.loads(model_bytes.decode("utf-8"))
        except ValueError as exc:
            problems.append("model.json is not valid JSON: %s" % exc)
        else:
            if not isinstance(doc, dict) or "learner" not in doc:
                problems.append("model.json is not an XGBoost JSON model (missing 'learner' key)")
    if SHA_FILE in names and os.path.isfile(os.path.join(directory, SHA_FILE)):
        _check_sha(directory, model_bytes, problems)
    if METADATA_FILE in names and os.path.isfile(os.path.join(directory, METADATA_FILE)):
        _check_metadata(os.path.join(directory, METADATA_FILE), problems)
    return problems


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "verify":
        sys.stderr.write("usage: chronosml_artifact.py verify <dir>\n")
        return 2
    problems = verify_artifact(args[1])
    if problems:
        for problem in problems:
            sys.stderr.write("INVALID: %s\n" % problem)
        return 1
    sys.stdout.write("OK: %s is a valid %s artifact\n" % (args[1], MODEL_NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())
