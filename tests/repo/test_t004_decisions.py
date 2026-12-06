import re

from tests._lib import paths

DEC = paths.REPO_ROOT / "docs" / "decisions"
HEADINGS = [
    "Status", "Decider", "Contract reference", "Context",
    "Options considered", "Decision", "Consequences", "How to change",
]
STATUSES = {"Proposed", "Accepted", "Superseded"}
STATUS_RE = re.compile(r"^## Status\s*\n+\s*(\S[^\n]*)", re.M)


def _adrs():
    return sorted(DEC.glob("[0-9][0-9][0-9][0-9]-*.md"))


def _readme():
    return (DEC / "README.md").read_text(encoding="utf-8")


def test_index_matches_files():
    indexed = set(re.findall(r"\]\((\d{4}-[^)]+\.md)\)", _readme()))
    assert indexed == {p.name for p in _adrs()}


def test_ids_0001_to_0015_present():
    ids = [p.name[:4] for p in _adrs()]
    assert len(ids) == len(set(ids))
    assert {f"{i:04d}" for i in range(1, 16)} <= set(ids)


def test_index_columns():
    header = next(l for l in _readme().splitlines() if l.startswith("| ID"))
    cols = [c.strip().lower() for c in header.strip().strip("|").split("|")]
    assert cols == ["id", "title", "status", "decider", "contract ref"]


def test_required_headings_and_status():
    for p in _adrs():
        text = p.read_text(encoding="utf-8")
        found = re.findall(r"^## (.+?)\s*$", text, re.M)
        for h in HEADINGS:
            assert h in found, f"{p.name} missing heading {h}"
        m = STATUS_RE.search(text)
        assert m and m.group(1).strip() in STATUSES, p.name


def test_index_status_matches_file():
    lines = _readme().splitlines()
    for p in _adrs():
        status = STATUS_RE.search(p.read_text(encoding="utf-8")).group(1).strip()
        row = next(l for l in lines if p.name in l)
        assert f"| {status} |" in row, p.name


def test_contract_change_adrs_are_proposed():
    for n in ("0011", "0012", "0013"):
        text = next(p for p in _adrs() if p.name.startswith(n)).read_text(encoding="utf-8")
        assert "contract" in text and "Proposed" in text, n
