"""T-051: threat model, policy, checklist and validation points (static checks)."""
import json
import re

import pytest

from tests._lib import contract
from tests._lib.paths import REPO_ROOT

SEC = REPO_ROOT / "security"
THREAT_COLUMNS = ["ID", "Threat", "Asset", "Entry point", "Impact", "Control", "Gate/check", "Owner", "Test"]
VP_COLUMNS = ["ID", "Validation point", "Owner", "Where it runs", "Input", "Blocking condition", "Evidence artifact"]
PLANNED_PREFIX = re.compile(r"^(application|data|models|mlops|security)/")
PLANNED_MARK = re.compile(r"^\s*\(planned (T-\d{3})\)")


def _read(name):
    return (SEC / name).read_text(encoding="utf-8")


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(text, first_header):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("|") and _cells(line)[0] == first_header:
            header = _cells(line)
            sep = lines[i + 1]
            assert re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", sep.strip()), "bad separator: %r" % sep
            assert len(_cells(sep)) == len(header)
            rows = []
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                cells = _cells(row)
                assert len(cells) == len(header), "ragged row: %r" % row
                rows.append(dict(zip(header, cells)))
            return header, rows
    raise AssertionError("table starting with %r not found" % first_header)


def _task_ids():
    data = json.loads((REPO_ROOT / "scripts" / "tasks.json").read_text(encoding="utf-8"))
    tasks = data["tasks"] if isinstance(data, dict) else data
    return {t["id"] for t in tasks}


def _threats():
    header, rows = _table(_read("THREAT_MODEL.md"), "ID")
    assert header == THREAT_COLUMNS
    return rows


def _vps():
    header, rows = _table(_read("VALIDATION_POINTS.md"), "ID")
    assert header == VP_COLUMNS
    return rows


def test_security_files_exist():
    for name in ("THREAT_MODEL.md", "POLICY.md", "CHECKLIST.md", "VALIDATION_POINTS.md", "README.md"):
        assert (SEC / name).is_file(), name


def test_threats_tm01_to_tm08_complete():
    rows = _threats()
    ids = [r["ID"] for r in rows]
    for n in range(1, 9):
        assert "TM-%02d" % n in ids
    assert len(ids) == len(set(ids))
    for r in rows:
        for col in THREAT_COLUMNS:
            assert r[col] and r[col].upper() not in ("TBD", "TODO", "-", "N/A"), (r["ID"], col)
        assert r["Owner"].count("E") >= 1 and re.search(r"E[123]", r["Owner"]), r["ID"]


def test_threat_model_sections():
    text = _read("THREAT_MODEL.md")
    for heading in ("## Scope and assets", "## Trust boundaries", "## Threats", "## Residual risks"):
        assert heading in text
    for asset in ("DVC", "MLflow", "MinIO", "image", "Git", "secret", "Kafka", "Decisions table", "Forecast signal"):
        assert asset.lower() in text.lower(), asset
    assert "SYNTHETIC" in text


def _path_refs(cell):
    """Yield (path, trailing_text) for each backticked path-like token in the cell."""
    for m in re.finditer(r"`([^`]+)`", cell):
        token = m.group(1)
        if "/" in token and " " not in token and not token.startswith("http"):
            yield token, cell[m.end():]


def test_referenced_paths_exist_or_are_planned():
    tasks = _task_ids()
    seen_planned = 0
    for r in _threats():
        for col in ("Entry point", "Control", "Test"):
            for path, after in _path_refs(r[col]):
                if (REPO_ROOT / path).exists():
                    continue
                planned = PLANNED_MARK.match(after)
                assert planned, "%s %s: %s does not exist and is not marked (planned T-0xx)" % (r["ID"], col, path)
                assert PLANNED_PREFIX.match(path), "%s: planned path %s outside allowed prefixes" % (r["ID"], path)
                tid = planned.group(1)
                assert tid in tasks, "%s: unknown task %s" % (r["ID"], tid)
                assert 52 <= int(tid[2:]) <= 94, "%s: %s outside T-052..T-094" % (r["ID"], tid)
                seen_planned += 1
        assert any(True for _ in _path_refs(r["Control"])), "%s control names no path" % r["ID"]
    assert seen_planned > 0


def test_each_control_names_a_contract_job_or_a_path():
    jobs = contract.ci_jobs()
    for r in _threats():
        names_job = any(("`%s`" % j) in r["Control"] or ("`%s`" % j) in r["Gate/check"] or j in r["Gate/check"] for j in jobs)
        assert names_job or re.search(r"VP-[1-7]", r["Gate/check"]) or list(_path_refs(r["Control"])), r["ID"]


def test_all_contract_jobs_in_policy():
    jobs = contract.ci_jobs()
    assert len(jobs) == 9
    policy = _read("POLICY.md")
    for job in jobs:
        assert "`%s`" % job in policy, job


def test_policy_minimum_rules():
    text = _read("POLICY.md")
    for heading in ("## 1. Branch rules", "## 2. Secrets", "## 3. Images", "## 4. Model release",
                    "## 5. Severity definitions", "## 6. Exception process"):
        assert heading in text
    for needle in ("force push", "docs/CODEOWNERS", "ADR-0002", "USER 10001", "CRITICAL", "HIGH",
                   "digest", "XGBoost", "ModelScan", "Cleanlab", "Cosign", "champion", "expiry",
                   "owner", "justification", "Engineer 3", "rotat"):
        assert needle.lower() in text.lower(), needle


def test_validation_points_complete():
    rows = _vps()
    ids = [r["ID"] for r in rows]
    assert ids == ["VP-%d" % n for n in range(1, 8)]
    for r in rows:
        for col in VP_COLUMNS:
            assert r[col], (r["ID"], col)


def test_every_vp_referenced_by_a_threat_control():
    controls = " ".join(r["Control"] for r in _threats())
    for n in range(1, 8):
        assert "VP-%d" % n in controls, "VP-%d not referenced by any control" % n


def test_checklist_has_commands():
    header, rows = _table(_read("CHECKLIST.md"), "#")
    assert header[:3] == ["#", "Item", "Command"]
    assert len(rows) >= 10
    for r in rows:
        assert r["Command"].strip() and r["Item"].strip()
    for path, _ in _path_refs(" ".join(r["Command"] for r in rows)):
        assert (REPO_ROOT / path).exists() or path.startswith("security/"), path
    cmds = " ".join(r["Command"] for r in rows)
    for needle in ("semgrep", "trivy", "cleanlab", "modelscan", "cosign-sign", "verify"):
        assert needle in cmds


def test_readme_lists_documents():
    text = _read("README.md")
    for name in ("THREAT_MODEL.md", "POLICY.md", "CHECKLIST.md", "VALIDATION_POINTS.md"):
        assert name in text
