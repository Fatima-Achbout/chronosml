"""Run the retraining pipeline steps in order and write the lineage record.

Two ways to run it:
    run_pipeline(root, config, registry, runner=run_command)      all steps in one call
    run = PipelineRun(root, config, registry, runner=...)         step by step, used by the Prefect
    run.run_step(name) / run.execute(name) + run.record_result()   flows (mlops/flows) to wrap each step
    run.finish()                                                    in a task
Any failed step stops the later steps (recorded as skipped) and the alias champion is not moved
(CONTRACT section 7). All data is SYNTHETIC.
"""
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import blocked_metric as bm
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


class PipelineRun:
    """One pipeline run. Setup problems are recorded and make every step fail closed (skipped)."""

    def __init__(self, root, config, registry, runner=st.run_command, clock=None, run_id=None, git_sha=None,
                 hooks=None, metric_pusher=None):
        # hooks: {step name: callable(ctx)} run right after that step passed, before the next step. They
        # let a test change the candidate between two steps (for example add a file to the artifact
        # directory, or edit model.json after signing). A hook that raises fails the step (fail closed).
        # Nothing in production passes hooks.
        # metric_pusher: callable(vm_url, gate, timestamp_ms) -> dict, called when a gate blocks the
        # candidate (default blocked_metric.push_blocked, T-093). It runs only when the environment
        # variable VM_URL is set; a failed push never changes the decision, it adds a reason.
        unknown = sorted(set(hooks or {}) - set(st.STEP_NAMES))
        if unknown:
            raise ConfigError("unknown step hook(s): %s" % ", ".join(unknown))
        self.hooks = dict(hooks or {})
        self.metric_pusher = metric_pusher or bm.push_blocked
        self.blocked_metrics = []
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.root = Path(root)
        self.registry = registry
        run_id = run_id or uuid.uuid4().hex
        paths = config["paths"]
        self.work = self.root / paths["work_dir"] / run_id
        dataset = self.root / paths["dataset"]
        record = LineageRecord(run_id=run_id, started_at=_now(self.clock))
        record.git_sha = git_sha or os.environ.get("GIT_SHA", "").strip() or None
        record.data_path = str(paths["dataset"])
        # Until the split exists the data version is the one of the dataset (DVC md5 or the label given
        # by the caller); prepare_clean_data then replaces it by the hashes of the training split.
        dataset_version = config.get("dataset_version") or dvc_md5(self.root / paths["dvc_file"])
        record.data_version = dataset_version
        record.data_sha256 = sha256_file(dataset)
        record.params = load_params(self.root / paths["params"])
        record.params["seed"] = config.get("seed", 42)
        record.params["dataset_path"] = str(paths["dataset"])
        record.params["dataset_version"] = dataset_version
        record.params["dataset_sha256"] = record.data_sha256
        self.record = record
        self.reasons = []
        self.ctx = None
        self.failed = False
        try:
            promotion = st.load_promotion_evaluate(self.root)
            criteria = promotion.load_criteria(self.root / paths["criteria"])
            values = {
                "dataset": str(dataset), "split_dir": str(self.work / "data"),
                "train_csv": str(self.work / "data" / "train.csv"), "test_csv": str(self.work / "data" / "test.csv"),
                "model_dir": str(self.work / "model"), "champion_dir": str(self.work / "champion"),
                "params": str(self.root / paths["params"]), "seed": str(config.get("seed", 42)),
                "threshold": str(criteria["threshold"]), "evaluation_report": str(self.work / "evaluation.json"),
                "approval_record": str(self.work / "approval.json"), "candidate_version": "",
                "run_id": run_id, "generated_at": _now(self.clock),
                "lineage": str(self.work / "lineage.json"), "data_version": str(dataset_version or ""),
                "vm_url": os.environ.get("VM_URL", "").strip(),
                # T-087: the retraining pipeline always promotes a freshly trained candidate, so it is never a
                # rollback: no config key can exempt it from the incident freeze (ADR-0019).
                "rollback": "false", "previous_champion_version": "", "previous_champion_sha256": "",
            }
            self.ctx = st.Context(root=self.root, config=config, runner=runner, registry=registry, record=record,
                                  values=values, work_dir=self.work, promotion=promotion, criteria=criteria)
        except Exception as exc:  # unreadable criteria: nothing can be evaluated, fail closed
            self.reasons.append("pipeline setup failed: %s" % exc)
        try:
            record.champion_before = registry.champion_version()
        except Exception as exc:  # the evaluate step reads it again and fails closed
            self.reasons.append("cannot read the champion before the run: %s" % exc)
        self.failed = self.ctx is None

    def execute(self, name):
        """Run one step and return its StepResult without recording it (fail closed on any error)."""
        try:
            result = st.STEP_FUNCTIONS[name](self.ctx)
            hook = self.hooks.get(name)
            if hook is not None and result.ok:
                hook(self.ctx)
            return result
        except Exception as exc:  # fail closed: any unexpected error stops the pipeline
            return st.StepResult(name, st.FAILED, None, None, "%s: %s" % (type(exc).__name__, exc))

    def record_result(self, name, result):
        """Record a step result; a failure stops the later steps and rejects the candidate."""
        self.record.add_step(name, result.status, result.exit_code, result.report_sha256, result.reason)
        if not result.ok:
            self.failed = True
            self.reasons.append("%s: %s" % (name, result.reason))
            _reject(self.ctx, self.record, self.reasons)
            gate = bm.gate_for(name, result)
            if gate is not None:
                self._emit_blocked(gate)

    def _emit_blocked(self, gate):
        """Push chronosml_promotion_blocked_total{gate} (ADR-0018). Never raises, never changes the decision."""
        vm_url = os.environ.get("VM_URL", "").strip()
        entry = {"metric": bm.METRIC, "gate": gate, "pushed": False, "value": None, "note": None}
        if not vm_url:
            entry["note"] = "VM_URL is not set: nothing pushed"
        else:
            stamp = int(self.clock().timestamp() * 1000)
            try:
                entry.update(self.metric_pusher(vm_url, gate, stamp))
            except Exception as exc:  # any push problem is reported, the block stands
                entry["note"] = str(exc)
                self.reasons.append("metric %s{gate=\"%s\"} not pushed: %s" % (bm.METRIC, gate, exc))
        self.blocked_metrics.append(entry)
        print("blocked-metric %s" % json.dumps(entry, sort_keys=True), file=sys.stderr)

    def skip(self, name):
        self.record.add_step(name, st.SKIPPED, reason="an earlier step failed")

    def run_step(self, name):
        if self.failed:
            self.skip(name)
            return None
        result = self.execute(name)
        self.record_result(name, result)
        return result

    def finish(self):
        """Decide, store lineage.json (and the MLflow artifact) and return the LineageRecord."""
        record = self.record
        promoted = not self.failed
        try:
            record.champion_after = self.registry.champion_version()
        except Exception as exc:
            record.champion_after = None
            self.reasons.append("cannot read the champion after the run: %s" % exc)
            promoted = False
        record.status = "promoted" if promoted else "failed"
        record.decision = "promote" if promoted else "keep_champion"
        record.reasons = self.reasons if not promoted else ["all steps passed"]
        record.finished_at = _now(self.clock)
        _store(record, self.work, self.registry)
        return record


def run_pipeline(root, config, registry, runner=st.run_command, clock=None, run_id=None, git_sha=None,
                 hooks=None):
    """Run every step; return the LineageRecord (also written to <work_dir>/<run_id>/lineage.json)."""
    run = PipelineRun(root, config, registry, runner=runner, clock=clock, run_id=run_id, git_sha=git_sha,
                      hooks=hooks)
    for name in st.STEP_NAMES:
        run.run_step(name)
    return run.finish()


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
