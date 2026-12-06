"""Stdlib parser of docs/CONTRACT.md (read only).

Tables are located and read by header names, so a renamed column or a moved
section raises ContractError instead of returning silently wrong data.
"""
import re
from collections import OrderedDict
from functools import lru_cache

from tests._lib.paths import REPO_ROOT

CONTRACT_PATH = REPO_ROOT / "docs" / "CONTRACT.md"


class ContractError(Exception):
    """CONTRACT.md does not have the expected structure."""


@lru_cache(maxsize=None)
def _text():
    return CONTRACT_PATH.read_text(encoding="utf-8")


def _section(number):
    """Return the body of '## <number>. ...' up to the next '## ' heading."""
    match = re.search(r"^## %d\. .*$" % number, _text(), re.M)
    if not match:
        raise ContractError("section %d not found in CONTRACT.md" % number)
    rest = _text()[match.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def _split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(section_text, headers):
    """Return rows (list of dicts) of the first table whose header row contains all `headers`."""
    lines = section_text.splitlines()
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        cells = _split_row(line)
        if not all(h in cells for h in headers):
            continue
        rows = []
        for row_line in lines[i + 2:]:  # skip the |---| separator
            if not row_line.lstrip().startswith("|"):
                break
            values = _split_row(row_line)
            if len(values) != len(cells):
                raise ContractError("ragged table row: %r" % row_line)
            rows.append(dict(zip(cells, values)))
        if not rows:
            raise ContractError("empty table with headers %r" % (headers,))
        return rows
    raise ContractError("no table with headers %r" % (headers,))


def _ticks(cell):
    return re.findall(r"`([^`]*)`", cell)


def _name(cell):
    names = _ticks(cell)
    if len(names) != 1:
        raise ContractError("expected one backticked name in %r" % cell)
    return names[0]


def services():
    """dict name -> {"ports": [int, ...], "owner": str} (section 1)."""
    result = OrderedDict()
    for row in _table(_section(1), ["Service name", "Port", "Owner"]):
        ports = [int(p) for p in re.findall(r"\b(\d{2,5})\b", row["Port"])]
        if not ports:
            raise ContractError("no port in %r" % row["Port"])
        result[_name(row["Service name"])] = {"ports": ports, "owner": row["Owner"]}
    return result


def env_vars():
    """OrderedDict name -> example value, from the dotenv block of section 3."""
    block = re.search(r"```dotenv\n(.*?)```", _section(3), re.S)
    if not block:
        raise ContractError("dotenv block not found in section 3")
    result = OrderedDict()
    for line in block.group(1).splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise ContractError("bad dotenv line: %r" % line)
        result[key] = value
    return result


def dotenv_header():
    """The comment lines at the top of the dotenv block."""
    block = re.search(r"```dotenv\n(.*?)```", _section(3), re.S)
    if not block:
        raise ContractError("dotenv block not found in section 3")
    return [ln for ln in block.group(1).splitlines() if ln.startswith("#")]


def metrics():
    """dict metric -> {"type": str, "labels": [str, ...]} (section 4)."""
    result = OrderedDict()
    for row in _table(_section(4), ["Metric", "Type", "Labels"]):
        mtype = row["Type"].split()[0]
        labels_cell = re.sub(r"\([^)]*\)", "", row["Labels"])
        labels = [t.split("=")[0] for t in _ticks(labels_cell)]
        result[_name(row["Metric"])] = {"type": mtype, "labels": labels}
    return result


def latency_buckets():
    """list of floats (section 4, 'Histogram buckets' line)."""
    match = re.search(r"^Histogram buckets.*?:\s*`([^`]*)`", _section(4), re.M)
    if not match:
        raise ContractError("histogram buckets line not found in section 4")
    return [float(x) for x in match.group(1).split(",")]


def _memory_mib(cell):
    match = re.fullmatch(r"([\d.]+)\s*(MiB|GiB)", cell)
    if not match:
        raise ContractError("bad memory value %r" % cell)
    value = float(match.group(1)) * (1024 if match.group(2) == "GiB" else 1)
    return int(value)


def resource_budget():
    """dict service -> (cpu float, memory MiB int) (section 8 table; Total row excluded)."""
    result = OrderedDict()
    for row in _table(_section(8), ["Service", "CPU limit", "Memory limit"]):
        if row["Service"].startswith("**Total"):
            continue
        name = re.match(r"[a-z][a-z-]*", row["Service"])
        if not name:
            raise ContractError("bad service cell %r" % row["Service"])
        result[name.group(0)] = (float(row["CPU limit"]), _memory_mib(row["Memory limit"]))
    return result


def namespaces():
    """list of Kubernetes namespaces from section 8 rule 8."""
    match = re.search(r"^8\. Kubernetes namespaces:(.*)$", _section(8), re.M)
    if not match:
        raise ContractError("rule 8 (namespaces) not found in section 8")
    return _ticks(match.group(1))


def ci_jobs():
    """ordered list of CI job names (section 9 table)."""
    return [_name(r["Job"]) for r in _table(_section(9), ["#", "Job", "What it does"])]
