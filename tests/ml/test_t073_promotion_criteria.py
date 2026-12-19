"""T-073: promotion evaluation criteria (mlops/promotion). Host test: stdlib, PyYAML, numpy."""
import copy
import importlib.util
import json
import math

import pytest
import yaml

from tests._lib.paths import REPO_ROOT

PROMO = REPO_ROOT / "mlops" / "promotion"
_spec = importlib.util.spec_from_file_location("t073_evaluate", PROMO / "evaluate.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)

NAN = float("nan")


@pytest.fixture(scope="module")
def criteria():
    return ev.load_criteria(PROMO / "criteria.yaml")


def m(pr_auc=0.9, recall=0.8, precision=0.8):
    return {"pr_auc": pr_auc, "recall": recall, "precision": precision}


def names(result):
    return {c["name"]: c["passed"] for c in result.checks}


def test_committed_criteria_valid(criteria):
    assert criteria["threshold"] == 0.5
    assert set(criteria["absolute"]) == {"min_pr_auc", "min_recall", "min_precision"}
    assert set(criteria["relative"]) == {"pr_auc_tolerance", "recall_tolerance"}


@pytest.mark.parametrize("candidate,champion,expected", [
    (m(), None, True),                                   # no champion: absolute only
    (m(), m(), True),                                    # equal
    (m(0.5, 0.5, 0.5), None, True),                      # absolute boundaries
    (m(0.4999, 0.9, 0.9), None, False),
    (m(0.9, 0.4999, 0.9), None, False),
    (m(0.9, 0.9, 0.4999), None, False),
    (m(0.88, 0.8, 0.8), m(0.9, 0.8, 0.8), True),         # relative pr_auc boundary (-0.02)
    (m(0.8799, 0.8, 0.8), m(0.9, 0.8, 0.8), False),
    (m(0.9, 0.78, 0.8), m(0.9, 0.8, 0.8), True),         # relative recall boundary
    (m(0.9, 0.7799, 0.8), m(0.9, 0.8, 0.8), False),
    (m(0.95, 0.95, 0.5), m(0.9, 0.8, 0.99), True),       # precision has no relative rule
    (m(0.4, 0.4, 0.4), m(0.3, 0.3, 0.3), False),         # better than champion, below minimums
    (m(0.9, 0.8, 0.8), m(0.99, 0.99, 0.99), False),      # worse than champion
])
def test_compare_table(criteria, candidate, champion, expected):
    result = ev.compare(candidate, champion, criteria)
    assert result.passed is expected
    assert result.passed == (not result.reasons)
    assert result.passed == all(c["passed"] for c in result.checks)


def test_checks_structure_and_count(criteria):
    alone = ev.compare(m(), None, criteria)
    assert [c["name"] for c in alone.checks] == [
        "absolute_pr_auc", "absolute_recall", "absolute_precision"]
    both = ev.compare(m(), m(), criteria)
    assert len(both.checks) == 5
    for check in both.checks:
        assert set(check) == {"name", "value", "threshold", "passed"}
    rel = {c["name"]: c for c in both.checks}["relative_pr_auc"]
    assert math.isclose(rel["threshold"], 0.9 - criteria["relative"]["pr_auc_tolerance"])


def test_failure_reason_names_the_check(criteria):
    result = ev.compare(m(0.9, 0.7, 0.8), m(), criteria)
    assert not result.passed
    assert names(result)["relative_recall"] is False
    assert any(r.startswith("relative_recall") for r in result.reasons)


@pytest.mark.parametrize("bad", [
    {"pr_auc": NAN, "recall": 0.8, "precision": 0.8},
    {"pr_auc": 0.9, "recall": float("inf"), "precision": 0.8},
    {"pr_auc": 0.9, "recall": 0.8},                                   # missing key
    {"pr_auc": 0.9, "recall": 0.8, "precision": 0.8, "f1": 0.8},      # unknown key
    {"pr_auc": 0.9, "recall": 0.8, "precision": None},
    {"pr_auc": 0.9, "recall": 0.8, "precision": "0.8"},
    {"pr_auc": 0.9, "recall": 0.8, "precision": True},
    {"pr_auc": 1.5, "recall": 0.8, "precision": 0.8},
    {"pr_auc": 0.9, "recall": -0.1, "precision": 0.8},
    {},
    None,
    [0.9, 0.8, 0.8],
])
def test_bad_candidate_fails_closed(criteria, bad):
    for champion in (None, m()):
        result = ev.compare(bad, champion, criteria)
        assert result.passed is False and result.reasons and result.checks == []


def test_bad_champion_fails_closed(criteria):
    for bad in ({"pr_auc": NAN, "recall": 0.8, "precision": 0.8}, {"recall": 0.8}, {}, "x"):
        result = ev.compare(m(), bad, criteria)
        assert result.passed is False
        assert any(r.startswith("champion") for r in result.reasons)


def test_empty_champion_is_not_missing_champion(criteria):
    assert ev.compare(m(), {}, criteria).passed is False


def _mutated(criteria, fn):
    data = copy.deepcopy(criteria)
    fn(data)
    return data


@pytest.mark.parametrize("fn", [
    lambda d: d.pop("absolute"),
    lambda d: d.pop("relative"),
    lambda d: d.pop("threshold"),
    lambda d: d["absolute"].pop("min_recall"),
    lambda d: d["absolute"].update(min_f1=0.5),
    lambda d: d["relative"].update(extra=0.1),
    lambda d: d.update(unknown=1),
    lambda d: d["absolute"].update(min_recall=NAN),
    lambda d: d["absolute"].update(min_recall=1.5),
    lambda d: d["relative"].update(recall_tolerance=-0.01),
    lambda d: d["relative"].update(pr_auc_tolerance="0.02"),
    lambda d: d.update(threshold=True),
    lambda d: d.update(absolute=[1, 2]),
])
def test_invalid_criteria_fail_closed(criteria, fn):
    bad = _mutated(criteria, fn)
    with pytest.raises(ev.CriteriaError):
        ev.validate_criteria(bad)
    result = ev.compare(m(), None, bad)
    assert result.passed is False and result.reasons


@pytest.mark.parametrize("not_a_mapping", [None, [], "text", 3])
def test_criteria_not_a_mapping(not_a_mapping):
    assert ev.compare(m(), None, not_a_mapping).passed is False


@pytest.mark.parametrize("text", [
    "absolute: [unclosed",
    "a: b: c: [",
    "",
    "- just\n- a list\n",
    "version: 1\nthreshold: 0.5\nabsolute:\n  min_pr_auc: 0.5\n",
    "\tbad: tab\n",
])
def test_malformed_yaml_file(tmp_path, text):
    path = tmp_path / "criteria.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ev.CriteriaError):
        ev.load_criteria(path)


def test_missing_and_binary_file(tmp_path):
    with pytest.raises(ev.CriteriaError):
        ev.load_criteria(tmp_path / "absent.yaml")
    binary = tmp_path / "bin.yaml"
    binary.write_bytes(b"\xff\xfe\x00\x80")
    with pytest.raises(ev.CriteriaError):
        ev.load_criteria(binary)


def test_custom_criteria_file_round_trip(tmp_path, criteria):
    data = _mutated(criteria, lambda d: d["absolute"].update(min_recall=0.9))
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    loaded = ev.load_criteria(path)
    assert ev.compare(m(0.9, 0.85, 0.8), None, loaded).passed is False
    assert ev.compare(m(0.9, 0.85, 0.8), None, criteria).passed is True


def test_report_json_structure(tmp_path, criteria):
    cand, champ = m(0.9, 0.7, 0.8), m()
    result = ev.compare(cand, champ, criteria)
    path = tmp_path / "evaluation.json"
    ev.write_report(path, result, cand, champ, criteria, "2026-01-01T00:00:00Z")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert set(report) == {"passed", "checks", "reasons", "candidate_metrics", "champion_metrics",
                           "criteria", "champion_present", "generated_at", "synthetic_data", "note"}
    assert report["passed"] is False and report["champion_present"] is True
    assert report["synthetic_data"] is True
    assert report["candidate_metrics"] == cand and report["criteria"] == criteria
    assert all(set(c) == {"name", "value", "threshold", "passed"} for c in report["checks"])
    assert report["reasons"] == result.reasons
    assert "E3" in report["note"]


def test_report_without_champion_and_failed_input(tmp_path, criteria):
    result = ev.compare(m(), None, criteria)
    report = ev.write_report(tmp_path / "r.json", result, m(), None, criteria, "t")
    assert report["champion_present"] is False and report["champion_metrics"] is None
    bad = ev.compare({"pr_auc": NAN, "recall": 0.8, "precision": 0.8}, None, criteria)
    path = tmp_path / "bad.json"
    ev.write_report(path, bad, None, None, criteria, "t")
    assert json.loads(path.read_text(encoding="utf-8"))["passed"] is False  # valid JSON, no NaN


def test_score_metrics_known_values():
    y = [1, 1, 0, 0]
    perfect = ev.score_metrics(y, [0.9, 0.8, 0.2, 0.1], 0.5)
    assert perfect == {"pr_auc": 1.0, "recall": 1.0, "precision": 1.0}
    mixed = ev.score_metrics(y, [0.9, 0.3, 0.6, 0.1], 0.5)
    assert mixed["recall"] == 0.5 and mixed["precision"] == 0.5
    assert math.isclose(mixed["pr_auc"], 0.5 * 1.0 + 0.5 * (2 / 3))
    none = ev.score_metrics(y, [0.1, 0.2, 0.3, 0.4], 0.5)
    assert none["recall"] == 0.0 and none["precision"] == 0.0


@pytest.mark.parametrize("y,s", [
    ([], []), ([1, 0], [0.5]), ([0, 0], [0.5, 0.5]), ([1, 2], [0.5, 0.5]), ([1, 0], [NAN, 0.5]),
])
def test_score_metrics_rejects_bad_input(y, s):
    with pytest.raises(ValueError):
        ev.score_metrics(y, s, 0.5)


def test_same_test_set_rescoring_feeds_compare(criteria):
    y = [1, 1, 1, 0, 0, 0, 0, 0]
    champion = ev.score_metrics(y, [0.9, 0.8, 0.7, 0.4, 0.3, 0.2, 0.1, 0.1], criteria["threshold"])
    weak = ev.score_metrics(y, [0.9, 0.2, 0.2, 0.6, 0.6, 0.2, 0.1, 0.1], criteria["threshold"])
    assert ev.compare(champion, None, criteria).passed is True
    assert ev.compare(weak, champion, criteria).passed is False


def test_readme_states_necessary_not_sufficient():
    text = (PROMO / "README.md").read_text(encoding="utf-8")
    assert "necessary but not sufficient" in text
    assert "T-077" in text and "SYNTHETIC" in text
