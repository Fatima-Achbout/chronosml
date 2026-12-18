"""T-015: Dockerfile policy (CONTRACT.md section 8).

Every Dockerfile under infrastructure/, application/, models/, mlops/ and security/
must pass (present and future). Violations fail the test.
"""

from tests._lib import dockerfile_policy
from tests._lib.paths import REPO_ROOT

GOOD = """FROM python:3.12-slim-bookworm
WORKDIR /app
USER 10001
EXPOSE 8000
"""


def _write(tmp_path, content, dockerignore=True):
    (tmp_path / "Dockerfile").write_text(content, encoding="utf-8")
    ignore = tmp_path / ".dockerignore"
    if dockerignore:
        ignore.write_text(".git\n", encoding="utf-8")
    return tmp_path / "Dockerfile"


def _has(violations, text):
    return any(text in v for v in violations)


def test_infrastructure_dockerfiles_pass():
    files = dockerfile_policy.find_dockerfiles(REPO_ROOT / "infrastructure")
    assert len(files) >= 3, files
    failures = {str(f.relative_to(REPO_ROOT)): dockerfile_policy.check(f) for f in files}
    failures = {k: v for k, v in failures.items() if v}
    assert not failures, failures


def test_e2_e3_dockerfiles_pass():
    checked = 0
    failures = {}
    for folder in ("application", "models", "mlops", "security"):
        root = REPO_ROOT / folder
        if not root.is_dir():
            continue
        for file in dockerfile_policy.find_dockerfiles(root):
            checked += 1
            violations = dockerfile_policy.check(file)
            if violations:
                failures[file.relative_to(REPO_ROOT).as_posix()] = violations
    assert checked >= 3, checked  # producer, inference-api, models/training
    assert not failures, failures


def test_find_dockerfiles_skips_dockerignore_files(tmp_path):
    (tmp_path / "Dockerfile").write_text(GOOD, encoding="utf-8")
    (tmp_path / "Dockerfile.dockerignore").write_text("*\n", encoding="utf-8")
    (tmp_path / "Dockerfile.dev").write_text(GOOD, encoding="utf-8")
    names = [p.name for p in dockerfile_policy.find_dockerfiles(tmp_path)]
    assert names == ["Dockerfile", "Dockerfile.dev"]


def test_good_dockerfile_passes(tmp_path):
    assert dockerfile_policy.check(_write(tmp_path, GOOD)) == []


def test_missing_tag(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD.replace(":3.12-slim-bookworm", "")))
    assert _has(v, "no explicit tag")


def test_latest_tag(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD.replace("3.12-slim-bookworm", "latest")))
    assert _has(v, "latest")


def test_digest_is_accepted(tmp_path):
    content = GOOD.replace("python:3.12-slim-bookworm", "python@sha256:" + "a" * 64)
    assert dockerfile_policy.check(_write(tmp_path, content)) == []


def test_registry_port_is_not_a_tag(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD.replace("python:3.12-slim-bookworm", "localhost:5000/python")))
    assert _has(v, "no explicit tag")


def test_missing_user(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD.replace("USER 10001\n", "")))
    assert _has(v, "USER 10001")


def test_non_numeric_user(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD.replace("10001", "appuser")))
    assert _has(v, "USER 10001")


def test_user_only_in_builder_stage(tmp_path):
    content = "FROM python:3.12-slim AS build\nUSER 10001\nFROM python:3.12-slim\nCOPY --from=build /a /a\n"
    assert _has(dockerfile_policy.check(_write(tmp_path, content)), "USER 10001")


def test_add_remote_url(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD + "ADD https://example.com/x.tar /x\n"))
    assert _has(v, "ADD")


def test_secret_env_with_default(tmp_path):
    for line in ("ENV DB_PASSWORD=hunter2", "ARG API_TOKEN=abc", "ENV MY_SECRET value", "ENV A=1 SOME_KEY=zzz"):
        v = dockerfile_policy.check(_write(tmp_path, GOOD + line + "\n"))
        assert _has(v, "non-empty default"), line


def test_secret_name_with_empty_default_is_allowed(tmp_path):
    content = GOOD + "ARG API_TOKEN\nENV DB_PASSWORD=\n"
    assert dockerfile_policy.check(_write(tmp_path, content)) == []


def test_missing_dockerignore(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD, dockerignore=False))
    assert _has(v, ".dockerignore")


def test_privileged(tmp_path):
    v = dockerfile_policy.check(_write(tmp_path, GOOD + "RUN docker run --privileged x\n"))
    assert _has(v, "--privileged")


def test_cli_exit_codes(tmp_path, capsys):
    good = tmp_path / "good"
    bad = tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    _write(good, GOOD)
    _write(bad, GOOD.replace("USER 10001\n", ""))
    assert dockerfile_policy.main([str(good)]) == 0
    assert dockerfile_policy.main([str(bad / "Dockerfile")]) == 1
    assert dockerfile_policy.main([]) == 2
    assert "FAIL" in capsys.readouterr().out
