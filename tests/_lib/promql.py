"""Minimal PromQL helper: extract metric identifiers from an expression (stdlib only)."""
import re

KEYWORDS = {
    "by", "without", "on", "ignoring", "group_left", "group_right", "bool", "offset",
    "and", "or", "unless", "inf", "nan", "atan2",
}


def metric_names(expr):
    """Return the sorted list of metric names used in a PromQL expression.

    Ignored: functions (identifier followed by '('), label matchers ({...}),
    quoted strings, grouping label lists after by/without/on/ignoring/group_*,
    range/offset durations, numbers, keywords and Grafana variables ($__rate_interval).
    """
    text = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`', '""', expr)
    text = re.sub(r"\$\{[^}]*\}|\$\w+", " ", text)
    text = re.sub(r"\{[^{}]*\}", " ", text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", " ", text)
    names = set()
    for match in re.finditer(r"[A-Za-z_:][A-Za-z0-9_:]*", text):
        name = match.group(0)
        if text[match.start() - 1:match.start()].isdigit() if match.start() else False:
            continue
        if name.lower() in KEYWORDS:
            continue
        if re.match(r"\s*\(", text[match.end():]):
            continue
        names.add(name)
    return sorted(names)
