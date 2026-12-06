from pathlib import Path

import yaml


def load_all(path):
    """Return the non-empty YAML documents of a file."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return [d for d in yaml.safe_load_all(fh) if d]