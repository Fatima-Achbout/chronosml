import pytest

E1 = {"@chronosml/e1-platform"}
E2 = {"@chronosml/e2-ml"}
E3 = {"@chronosml/e3-security"}
ALL = E1 | E2 | E3

EXPECTED = {
    "/infrastructure/": E1,
    "/gitops/": E1,
    "/observability/": E1,
    "/.github/workflows/": E1,
    "/docker-compose.yml": E1,
    "/README.md": E1,
    "/.env.example": E1,
    "/application/": E2,
    "/mlops/": E2,
    "/data/": E2,
    "/models/": E2,
    "/security/": E3,
    "/tests/": ALL,
    "/docs/": ALL,
    "/docs/CONTRACT.md": ALL,
}

CI_JOBS = [
    "test", "semgrep", "build", "trivy", "cleanlab",
    "modelscan", "cosign-sign", "verify", "deploy",
]
HEADINGS = ["Branch naming", "Pull requests", "Contract changes", "Manual GitHub settings"]


@pytest.fixture(scope="module")
def rules(repo_root):
    text = (repo_root / "docs" / "CODEOWNERS").read_text(encoding="utf-8")
    parsed = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        parsed[parts[0]] = parts[1:]
    return parsed


@pytest.mark.parametrize("pattern", sorted(EXPECTED))
def test_pattern_has_expected_owners(rules, pattern):
    assert pattern in rules, f"missing pattern {pattern}"
    assert set(rules[pattern]) == EXPECTED[pattern]
    assert len(rules[pattern]) == len(set(rules[pattern]))


def test_all_owner_tokens_start_with_at(rules):
    assert rules
    for pattern, owners in rules.items():
        assert owners, f"{pattern} has no owner"
        for owner in owners:
            assert owner.startswith("@"), f"{pattern}: {owner}"


def test_placeholder_notice_in_codeowners(repo_root):
    text = (repo_root / "docs" / "CODEOWNERS").read_text(encoding="utf-8")
    first_lines = [l for l in text.splitlines() if l.strip()][:6]
    assert any("replace" in l.lower() for l in first_lines) or "replace" in text[:600].lower()


def test_contributing_content(repo_root):
    text = (repo_root / "docs" / "CONTRIBUTING.md").read_text(encoding="utf-8")
    for job in CI_JOBS:
        assert f"`{job}`" in text, job
    for heading in HEADINGS:
        assert any(
            line.startswith("#") and heading in line for line in text.splitlines()
        ), heading
    assert "@chronosml/e1-platform" in text
    assert "docker compose up" in text


def test_pr_template_checklist(repo_root):
    text = (repo_root / "docs" / "pull_request_template.md").read_text(encoding="utf-8")
    items = [l for l in text.splitlines() if l.lstrip().startswith("- [ ]")]
    assert len(items) >= 6
