"""Import code from folders whose names are not valid Python identifiers."""
import importlib.util
import sys
from pathlib import Path


def load_module(path, name):
    """Load the Python file at `path` as a fresh module called `name`.

    The module is registered in sys.modules under `name` for the duration of
    the import (needed by dataclasses and pydantic) and replaces any earlier
    module of the same name. Pick a unique `name` per source file to avoid
    collisions between folders such as application/inference-api and
    infrastructure/stubs/inference-api.
    """
    path = Path(path)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
        raise
    return module
