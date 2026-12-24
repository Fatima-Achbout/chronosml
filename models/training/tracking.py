"""MLflow tracking and model registration for train.py (--mlflow). SYNTHETIC data only.

Uses the tracking server's proxied artifact store (mlflow-artifacts:/), so the client needs no
MinIO credentials. Registration creates a new version of 'chronosml-fraud' and never sets an
alias: promotion to 'champion' is a separate, gated step. The mlflow client is imported lazily
and can be injected (tests on the host use a fake).
"""
import os
import time

EXPERIMENT = "chronosml-fraud"
MODEL_NAME = "chronosml-fraud"
ARTIFACT_PATH = "model"
DATASET_TAG = os.environ.get("CHRONOSML_DATASET_NAME", "").strip() or "synthetic"  # same rule as metrics.dataset_name
UNKNOWN_SHA = "unknown"


class TrackingError(ValueError):
    """The tracking server could not be used; the message says what failed."""


def flatten_metrics(result):
    """Numeric entries of the metrics dict as {name: float}; nested keys are joined with '_'.

    Strings (dataset) and None (roc_auc without both classes) are not metrics and are skipped.
    """
    flat = {}

    def walk(prefix, value):
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return
        if isinstance(value, dict):
            for key, item in value.items():
                walk("%s_%s" % (prefix, key) if prefix else str(key), item)
            return
        flat[prefix] = float(value)

    walk("", result)
    return flat


def run_params(booster_params, rounds, seed, n_train, data_version, git_sha):
    """All training parameters as {name: str}: every XGBoost parameter plus the run context."""
    params = {str(key): str(value) for key, value in booster_params.items()}
    params["n_estimators"] = str(rounds)
    params["seed"] = str(seed)
    params["n_train"] = str(n_train)
    params["data_version"] = str(data_version)
    params["git_sha"] = git_sha or UNKNOWN_SHA
    return params


class Tracker:
    """One training run on an MLflow tracking server."""

    def __init__(self, tracking_uri, client=None):
        if not tracking_uri:
            raise TrackingError("--mlflow needs MLFLOW_TRACKING_URI in the environment")
        if client is None:
            from mlflow import MlflowClient

            client = MlflowClient(tracking_uri=tracking_uri)
        self.client = client
        self.uri = tracking_uri
        self.run_id = None
        self.version = None

    def _call(self, what, func, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as exc:  # mlflow and requests raise many types; report one readable error
            raise TrackingError("MLflow %s failed at %s: %s" % (what, self.uri, exc)) from exc

    def start(self, data_version, git_sha):
        """Create the run in experiment 'chronosml-fraud' (created if missing)."""
        experiment = self._call("experiment lookup", self.client.get_experiment_by_name, EXPERIMENT)
        if experiment is None:
            exp_id = self._call("experiment creation", self.client.create_experiment, EXPERIMENT)
        else:
            exp_id = experiment.experiment_id
        tags = {"dataset": DATASET_TAG, "data_version": str(data_version)}
        if git_sha:
            tags["mlflow.source.git.commit"] = git_sha
        run = self._call("run creation", self.client.create_run, exp_id, tags=tags)
        self.run_id = run.info.run_id
        return self.run_id

    def log(self, params, metrics):
        """Log params ({name: str}) and metrics ({name: float}) in one batch."""
        from mlflow.entities import Metric, Param

        now = int(time.time() * 1000)
        self._call(
            "logging", self.client.log_batch, self.run_id,
            metrics=[Metric(k, v, now, 0) for k, v in sorted(metrics.items())],
            params=[Param(k, v) for k, v in sorted(params.items())],
        )

    def register(self, data_version):
        """Create the next version of 'chronosml-fraud' for this run; return it as a string.

        The version is created before the artifacts exist (its source is runs:/<run>/model), so
        the number can be written into metadata.json before the upload. No alias is set.
        """
        try:
            self.client.get_registered_model(MODEL_NAME)
        except Exception:  # not found: create it. Any other failure shows on the next call.
            self._call("model registration", self.client.create_registered_model, MODEL_NAME)
        created = self._call(
            "model version creation", self.client.create_model_version, MODEL_NAME,
            "runs:/%s/%s" % (self.run_id, ARTIFACT_PATH), run_id=self.run_id,
            tags={"dataset": DATASET_TAG, "data_version": str(data_version)},
        )
        self.version = str(created.version)
        return self.version

    def upload(self, directory):
        """Upload the artifact directory under 'model/' of the run."""
        self._call("artifact upload", self.client.log_artifacts, self.run_id, str(directory), ARTIFACT_PATH)

    def finish(self, ok):
        """Close the run. After a failure the unused model version is deleted (best effort)."""
        if self.run_id is None:
            return
        if not ok and self.version is not None:
            try:
                self.client.delete_model_version(MODEL_NAME, self.version)
            except Exception:
                pass
        try:
            self.client.set_terminated(self.run_id, "FINISHED" if ok else "FAILED")
        except Exception:
            pass
