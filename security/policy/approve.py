"""ChronosML promotion approval (T-077, project.txt section 15 and 18, CONTRACT section 7). SYNTHETIC data only.

    python security/policy/approve.py --candidate-dir <dir> --lineage lineage.json --reports-dir reports

Decides from the gate reports, never from a claim: the candidate may be promoted only when the
cleanlab, modelscan, cosign-sign and verify gates passed (report present, sha256 equal to the one
the pipeline recorded in lineage.json), the model scanned and signed is the candidate, the data
provenance is consistent, the reports are fresh and the signer identity is the allowed one.
The rules are in security/policy/promotion.yaml. Exceptions never apply to model gates.

Reports read under --reports-dir (the layout written by infrastructure/ci/run-gate.sh):
  cleanlab/report.txt + summary.json, modelscan/report.txt + summary.json,
  cosign-sign/report.txt, verify/report.txt.

Incident freeze (ADR-0019): while an alert of promotion.yaml incident_alerts fires in VictoriaMetrics
(--vm-url or env VM_URL) or env CHRONOSML_PROMOTION_FREEZE=true, a new candidate is denied ('incident').
A missing VM_URL or an unreachable VictoriaMetrics is denied ('incident check unavailable'). --rollback
is exempt only when the candidate equals the recorded previous champion (--previous-champion-version /
--previous-champion-sha256); it still passes every other check, including the signature verification.

Exit codes: 0 approved, 1 denied (reasons in approval.json), 2 missing or invalid input (fail closed).
Outputs: approval.json {approved, candidate_version, model_sha256, checks, reasons, policy_sha256,
decided_at} and approval.txt (readable). Only the standard library and PyYAML are used.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EXIT_APPROVED = 0
EXIT_DENIED = 1
EXIT_INVALID = 2

DEFAULT_POLICY = Path(__file__).resolve().with_name("promotion.yaml")
DEFAULT_OUT = "reports/policy/approval.json"
MANDATORY_GATES = ("cleanlab", "modelscan", "cosign-sign", "verify")
POLICY_KEYS = {"version", "required_gates", "max_report_age_seconds", "max_clock_skew_seconds",
               "allow_exceptions_for_model_gates", "data_provenance", "signature", "incident_alerts"}
ALERT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
FREEZE_ENV = "CHRONOSML_PROMOTION_FREEZE"
VM_URL_ENV = "VM_URL"
VM_TIMEOUT_SECONDS = 5
TRUE_VALUES = ("1", "true", "yes", "on")
SIGNATURE_KEYS = {"allowed_modes", "oidc_issuer", "identity_regexp"}
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SYNTHETIC_NOTE = "SYNTHETIC data only: no real-world performance or security claim."


class InputError(Exception):
    """Missing or invalid input: readable reason, exit code 2."""


# ----------------------------------------------------------------------------- helpers
def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read_json(path, label):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputError("cannot read %s %s: %s" % (label, path, exc)) from exc
    except ValueError as exc:
        raise InputError("%s %s is not valid JSON: %s" % (label, path, exc)) from exc


# ----------------------------------------------------------------------------- policy
def load_policy(path):
    """Return (policy dict, sha256 of the policy file bytes). Raise InputError when malformed."""
    try:
        import yaml
    except ImportError as exc:
        raise InputError("PyYAML is not installed: %s" % exc) from exc
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise InputError("cannot read the policy %s: %s" % (path, exc)) from exc
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise InputError("the policy %s is not valid YAML: %s" % (path, exc)) from exc
    return validate_policy(data, path), sha256_bytes(raw)


def validate_policy(data, label="policy"):
    def bad(message):
        raise InputError("invalid policy %s: %s" % (label, message))

    if not isinstance(data, dict):
        bad("it must hold a mapping")
    missing = sorted(POLICY_KEYS - set(data))
    if missing:
        bad("missing keys: %s" % ", ".join(missing))
    unknown = sorted(str(k) for k in set(data) - POLICY_KEYS)
    if unknown:
        bad("unknown keys: %s" % ", ".join(unknown))
    if data["version"] != 1 or isinstance(data["version"], bool):
        bad("version must be 1")
    gates = data["required_gates"]
    if not isinstance(gates, dict):
        bad("required_gates must be a mapping")
    absent = [g for g in MANDATORY_GATES if g not in gates]
    if absent:
        bad("required_gates must include %s (missing: %s)" % (", ".join(MANDATORY_GATES), ", ".join(absent)))
    for name, spec in gates.items():
        if (not isinstance(name, str) or not isinstance(spec, dict) or set(spec) != {"lineage_step"}
                or not isinstance(spec["lineage_step"], str) or not spec["lineage_step"]):
            bad("required_gates.%s must be a mapping with only 'lineage_step' (a step name)" % (name,))
    for key in ("max_report_age_seconds", "max_clock_skew_seconds"):
        if not _is_int(data[key]) or data[key] < (1 if key == "max_report_age_seconds" else 0):
            bad("%s must be a positive integer number of seconds" % key)
    if data["allow_exceptions_for_model_gates"] is not False:
        bad("allow_exceptions_for_model_gates must be false: model gates admit no exception")
    provenance = data["data_provenance"]
    if (not isinstance(provenance, dict) or set(provenance) != {"require_cleanlab_dataset_hash"}
            or provenance["require_cleanlab_dataset_hash"] is not True):
        bad("data_provenance must be {require_cleanlab_dataset_hash: true}")
    signature = data["signature"]
    if not isinstance(signature, dict) or set(signature) != SIGNATURE_KEYS:
        bad("signature must have exactly the keys %s" % ", ".join(sorted(SIGNATURE_KEYS)))
    modes = signature["allowed_modes"]
    if (not isinstance(modes, list) or not modes
            or any(m not in ("keyless", "key") for m in modes)):
        bad("signature.allowed_modes must be a non-empty list of keyless or key")
    for key in ("oidc_issuer", "identity_regexp"):
        if not isinstance(signature[key], str) or not signature[key]:
            bad("signature.%s must be a non-empty string" % key)
    try:
        re.compile(signature["identity_regexp"])
    except re.error as exc:
        bad("signature.identity_regexp is not a valid regular expression: %s" % exc)
    alerts = data["incident_alerts"]
    if (not isinstance(alerts, list) or not alerts or len(set(alerts)) != len(alerts)
            or any(not isinstance(a, str) or not ALERT_NAME.match(a) for a in alerts)):
        bad("incident_alerts must be a non-empty list of distinct alert names (letters, digits, underscore)")
    return data


# ----------------------------------------------------------------------------- inputs
def load_candidate(candidate_dir):
    """Return (model sha256, metadata dict, model.json.sha256 sidecar value or None, has signature file)."""
    root = Path(candidate_dir)
    if not root.is_dir():
        raise InputError("the candidate directory %s does not exist" % candidate_dir)
    model = root / "model.json"
    if not model.is_file():
        raise InputError("%s not found" % model)
    metadata = _read_json(root / "metadata.json", "candidate metadata")
    if not isinstance(metadata, dict):
        raise InputError("%s must hold a JSON object" % (root / "metadata.json"))
    sidecar = None
    sidecar_path = root / "model.json.sha256"
    if sidecar_path.is_file():
        try:
            tokens = sidecar_path.read_text(encoding="utf-8").split()
        except (OSError, UnicodeDecodeError) as exc:
            raise InputError("cannot read %s: %s" % (sidecar_path, exc)) from exc
        sidecar = tokens[0].lower() if tokens else ""
    signature = root / "model.json.sig"
    has_signature = signature.is_file() and signature.stat().st_size > 0
    try:
        digest = sha256_file(model)
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (model, exc)) from exc
    return digest, metadata, sidecar, has_signature


def load_lineage(path):
    data = _read_json(path, "lineage")
    if not isinstance(data, dict) or not isinstance(data.get("steps", []), list):
        raise InputError("the lineage %s must be a JSON object with a 'steps' list" % path)
    return data


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ----------------------------------------------------------------------------- checks
class Decision:
    """Collects checks (each passed or failed) and the denial reasons."""

    def __init__(self):
        self.checks = []
        self.reasons = []

    def check(self, name, passed, detail, reason=None):
        self.checks.append({"name": name, "passed": bool(passed), "detail": detail})
        if not passed:
            self.reasons.append(reason or ("%s: %s" % (name, detail)))
        return bool(passed)


def _report_age(path, now_ts, policy, gate, decision):
    """Return True when the file is fresh enough (and not dated in the future)."""
    age = now_ts - path.stat().st_mtime
    if age > policy["max_report_age_seconds"]:
        return decision.check("gate %s: freshness" % gate, False,
                              "report age %d s exceeds max_report_age_seconds %d" % (age, policy["max_report_age_seconds"]),
                              "gate %s: report stale (age %d s > %d s)" % (gate, age, policy["max_report_age_seconds"]))
    if age < -policy["max_clock_skew_seconds"]:
        return decision.check("gate %s: freshness" % gate, False, "report is dated in the future",
                              "gate %s: report dated in the future (clock error or tampering)" % gate)
    return decision.check("gate %s: freshness" % gate, True, "report age %d s" % max(age, 0))


def _gate_report(gate, spec, reports, lineage_steps, now_ts, policy, decision):
    """Common checks of one gate: lineage step, report file present, sha256 recorded, fresh.

    Returns the report text when the gate's generic checks pass, else None.
    """
    step = lineage_steps.get(spec["lineage_step"])
    ok = True
    if step is None:
        ok = decision.check("gate %s: lineage step" % gate, False,
                            "step %s is not in lineage.json" % spec["lineage_step"],
                            "gate %s: missing, step %s not recorded in lineage.json" % (gate, spec["lineage_step"]))
    elif step.get("status") != "passed" or step.get("exit_code") != 0:
        ok = decision.check("gate %s: lineage step" % gate, False,
                            "step %s status=%r exit_code=%r" % (spec["lineage_step"], step.get("status"), step.get("exit_code")),
                            "gate %s: failed (lineage step %s status=%r exit_code=%r)"
                            % (gate, spec["lineage_step"], step.get("status"), step.get("exit_code")))
    else:
        decision.check("gate %s: lineage step" % gate, True, "step %s passed with exit code 0" % spec["lineage_step"])
    report = reports / gate / "report.txt"
    if not report.is_file():
        decision.check("gate %s: report present" % gate, False, "%s not found" % report,
                       "gate %s: report missing (%s)" % (gate, report))
        return None
    decision.check("gate %s: report present" % gate, True, str(report))
    actual = sha256_file(report)
    recorded = step.get("report_sha256") if step else None
    if not isinstance(recorded, str) or not SHA256.match(recorded):
        ok = decision.check("gate %s: report sha256 recorded" % gate, False,
                            "lineage records no valid report_sha256", "gate %s: report sha256 not recorded in lineage.json" % gate)
    elif recorded != actual:
        ok = decision.check("gate %s: report sha256 recorded" % gate, False,
                            "recorded %s, actual %s" % (recorded, actual),
                            "gate %s: report sha256 mismatch (recorded %s, actual %s): the report changed after the run"
                            % (gate, recorded, actual))
    else:
        decision.check("gate %s: report sha256 recorded" % gate, True, actual)
    if not _report_age(report, now_ts, policy, gate, decision):
        ok = False
    text = read_text(report)
    return text if ok else None


def _check_cleanlab(reports, text, lineage, metadata, decision):
    summary_path = reports / "cleanlab" / "summary.json"
    try:
        summary = _read_json(summary_path, "cleanlab summary")
    except InputError:
        summary = None
    if not isinstance(summary, dict):
        decision.check("gate cleanlab: status", False, "%s missing or invalid" % summary_path,
                       "gate cleanlab: summary.json missing or invalid (%s)" % summary_path)
        return None
    passed = summary.get("decision") == "pass" and summary.get("exit_code") == 0
    decision.check("gate cleanlab: status", passed, "decision=%r exit_code=%r" % (summary.get("decision"), summary.get("exit_code")),
                   "gate cleanlab: failed (decision=%r exit_code=%r)" % (summary.get("decision"), summary.get("exit_code")))
    return summary


def _check_modelscan(reports, model_sha, decision):
    summary_path = reports / "modelscan" / "summary.json"
    try:
        summary = _read_json(summary_path, "modelscan summary")
    except InputError:
        summary = None
    if not isinstance(summary, dict):
        decision.check("gate modelscan: status", False, "%s missing or invalid" % summary_path,
                       "gate modelscan: summary.json missing or invalid (%s)" % summary_path)
        return
    decision.check("gate modelscan: status", summary.get("result") == "PASSED" and summary.get("exit_code") == 0,
                   "result=%r exit_code=%r" % (summary.get("result"), summary.get("exit_code")),
                   "gate modelscan: failed (result=%r exit_code=%r)" % (summary.get("result"), summary.get("exit_code")))
    scanned = summary.get("model_sha256")
    decision.check("model sha256 equals sha scanned by modelscan", scanned == model_sha,
                   "candidate %s, scanned %s" % (model_sha, scanned),
                   "model sha256 mismatch: candidate %s, scanned by modelscan %s" % (model_sha, scanned))


def _parse_mode(text, prefix):
    match = re.search(r"^%s: mode (\S+?),? " % re.escape(prefix), text, re.MULTILINE)
    return match.group(1) if match else None


def _check_signature(sign_text, verify_text, model_sha, sidecar, has_signature, policy, decision):
    rules = policy["signature"]
    if sign_text is not None:
        done = "cosign-sign: all inputs signed" in sign_text and re.search(r"^SIGNED model .*model\.json\b", sign_text, re.MULTILINE)
        decision.check("gate cosign-sign: status", bool(done) and "BLOCKED" not in sign_text,
                       "report shows the model signed" if done else "report does not show the model signed",
                       "gate cosign-sign: failed (the report does not show 'SIGNED model' and 'all inputs signed')")
    if verify_text is not None:
        done = "verify: all inputs verified" in verify_text and re.search(r"^VERIFIED model .*model\.json\b", verify_text, re.MULTILINE)
        decision.check("gate verify: status", bool(done) and "BLOCKED" not in verify_text,
                       "report shows the model verified" if done else "report does not show the model verified",
                       "gate verify: failed (the report does not show 'VERIFIED model' and 'all inputs verified')")
        mode = _parse_mode(verify_text, "verify")
        allowed = mode in rules["allowed_modes"]
        decision.check("signer: mode allowed", allowed, "mode %r, allowed %s" % (mode, rules["allowed_modes"]),
                       "signer identity not allowed: verify mode %r, allowed %s" % (mode, rules["allowed_modes"]))
        if mode == "keyless":
            issuer = re.search(r"^verify: pinned issuer (\S+)\s*$", verify_text, re.MULTILINE)
            identity = re.search(r"^verify: pinned identity regexp (.+?)\s*$", verify_text, re.MULTILINE)
            got = (issuer.group(1) if issuer else None, identity.group(1) if identity else None)
            decision.check("signer: identity pinned to the allowed one", got == (rules["oidc_issuer"], rules["identity_regexp"]),
                           "issuer %r, identity %r" % got,
                           "signer identity not allowed: verify pinned issuer/identity %r differ from the policy" % (got,))
        if sign_text is not None:
            decision.check("signer: sign and verify use the same mode", _parse_mode(sign_text, "cosign-sign") == mode,
                           "sign mode %r, verify mode %r" % (_parse_mode(sign_text, "cosign-sign"), mode),
                           "signer: cosign-sign mode %r differs from verify mode %r" % (_parse_mode(sign_text, "cosign-sign"), mode))
    for gate, text in (("cosign-sign", sign_text), ("verify", verify_text)):
        for found in re.findall(r"^model_sha256: ([0-9a-f]{64})\s*$", text or "", re.MULTILINE):
            decision.check("model sha256 equals sha named by %s" % gate, found == model_sha,
                           "candidate %s, report %s" % (model_sha, found),
                           "model sha256 mismatch: candidate %s, %s report %s" % (model_sha, gate, found))
    decision.check("model.json.sha256 equals the candidate sha256 (the signed bytes)", sidecar == model_sha,
                   "candidate %s, model.json.sha256 %s" % (model_sha, sidecar),
                   "model sha256 mismatch: candidate %s, model.json.sha256 says %s" % (model_sha, sidecar))
    decision.check("signature file model.json.sig present", has_signature,
                   "model.json.sig %s" % ("found" if has_signature else "missing or empty"),
                   "signature missing: model.json.sig is absent or empty")


def _check_provenance(lineage, metadata, cleanlab_summary, decision):
    lineage_version = lineage.get("data_version")
    meta_version = metadata.get("data_version")
    decision.check("data_version: lineage equals metadata.json",
                   isinstance(lineage_version, str) and bool(lineage_version) and lineage_version == meta_version,
                   "lineage %r, metadata %r" % (lineage_version, meta_version),
                   "data_version mismatch: lineage %r, metadata.json %r" % (lineage_version, meta_version))
    if cleanlab_summary is not None:
        hashes = [cleanlab_summary.get("data_md5"), cleanlab_summary.get("data_sha256")]
        decision.check("data_version equals the dataset hash of the cleanlab report",
                       isinstance(lineage_version, str) and bool(lineage_version) and lineage_version in hashes,
                       "data_version %r, cleanlab md5 %r, sha256 %r" % (lineage_version, hashes[0], hashes[1]),
                       "data_version mismatch: %r is not the dataset hash scanned by cleanlab (md5 %r, sha256 %r)"
                       % (lineage_version, hashes[0], hashes[1]))
        own = lineage.get("data_sha256")
        if own:
            decision.check("lineage data_sha256 equals the cleanlab dataset sha256", own == hashes[1],
                           "lineage %r, cleanlab %r" % (own, hashes[1]),
                           "data_version mismatch: lineage data_sha256 %r differs from cleanlab %r" % (own, hashes[1]))


# ----------------------------------------------------------------------------- incident freeze (ADR-0019)
class IncidentCheckError(Exception):
    """The incident state cannot be read (fail closed: promotion denied)."""


def _http_get(url):
    with urllib.request.urlopen(url, timeout=VM_TIMEOUT_SECONDS) as response:  # scheme checked by the caller
        return response.read().decode("utf-8")


def query_firing_alerts(vm_url, names, fetch=None):
    """Return the sorted names of the firing incident alerts, read from VictoriaMetrics (/api/v1/query)."""
    parsed = urllib.parse.urlparse(vm_url or "")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise IncidentCheckError("VM_URL %r is not an http(s) URL" % (vm_url,))
    query = 'ALERTS{alertstate="firing",alertname=~"%s"}' % "|".join(names)
    url = vm_url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    try:
        data = json.loads((fetch or _http_get)(url))
    except (OSError, ValueError) as exc:  # URLError and timeouts are OSError
        raise IncidentCheckError("cannot query VictoriaMetrics at %s: %s" % (vm_url, exc)) from exc
    if (not isinstance(data, dict) or data.get("status") != "success" or not isinstance(data.get("data"), dict)
            or not isinstance(data["data"].get("result"), list)):
        raise IncidentCheckError("unexpected VictoriaMetrics answer from %s" % vm_url)
    firing = set()
    for series in data["data"]["result"]:
        metric = series.get("metric") if isinstance(series, dict) else None
        name = metric.get("alertname") if isinstance(metric, dict) else None
        if name in names:
            firing.add(name)
    return sorted(firing)


def rollback_target_matches(previous, version, model_sha):
    """True when the candidate is the recorded previous champion: every given identity field equals it."""
    prev_version = (previous or {}).get("version") or ""
    prev_sha = (previous or {}).get("sha256") or ""
    if not prev_version and not prev_sha:
        return False
    if prev_version and str(version) != prev_version:
        return False
    return not prev_sha or model_sha == prev_sha


def check_incident(decision, policy, vm_url, environ, rollback, fetch=None, previous=None, version=None,
                   model_sha=None):
    """Deny every promotion of a new candidate during an incident (manual freeze or firing alert).

    Only a rollback to the recorded previous champion is exempt: --rollback counts only when the candidate
    version / model sha256 equals the given previous champion identity. The other checks still apply (its
    signature is verified again). A verified rollback is also allowed when the incident state is unreadable;
    any other candidate is denied then (fail closed).
    """
    is_rollback = bool(rollback) and rollback_target_matches(previous, version, model_sha)
    identity = "candidate version %r sha256 %s; recorded previous champion %r" % (
        version, model_sha, {k: v for k, v in (previous or {}).items() if v})
    manual = str(environ.get(FREEZE_ENV, "")).strip().lower() in TRUE_VALUES
    if manual:
        detail = "manual freeze (%s=true)" % FREEZE_ENV
        reason = "incident: manual promotion freeze (%s=true)" % FREEZE_ENV
    else:
        try:
            if not vm_url:
                raise IncidentCheckError("VM_URL is not set")
            firing = query_firing_alerts(vm_url, policy["incident_alerts"], fetch)
        except IncidentCheckError as exc:
            if is_rollback:
                decision.check("incident freeze", True, "incident state unreadable (%s); verified rollback to the "
                               "previous champion is not frozen (%s)" % (exc, identity))
            else:
                decision.check("incident freeze", False, "incident check unavailable: %s (%s)" % (exc, identity),
                               "incident check unavailable: %s" % exc)
            return
        if not firing:
            decision.check("incident freeze", True, "no incident alert firing (%s)" % ", ".join(policy["incident_alerts"]))
            return
        detail = "firing: %s" % ", ".join(firing)
        reason = "incident: alert(s) firing: %s" % ", ".join(firing)
    if is_rollback:
        decision.check("incident freeze", True,
                       "%s; allowed: the candidate is the recorded previous champion (%s)" % (detail, identity))
    elif rollback:
        decision.check("incident freeze", False, "%s; rollback requested but %s" % (detail, identity),
                       "incident: rollback target is not the recorded previous champion (%s)" % detail)
    else:
        decision.check("incident freeze", False, detail, reason)


def evaluate(policy, candidate_dir, lineage, reports_dir, now, candidate_version=None, vm_url=None,
             environ=None, rollback=False, fetch=None, previous=None):
    """Apply the policy. Returns a Decision plus the candidate model sha256 and version."""
    model_sha, metadata, sidecar, has_signature = load_candidate(candidate_dir)
    reports = Path(reports_dir)
    if not reports.is_dir():
        raise InputError("the reports directory %s does not exist" % reports_dir)
    decision = Decision()
    now_ts = now.timestamp()
    version = lineage.get("candidate_version")
    decision.check("candidate version known", version is not None and str(version) != "",
                   "lineage candidate_version %r" % (version,), "candidate version missing in lineage.json")
    if candidate_version is not None and str(version) != str(candidate_version):
        decision.check("candidate version equals the requested one", False,
                       "requested %r, lineage %r" % (candidate_version, version),
                       "candidate version mismatch: requested %r, lineage %r" % (candidate_version, version))
    steps = {s.get("name"): s for s in lineage.get("steps", []) if isinstance(s, dict)}
    texts = {}
    for gate, spec in policy["required_gates"].items():
        texts[gate] = _gate_report(gate, spec, reports, steps, now_ts, policy, decision)
    cleanlab_summary = _check_cleanlab(reports, texts.get("cleanlab"), lineage, metadata, decision) \
        if (reports / "cleanlab" / "report.txt").is_file() else None
    if (reports / "modelscan" / "report.txt").is_file():
        _check_modelscan(reports, model_sha, decision)
    _check_signature(texts.get("cosign-sign"), texts.get("verify"), model_sha, sidecar, has_signature, policy, decision)
    _check_provenance(lineage, metadata, cleanlab_summary, decision)
    check_incident(decision, policy, vm_url, os.environ if environ is None else environ, rollback, fetch,
                   previous, None if version is None else str(version), model_sha)
    return decision, model_sha, (None if version is None else str(version))


# ----------------------------------------------------------------------------- outputs
def build_record(decision, version, model_sha, policy_sha, now):
    return {
        "approved": not decision.reasons,
        "candidate_version": version,
        "model_sha256": model_sha,
        "checks": decision.checks,
        "reasons": decision.reasons,
        "policy_sha256": policy_sha,
        "decided_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def render_text(record):
    lines = ["ChronosML promotion approval. " + SYNTHETIC_NOTE,
             "decision: %s" % ("APPROVED" if record["approved"] else "DENIED"),
             "candidate version: %s" % record["candidate_version"],
             "model sha256: %s" % record["model_sha256"],
             "policy sha256: %s" % record["policy_sha256"],
             "decided at: %s" % record["decided_at"]]
    for reason in record["reasons"]:
        lines.append("reason: " + reason)
    lines.append("checks:")
    for item in record["checks"]:
        lines.append("  [%s] %s: %s" % ("ok" if item["passed"] else "FAIL", item["name"], item["detail"]))
    return "\n".join(lines) + "\n"


def write_outputs(out, record, text):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
    with open(out.with_suffix(".txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def build_parser():
    parser = argparse.ArgumentParser(description="ChronosML promotion approval (SYNTHETIC data).")
    parser.add_argument("--candidate-dir", "--model", dest="candidate_dir", required=True,
                        help="candidate model directory (model.json, metadata.json, model.json.sha256, model.json.sig)")
    parser.add_argument("--lineage", required=True, help="lineage.json of the pipeline run")
    parser.add_argument("--reports-dir", default="reports",
                        help="directory holding <gate>/report.txt of the gates (default: %(default)s)")
    parser.add_argument("--policy", default=str(DEFAULT_POLICY), help="policy file (default: %(default)s)")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="approval.json path; approval.txt is written next to it (default: %(default)s)")
    parser.add_argument("--candidate-version", default=None,
                        help="when given, must equal candidate_version of lineage.json")
    parser.add_argument("--vm-url", default=None,
                        help="VictoriaMetrics base URL for the incident check (default: env VM_URL)")
    parser.add_argument("--rollback", nargs="?", const="true", default="false", choices=("true", "false"),
                        help="the candidate is the recorded previous champion (rollback). The incident freeze "
                             "exempts it only when --previous-champion-version / --previous-champion-sha256 "
                             "equal the candidate; every other check applies (default: false)")
    parser.add_argument("--previous-champion-version", default="",
                        help="version recorded as previous champion (tag chronosml.previous_champion)")
    parser.add_argument("--previous-champion-sha256", default="",
                        help="model sha256 of the recorded previous champion")
    parser.add_argument("--evaluation", default=None, help="accepted for the pipeline command; not used by this policy")
    return parser


def main(argv=None, now=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse: usage error means missing or invalid input
        return EXIT_INVALID if exc.code else EXIT_APPROVED
    moment = now or datetime.now(timezone.utc)
    try:
        policy, policy_sha = load_policy(args.policy)
        lineage = load_lineage(args.lineage)
        previous = {"version": args.previous_champion_version.strip(),
                    "sha256": args.previous_champion_sha256.strip().lower()}
        if previous["sha256"] and not SHA256.match(previous["sha256"]):
            raise InputError("--previous-champion-sha256 is not a sha256 hex digest")
        decision, model_sha, version = evaluate(policy, args.candidate_dir, lineage, args.reports_dir, moment,
                                                args.candidate_version,
                                                vm_url=args.vm_url or os.environ.get(VM_URL_ENV),
                                                rollback=args.rollback == "true", previous=previous)
    except InputError as exc:
        sys.stderr.write("approve: invalid input: %s\n" % exc)
        sys.stdout.write("DENIED (exit 2, fail closed): %s\n" % exc)
        return EXIT_INVALID
    record = build_record(decision, version, model_sha, policy_sha, moment)
    text = render_text(record)
    try:
        write_outputs(args.out, record, text)
    except OSError as exc:
        sys.stderr.write("approve: cannot write %s: %s\n" % (args.out, exc))
        return EXIT_INVALID
    sys.stdout.write(text)
    sys.stdout.flush()
    return EXIT_APPROVED if record["approved"] else EXIT_DENIED


if __name__ == "__main__":
    sys.exit(main())
