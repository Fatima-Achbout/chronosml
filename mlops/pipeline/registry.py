"""Model registry abstraction: MlflowRegistry (lazy MLflow client) and InMemoryRegistry (tests).

Tags and the single alias `champion` follow ADR-0016. Only the pipeline moves the alias.
"""
import os
import re
import shutil
from abc import ABC, abstractmethod
from pathlib import Path

MODEL_NAME = "chronosml-fraud"
EXPERIMENT = "chronosml-fraud"
ALIAS = "champion"
ARTIFACT_PATH = "model"

TAG_STAGE = "chronosml.stage"
TAG_PREVIOUS = "chronosml.previous_champion"
GATE_TAG = "chronosml.gate.%s"
GATE_REPORT_TAG = "chronosml.gate.%s.report_sha256"


class RegistryError(Exception):
    """A registry operation failed. The pipeline treats it as a failed step (fail closed)."""


class Registry(ABC):
    @abstractmethod
    def champion_version(self):
        """Version string holding the alias `champion`, or None when there is no champion."""

    @abstractmethod
    def download_model(self, version, dest):
        """Copy the artifact of `version` (model.json, metadata.json) into `dest`; return its path."""

    @abstractmethod
    def register(self, model_dir, info):
        """Register the artifact directory as a new version tagged chronosml.stage=candidate.

        Never sets an alias. Returns the version as a string.
        """

    @abstractmethod
    def set_tags(self, version, tags):
        """Set model version tags ({name: str})."""

    @abstractmethod
    def set_champion(self, version):
        """Move the alias `champion` to `version`."""

    @abstractmethod
    def log_lineage(self, path):
        """Store the lineage.json file as an artifact of the run."""


class InMemoryRegistry(Registry):
    """Registry for tests. `fail` maps an operation name to an exception to raise."""

    def __init__(self, fail=None):
        self.versions = {}
        self.alias = {}
        self.lineage_logged = []
        self.alias_moves = []
        self.fail = dict(fail or {})
        self._next = 1

    def _maybe_fail(self, op):
        if op in self.fail:
            raise self.fail[op]

    def add_version(self, model_dir, tags=None, champion=False):
        """Seed a version (for example the current champion) from a directory."""
        version = str(self._next)
        self._next += 1
        self.versions[version] = {"dir": Path(model_dir), "tags": dict(tags or {})}
        if champion:
            self.alias[ALIAS] = version
        return version

    def champion_version(self):
        self._maybe_fail("champion_version")
        return self.alias.get(ALIAS)

    def download_model(self, version, dest):
        self._maybe_fail("download_model")
        if version not in self.versions:
            raise RegistryError("unknown version %s" % version)
        dest = Path(dest)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(self.versions[version]["dir"], dest)
        return dest

    def register(self, model_dir, info):
        self._maybe_fail("register")
        return self.add_version(model_dir, {TAG_STAGE: "candidate"})

    def set_tags(self, version, tags):
        self._maybe_fail("set_tags")
        if version not in self.versions:
            raise RegistryError("unknown version %s" % version)
        self.versions[version]["tags"].update({k: str(v) for k, v in tags.items()})

    def set_champion(self, version):
        self._maybe_fail("set_champion")
        if version not in self.versions:
            raise RegistryError("unknown version %s" % version)
        self.alias_moves.append((self.alias.get(ALIAS), version))
        self.alias[ALIAS] = version

    def log_lineage(self, path):
        self._maybe_fail("log_lineage")
        self.lineage_logged.append(str(path))


class MlflowRegistry(Registry):
    """MLflow model registry. The MLflow client is imported and created lazily."""

    def __init__(self, tracking_uri, client=None, model_name=MODEL_NAME, experiment=EXPERIMENT,
                 artifact_location=None):
        if not tracking_uri and client is None:
            raise RegistryError("MlflowRegistry needs a tracking URI (MLFLOW_TRACKING_URI)")
        self.tracking_uri = tracking_uri
        self.model_name = model_name
        self.experiment = experiment
        # Artifact root of a newly created experiment (env MLFLOW_ARTIFACT_ROOT). Needed with a sqlite
        # backend, whose default root is ./mlruns in the current directory.
        self.artifact_location = artifact_location or os.environ.get("MLFLOW_ARTIFACT_ROOT") or None
        self._client = client
        self.run_id = None

    @property
    def client(self):
        if self._client is None:
            from mlflow import MlflowClient

            self._client = MlflowClient(tracking_uri=self.tracking_uri)
        return self._client

    def _call(self, what, func, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except RegistryError:
            raise
        except Exception as exc:  # mlflow and requests raise many types
            raise RegistryError("MLflow %s failed: %s" % (what, exc)) from exc

    def champion_version(self):
        try:
            return str(self.client.get_model_version_by_alias(self.model_name, ALIAS).version)
        except Exception as exc:
            # No alias yet: RESOURCE_DOES_NOT_EXIST on a tracking server, INVALID_PARAMETER_VALUE
            # ("Registered model alias champion not found.") with a database backend.
            text = str(exc).lower()
            if getattr(exc, "error_code", None) == "RESOURCE_DOES_NOT_EXIST" or (
                    "alias" in text and "not found" in text):
                return None
            raise RegistryError("MLflow champion lookup failed: %s" % exc) from exc

    def _download(self, uri, staging):
        """Download `uri` into `staging` with this registry's own tracking store (not the global one)."""
        match = re.match(r"^runs:/([^/]+)/(.+)$", uri)
        if match:
            return self.client.download_artifacts(match.group(1), match.group(2), str(staging))
        from mlflow.artifacts import download_artifacts

        return download_artifacts(artifact_uri=uri, dst_path=str(staging), tracking_uri=self.tracking_uri or None)

    def download_model(self, version, dest):
        def fetch():
            uri = self.client.get_model_version_download_uri(self.model_name, str(version))
            dest_path = Path(dest)
            if dest_path.exists():
                shutil.rmtree(dest_path)
            staging = dest_path.with_name(dest_path.name + ".download")
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            try:
                downloaded = Path(self._download(uri, staging))
                # The artifact is stored under 'model/'; the directory holding model.json is the model.
                source = next((p.parent for p in [downloaded / "model.json", downloaded / ARTIFACT_PATH / "model.json",
                                                  staging / "model.json", staging / ARTIFACT_PATH / "model.json"]
                               if p.is_file()), None)
                if source is None:
                    raise RegistryError("version %s holds no model.json" % version)
                shutil.copytree(source, dest_path)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            return dest_path

        return self._call("model download", fetch)

    def _run_id(self):
        if self.run_id is None:
            experiment = self._call("experiment lookup", self.client.get_experiment_by_name, self.experiment)
            if experiment is not None:
                exp_id = experiment.experiment_id
            elif self.artifact_location:
                exp_id = self._call("experiment creation", self.client.create_experiment, self.experiment,
                                    self.artifact_location)
            else:
                exp_id = self._call("experiment creation", self.client.create_experiment, self.experiment)
            self.run_id = self._call("run creation", self.client.create_run, exp_id).info.run_id
        return self.run_id

    def register(self, model_dir, info):
        run_id = self._run_id()
        self._call("artifact upload", self.client.log_artifacts, run_id, str(model_dir), ARTIFACT_PATH)
        try:
            self.client.get_registered_model(self.model_name)
        except Exception:  # not found: create it; any other failure shows on the next call
            self._call("model registration", self.client.create_registered_model, self.model_name)
        created = self._call(
            "model version creation", self.client.create_model_version, self.model_name,
            "runs:/%s/%s" % (run_id, ARTIFACT_PATH), run_id=run_id,
            tags={TAG_STAGE: "candidate"},
        )
        return str(created.version)

    def set_tags(self, version, tags):
        for key, value in sorted(tags.items()):
            self._call("tag %s" % key, self.client.set_model_version_tag, self.model_name, str(version), key, str(value))

    def set_champion(self, version):
        self._call("alias move", self.client.set_registered_model_alias, self.model_name, ALIAS, str(version))

    def log_lineage(self, path):
        run_id = self._run_id()
        self._call("lineage upload", self.client.log_artifact, run_id, str(path))
        self._call("run close", self.client.set_terminated, run_id, "FINISHED")
