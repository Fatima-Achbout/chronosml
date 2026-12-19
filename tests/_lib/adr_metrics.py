"""Stdlib parser of the metric table of docs/decisions/0018-ml-lifecycle-metrics.md (read only).

The table is located by its header row, so a renamed column raises AdrMetricsError instead of
returning silently wrong data. Same shape as tests._lib.contract.metrics().
"""
import re
from collections import OrderedDict

from tests._lib.paths import REPO_ROOT

ADR_PATH = REPO_ROOT / "docs" / "decisions" / "0018-ml-lifecycle-metrics.md"
HEADERS = ["Metric", "Type", "Labels", "Producer", "Unit"]


class AdrMetricsError(Exception):
    """ADR-0018 does not have the expected table."""


def _split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def rows():
    """Rows of the metric table as dicts keyed by header cell."""
    lines = ADR_PATH.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("|") and _split_row(line) == HEADERS:
            out = []
            for row_line in lines[i + 2:]:
                if not row_line.lstrip().startswith("|"):
                    break
                cells = _split_row(row_line)
                if len(cells) != len(HEADERS):
                    raise AdrMetricsError("ragged table row: %r" % row_line)
                out.append(dict(zip(HEADERS, cells)))
            if not out:
                raise AdrMetricsError("empty metric table")
            return out
    raise AdrMetricsError("no table with headers %r in %s" % (HEADERS, ADR_PATH.name))


def metrics():
    """dict metric -> {"type": str, "labels": [str, ...], "producer": str} (labels [] for 'none')."""
    result = OrderedDict()
    for row in rows():
        names = re.findall(r"`([^`]*)`", row["Metric"])
        if len(names) != 1:
            raise AdrMetricsError("expected one backticked name in %r" % row["Metric"])
        labels = [t.split("=")[0] for t in re.findall(r"`([^`]*)`", row["Labels"])]
        result[names[0]] = {"type": row["Type"].split()[0], "labels": labels, "producer": row["Producer"]}
    return result
