import re

import pytest

from tests._lib import contract

EXPECTED_PORTS = {
    "producer": [8001],
    "inference-api": [8000],
    "forecaster": [8002],
    "redpanda": [9092, 9644],
    "postgres": [5432],
    "minio": [9000, 9001],
    "mlflow": [5000],
    "prefect": [4200],
    "victoriametrics": [8428],
    "grafana": [3000],
}
SECRETS = ["POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY", "GRAFANA_ADMIN_PASSWORD"]
JOBS = ["test", "semgrep", "build", "trivy", "cleanlab", "modelscan", "cosign-sign", "verify", "deploy"]


def _read_env_example(repo_root):
    text = (repo_root / ".env.example").read_text(encoding="utf-8")
    pairs = []
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            pairs.append((key, value))
    return text, pairs


def test_services():
    svc = contract.services()
    assert len(svc) == 10
    assert {k: v["ports"] for k, v in svc.items()} == EXPECTED_PORTS
    assert all(v["owner"] for v in svc.values())


def test_env_vars_count():
    assert len(contract.env_vars()) == 23


def test_metrics():
    m = contract.metrics()
    assert len(m) == 12
    assert m["chronosml_http_requests_total"] == {"type": "counter", "labels": ["method", "path", "status"]}
    assert m["chronosml_model_info"]["type"] == "gauge"
    assert m["chronosml_errors_total"]["labels"] == ["service", "type"]
    assert m["chronosml_forecast_requests_per_second"]["labels"] == ["horizon"]
    assert m["chronosml_db_write_duration_seconds"]["labels"] == []


def test_latency_buckets():
    assert contract.latency_buckets() == [0.001, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0]


def test_resource_budget():
    b = contract.resource_budget()
    assert len(b) == 10
    assert list(b) == list(EXPECTED_PORTS) or set(b) == set(EXPECTED_PORTS)
    assert b["inference-api"] == (1.0, 768)
    assert b["redpanda"] == (1.0, 1024)
    assert b["producer"] == (0.25, 256)
    assert b["prefect"] == (0.5, 1024)


def test_namespaces():
    assert contract.namespaces() == ["chronosml-app", "chronosml-data", "chronosml-mlops", "chronosml-obs"]


def test_ci_jobs():
    assert contract.ci_jobs() == JOBS


def test_env_example_matches_contract(repo_root):
    text, pairs = _read_env_example(repo_root)
    assert pairs == list(contract.env_vars().items())
    header = [ln for ln in text.splitlines() if ln.startswith("#")]
    assert header == contract.dotenv_header()
    assert text.splitlines()[0].startswith("# ChronosML - Contract v1.0")


@pytest.mark.parametrize("name", SECRETS)
def test_secret_placeholders(repo_root, name):
    _, pairs = _read_env_example(repo_root)
    assert dict(pairs)[name] == "change-me-dev-only"


def test_only_secret_vars_use_placeholder(repo_root):
    _, pairs = _read_env_example(repo_root)
    assert sorted(k for k, v in pairs if v == "change-me-dev-only") == sorted(SECRETS)


def test_env_is_gitignored(repo_root):
    lines = [ln.strip().lstrip("\ufeff") for ln in (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert ".env" in lines
    assert ".env.example" not in lines


def test_runtime_conventions_rows_and_ports(repo_root):
    text = (repo_root / "docs" / "conventions" / "runtime-conventions.md").read_text(encoding="utf-8")
    rows = [ln for ln in text.splitlines() if ln.startswith("|")]
    for name, ports in contract.services().items():
        matching = [r for r in rows if r.split("|")[1].strip() == "`%s`" % name]
        assert len(matching) == 1, "no single table row for %s" % name
        for port in ports["ports"]:
            assert re.search(r"\b%d\b" % port, matching[0]), "port %d missing in row of %s" % (port, name)
            assert re.search(r"\b%d\b" % port, text)


def test_runtime_conventions_content(repo_root):
    text = (repo_root / "docs" / "conventions" / "runtime-conventions.md").read_text(encoding="utf-8")
    for needle in [
        "rpk cluster health", "pg_isready", "/minio/health/live", "/minio/health/ready",
        "/health", "/ready", "/api/health", "E1 assumption", "${VAR:?message}",
        ".svc.cluster.local", "LOG_LEVEL", "stdout", "fail fast",
    ]:
        assert needle in text, needle
    assert "<service>.<namespace>.svc.cluster.local" in text
