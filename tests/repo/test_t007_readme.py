import re

import yaml

from tests._lib import paths

README = paths.REPO_ROOT / "README.md"
COMPOSE = paths.REPO_ROOT / "docker-compose.yml"

HEADINGS = [
    "Overview",
    "Team and ownership",
    "Prerequisites",
    "Architecture summary",
    "Quick start",
    "Kind and GitOps quick start",
    "Stub status",
    "Components of the real stack",
    "Stop and reset",
    "Repository layout",
    "Contracts and decisions",
    "Running tests",
]
# project.txt section 7 folders and root files
FOLDERS = [
    "infrastructure/",
    "gitops/",
    "observability/",
    ".github/workflows/",
    "docker-compose.yml",
    "README.md",
    "tests/",
    "docs/",
    "application/",
    "data/",
    "models/",
    "mlops/",
    "security/",
]


def _text():
    return README.read_text(encoding="utf-8")


def _code_lines():
    lines = []
    for block in re.findall(r"```[^\n]*\n(.*?)```", _text(), re.S):
        lines += [l.strip() for l in block.splitlines() if l.strip()]
    return lines


def test_required_headings_exist():
    found = {m.group(1).strip() for m in re.finditer(r"^##\s+(.+)$", _text(), re.M)}
    assert not [h for h in HEADINGS if h not in found]


def test_relative_links_exist():
    text = re.sub(r"```.*?```", "", _text(), flags=re.S)
    targets = re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", text)
    assert targets
    for t in targets:
        if re.match(r"^[a-z][a-z0-9+.-]*:", t) or t.startswith("#"):
            continue
        path = t.split("#", 1)[0]
        assert (paths.REPO_ROOT / path).exists(), t
    for required in ["docs/CODEOWNERS", "docs/CONTRACT.md", "docs/decisions/README.md",
                     "docs/architecture/deployment-view.md"]:
        assert "(%s)" % required in text, required


def test_all_project_folders_mentioned():
    text = _text()
    assert not [f for f in FOLDERS if "`%s`" % f not in text]


def test_compose_commands_match_compose_file():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    profiles = {p for s in compose["services"].values() for p in s.get("profiles", [])}
    cmds = [l for l in _code_lines() if l.startswith("docker compose")]
    assert "docker compose up -d --wait" in cmds
    assert ("docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml "
            "up -d --wait") in cmds
    assert "docker compose ps" in cmds
    assert "docker compose down" in cmds
    assert "docker compose down -v" in cmds
    used = set()
    for c in cmds:
        used.update(re.findall(r"--profile[ =](\S+)", c))
        args = c.split()[2:]
        files = {args[i + 1] for i, a in enumerate(args[:-1]) if a == "-f"}
        for f in files:
            assert (paths.REPO_ROOT / f).is_file(), f
        sub = [a for a in args if not a.startswith("-") and a not in used and a not in files]
        assert sub and sub[0] in {"up", "ps", "down"}, c
    assert used == {"ui"}
    assert used <= profiles


def test_quick_start_has_both_shells_and_env_copy():
    lines = _code_lines()
    assert "Copy-Item .env.example .env" in lines
    assert "cp .env.example .env" in lines
    assert "python -m pytest tests" in lines
    assert "down -v" in _text() and "Warning" in _text()


def _section(title):
    m = re.search(r"^## %s\s*$" % re.escape(title), _text(), re.M)
    assert m, title
    rest = _text()[m.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def test_real_stack_quick_start_runs_init_before_up():
    text = _text()
    quick = _section("Quick start")
    assert r".\infrastructure\scripts\compose.ps1 -Action init" in quick
    assert quick.index("-Action init") < quick.index("docker compose up -d --wait")
    assert "SYNTHETIC" in quick
    assert "-Stubs" in text


def test_stub_status_says_real_services_delivered_and_stubs_kept_for_tests():
    section = _section("Stub status")
    rows = [l for l in section.splitlines() if l.startswith("| ") and "Deliverable" not in l and "---" not in l]
    assert len(rows) == 6
    for row in rows:
        assert "Delivered" in row, row
        assert "Missing" not in row, row
    for name in ("producer", "inference-api", "forecaster"):
        assert "infrastructure/stubs/%s/" % name in section, name
    assert "platform tests" in section


def test_components_section_links_each_real_folder_readme():
    section = _section("Components of the real stack")
    for target in ("application/README.md", "data/README.md", "models/README.md", "mlops/README.md",
                   "security/README.md"):
        assert "(%s)" % target in section, target
        assert (paths.REPO_ROOT / target).is_file(), target
