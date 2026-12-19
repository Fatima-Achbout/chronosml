"""Lineage record of one pipeline run: lineage.json plus an MLflow artifact. SYNTHETIC data only."""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

LINEAGE_KEYS = (
    "run_id", "started_at", "finished_at", "git_sha", "data_path", "data_version", "data_sha256",
    "params", "candidate_version", "champion_before", "champion_after", "status", "steps",
    "decision", "reasons", "synthetic_data",
)
STEP_KEYS = ("name", "status", "exit_code", "report_sha256", "reason")


def sha256_file(path):
    """sha256 hex of a file, or None when it does not exist."""
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def md5_file(path):
    """md5 hex of a file (the DVC md5 convention, an identifier and not a security check), or None."""
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dvc_md5(dvc_file):
    """md5 of the first output of a .dvc file (the DVC data version), or None when unreadable."""
    try:
        import yaml

        with open(dvc_file, encoding="utf-8") as handle:
            return str(yaml.safe_load(handle)["outs"][0]["md5"])
    except Exception:  # missing file or unexpected layout: recorded as None
        return None


def load_params(path):
    try:
        import yaml

        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@dataclass
class LineageRecord:
    run_id: str
    started_at: str = None
    finished_at: str = None
    git_sha: str = None
    data_path: str = None
    data_version: str = None
    data_sha256: str = None
    params: dict = field(default_factory=dict)
    candidate_version: str = None
    champion_before: str = None
    champion_after: str = None
    status: str = "running"
    steps: list = field(default_factory=list)
    decision: str = None
    reasons: list = field(default_factory=list)

    def add_step(self, name, status, exit_code=None, report_sha256=None, reason=None):
        self.steps.append({"name": name, "status": status, "exit_code": exit_code,
                           "report_sha256": report_sha256, "reason": reason})

    def to_dict(self):
        return {
            "run_id": self.run_id, "started_at": self.started_at, "finished_at": self.finished_at,
            "git_sha": self.git_sha, "data_path": self.data_path, "data_version": self.data_version,
            "data_sha256": self.data_sha256, "params": self.params,
            "candidate_version": self.candidate_version, "champion_before": self.champion_before,
            "champion_after": self.champion_after, "status": self.status, "steps": list(self.steps),
            "decision": self.decision, "reasons": list(self.reasons), "synthetic_data": True,
        }

    def write(self, path):
        """Write lineage.json (sorted keys, LF) and return the path."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(self.to_dict(), handle, indent=2, sort_keys=True, default=str)
            handle.write("\n")
        return path
