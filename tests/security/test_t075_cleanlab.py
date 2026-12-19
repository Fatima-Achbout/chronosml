"""T-075: cleanlab data gate security/cleanlab_check.py (CONTRACT section 9 job 5, VP-1 and VP-2). SYNTHETIC data.

Host tests cover the decision logic, the configuration validation and the exit codes with an injected
issue finder. Live tests run 'bash infrastructure/ci/run-gate.sh cleanlab ...' in the image built from
security/cleanlab: the repository is mounted read-only at /repo, a writable temporary directory is the
working directory (reports/cleanlab/report.txt is written there).
"""
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from tests._lib import dockerfile_policy, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

CLEANLAB_DIR = REPO_ROOT / "security" / "cleanlab"
SCRIPT = REPO_ROOT / "security" / "cleanlab_check.py"
THRESHOLDS = CLEANLAB_DIR / "thresholds.yaml"
SCHEMA = REPO_ROOT / "data" / "schema.json"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


check = _load("t075_cleanlab_check", SCRIPT)
gen = _load("t075_generate", REPO_ROOT / "data" / "generate_dataset.py")

GOOD_CONFIG = {
    "version": 1, "max_rows": 20000, "n_splits": 5, "seed": 42, "filter_by": "prune_by_noise_rate",
    "max_issue_fraction": 0.01, "per_class_max_issue_fraction": {"0": 0.01, "1": 0.2}, "top_suspicious": 5,
}


def _pins(path):
    pins = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s#]+)", line.strip())
        if match:
            pins[match.group(1).lower()] = match.group(2)
    return pins


def _config(**changes):
    config = json.loads(json.dumps(GOOD_CONFIG))
    config.update(changes)
    return config


def _write_config(tmp_path, config, name="thresholds.yaml"):
    path = tmp_path / name
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def _metrics(labels, issues):
    return check.compute_metrics(labels, issues, len(labels))


# ------------------------------------------------------------------ host: files and pins
def test_numpy_pin_equals_the_app_requirements_pin():
    ours, app = _pins(CLEANLAB_DIR / "requirements.txt"), _pins(REPO_ROOT / "tests" / "requirements-app.txt")
    assert ours["numpy"] == app["numpy"]
    assert {"cleanlab", "scikit-learn", "numpy", "pyyaml"} <= set(ours)
    lines = [l.strip() for l in (CLEANLAB_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines and all("==" in l for l in lines), lines


def test_image_files_follow_the_dockerfile_policy():
    dockerfile = CLEANLAB_DIR / "Dockerfile"
    assert dockerfile_policy.check(dockerfile) == []
    text = dockerfile.read_text(encoding="utf-8")
    assert "USER 10001" in text and "python:3.12-slim-bookworm" in text and ":latest" not in text
    assert (CLEANLAB_DIR / ".dockerignore").is_file()


def test_committed_thresholds_are_valid_and_cover_both_classes():
    config = check.load_config(str(THRESHOLDS))
    assert set(config["per_class_max_issue_fraction"]) == {"0", "1"}
    assert 0 < config["max_issue_fraction"] < 1
    assert config["n_splits"] == 5 and config["filter_by"] in check.FILTER_BY


def test_readme_documents_the_calibration_command():
    text = (CLEANLAB_DIR / "README.md").read_text(encoding="utf-8")
    assert "calibrate.py" in text and "--seeds" in text and "SYNTHETIC" in text
    assert (CLEANLAB_DIR / "calibrate.py").is_file()


# ------------------------------------------------------------------ host: configuration
@pytest.mark.parametrize("changes", [
    {"version": 2}, {"max_rows": 10}, {"max_rows": "20000"}, {"n_splits": 1}, {"n_splits": True},
    {"seed": -1}, {"filter_by": "magic"}, {"max_issue_fraction": 1.5}, {"max_issue_fraction": -0.1},
    {"max_issue_fraction": "0.1"}, {"max_issue_fraction": float("nan")}, {"max_issue_fraction": True},
    {"per_class_max_issue_fraction": {}}, {"per_class_max_issue_fraction": {"0": 2}},
    {"per_class_max_issue_fraction": {"fraud": 0.1}}, {"per_class_max_issue_fraction": [0.1]},
    {"top_suspicious": -1}, {"surprise": 1},
])
def test_invalid_configuration_is_rejected(changes):
    with pytest.raises(check.ConfigError):
        check.validate_config(_config(**changes))


@pytest.mark.parametrize("missing", sorted(check.REQUIRED_KEYS))
def test_every_threshold_key_is_required(missing):
    config = _config()
    del config[missing]
    with pytest.raises(check.ConfigError) as exc:
        check.validate_config(config)
    assert missing in str(exc.value)


def test_config_defaults_and_non_mapping():
    config = _config()
    del config["top_suspicious"]
    assert check.validate_config(config)["top_suspicious"] == 20
    with pytest.raises(check.ConfigError):
        check.validate_config(["not", "a", "mapping"])


def test_load_config_reports_unreadable_and_malformed_files(tmp_path):
    with pytest.raises(check.ConfigError):
        check.load_config(str(tmp_path / "missing.yaml"))
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(check.ConfigError):
        check.load_config(str(bad))
    assert check.load_config(str(_write_config(tmp_path, GOOD_CONFIG)))["seed"] == 42


# ------------------------------------------------------------------ host: decision logic
def test_decision_passes_below_and_at_the_limits():
    labels = [0] * 90 + [1] * 10
    config = check.validate_config(_config(max_issue_fraction=0.05, per_class_max_issue_fraction={"0": 0.1, "1": 0.2}))
    assert check.decide(_metrics(labels, []), config) == (False, [])
    blocked, reasons = check.decide(_metrics(labels, [0, 1, 2, 3, 4]), config)  # 5 percent equals the limit
    assert (blocked, reasons) == (False, [])


def test_decision_blocks_on_the_overall_fraction():
    labels = [0] * 90 + [1] * 10
    config = check.validate_config(_config(max_issue_fraction=0.05, per_class_max_issue_fraction={"0": 1, "1": 1}))
    blocked, reasons = check.decide(_metrics(labels, list(range(6))), config)
    assert blocked and len(reasons) == 1 and "overall" in reasons[0]


def test_decision_blocks_on_one_class_only():
    labels = [0] * 90 + [1] * 10
    config = check.validate_config(_config(max_issue_fraction=0.5, per_class_max_issue_fraction={"0": 0.5, "1": 0.1}))
    blocked, reasons = check.decide(_metrics(labels, [95, 96]), config)  # 2 of 10 in class 1, 2 percent overall
    assert blocked and len(reasons) == 1 and "class 1" in reasons[0]


def test_metrics_counts_and_fractions():
    metrics = _metrics([0, 0, 0, 0, 1, 1], [0, 5])
    assert metrics["issues"] == 2 and metrics["rows_checked"] == 6 and metrics["sampled"] is False
    assert metrics["issue_fraction"] == pytest.approx(1 / 3)
    assert metrics["per_class"]["0"] == {"rows": 4, "issues": 1, "issue_fraction": 0.25}
    assert metrics["per_class"]["1"] == {"rows": 2, "issues": 1, "issue_fraction": 0.5}
    assert check.compute_metrics([0, 1], [], 10)["sampled"] is True


def test_missing_per_class_limit_fails_closed():
    config = check.validate_config(_config(per_class_max_issue_fraction={"0": 0.1}))
    with pytest.raises(check.GateError):
        check.decide(_metrics([0, 0, 1, 1], []), config)


# ------------------------------------------------------------------ host: exit codes with fakes
@pytest.fixture()
def workdir(tmp_path):
    csv_path = tmp_path / "clean.csv"
    gen.generate(csv_path, rows=600, seed=3, fraud_rate=0.1, profile="normal")
    config = _write_config(tmp_path, _config(max_rows=1000, max_issue_fraction=0.05,
                                             per_class_max_issue_fraction={"0": 0.05, "1": 0.2}))
    return tmp_path, csv_path, config


def _argv(tmp_path, csv_path, config, *extra):
    return ["--data", str(csv_path), "--schema", str(SCHEMA), "--config", str(config),
            "--report-dir", str(tmp_path / "out"), *extra]


class Finder:
    def __init__(self, positions):
        self.positions, self.calls = positions, []

    def __call__(self, features, labels, params):
        self.calls.append((features.shape, len(labels), params["seed"]))
        return self.positions


def test_pass_writes_summary_with_hashes_and_equal_report(workdir, capsys):
    tmp_path, csv_path, config = workdir
    finder = Finder([5, 1])
    assert check.main(_argv(tmp_path, csv_path, config), find_issues=finder) == 0
    out = capsys.readouterr().out
    report = (tmp_path / "out" / "report.txt").read_text(encoding="utf-8")
    assert out == report and "decision: PASS (exit code 0)" in report and "SYNTHETIC" in report
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    data = csv_path.read_bytes()
    assert summary["data_path"] == str(csv_path)
    assert summary["data_md5"] == hashlib.md5(data).hexdigest()
    assert summary["data_sha256"] == hashlib.sha256(data).hexdigest()
    assert summary["decision"] == "pass" and summary["exit_code"] == 0 and summary["synthetic"] is True
    assert summary["issue_indices"] == [5, 1] and summary["top_suspicious_indices"] == [5, 1]
    assert summary["metrics"]["rows_checked"] == 600 and summary["metrics"]["issues"] == 2
    assert "5, 1" in report and finder.calls == [((600, 30), 600, 42)]


def test_block_when_the_fraction_is_over_the_limit(workdir, capsys):
    tmp_path, csv_path, config = workdir
    assert check.main(_argv(tmp_path, csv_path, config), find_issues=Finder(list(range(100)))) == 1
    out = capsys.readouterr().out
    assert "decision: BLOCK (exit code 1)" in out and "reason: overall issue_fraction" in out
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["decision"] == "block" and len(summary["top_suspicious_indices"]) == 5


def test_subsample_maps_positions_back_to_csv_rows(tmp_path):
    csv_path = tmp_path / "big.csv"
    gen.generate(csv_path, rows=1200, seed=4, fraud_rate=0.1, profile="normal")
    config = _write_config(tmp_path, _config(max_rows=300))
    seen = {}

    def finder(features, labels, params):
        seen["n"] = len(labels)
        return [0, 299]

    code = check.main(_argv(tmp_path, csv_path, config), find_issues=finder)
    assert code == 0 and seen["n"] == 300
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["metrics"]["sampled"] is True and summary["metrics"]["rows_total"] == 1200
    first, last = summary["issue_indices"]
    assert 0 <= first < last < 1200 and last > 299  # CSV indices, not positions in the subsample


def test_subsample_is_stratified_and_seeded():
    import numpy as np
    labels = np.array([0] * 950 + [1] * 50)
    one = check.stratified_subsample(labels, 200, 5, 7)
    assert one.tolist() == check.stratified_subsample(labels, 200, 5, 7).tolist()
    assert one.tolist() != check.stratified_subsample(labels, 200, 5, 8).tolist()
    assert len(one) == 200 and int((labels[one] == 1).sum()) == 10
    assert check.stratified_subsample(labels, 5000, 5, 7).tolist() == list(range(1000))


def test_missing_data_file_exits_2(workdir, capsys):
    tmp_path, _, config = workdir
    assert check.main(_argv(tmp_path, tmp_path / "nope.csv", config), find_issues=Finder([])) == 2
    out = capsys.readouterr().out
    assert "decision: ERROR (exit code 2)" in out and "does not exist" in out
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["decision"] == "error" and summary["data_md5"] is None


def test_bad_config_or_schema_exits_2(workdir):
    tmp_path, csv_path, config = workdir
    bad = _write_config(tmp_path, _config(max_issue_fraction=7), "bad.yaml")
    assert check.main(_argv(tmp_path, csv_path, bad), find_issues=Finder([])) == 2
    assert check.main(_argv(tmp_path, csv_path, tmp_path / "none.yaml"), find_issues=Finder([])) == 2
    argv = _argv(tmp_path, csv_path, config)
    argv[argv.index("--schema") + 1] = str(tmp_path / "none.json")
    assert check.main(argv, find_issues=Finder([])) == 2
    assert check.main(_argv(tmp_path, csv_path, config, "--label-column", "Nope"), find_issues=Finder([])) == 2


def test_cleanlab_not_installed_exits_2(workdir, monkeypatch, capsys):
    tmp_path, csv_path, config = workdir
    monkeypatch.setitem(sys.modules, "cleanlab", None)
    monkeypatch.setitem(sys.modules, "cleanlab.filter", None)
    assert check.main(_argv(tmp_path, csv_path, config)) == 2
    assert "cleanlab is not installed" in capsys.readouterr().out


def test_finder_failures_and_invalid_output_exit_2(workdir):
    tmp_path, csv_path, config = workdir

    def boom(features, labels, params):
        raise RuntimeError("exploded")

    assert check.main(_argv(tmp_path, csv_path, config), find_issues=boom) == 2
    for positions in ([600], [-1], [3, 3], ["x"], None):
        assert check.main(_argv(tmp_path, csv_path, config), find_issues=Finder(positions)) == 2, positions


def test_single_class_data_exits_2(tmp_path):
    csv_path = tmp_path / "one.csv"
    gen.generate(csv_path, rows=200, seed=1, fraud_rate=0.0, profile="normal")
    config = _write_config(tmp_path, _config(max_rows=1000))
    assert check.main(_argv(tmp_path, csv_path, config), find_issues=Finder([])) == 2


def test_schema_errors_block_with_exit_1_and_never_call_the_finder(workdir, capsys):
    tmp_path, csv_path, config = workdir
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    cells = lines[2].split(",")
    cells[-1] = "2"
    lines[2] = ",".join(cells)
    cells = lines[3].split(",")
    cells[5] = "nan"
    lines[3] = ",".join(cells)
    lines[4] = lines[4] + ",1"
    bad = tmp_path / "bad.csv"
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    finder = Finder([])
    assert check.main(_argv(tmp_path, bad, config), find_issues=finder) == 1
    out = capsys.readouterr().out
    assert "decision: BLOCK (exit code 1)" in out and "schema errors: 3" in out
    assert finder.calls == []
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["schema_error_count"] == 3 and summary["data_md5"] and summary["metrics"] is None


@pytest.mark.parametrize("content", [
    "", "Time,V1\n1,2\n", "\n".join(["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]) + "\n",
    b"\xff\xfe\x00bad",
])
def test_corrupted_files_block(workdir, content):
    tmp_path, _, config = workdir
    bad = tmp_path / "bad.csv"
    bad.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    assert check.main(_argv(tmp_path, bad, config), find_issues=Finder([])) == 1


def test_negative_amount_and_header_order_block(workdir):
    tmp_path, csv_path, config = workdir
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    cells = lines[1].split(",")
    cells[-2] = "-5.000000"
    lines[1] = ",".join(cells)
    bad = tmp_path / "neg.csv"
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert check.main(_argv(tmp_path, bad, config), find_issues=Finder([])) == 1
    swapped = tmp_path / "swapped.csv"
    swapped.write_text("\n".join(["Class" + lines[0][len("Time"):-len("Class")] + "Time"] + lines[1:]) + "\n",
                       encoding="utf-8")
    assert check.main(_argv(tmp_path, swapped, config), find_issues=Finder([])) == 1


def test_data_default_comes_from_the_environment(workdir):
    tmp_path, csv_path, config = workdir
    argv = ["--schema", str(SCHEMA), "--config", str(config), "--report-dir", str(tmp_path / "out")]
    assert check.main(argv, env={"CLEANLAB_DATA": str(csv_path)}, find_issues=Finder([])) == 0
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["data_path"] == str(csv_path)
    assert check.build_parser({}).get_default("data") == "data/creditcard.csv"
    assert check.build_parser({}).get_default("report_dir") == "reports/cleanlab"


# ------------------------------------------------------------------ live: the image
@pytest.fixture(scope="module")
def image():
    require_docker()
    return images.build_image(CLEANLAB_DIR, "cleanlab")


def _gate(image, work, *args):
    """Run 'bash infrastructure/ci/run-gate.sh cleanlab ...' with the repo read-only, `work` writable."""
    work.mkdir(parents=True, exist_ok=True)
    work.chmod(0o777)
    script = 'ln -s /repo/security security && exec bash /repo/infrastructure/ci/run-gate.sh cleanlab "$@"'
    cmd = ["docker", "run", "--rm", "--network", "none", "--label", images.TEST_LABEL,
           "-v", f"{REPO_ROOT.as_posix()}:/repo:ro", "-v", f"{work.as_posix()}:/work:rw", "-w", "/work",
           "--entrypoint", "bash", image, "-c", script, "gate",
           "--schema", "/repo/data/schema.json", *args]
    res = run(cmd, timeout=1200)
    report = work / "reports" / "cleanlab" / "report.txt"
    summary = work / "reports" / "cleanlab" / "summary.json"
    return (res.returncode, res.stdout,
            report.read_text(encoding="utf-8") if report.is_file() else "",
            json.loads(summary.read_text(encoding="utf-8")) if summary.is_file() else None)


def _generate(tmp_path, profile, seed, rows=20000, name=None):
    path = tmp_path / "input" / (name or "%s-%d.csv" % (profile, seed))
    gen.generate(path, rows=rows, seed=seed, fraud_rate=0.0017, profile=profile)
    return path


def _mounted(tmp_path, csv_path):
    """Copy the CSV into the writable workdir (the container sees it under /work/input)."""
    work = tmp_path / "work"
    (work / "input").mkdir(parents=True, exist_ok=True)
    target = work / "input" / csv_path.name
    target.write_bytes(csv_path.read_bytes())
    return work, "/work/input/" + csv_path.name


@pytest.mark.live
@pytest.mark.parametrize("seed", [1, 2])
def test_live_clean_data_passes(image, tmp_path, seed):
    csv_path = _generate(tmp_path, "normal", seed)
    work, data = _mounted(tmp_path, csv_path)
    code, stdout, report, summary = _gate(image, work, "--data", data)
    assert code == 0, stdout[-3000:]
    assert report == stdout and "decision: PASS" in report  # run-gate tees the gate output
    assert summary["decision"] == "pass" and summary["metrics"]["rows_checked"] == 20000
    assert summary["data_md5"] == hashlib.md5(csv_path.read_bytes()).hexdigest()
    assert summary["data_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert summary["data_path"] == data


@pytest.mark.live
def test_live_poisoned_data_blocks_and_reports_the_flagged_manifest_share(image, tmp_path):
    csv_path = _generate(tmp_path, "poisoned", 1)
    manifest = json.loads(Path(str(csv_path) + ".poison.json").read_text(encoding="utf-8"))
    poisoned = set(manifest["poisoned_indices"])
    assert len(poisoned) == 1000
    work, data = _mounted(tmp_path, csv_path)
    code, stdout, report, summary = _gate(image, work, "--data", data)
    assert code == 1, stdout[-3000:]
    assert report == stdout and "decision: BLOCK" in report and "reason:" in report
    flagged = poisoned & set(summary["issue_indices"])
    share = len(flagged) / len(poisoned)
    print("T-075 SYNTHETIC poisoned profile (5 percent): %d of %d manifest rows flagged (%.4f); "
          "%d rows flagged in total, issue_fraction=%.6f" % (
              len(flagged), len(poisoned), share, summary["metrics"]["issues"], summary["metrics"]["issue_fraction"]))
    assert 0.0 < share <= 1.0
    assert summary["decision"] == "block" and summary["metrics"]["issues"] > 0
    assert set(summary["top_suspicious_indices"]) <= set(summary["issue_indices"])


@pytest.mark.live
def test_live_missing_file_exits_2(image, tmp_path):
    code, stdout, report, summary = _gate(image, tmp_path / "work", "--data", "/work/input/missing.csv")
    assert code == 2 and "does not exist" in stdout
    assert "decision: ERROR" in report and summary["decision"] == "error"


@pytest.mark.live
def test_live_schema_corrupted_file_blocks(image, tmp_path):
    csv_path = _generate(tmp_path, "normal", 3, rows=2000)
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    cells = lines[10].split(",")
    cells[-1] = "7"
    lines[10] = ",".join(cells)
    cells = lines[11].split(",")
    cells[1] = "inf"
    lines[11] = ",".join(cells)
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    work, data = _mounted(tmp_path, csv_path)
    code, stdout, report, summary = _gate(image, work, "--data", data)
    assert code == 1, stdout[-3000:]
    assert "schema errors: 2" in report and summary["schema_error_count"] == 2
    assert summary["data_md5"] == hashlib.md5(csv_path.read_bytes()).hexdigest()
