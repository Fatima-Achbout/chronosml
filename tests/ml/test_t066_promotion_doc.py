"""T-066: promotion path document (mlops/PROMOTION.md) and ADR-0016. Static, stdlib only."""
import re

from tests._lib.paths import REPO_ROOT

PROMOTION = REPO_ROOT / "mlops" / "PROMOTION.md"
ADR = REPO_ROOT / "docs" / "decisions" / "0016-model-promotion-conventions.md"
VP = REPO_ROOT / "security" / "VALIDATION_POINTS.md"
HANDOVER = REPO_ROOT / "docs" / "handover.md"
LINK_RE = re.compile(r"\]\(([^)\s]+)\)")


def _tags(path):
    text = path.read_text(encoding="utf-8")
    section = text.split("\n## Tags", 1)[1]
    section = re.split(r"\n## ", section, maxsplit=1)[0]
    tags = re.findall(r"^\|\s*`(chronosml\.[^`]+)`", section, re.M)
    assert tags, path.name
    return tags


def test_every_vp_id_in_promotion_doc():
    ids = sorted(set(re.findall(r"VP-\d+", VP.read_text(encoding="utf-8"))))
    assert ids == ["VP-%d" % i for i in range(1, 8)]
    text = PROMOTION.read_text(encoding="utf-8")
    assert [i for i in ids if i not in text] == []


def test_tag_lists_equal():
    a, b = _tags(PROMOTION), _tags(ADR)
    assert a == b
    for needed in ("chronosml.stage", "chronosml.previous_champion",
                   "chronosml.gate.cleanlab", "chronosml.gate.modelscan",
                   "chronosml.gate.evaluation", "chronosml.gate.signature",
                   "chronosml.gate.<name>.report_sha256"):
        assert needed in a


def test_doc_content():
    text = PROMOTION.read_text(encoding="utf-8")
    assert "```mermaid" in text and "sequenceDiagram" in text
    assert "Failure rule" in text and "Who may do what" in text
    assert "champion" in text and "rollout restart" in text


def test_relative_links_resolve():
    for path in (PROMOTION, ADR):
        for target in LINK_RE.findall(path.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            rel = target.split("#", 1)[0]
            assert (path.parent / rel).exists(), (path.name, target)


def test_adr_in_handover_open_items_and_index():
    open_items = HANDOVER.read_text(encoding="utf-8").split("## Open items", 1)[1]
    assert "ADR-0016" in open_items
    index = (REPO_ROOT / "docs" / "decisions" / "README.md").read_text(encoding="utf-8")
    assert "(0016-model-promotion-conventions.md)" in index
