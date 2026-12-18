"""T-049: model artifact format library (CONTRACT section 7). Synthetic-data demo only."""
import hashlib
import json
import re
import subprocess
import sys

import pytest

from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import docker_run, require_docker

LIB = REPO_ROOT / "models" / "artifact" / "chronosml_artifact.py"
art = load_module(LIB, "t049_chronosml_artifact")

MODEL = json.dumps({"version": [2, 1, 0], "learner": {"objective": "binary:logistic"}}).encode()
META = {"version": 3, "train_date": "2026-12-18T10:00:00Z", "metrics": {"pr_auc": 0.5}, "data_version": "abc123"}


def make(tmp_path, name="art"):
    out = tmp_path / name
    art.write_artifact(out, MODEL, META)
    return out


def test_round_trip(tmp_path):
    out = make(tmp_path)
    assert art.verify_artifact(out) == []
    meta = json.loads((out / "metadata.json").read_text())
    assert meta["model_name"] == "chronosml-fraud" and meta["version"] == "3"
    assert meta["feature_names"] == art.MODEL_FEATURES
    assert (out / "model.json").read_bytes() == MODEL
    raw = (out / "metadata.json").read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    assert list(meta) == sorted(meta)
    sha = (out / "model.json.sha256").read_bytes()
    assert re.fullmatch(rb"[0-9a-f]{64} +model\.json\n", sha)
    assert sha.startswith(hashlib.sha256(MODEL).hexdigest().encode())


def test_signature_files_allowed(tmp_path):
    out = make(tmp_path)
    for name in art.SIGNATURE_FILES:
        (out / name).write_text("sig")
    assert art.verify_artifact(out) == []
    assert art.SIGNATURE_FILES == ("model.json.sig", "model.json.bundle", "model.json.pem")


def test_export_name():
    assert art.export_name(7) == "chronosml-fraud-v7.json"
    assert art.export_name("0") == "chronosml-fraud-v0.json"


def has(problems, text):
    return any(text in p for p in problems)


def test_missing_files(tmp_path):
    for name in art.REQUIRED_FILES:
        out = make(tmp_path, "m_" + name)
        (out / name).unlink()
        assert has(art.verify_artifact(out), "missing file: " + name)
    assert has(art.verify_artifact(tmp_path / "nope"), "not a directory")


def test_sha_mismatch(tmp_path):
    out = make(tmp_path)
    (out / "model.json").write_bytes(MODEL + b" ")
    assert has(art.verify_artifact(out), "sha256 mismatch")


def test_sha_bad_format(tmp_path):
    out = make(tmp_path)
    (out / "model.json.sha256").write_bytes(b"zzz model.json\n")
    assert has(art.verify_artifact(out), "sha256 format invalid")


def test_metadata_problems(tmp_path):
    cases = {
        "missing key: data_version": lambda m: m.pop("data_version"),
        "missing key: metrics": lambda m: m.pop("metrics"),
        "model_name must be chronosml-fraud": lambda m: m.update(model_name="other"),
        "feature_names must equal MODEL_FEATURES": lambda m: m.update(feature_names=["Time", "Amount"]),
        "version must be": lambda m: m.update(version="v1"),
        "train_date must be": lambda m: m.update(train_date="yesterday"),
    }
    for i, (msg, mutate) in enumerate(cases.items()):
        out = make(tmp_path, "c%d" % i)
        path = out / "metadata.json"
        meta = json.loads(path.read_text())
        mutate(meta)
        path.write_text(json.dumps(meta))
        assert has(art.verify_artifact(out), msg), msg
    out = make(tmp_path, "badjson")
    (out / "metadata.json").write_text("{nope")
    assert has(art.verify_artifact(out), "metadata.json is not valid JSON")


def test_feature_order_matters(tmp_path):
    out = make(tmp_path)
    path = out / "metadata.json"
    meta = json.loads(path.read_text())
    meta["feature_names"] = list(reversed(meta["feature_names"]))
    path.write_text(json.dumps(meta))
    assert has(art.verify_artifact(out), "feature_names must equal")


def test_model_json_problems(tmp_path):
    out = make(tmp_path, "notjson")
    garbage = b"\x80\x04pickle"
    (out / "model.json").write_bytes(garbage)
    (out / "model.json.sha256").write_bytes(("%s  model.json\n" % hashlib.sha256(garbage).hexdigest()).encode())
    assert has(art.verify_artifact(out), "model.json is not valid JSON")
    out = make(tmp_path, "nolearner")
    body = b'{"foo": 1}'
    (out / "model.json").write_bytes(body)
    (out / "model.json.sha256").write_bytes(("%s  model.json\n" % hashlib.sha256(body).hexdigest()).encode())
    assert has(art.verify_artifact(out), "missing 'learner' key")


def test_forbidden_and_unexpected_files(tmp_path):
    for ext in art.FORBIDDEN_EXTENSIONS:
        out = make(tmp_path, "f" + ext.strip("."))
        (out / ("model" + ext)).write_bytes(b"x")
        assert has(art.verify_artifact(out), "forbidden file extension: model" + ext)
    out = make(tmp_path, "extra")
    (out / "notes.txt").write_text("x")
    (out / "sub").mkdir()
    problems = art.verify_artifact(out)
    assert has(problems, "unexpected file: notes.txt") and has(problems, "unexpected file: sub")


def run_cli(*args):
    return subprocess.run([sys.executable, str(LIB), *args], capture_output=True, text=True)


def test_cli_exit_codes(tmp_path):
    out = make(tmp_path)
    assert run_cli("verify", str(out)).returncode == 0
    (out / "model.json").write_bytes(b"{}")
    bad = run_cli("verify", str(out))
    assert bad.returncode == 1 and "sha256 mismatch" in bad.stderr
    assert run_cli().returncode == 2
    assert run_cli("verify").returncode == 2
    assert run_cli("check", str(out)).returncode == 2
    assert art.main(["verify", str(out)]) == 1


def test_model_features_match_contract_source():
    schemas = REPO_ROOT / "application" / "schemas" / "chronosml_schemas.py"
    if schemas.exists():
        expected = list(load_module(schemas, "t049_schemas").MODEL_FEATURES)
    else:
        expected = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount"]
    assert art.MODEL_FEATURES == expected
    assert len(expected) == 30


@pytest.mark.live
def test_sha_file_passes_sha256sum(tmp_path):
    require_docker()
    out = make(tmp_path)
    res = docker_run("bash", ["-c", "sha256sum -c model.json.sha256"],
                     mounts=[(out, "/art", "ro")], workdir="/art", entrypoint="bash")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "model.json: OK" in res.stdout
