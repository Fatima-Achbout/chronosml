"""Run the retraining pipeline steps in order and write the lineage record.

Usage from Python (the Prefect flow of a later task wraps this function):
    run_pipeline(root, config, registry, runner=run_command)
Any failed step stops the later steps (recorded as skipped) and the alias champion is not moved
(CONTRACT section 7). All data is SYNTHETIC.
"""
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import registry as reg
from . import steps as st
from .lineage import LineageRecord, dvc_md5, load_params, sha256_file

DEFAULT_CONFIG = Path(__file__).with_name("pipeline.yaml")


class ConfigError(Exception):
    pass


def load_config(path=DEFAULT_CONFIG):
    import yaml

    try:
        with open(path, encoding="utf-8") as handle:
            config = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError("cannot read pipeline config %s: %s" % (path, exc)) from exc
    if not isinstance(config, dict) or not isinstance(config.get("paths"), dict):
        raise ConfigError("pipeline config needs a 'paths' mapping")
    for key, argv in (config.get("commands") or {}).items():
        try:
            st.check_argv(argv)
        except st.StepError as exc:
            raise ConfigError("command '%s': %s" % (key, exc)) from exc
    for key in ("dataset", "dvc_file", "params", "criteria", "work_dir"):
        if not config["paths"].get(key):
            raise ConfigError("pipeline config: paths.%s is missing" % key)
    return config


def _now(clock):
    return clock().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_pipeline(root, config, registry, runner=st.run_command, clock=None, run_id=None, git_sha=None):
    """Run every step; return the LineageRecord (also written to <work_dir>/<run_id>/lineage.json)."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    root = Path(root)
    run_id = run_id or uuid.uuid4().hex
    paths = config["paths"]
    work = root / paths["work_dir"] / run_id
    dataset = root / paths["dataset"]
    record = LineageRecord(run_id=run_id, started_at=_now(clock))
    record.git_sha = git_sha or os.environ.get("GIT_SHA", "").strip() or None
    record.data_path = str(paths["dataset"])
    record.data_version = dvc_md5(root / paths["dvc_file"])
    record.data_sha256 = sha256_file(dataset)
    record.params = load_params(root / paths["params"])
    record.params["seed"] = config.get("seed", 42)

    reasons = []
    ctx = None
    try:
        promotion = st.load_promotion_evaluate(root)
        criteria = promotion.load_criteria(root / paths["criteria"])
        values = {
            "dataset": str(dataset), "split_dir": str(work / "data"),
            "train_csv": str(work / "data" / "train.csv"), "test_csv": str(work / "data" / "test.csv"),
            "model_dir": str(work / "model"), "champion_dir": str(work / "champion"),
            "params": str(root / paths["params"]), "seed": str(config.get("seed", 42)),
            "threshold": str(criteria["threshold"]), "evaluation_report": str(work / "evaluation.json"),
            "approval_record": str(work / "approval.json"), "candidate_version": "",
            "run_id": run_id, "generated_at": _now(clock),
        }
        ctx = st.Context(root=root, config=config, runner=runner, registry=registry, record=record,
                         values=values, work_dir=work, promotion=promotion, criteria=criteria)
    except Exception as exc:  # unreadable criteria: nothing can be evaluated, fail closed
        reasons.append("pipeline setup failed: %s" % exc)

    try:
        record.champion_before = registry.champion_version()
    except Exception as exc:  # the evaluate step reads it again and fails closed
        reasons.append("cannot read the champion before the run: %s" % exc)

    failed = ctx is None
    for name in st.STEP_NAMES:
        if failed:
            record.add_step(name, st.SKIPPED, reason="an earlier step failed")
            continue
        try:
            result = st.STEP_FUNCTIONS[name](ctx)
        except Exception as exc:  # fail closed: any unexpected error stops the pipeline
            result = st.StepResult(name, st.FAILED, None, None, "%s: %s" % (type(exc).__name__, exc))
        record.add_step(name, result.status, result.exit_code, result.report_sha256, result.reason)
        if not result.ok:
            failed = True
            reasons.append("%s: %s" % (name, result.reason))
            _reject(ctx, record, reasons)

    promoted = not failed
    try:
        record.champion_after = registry.champion_version()
    except Exception as exc:
        record.champion_after = None
        reasons.append("cannot read the champion after the run: %s" % exc)
        promoted = False
    record.status = "promoted" if promoted else "failed"
    record.decision = "promote" if promoted else "keep_champion"
    record.reasons = reasons if not promoted else ["all steps passed"]
    record.finished_at = _now(clock)
    _store(record, work, registry)
    return record


def _reject(ctx, record, reasons):
    """Mark the registered candidate as rejected (ADR-0016). Never moves the alias."""
    if ctx is None or record.candidate_version is None:
        return
    try:
        ctx.registry.set_tags(record.candidate_version, {reg.TAG_STAGE: "rejected"})
    except Exception as exc:
        reasons.append("cannot tag version %s as rejected: %s" % (record.candidate_version, exc))


def _store(record, work, registry):
    path = record.write(work / "lineage.json")
    try:
        registry.log_lineage(path)
    except Exception as exc:
        record.reasons.append("lineage artifact upload failed: %s" % exc)
        record.write(path)
    return path
