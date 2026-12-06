"""Helpers to read GitHub Actions workflow files."""
from pathlib import Path

import yaml


def load_workflow(path):
    """Load a workflow YAML. PyYAML parses the key 'on' as boolean True; map it back."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def job_ids(workflow):
    """Job ids in file order."""
    return list(workflow.get("jobs", {}))


def needs(job):
    """The 'needs' of a job as a list (string or list in YAML)."""
    value = job.get("needs", [])
    return [value] if isinstance(value, str) else list(value)


def find_key(node, key):
    """Yield every value stored under `key` anywhere in a nested structure."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from find_key(v, key)
    elif isinstance(node, list):
        for item in node:
            yield from find_key(item, key)
