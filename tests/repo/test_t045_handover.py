import re
from pathlib import Path

from tests._lib import paths

README = paths.REPO_ROOT / "README.md"
HANDOVER = paths.REPO_ROOT / "docs" / "handover.md"
DECISIONS = paths.REPO_ROOT / "docs" / "decisions"
EVIDENCE = paths.REPO_ROOT / "docs" / "evidence"

STATUSES = ["Done (static)", "Done (automated tests)", "Pending manual run", "Pending E2/E3 deliverable"]


def _links(doc):
    text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
    return re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", text)


def _check_links(doc):
    targets = _links(doc)
    assert targets, doc
    missing = []
    for t in targets:
        if re.match(r"^[a-z][a-z0-9+.-]*:", t) or t.startswith("#"):
            continue
        if not (doc.parent / t.split("#", 1)[0]).exists():
            missing.append(t)
    assert not missing, "%s: %s" % (doc.name, missing)


def _handover():
    return HANDOVER.read_text(encoding="utf-8")


def test_readme_links_exist():
    _check_links(README)


def test_handover_links_exist():
    _check_links(HANDOVER)


def test_readme_links_new_sections():
    text = README.read_text(encoding="utf-8")
    for target in ["docs/handover.md", "docs/evidence/README.md", "docs/runbooks/README.md",
                   "docs/decisions/README.md", "docs/architecture/deployment-view.md"]:
        assert "(%s)" % target in text, target
    for dash in ["chronosml-platform", "chronosml-ml-lifecycle", "chronosml-autoscaling"]:
        assert dash in text, dash


def test_handover_lists_runbook_types():
    text = _handover()
    for rb in ["deploy.md", "inspect.md", "scale.md", "upgrade-rollback.md", "recover.md"]:
        assert "runbooks/%s" % rb in text, rb


def test_handover_lists_scenarios_and_milestones():
    text = _handover()
    for n in (1, 2, 3):
        assert "evidence/scenario-%d-" % n in text, n
        assert "runbooks/scenario-%d-" % n in text, n
    for s in ("S1", "S2", "S3", "S4", "S5", "S6"):
        assert re.search(r"^\|\s*%s\s*\|" % s, text, re.M), s


def test_milestone_rows_have_honest_status():
    rows = re.findall(r"^\|\s*(S[1-6])\s*\|.*$", _handover(), re.M)
    assert rows == ["S1", "S2", "S3", "S4", "S5", "S6"]
    for line in re.findall(r"^\|\s*S[1-6]\s*\|.*$", _handover(), re.M):
        assert any(s in line for s in STATUSES), line
    # S5 and S6 need real runs, so they cannot be claimed as done.
    for s in ("S5", "S6"):
        line = re.search(r"^\|\s*%s\s*\|.*$" % s, _handover(), re.M).group(0)
        assert "Pending manual run" in line, s


def test_every_proposed_adr_is_in_open_items():
    text = _handover()
    assert "## Open items" in text
    open_items = text.split("## Open items", 1)[1]
    proposed = []
    for adr in sorted(DECISIONS.glob("0*.md")):
        body = adr.read_text(encoding="utf-8")
        m = re.search(r"^## Status\s*\n+\s*(\w+)", body, re.M)
        assert m, adr.name
        if m.group(1) == "Proposed":
            proposed.append(adr.name[:4])
    assert proposed
    missing = [a for a in proposed if "ADR-%s" % a not in open_items]
    assert not missing, missing
    assert "ADR-0011" in open_items and "ADR-0012" in open_items
    assert "contract" in open_items.lower()


def test_open_items_cover_missing_deliverables_and_evidence():
    open_items = _handover().split("## Open items", 1)[1]
    for word in ["Engineer 2", "Engineer 3", "security/", "mlops/", "TODO(measure)"]:
        assert word in open_items, word


def test_no_pass_verdict_in_evidence_templates():
    templates = [p for p in EVIDENCE.glob("*.md") if p.name != "README.md"]
    assert len(templates) == 5
    for p in templates:
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"\bPASS\b", text), p.name
        assert "NOT RUN" in text, p.name
    # Recorded runs are separate files, checked by test_t096_final.py.


def _tables(text):
    blocks, cur = [], []
    for line in text.splitlines():
        if line.startswith("|"):
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def _cells(line):
    return len(line.strip()[1:-1].split("|"))


def test_handover_tables_are_well_formed():
    blocks = _tables(_handover())
    assert len(blocks) >= 5
    for block in blocks:
        for line in block:
            assert line.startswith("|") and line.rstrip().endswith("|"), line
            assert "||" not in line, line
        assert len(block) >= 3, block
        assert re.match(r"^\|(\s*:?-+:?\s*\|)+$", block[1]), block[1]
        width = _cells(block[0])
        for line in block:
            assert _cells(line) == width, line


def test_each_proposed_adr_has_its_own_row():
    open_items = _handover().split("## Open items", 1)[1]
    rows = re.findall(r"^\| (ADR-\d{4}) \|.*\| Proposed \|$", open_items, re.M)
    expected = []
    for p in sorted(DECISIONS.glob("0*.md")):
        if re.search(r"^## Status\s*\n+\s*Proposed", p.read_text(encoding="utf-8"), re.M):
            expected.append("ADR-" + p.name[:4])
    assert expected
    assert rows == expected


def _live_folders():
    folders = set()
    for f in (paths.REPO_ROOT / "tests").rglob("*.py"):
        if f.name != Path(__file__).name and "pytest.mark.live" in f.read_text(encoding="utf-8"):
            folders.add(f.parent.name)
    return folders


def test_documented_test_commands_split_by_live_marker():
    live = _live_folders()
    assert {"static", "stubs", "e2e"} <= live
    for doc in (README, paths.REPO_ROOT / "tests" / "README.md"):
        text = doc.read_text(encoding="utf-8")
        assert '-m "not live"' in text, doc.name
        assert "-m live" in text, doc.name
        for line in text.splitlines():
            if "pytest" in line and 'not live' in line:
                for folder in live:
                    assert "tests/%s" % folder not in line, (doc.name, line)
            if "pytest" in line and "-m live" not in line and "not live" not in line:
                # a documented command that selects a folder must not claim static scope
                assert not re.search(r"static (tests )?only", line, re.I), (doc.name, line)


def test_text_files_have_no_bom_and_end_with_newline():
    for f in (README, HANDOVER, paths.REPO_ROOT / "tests" / "README.md",
              Path(__file__), Path(__file__).with_name("test_t007_readme.py")):
        data = f.read_bytes()
        assert not data.startswith(b"\xef\xbb\xbf"), f.name
        assert data.endswith(b"\n"), f.name
