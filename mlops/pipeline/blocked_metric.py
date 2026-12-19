"""Counter chronosml_promotion_blocked_total{gate}: pushed to VictoriaMetrics when a gate blocks a candidate.

ADR-0018 (Proposed) lists the metric. The pipeline is a batch job, not a scraped service, so the value reaches
VictoriaMetrics by push (POST /api/v1/import/prometheus, Prometheus text format), like the drift gauges. A counter
needs a running total: the pusher reads the last value of the series (instant query) and pushes value + 1 with the
block time as sample timestamp. When the previous value cannot be read, the series restarts at 1 (a counter reset,
which rate() and increase() handle). The alert rule PromotionBlocked reads the metric (observability/alerts).

Standard library only; HTTP is injectable so the logic is testable on the host. All data is SYNTHETIC.
"""
import json
import urllib.parse
import urllib.request

METRIC = "chronosml_promotion_blocked_total"
IMPORT_PATH = "/api/v1/import/prometheus"
QUERY_PATH = "/api/v1/query"
TIMEOUT_SECONDS = 10.0

# Pipeline step -> value of the label `gate`. The first four names are the run-gate.sh commands of
# mlops/pipeline/steps.py GATE_NAMES; approval is security/policy/approve.py, evaluation the promotion criteria.
STEP_GATES = {
    "validate_data": "cleanlab",
    "scan_model": "modelscan",
    "sign": "cosign-sign",
    "verify": "verify",
    "request_approval": "approval",
    "evaluate": "evaluation",
}
GATES = tuple(STEP_GATES.values())


class MetricError(Exception):
    """The counter could not be read or pushed (readable reason)."""


def gate_for(step_name, result):
    """The gate label when `result` (a failed StepResult) is a verdict of a gate, else None.

    A registry failure (transient) is infrastructure, not a verdict. The evaluate step is a verdict only when
    the criteria said no (it ran and exited 0); a metrics or command error is not.
    """
    gate = STEP_GATES.get(step_name)
    if gate is None or getattr(result, "ok", False) or getattr(result, "transient", False):
        return None
    if step_name == "evaluate" and getattr(result, "exit_code", None) != 0:
        return None
    return gate


def _http_get(url):
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:  # URL built from VM_URL by the caller
        return response.status, response.read().decode("utf-8", "replace")


def _http_post(url, data):
    request = urllib.request.Request(url, data=data.encode("utf-8"), method="POST",
                                     headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.status


def _check_gate(gate):
    if gate not in GATES:
        raise MetricError("unknown gate label %r" % (gate,))


def read_current(vm_url, gate, http_get=None):
    """Last pushed value of the series for `gate` (0.0 when there is none). Raises MetricError."""
    _check_gate(gate)
    query = 'last_over_time(%s{gate="%s"}[30d])' % (METRIC, gate)
    url = vm_url.rstrip("/") + QUERY_PATH + "?" + urllib.parse.urlencode({"query": query})
    try:
        status, body = (http_get or _http_get)(url)
        document = json.loads(body)
    except (OSError, ValueError) as exc:
        raise MetricError("cannot read %s from %s: %s" % (METRIC, vm_url, exc)) from exc
    if status != 200 or not isinstance(document, dict) or document.get("status") != "success":
        raise MetricError("reading %s from %s answered HTTP %s" % (METRIC, vm_url, status))
    result = (document.get("data") or {}).get("result") or []
    if not result:
        return 0.0
    try:
        return float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise MetricError("unreadable value of %s: %s" % (METRIC, exc)) from exc


def payload(gate, value, timestamp_ms):
    """One Prometheus text line (value is a count, timestamp in milliseconds)."""
    _check_gate(gate)
    return '%s{gate="%s"} %s %d\n' % (METRIC, gate, format(float(value), ".13g"), int(timestamp_ms))


def push_blocked(vm_url, gate, timestamp_ms, http_get=None, http_post=None):
    """Increment the counter of `gate` in VictoriaMetrics; return {metric, gate, value, pushed, note}.

    Raises MetricError when the sample cannot be pushed.
    """
    _check_gate(gate)
    note = None
    try:
        previous = read_current(vm_url, gate, http_get)
    except MetricError as exc:
        previous, note = 0.0, "previous value unreadable, counter restarts at 1 (%s)" % exc
    value = previous + 1.0
    url = vm_url.rstrip("/") + IMPORT_PATH
    try:
        status = (http_post or _http_post)(url, payload(gate, value, timestamp_ms))
    except OSError as exc:
        raise MetricError("push to %s failed: %s" % (url, exc)) from exc
    if not 200 <= int(status) < 300:
        raise MetricError("push to %s answered HTTP %s" % (url, status))
    return {"metric": METRIC, "gate": gate, "value": value, "pushed": True, "note": note}
