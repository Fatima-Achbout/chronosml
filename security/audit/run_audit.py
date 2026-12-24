#!/usr/bin/env python3
"""ChronosML final security audit (project.txt section 17 Sprint 6 tasks 1 and 4, T-094).

Runs the security gates of the repository through infrastructure/ci/run-gate.sh inside their images and writes
reports/security-audit/AUDIT-YYYYMMDD-NN/summary.json and SECURITY_REPORT.md. Every finding in both files is
parsed from the output or the report file of a tool run by this command. Nothing is written by hand, and a tool
that cannot run is a blocking finding (fail closed, CONTRACT section 9, ADR-0013).

All data is SYNTHETIC (data/generate_dataset.py). The audit is a demonstration of the controls on a demo
repository. It is not a certification and it makes no claim about real-world security.

Checks (names accepted by --only):
  semgrep           semgrep gate (security/ci/semgrep.sh) in the pinned Semgrep image
  secrets           secrets gate on the repository files, in the pinned Python image
  pin-check         every requirements*.txt uses ==, every Dockerfile FROM is pinned, every GitHub action
                    uses a release tag or a commit SHA (pure Python, no Docker)
  modelscan         modelscan gate on the champion model (--model-dir) or the committed fixture
  sealed-secrets    security/sealed-secrets/check_sealed.py (manifests it reports as PENDING are findings with
                    status pending and are never counted as passed)
  config-scan       config-scan gate (helm templates, trivy config, ChronosML rules)
  trivy-fs          trivy gate in filesystem mode on the repository
  trivy-image       trivy gate on the three service images and the training and runner images
  secrets-image     secrets gate in image mode on the same five images (run on the host: needs the Docker daemon)
  cosign-verify     verify gate on --verify-image and --verify-model (needs --cosign-public-key, key mode)
  provenance-verify security/provenance/verify.py on --provenance-root (key mode)
--quick runs semgrep, secrets, pin-check and modelscan only. cosign-verify and provenance-verify run only when
their inputs are given. Checks that did not run are listed in the report as not run, never as passed.

Exit codes: 0 verdict PASS or PASS_WITH_PENDING, 1 verdict FAIL, 2 usage or tooling error (no summary written).
The host needs Python 3 (standard library only) and Docker (not for --only pin-check).

    python security/audit/run_audit.py --quick
    python security/audit/run_audit.py
    python security/audit/run_audit.py --verify-image <repo>@sha256:<digest> --cosign-public-key cosign.pub
"""
import argparse
import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

SCRIPT = Path(__file__).resolve()
REPO_ROOT = SCRIPT.parents[2]
SCHEMA = "chronosml-security-audit/1"
AUDIT_ID_RE = re.compile(r"^AUDIT-[0-9]{8}-[0-9]{2}$")
LABEL = "chronosml-audit=1"
TRIVY_CACHE_VOLUME = "chronosml-audit-trivy-cache"
FIXTURE_MODEL = "tests/fixtures/model"
INPUT_MOUNT = "/audit-input"
GATE_TIMEOUT = 3600
BUILD_TIMEOUT = 3600
SYNTHETIC_NOTE = ("SYNTHETIC demo repository. This audit lists what the tools reported during this run on this "
                  "machine. It is not a certification and it makes no claim about real-world security.")

QUICK_CHECKS = ("semgrep", "secrets", "pin-check", "modelscan")
ALL_CHECKS = ("pin-check", "semgrep", "secrets", "modelscan", "sealed-secrets", "config-scan", "trivy-fs",
              "trivy-image", "secrets-image", "cosign-verify", "provenance-verify")
NO_DOCKER_CHECKS = ("pin-check",)
CHECK_TOOL = {"pin-check": "pin-check", "semgrep": "semgrep", "secrets": "secrets", "modelscan": "modelscan",
              "sealed-secrets": "sealed-secrets", "config-scan": "config-scan", "trivy-fs": "trivy",
              "trivy-image": "trivy", "secrets-image": "secrets", "cosign-verify": "cosign",
              "provenance-verify": "provenance"}

SEVERITIES = ("critical", "high", "medium", "low", "info")
STATUSES = ("blocked", "pending", "excepted", "info")
VERDICTS = ("PASS", "PASS_WITH_PENDING", "FAIL")
CHECK_STATUSES = ("passed", "blocked", "pending", "error", "not_run")

SUMMARY_KEYS = ("schema", "id", "generated_at", "mode", "synthetic_data", "git_commit", "verdict", "verdict_reason",
                "counts", "findings", "checks", "not_run", "exceptions", "mitigations", "residual_risks", "inputs",
                "tool_images")
FINDING_KEYS = ("tool", "id", "severity", "location", "status", "detail")

# Images to audit with trivy-image and secrets-image: (name, build context, Dockerfile), paths from the repository root.
AUDITED_IMAGES = (
    ("producer", "application/producer", None),
    ("inference-api", "application/inference-api", None),
    ("forecaster", "application/forecaster", None),
    ("console", "application/console", None),
    ("training", "models", "models/training/Dockerfile"),
    ("runner", ".", "mlops/runner/Dockerfile"),
)

# Images that run the gates: key -> build context (the Dockerfile of each is in that folder).
GATE_IMAGES = {
    "semgrep": "security/ci/images/semgrep",
    "trivy": "security/ci/images/trivy",
    "config-scan": "security/ci/images/config-scan",
    "modelscan": "security/modelscan",
    "cosign": "security/ci/images/cosign",
    "provenance": "security/provenance",
}

# Control of each tool and the THREAT_MODEL ids it mitigates (security/THREAT_MODEL.md).
TOOL_CONTROLS = {
    "semgrep": ("Static analysis with the ChronosML rules (security/semgrep/chronosml.yml); ERROR results block "
                "unless covered by a valid exception.", ("TM-02", "TM-05")),
    "secrets": ("Secret scanner security/secrets/check_secrets.py on the tracked files; values are never printed.",
                ("TM-03",)),
    "pin-check": ("Dependency pin check: requirements use ==, Dockerfile FROM is pinned, GitHub actions use a "
                  "release tag or a commit SHA.", ("TM-02", "TM-08")),
    "modelscan": ("Format allow-list, sha256 check and ModelScan on the model artifact.", ("TM-04",)),
    "sealed-secrets": ("Sealed Secrets policy check on gitops/ (no plaintext Secret, ciphertext shape, inventory).",
                       ("TM-03",)),
    "config-scan": ("Configuration scan of rendered Helm manifests, Compose files, Dockerfiles, k6 and Chaos Mesh "
                    "manifests.", ("TM-02", "TM-03", "TM-06")),
    "trivy": ("Trivy on the repository and on the images: CRITICAL and HIGH vulnerabilities with a fix block.",
              ("TM-02",)),
    "cosign": ("Cosign signature verification of images and of the model artifact (key mode).",
               ("TM-04", "TM-07", "TM-08")),
    "provenance": ("Provenance chain of the model artifact and its signatures (security/provenance/verify.py).",
                   ("TM-01", "TM-04", "TM-07")),
    "exceptions": ("Exceptions are valid only with owner, justification and an expiry date "
                   "(security/exceptions.json, security/trivy/.trivyignore).", ("TM-02", "TM-08")),
}

# Residual risks that no tool of this audit can remove. Also listed in the committed security/SECURITY_REPORT.md.
RESIDUAL_RISKS = (
    ("RR-01", "No admission controller: the cluster does not reject an unsigned or unscanned image at admission. "
              "Signatures are verified by the pipeline and by security/deploy/verify_release.py, not by the cluster."),
    ("RR-02", "Keyless signing depends on GitHub OIDC (ADR-0010): the signer identity is only as trustworthy as the "
              "GitHub workflow and its branch protection. Local audits verify in key mode only."),
    ("RR-03", "Cleanlab thresholds are calibrated on SYNTHETIC data only (security/cleanlab/calibrate.py). They may "
              "not transfer to other data, and a subtle or clean-label poisoning can stay under the threshold."),
    ("RR-04", "Single-node Redpanda and PostgreSQL: no replication, so a node loss loses availability and possibly "
              "recent data."),
    ("RR-05", "Sealed Secrets controller key backup: without a backup of the controller key every sealed file is "
              "undecryptable after the cluster is recreated (security/sealed-secrets/POLICY.md). The backup is a "
              "manual operator task that this audit cannot verify."),
)

ACTION_TAG_RE = re.compile(r"^v?[0-9]+(\.[0-9]+){0,3}([-+][0-9A-Za-z.\-]+)?$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
REQ_PIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,\- ]+\])?\s*==\s*[^\s=<>!~;,*@]+\s*(;.*)?$")
SEMGREP_SEVERITY = {"ERROR": "high", "WARNING": "medium", "INFO": "info"}
SECRETS_LINE_RE = re.compile(r"^FINDING (?P<where>.+?): \[(?P<rule>[a-z0-9-]+)\] (?P<message>.*)$")
PENDING_LINE_RE = re.compile(r"^PENDING: (?P<what>.+?): (?P<path>gitops/\S+)\s*$")
FAIL_LINE_RE = re.compile(r"^FAIL: (?P<message>.+)$")
BROKEN_LINK_RE = re.compile(r"^BROKEN LINK (?P<link>\S+): (?P<reason>.*)$")
TRIVYIGNORE_META_RE = re.compile(
    r"^#\s*owner=(?P<owner>\S+)\s+justification=(?P<justification>.+?)\s+expires=(?P<expires>[0-9]{4}-[0-9]{2}-[0-9]{2})$")
EXCEPTION_FIELDS = ("tool", "rule_id", "path", "justification", "owner", "expires")
WALK_SKIP = {".git", "reports", "__pycache__", ".venv", "node_modules", ".agent-loop", ".pytest_cache", ".terraform"}


class AuditError(Exception):
    """Usage or tooling error: exit code 2, nothing is written."""


# ------------------------------------------------------------------ process runner (injected in tests)
class Runner:
    """Runs Docker and host commands. Tests inject a fake with the same two methods."""

    def docker(self, argv, timeout=GATE_TIMEOUT):
        return self.host(["docker"] + list(argv), timeout=timeout)

    def host(self, argv, cwd=None, timeout=600, env=None):
        """Run a command without a shell; returns a CompletedProcess with text output."""
        try:
            return subprocess.run(list(argv), cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                                  encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            return subprocess.CompletedProcess(list(argv), 127, "", "command not found: %s" % exc)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(list(argv), 124, "", "timed out after %s s" % timeout)


def posix(path):
    return Path(path).as_posix()


def text_of(proc):
    return ((proc.stdout or "") + (proc.stderr or "")).replace("\r\n", "\n")


def last_line(text, prefer=("BLOCKED", "ERROR", "RESULT", "FAIL")):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        if any(p in line for p in prefer):
            return line[:300]
    return lines[-1][:300] if lines else "no output"


# ------------------------------------------------------------------ findings
def make_finding(tool, fid, severity, location, status, detail=""):
    if severity not in SEVERITIES or status not in STATUSES:
        raise ValueError("bad severity or status: %s %s" % (severity, status))
    return {"tool": tool, "id": str(fid), "severity": severity, "location": str(location),
            "status": status, "detail": " ".join(str(detail).split())[:300]}


def sort_findings(findings):
    order = {s: i for i, s in enumerate(STATUSES)}
    sev = {s: i for i, s in enumerate(SEVERITIES)}
    return sorted(findings, key=lambda f: (order[f["status"]], sev[f["severity"]], f["tool"], f["id"], f["location"]))


def count_findings(findings):
    counts = {s: 0 for s in STATUSES}
    for f in findings:
        counts[f["status"]] += 1
    counts["total"] = len(findings)
    return counts


def compute_verdict(findings, checks):
    """Verdict derived only from the findings and the checks that ran. Returns (verdict, reason)."""
    ran = [c for c in checks if c["status"] != "not_run"]
    if not ran:
        return "FAIL", "no check ran (fail closed)"
    blocked = [f for f in findings if f["status"] == "blocked"]
    if blocked:
        return "FAIL", "%d blocking finding(s)" % len(blocked)
    pending = [f for f in findings if f["status"] == "pending"]
    if pending:
        return "PASS_WITH_PENDING", "no blocking finding; %d item(s) pending and not counted as passed" % len(pending)
    return "PASS", "no blocking finding"


# ------------------------------------------------------------------ pin check (pure Python)
def is_dockerfile(name):
    if name.endswith(".dockerignore"):
        return False
    return name == "Dockerfile" or name.startswith("Dockerfile.") or name.endswith(".Dockerfile")


def check_requirements(rel, text):
    findings = []
    logical, start = "", 0
    lines = text.replace("\r\n", "\n").split("\n")
    entries = []
    for number, raw in enumerate(lines, 1):
        line = raw.split(" #")[0].strip() if not raw.lstrip().startswith("#") else ""
        if not logical:
            start = number
        if line.endswith("\\"):
            logical += line[:-1] + " "
            continue
        logical += line
        if logical.strip():
            entries.append((start, logical.strip()))
        logical = ""
    for number, req in entries:
        if req.startswith(("-r ", "-c ", "--requirement", "--constraint", "--hash", "-i ", "--index-url",
                           "--extra-index-url", "--find-links", "--prefer-binary", "--no-binary", "--only-binary")):
            continue
        spec = re.split(r"\s+--hash=", req)[0].strip()
        if not REQ_PIN_RE.match(spec):
            findings.append(make_finding("pin-check", "unpinned-requirement", "medium", "%s:%d" % (rel, number),
                                         "blocked", "'%s' is not pinned with ==" % spec[:80]))
    return findings


def resolve_args(ref, args):
    def sub(match):
        name, default = match.group(1) or match.group(3), match.group(2)
        if name in args:
            return args[name]
        return default if default is not None else match.group(0)
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)", sub, ref)


def image_ref_pinned(ref):
    """True for name@sha256:<digest> or name:<tag> with a tag other than latest."""
    if re.search(r"@sha256:[0-9a-f]{64}$", ref):
        return True
    last = ref.rsplit("/", 1)[-1]
    if ":" not in last:
        return False
    tag = last.rsplit(":", 1)[1]
    return bool(tag) and tag != "latest" and "$" not in tag


def check_dockerfile(rel, text):
    findings = []
    args, stages = {}, set()
    seen_from = False
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        keyword = parts[0].upper()
        if keyword == "ARG" and not seen_from:
            for item in parts[1:]:
                name, sep, value = item.partition("=")
                if sep:
                    args[name] = value.strip("\"'")
            continue
        if keyword == "COPY":
            for part in parts[1:]:
                if part.startswith("--from="):
                    source = resolve_args(part[len("--from="):], args)
                    if not source.isdigit() and source.lower() not in stages and not image_ref_pinned(source):
                        findings.append(make_finding("pin-check", "unpinned-base-image", "medium",
                                                     "%s:%d" % (rel, number), "blocked",
                                                     "COPY --from=%s has no fixed tag or digest" % source[:100]))
            continue
        if keyword != "FROM":
            continue
        seen_from = True
        rest = [p for p in parts[1:] if not p.startswith("--")]
        if not rest:
            findings.append(make_finding("pin-check", "unpinned-base-image", "medium", "%s:%d" % (rel, number),
                                         "blocked", "FROM without an image"))
            continue
        ref = resolve_args(rest[0], args)
        alias = rest[2].lower() if len(rest) >= 3 and rest[1].upper() == "AS" else None
        if ref.lower() != "scratch" and ref.lower() not in stages and not image_ref_pinned(ref):
            findings.append(make_finding("pin-check", "unpinned-base-image", "medium", "%s:%d" % (rel, number),
                                         "blocked", "FROM %s has no fixed tag or digest" % ref[:100]))
        if alias:
            stages.add(alias)
    return findings


def check_workflow(rel, text):
    findings = []
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        match = re.match(r"^\s*(?:-\s*)?uses:\s*(\S+)", raw)
        if not match:
            continue
        ref = match.group(1).strip("\"'")
        if ref.startswith("./"):
            continue
        if ref.startswith("docker://"):
            if not image_ref_pinned(ref[len("docker://"):]):
                findings.append(make_finding("pin-check", "unpinned-action", "medium", "%s:%d" % (rel, number),
                                             "blocked", "%s has no fixed tag or digest" % ref[:100]))
            continue
        _, sep, version = ref.partition("@")
        if not sep or not (ACTION_TAG_RE.match(version) or SHA40_RE.match(version)):
            findings.append(make_finding("pin-check", "unpinned-action", "medium", "%s:%d" % (rel, number),
                                         "blocked", "%s does not use a release tag or a commit SHA" % ref[:100]))
    return findings


def is_workflow_file(rel):
    parts = rel.split("/")
    if rel.endswith(("action.yml", "action.yaml")) and rel.startswith(".github/"):
        return True
    return len(parts) >= 3 and parts[0] == ".github" and parts[1] == "workflows" and rel.endswith((".yml", ".yaml"))


def pin_check(root):
    """Return (findings, examined) for the files under `root`."""
    findings, examined = [], {"requirements": 0, "dockerfiles": 0, "workflows": 0}
    for rel in list_tree(root):
        name = rel.rsplit("/", 1)[-1]
        kind = None
        if name.startswith("requirements") and name.endswith(".txt"):
            kind, check = "requirements", check_requirements
        elif is_dockerfile(name):
            kind, check = "dockerfiles", check_dockerfile
        elif is_workflow_file(rel):
            kind, check = "workflows", check_workflow
        if kind is None:
            continue
        try:
            text = (Path(root) / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(make_finding("pin-check", "unreadable-file", "medium", rel, "blocked", str(exc)))
            continue
        examined[kind] += 1
        findings.extend(check(rel, text))
    return findings, examined


def list_tree(root):
    root = Path(root)
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in WALK_SKIP)
        for name in sorted(files):
            found.append(Path(base, name).relative_to(root).as_posix())
    return found


# ------------------------------------------------------------------ exceptions in force
def parse_exceptions_json(doc, today, source="security/exceptions.json"):
    entries = []
    items = doc.get("exceptions") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        return [{"source": source, "tool": "?", "rule_id": "?", "path": "", "owner": "", "justification": "",
                 "expires": "", "state": "invalid", "reason": "not an object with an 'exceptions' list"}]
    for entry in items:
        if not isinstance(entry, dict):
            entries.append({"source": source, "tool": "?", "rule_id": "?", "path": "", "owner": "",
                            "justification": "", "expires": "", "state": "invalid", "reason": "entry is not an object"})
            continue
        item = {"source": source, "tool": str(entry.get("tool", "")).strip() or "?",
                "rule_id": str(entry.get("rule_id", "")).strip() or "?", "path": str(entry.get("path", "")).strip(),
                "resource": str(entry.get("resource", "")).strip(),
                "owner": str(entry.get("owner", "")).strip(),
                "justification": " ".join(str(entry.get("justification", "")).split()),
                "expires": str(entry.get("expires", "")).strip(), "state": "active", "reason": ""}
        missing = [f for f in EXCEPTION_FIELDS if not isinstance(entry.get(f), str) or not entry[f].strip()]
        expires = None
        if not missing:
            try:
                expires = datetime.date.fromisoformat(item["expires"]) if len(item["expires"]) == 10 else None
            except ValueError:
                expires = None
        if missing:
            item["state"], item["reason"] = "invalid", "missing or empty field(s): %s" % ", ".join(missing)
        elif expires is None:
            item["state"], item["reason"] = "invalid", "expires is not YYYY-MM-DD"
        elif expires < today:
            item["state"], item["reason"] = "expired", "expired on %s" % item["expires"]
        entries.append(item)
    return entries


def parse_trivyignore(text, today, source="security/trivy/.trivyignore"):
    entries, prev = [], ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            prev = ""
            continue
        if line.startswith("#"):
            prev = line
            continue
        item = {"source": source, "tool": "trivy", "rule_id": line, "path": "", "resource": "", "owner": "",
                "justification": "", "expires": "", "state": "active", "reason": ""}
        meta = TRIVYIGNORE_META_RE.match(prev)
        if not meta:
            item["state"], item["reason"] = "invalid", "no '# owner=... justification=... expires=...' line above"
        else:
            item.update(owner=meta.group("owner"), justification=meta.group("justification"),
                        expires=meta.group("expires"))
            try:
                if datetime.date.fromisoformat(item["expires"]) < today:
                    item["state"], item["reason"] = "expired", "expired on %s" % item["expires"]
            except ValueError:
                item["state"], item["reason"] = "invalid", "expires is not YYYY-MM-DD"
        entries.append(item)
        prev = ""
    return entries


def exception_findings(entries):
    findings = []
    for e in entries:
        if e["state"] == "active":
            continue
        fid = "expired-exception" if e["state"] == "expired" else "invalid-exception"
        findings.append(make_finding("exceptions", fid, "medium", "%s: %s %s" % (e["source"], e["tool"], e["rule_id"]),
                                     "blocked", e["reason"]))
    return findings


def load_exceptions(root, today):
    entries = []
    path = Path(root) / "security" / "exceptions.json"
    if path.is_file():
        try:
            entries += parse_exceptions_json(json.loads(path.read_text(encoding="utf-8")), today)
        except (OSError, ValueError):
            entries.append({"source": "security/exceptions.json", "tool": "?", "rule_id": "?", "path": "", "owner": "",
                            "justification": "", "expires": "", "state": "invalid", "reason": "unreadable JSON"})
    ignore = Path(root) / "security" / "trivy" / ".trivyignore"
    if ignore.is_file():
        try:
            entries += parse_trivyignore(ignore.read_text(encoding="utf-8"), today)
        except (OSError, UnicodeDecodeError):
            entries.append({"source": "security/trivy/.trivyignore", "tool": "trivy", "rule_id": "?", "path": "",
                            "owner": "", "justification": "", "expires": "", "state": "invalid",
                            "reason": "unreadable file"})
    return entries


# ------------------------------------------------------------------ parsers of tool output
def norm_path(path):
    path = str(path or "").replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def parse_semgrep(report, exceptions, today):
    """Findings from the JSON of 'semgrep scan --json'. ERROR blocks unless a valid exception covers it."""
    findings = []
    valid = [e for e in exceptions if e["state"] == "active" and e["tool"] == "semgrep"]
    for result in (report.get("results") or []):
        extra = result.get("extra") or {}
        raw = str(extra.get("severity", "")).upper()
        check_id = str(result.get("check_id", "?"))
        location = "%s:%s" % (norm_path(result.get("path")), (result.get("start") or {}).get("line", "?"))
        detail = extra.get("message", "")
        if raw == "ERROR" or raw not in SEMGREP_SEVERITY:
            entry = next((e for e in valid if norm_path(e["path"]) == norm_path(result.get("path"))
                          and (check_id == e["rule_id"] or check_id.endswith("." + e["rule_id"]))), None)
            if raw == "ERROR" and entry:
                findings.append(make_finding("semgrep", check_id, "high", location, "excepted",
                                             "exception of %s expires %s" % (entry["owner"], entry["expires"])))
            else:
                findings.append(make_finding("semgrep", check_id, "high", location, "blocked", detail))
        else:
            findings.append(make_finding("semgrep", check_id, SEMGREP_SEVERITY[raw], location, "info", detail))
    for err in (report.get("errors") or []):
        message = err.get("message", err) if isinstance(err, dict) else err
        findings.append(make_finding("semgrep", "semgrep-error", "high", "semgrep", "blocked", message))
    return findings


def parse_secrets_output(text, tool="secrets"):
    findings = []
    for line in text.replace("\r\n", "\n").split("\n"):
        match = SECRETS_LINE_RE.match(line.strip())
        if match:
            findings.append(make_finding(tool, match.group("rule"), "high", match.group("where"), "blocked",
                                         match.group("message")))
    return findings


def parse_sealed_output(text):
    """check_sealed.py output: PENDING lines become pending findings, FAIL lines blocking findings."""
    findings = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        match = PENDING_LINE_RE.match(line)
        if match:
            findings.append(make_finding("sealed-secrets", "pending-sealed-secret", "medium", match.group("path"),
                                         "pending", match.group("what")))
            continue
        match = FAIL_LINE_RE.match(line)
        if match and not re.match(r"^\d+ violation\(s\)$", match.group("message")):
            message = match.group("message")
            where = re.match(r"^([\w./-]+\.ya?ml)\b", message)
            findings.append(make_finding("sealed-secrets", "sealed-secret-policy", "high",
                                         where.group(1) if where else "gitops/", "blocked", message))
    return findings


def parse_trivy_report(doc, exit_code):
    """Findings of the gating scan (CRITICAL and HIGH with a fix, secrets). Blocked when the gate exited non-zero."""
    status = "blocked" if exit_code != 0 else "info"
    findings = []
    for result in (doc.get("Results") or []):
        target = result.get("Target", "?")
        for v in (result.get("Vulnerabilities") or []):
            fixed = v.get("FixedVersion")
            location = "%s: %s %s" % (target, v.get("PkgName", "?"), v.get("InstalledVersion", "?"))
            if fixed:
                location += " (fixed in %s)" % fixed
            severity = str(v.get("Severity", "high")).lower()
            findings.append(make_finding("trivy", v.get("VulnerabilityID", "?"),
                                         severity if severity in SEVERITIES else "high", location, status,
                                         v.get("Title", "")))
        for s in (result.get("Secrets") or []):
            severity = str(s.get("Severity", "high")).lower()
            findings.append(make_finding("trivy", s.get("RuleID", "secret"),
                                         severity if severity in SEVERITIES else "high",
                                         "%s:%s" % (target, s.get("StartLine", "?")), status, s.get("Title", "")))
    return findings


def parse_config_scan(doc):
    findings = []
    for item in (doc.get("blocking") or []):
        findings.append(make_finding("config-scan", item.get("rule", "?"), "high",
                                     "%s%s" % (item.get("path", "?"), " (%s)" % item["resource"] if item.get("resource") else ""),
                                     "blocked", item.get("message", "")))
    for item in (doc.get("excepted") or []):
        entry = item.get("exception") or {}
        findings.append(make_finding("config-scan", item.get("rule", "?"), "high",
                                     "%s%s" % (item.get("path", "?"), " (%s)" % item["resource"] if item.get("resource") else ""),
                                     "excepted", "exception of %s expires %s" % (entry.get("owner", "?"),
                                                                                entry.get("expires", "?"))))
    for problem in (doc.get("invalid_exceptions") or []):
        findings.append(make_finding("config-scan", "invalid-exception", "medium", "security/exceptions.json",
                                     "blocked", problem))
    return findings


def parse_modelscan_summary(doc):
    findings = []
    for model in (doc.get("models") or []):
        directory = str(model.get("directory", "?"))
        for problem in (model.get("format_problems") or []):
            findings.append(make_finding("modelscan", "format-allow-list", "high", directory, "blocked", problem))
        for reason in (model.get("reasons") or []):
            if str(reason).startswith("format allow-list"):
                continue
            findings.append(make_finding("modelscan", "modelscan-blocked", "high", directory, "blocked", reason))
        if model.get("result") == "BLOCKED" and not model.get("reasons") and not model.get("format_problems"):
            findings.append(make_finding("modelscan", "modelscan-blocked", "high", directory, "blocked",
                                         doc.get("reason") or "blocked"))
    return findings


def parse_provenance_output(text):
    return [make_finding("provenance", "broken-link", "high", m.group("link"), "blocked", m.group("reason"))
            for m in (BROKEN_LINK_RE.match(line.strip()) for line in text.replace("\r\n", "\n").split("\n")) if m]


# ------------------------------------------------------------------ work copy
def snapshot(root, dest, runner):
    """Copy the files of the repository to `dest`: git tracked and not ignored files, else a walk of the tree.

    The gates write reports/ into the copy, so the repository stays untouched, and ignored files (.env,
    reports/, caches) are never audited. Returns 'git' or 'walk'.
    """
    root, dest = Path(root), Path(dest)
    names, mode = None, "walk"
    if (root / ".git").exists():
        top = runner.host(["git", "-C", str(root), "rev-parse", "--show-toplevel"], timeout=60)
        if top.returncode == 0 and top.stdout.strip() and os.path.samefile(top.stdout.strip(), str(root)):
            res = runner.host(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
                               "--exclude-standard"], timeout=120)
            if res.returncode == 0:
                names = sorted({n for n in (res.stdout or "").split("\0") if n})
                mode = "git"
    if names is None:
        names = list_tree(root)
    dest.mkdir(parents=True, exist_ok=True)
    for rel in names:
        src = root / rel
        if not src.is_file():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    open_permissions(dest)
    return mode


def open_permissions(path):
    """Let the non-root user of the gate images (uid 10001) write into the copy on POSIX hosts."""
    if os.name == "nt":
        return
    for base, dirs, files in os.walk(path):
        os.chmod(base, 0o777)
        for name in files:
            full = os.path.join(base, name)
            try:
                os.chmod(full, os.stat(full).st_mode | stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP
                         | stat.S_IROTH | stat.S_IWOTH)
            except OSError:
                pass


def remove_tree(path):
    def onerror(func, p, _info):
        try:
            os.chmod(p, 0o777)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onerror=onerror)


def pinned_image(root, key):
    """Image reference PINNED_IMAGES[key] of tests/_lib/tools.py of the audited repository."""
    path = Path(root) / "tests" / "_lib" / "tools.py"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AuditError("cannot read %s: %s" % (path, exc))
    match = re.search(r"""["']%s["']\s*:\s*["']([^"']+)["']""" % re.escape(key), text)
    if not match:
        raise AuditError("PINNED_IMAGES has no entry %r in %s" % (key, path))
    return match.group(1)


def next_audit_id(out_root, now):
    stamp = now.strftime("%Y%m%d")
    highest = 0
    root = Path(out_root)
    if root.is_dir():
        for child in root.iterdir():
            match = re.fullmatch(r"AUDIT-%s-([0-9]{2})" % stamp, child.name)
            if match:
                highest = max(highest, int(match.group(1)))
    if highest >= 99:
        raise AuditError("more than 99 audits on %s in %s" % (stamp, root))
    return "AUDIT-%s-%02d" % (stamp, highest + 1)


# ------------------------------------------------------------------ the audit
class Audit:
    def __init__(self, root, work, out_dir, runner, today, audit_id, options):
        self.root, self.work, self.out_dir = Path(root), Path(work), Path(out_dir)
        self.runner, self.today, self.audit_id, self.opt = runner, today, audit_id, options
        self.exceptions = []
        self.gate_images = {}
        self.audited = {}      # name -> (tag, error)
        self.image_dir = None  # host directory holding the docker save archives
        self.built_tags = []
        self.tool_images = {}
        self.inputs = {}

    # -- docker helpers
    def build_gate_image(self, key):
        if key in self.gate_images:
            return self.gate_images[key]
        tag = "chronosml-audit/%s:local" % key
        context = self.work / GATE_IMAGES[key]
        res = self.runner.docker(["build", "--label", LABEL, "-t", tag, posix(context)], timeout=BUILD_TIMEOUT)
        if res.returncode != 0:
            self.gate_images[key] = None
            self.tool_images[key] = "build failed"
            raise AuditError("build of the %s gate image failed: %s" % (key, last_line(text_of(res))))
        self.gate_images[key] = tag
        self.tool_images[key] = tag
        return tag

    def docker_gate(self, image, command, label, network="none", env=None, mounts=(), volumes=(), entrypoint="bash"):
        """docker run of `command` in `image` with the work copy mounted at /work. Returns (exit code, output)."""
        name = "chronosml-audit-%s" % uuid.uuid4().hex[:12]
        argv = ["run", "--rm", "--name", name, "--label", LABEL, "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--user", "10001:10001", "--network", network,
                "-v", "%s:/work:rw" % posix(self.work), "-w", "/work",
                "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1"]
        for key, value in sorted((env or {}).items()):
            argv += ["-e", "%s=%s" % (key, value)]
        for host, target in mounts:
            argv += ["-v", "%s:%s:ro" % (posix(host), target)]
        for volume, target in volumes:
            argv += ["-v", "%s:%s" % (volume, target)]
        argv += ["--entrypoint", entrypoint, image] + list(command)
        res = self.runner.docker(argv, timeout=GATE_TIMEOUT)
        if res.returncode in (124, 125, 126, 127):
            self.runner.docker(["rm", "-f", "-v", name], timeout=120)
        return res.returncode, text_of(res)

    def run_gate(self, label, image, gate, gate_args, **kwargs):
        code, output = self.docker_gate(image, ["infrastructure/ci/run-gate.sh", gate] + list(gate_args), label, **kwargs)
        return code, output

    def collect(self, label, output, gate=None):
        """Keep the raw output and the gate reports under raw/<label>, then clear reports/ of the work copy."""
        raw = self.out_dir / "raw" / label.replace(":", "-")
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "gate-output.txt").write_text(output, encoding="utf-8", newline="\n")
        reports = self.work / "reports"
        kept = ["raw/%s/gate-output.txt" % label.replace(":", "-")]
        if reports.is_dir():
            for item in reports.rglob("*"):
                if item.is_file():
                    target = raw / item.relative_to(reports)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
                    kept.append("raw/%s/%s" % (label.replace(":", "-"), item.relative_to(reports).as_posix()))
            remove_tree(reports)
        return kept

    def read_report(self, label, relative):
        path = self.out_dir / "raw" / label.replace(":", "-") / relative
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def finish(self, name, tool, code, findings, output, reports, note=""):
        """Build the check record. A tool that cannot run or contradicts itself is a blocking finding."""
        blocked = any(f["status"] == "blocked" for f in findings)
        if code is None or code not in (0, 1):
            findings.append(make_finding(tool, "gate-cannot-run", "high", name, "blocked",
                                         "exit %s: %s" % (code, last_line(output))))
            status = "error"
        elif code == 1 and not blocked:
            findings.append(make_finding(tool, "gate-blocked", "high", name, "blocked", last_line(output)))
            status = "blocked"
        elif blocked:
            status = "blocked"
        elif any(f["status"] == "pending" for f in findings):
            status = "pending"
        else:
            status = "passed"
        return {"name": name, "tool": tool, "status": status, "exit_code": code, "note": note,
                "reports": reports, "findings": findings}

    # -- checks
    def check_pin(self):
        findings, examined = pin_check(self.work)
        note = "examined %d requirements file(s), %d Dockerfile(s), %d workflow file(s)" % (
            examined["requirements"], examined["dockerfiles"], examined["workflows"])
        return self.finish("pin-check", "pin-check", 1 if findings else 0, findings, note, [], note)

    def check_semgrep(self):
        image = self.build_gate_image("semgrep")
        code, output = self.run_gate("semgrep", image, "semgrep", [])
        reports = self.collect("semgrep", output)
        findings = []
        report = self.read_report("semgrep", "semgrep/semgrep.json")
        if report is not None:
            findings = parse_semgrep(report, self.exceptions, self.today)
        elif code in (0, 1):
            findings.append(make_finding("semgrep", "report-missing", "high", "reports/semgrep/semgrep.json",
                                         "blocked", "the gate wrote no readable report"))
        return self.finish("semgrep", "semgrep", code, findings, output, reports)

    def check_secrets(self):
        code, output = self.run_gate("secrets", self.python_image(), "secrets", [])
        reports = self.collect("secrets", output)
        return self.finish("secrets", "secrets", code, parse_secrets_output(output), output, reports)

    def check_modelscan(self):
        image = self.build_gate_image("modelscan")
        mounts, args = [], []
        dirs = self.opt.get("model_dirs") or []
        if dirs:
            for index, directory in enumerate(dirs):
                target = "%s/model-%d" % (INPUT_MOUNT, index)
                mounts.append((Path(directory).resolve(), target))
                args += ["--model", target]
            self.inputs["model_dirs"] = [str(d) for d in dirs]
            self.inputs["model_is_fixture"] = False
            note = "model directory given with --model-dir"
        else:
            args = ["--model", FIXTURE_MODEL]
            self.inputs["model_dirs"] = [FIXTURE_MODEL]
            self.inputs["model_is_fixture"] = True
            note = "no --model-dir given: the committed fixture %s was checked, not a champion model" % FIXTURE_MODEL
        code, output = self.run_gate("modelscan", image, "modelscan", args, mounts=mounts)
        reports = self.collect("modelscan", output)
        findings = []
        summary = self.read_report("modelscan", "modelscan/summary.json")
        if summary is not None:
            findings = parse_modelscan_summary(summary)
        return self.finish("modelscan", "modelscan", code, findings, output, reports, note)

    def check_sealed(self):
        image = self.build_gate_image("config-scan")
        code, output = self.docker_gate(
            image, ["security/sealed-secrets/check_sealed.py", "--root", "/work"], "sealed-secrets",
            entrypoint="python3")
        reports = self.collect("sealed-secrets", output)
        return self.finish("sealed-secrets", "sealed-secrets", code, parse_sealed_output(output), output, reports)

    def check_config_scan(self):
        image = self.build_gate_image("config-scan")
        code, output = self.run_gate("config-scan", image, "config-scan", [], env={"TRIVY_SKIP_CHECK_UPDATE": "true"})
        reports = self.collect("config-scan", output)
        findings = []
        doc = self.read_report("config-scan", "config-scan/findings.json")
        if doc is not None:
            findings = parse_config_scan(doc)
        return self.finish("config-scan", "config-scan", code, findings, output, reports)

    def trivy_gate(self, label, args, mounts=()):
        image = self.build_gate_image("trivy")
        code, output = self.run_gate(label, image, "trivy", args, network="bridge", mounts=mounts,
                                     volumes=[(TRIVY_CACHE_VOLUME, "/cache")])
        reports = self.collect(label, output)
        findings = []
        doc = self.read_report(label, "trivy/trivy.json")
        if doc is not None:
            findings = parse_trivy_report(doc, code if code is not None else 2)
        return code, output, reports, findings

    def check_trivy_fs(self):
        code, output, reports, findings = self.trivy_gate("trivy-fs", ["--fs", "."])
        return self.finish("trivy-fs", "trivy", code, findings, output, reports)

    def build_audited_images(self):
        """Build the five audited images from the work copy and save them as archives for trivy."""
        if self.image_dir is not None:
            return
        self.image_dir = Path(tempfile.mkdtemp(prefix="chronosml-audit-images-"))
        open_permissions(self.image_dir)
        for name, context, dockerfile in AUDITED_IMAGES:
            tag = "chronosml-audit/%s:%s" % (name, self.audit_id.lower())
            argv = ["build", "--label", LABEL, "-t", tag]
            if dockerfile:
                argv += ["-f", posix(self.work / dockerfile)]
            argv.append(posix(self.work / context))
            res = self.runner.docker(argv, timeout=BUILD_TIMEOUT)
            if res.returncode != 0:
                self.audited[name] = (None, "docker build failed: %s" % last_line(text_of(res)))
                continue
            self.built_tags.append(tag)
            saved = self.runner.docker(["save", "-o", posix(self.image_dir / ("%s.tar" % name)), tag], timeout=BUILD_TIMEOUT)
            if saved.returncode != 0:
                self.audited[name] = (tag, "docker save failed: %s" % last_line(text_of(saved)))
                continue
            self.audited[name] = (tag, None)
        open_permissions(self.image_dir)

    def check_trivy_image(self, name):
        self.build_audited_images()
        tag, error = self.audited[name]
        label = "trivy-image:%s" % name
        if error:
            return self.finish(label, "trivy", None, [], error, [], error)
        archive = "%s/images/%s.tar" % (INPUT_MOUNT, name)
        code, output, reports, findings = self.trivy_gate(label, ["--input", archive],
                                                          mounts=[(self.image_dir, "%s/images" % INPUT_MOUNT)])
        return self.finish(label, "trivy", code, findings, output, reports, "image %s" % tag)

    def check_secrets_image(self, name):
        self.build_audited_images()
        tag, error = self.audited[name]
        label = "secrets-image:%s" % name
        if error and tag is None:
            return self.finish(label, "secrets", None, [], error, [], error)
        res = self.runner.host([sys.executable, "security/secrets/check_secrets.py", "--image", tag],
                               cwd=str(self.work), timeout=600)
        output = text_of(res)
        reports = self.collect(label, output)
        return self.finish(label, "secrets", res.returncode, parse_secrets_output(output), output, reports,
                           "image %s" % tag)

    def key_mount(self):
        key = self.opt.get("cosign_public_key")
        if self.opt.get("cosign_mode", "key") != "key":
            return [], {"COSIGN_MODE": "keyless"}, None
        if not key or not Path(key).is_file():
            return [], {}, "key mode needs --cosign-public-key <file>"
        return [(Path(key).resolve(), "%s/cosign.pub" % INPUT_MOUNT)], {
            "COSIGN_MODE": "key", "COSIGN_PUBLIC_KEY": "%s/cosign.pub" % INPUT_MOUNT}, None

    def check_cosign_verify(self):
        mounts, env, problem = self.key_mount()
        if problem:
            return self.finish("cosign-verify", "cosign", None, [], problem, [], problem)
        image = self.build_gate_image("cosign")
        extra = os.environ.get("CHRONOSML_COSIGN_EXTRA_ARGS")
        if extra:
            env["CHRONOSML_COSIGN_EXTRA_ARGS"] = extra
        network = self.opt.get("docker_network") or "bridge"
        findings, reports, output, codes = [], [], "", []
        inputs = [("image", ref, [ref], []) for ref in self.opt.get("verify_images", [])]
        for index, directory in enumerate(self.opt.get("verify_models", [])):
            target = "%s/signed-model-%d" % (INPUT_MOUNT, index)
            inputs.append(("model", str(directory), ["--model", target], [(Path(directory).resolve(), target)]))
        for index, (kind, shown, args, extra_mounts) in enumerate(inputs):
            label = "cosign-verify:%d" % (index + 1)
            code, out = self.run_gate(label, image, "verify", args, network=network, env=env,
                                      mounts=mounts + extra_mounts)
            reports += self.collect(label, out)
            output += out
            codes.append(code)
            if code == 1:
                findings.append(make_finding("cosign", "signature-invalid", "high", "%s %s" % (kind, shown),
                                             "blocked", last_line(out)))
            elif code != 0:
                break
        errors = [c for c in codes if c not in (0, 1)]
        worst = errors[0] if errors else (1 if 1 in codes else 0)
        return self.finish("cosign-verify", "cosign", worst, findings, output, reports,
                           "%d input(s), mode %s" % (len(inputs), env.get("COSIGN_MODE", "key")))

    def check_provenance_verify(self):
        mounts, env, problem = self.key_mount()
        if problem:
            return self.finish("provenance-verify", "provenance", None, [], problem, [], problem)
        root = Path(self.opt["provenance_root"]).resolve()
        image = self.build_gate_image("provenance")
        target = "%s/provenance" % INPUT_MOUNT
        code, output = self.docker_gate(image, ["security/provenance/verify.py", "--root", target],
                                        "provenance-verify", env=env, mounts=mounts + [(root, target)],
                                        entrypoint="python")
        reports = self.collect("provenance-verify", output)
        findings = parse_provenance_output(output)
        if code == 0 and "result: VERIFIED" not in output:
            findings.append(make_finding("provenance", "not-verified", "high", "provenance-verify", "blocked",
                                         "exit 0 without 'result: VERIFIED' (fail closed)"))
        return self.finish("provenance-verify", "provenance", code, findings, output, reports)

    def python_image(self):
        key = "python"
        if key not in self.gate_images:
            self.gate_images[key] = pinned_image(self.root, "python")
            self.tool_images[key] = self.gate_images[key]
        return self.gate_images[key]

    def run(self, selection):
        """Run the selected checks in a fixed order. Returns (checks, not_run, findings)."""
        self.exceptions = load_exceptions(self.work, self.today)
        findings = exception_findings(self.exceptions)
        checks, not_run = [], []

        def execute(name, func, *args):
            try:
                result = func(*args)
            except AuditError as exc:
                result = self.finish(name, CHECK_TOOL[name.split(":")[0]], None, [], str(exc), [], str(exc))
            checks.append(result)
            findings.extend(result["findings"])

        for base in ALL_CHECKS:
            if base not in selection:
                not_run.append({"name": base, "reason": "not selected (--quick or --only)"})
                continue
            if base == "pin-check":
                execute(base, self.check_pin)
            elif base == "semgrep":
                execute(base, self.check_semgrep)
            elif base == "secrets":
                execute(base, self.check_secrets)
            elif base == "modelscan":
                execute(base, self.check_modelscan)
            elif base == "sealed-secrets":
                execute(base, self.check_sealed)
            elif base == "config-scan":
                execute(base, self.check_config_scan)
            elif base == "trivy-fs":
                execute(base, self.check_trivy_fs)
            elif base == "trivy-image":
                for name, _, _ in AUDITED_IMAGES:
                    execute("trivy-image:%s" % name, self.check_trivy_image, name)
            elif base == "secrets-image":
                for name, _, _ in AUDITED_IMAGES:
                    execute("secrets-image:%s" % name, self.check_secrets_image, name)
            elif base == "cosign-verify":
                if self.opt.get("verify_images") or self.opt.get("verify_models"):
                    execute(base, self.check_cosign_verify)
                else:
                    not_run.append({"name": base, "reason": "no --verify-image or --verify-model given"})
            elif base == "provenance-verify":
                if self.opt.get("provenance_root"):
                    execute(base, self.check_provenance_verify)
                else:
                    not_run.append({"name": base, "reason": "no --provenance-root given"})
        return checks, not_run, sort_findings(findings)


# ------------------------------------------------------------------ summary and report
def build_summary(audit_id, now, mode, git_commit, checks, not_run, findings, exceptions, inputs, tool_images):
    verdict, reason = compute_verdict(findings, checks)
    ran = {c["tool"] for c in checks}
    mitigations = [{"tool": tool, "control": control, "threats": list(threats),
                    "checks": sorted(c["name"] for c in checks if c["tool"] == tool),
                    "result": ", ".join(sorted({c["status"] for c in checks if c["tool"] == tool}))}
                   for tool, (control, threats) in TOOL_CONTROLS.items() if tool in ran]
    return {
        "schema": SCHEMA,
        "id": audit_id,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "synthetic_data": True,
        "git_commit": git_commit,
        "verdict": verdict,
        "verdict_reason": reason,
        "counts": count_findings(findings),
        "findings": findings,
        "checks": [{"name": c["name"], "tool": c["tool"], "status": c["status"], "exit_code": c["exit_code"],
                    "note": c["note"], "reports": c["reports"]} for c in checks],
        "not_run": not_run,
        "exceptions": exceptions,
        "mitigations": mitigations,
        "residual_risks": [{"id": rid, "text": text} for rid, text in RESIDUAL_RISKS],
        "inputs": inputs,
        "tool_images": tool_images,
    }


def cell(value, limit=160):
    text = " ".join(str(value).split()).replace("|", "\\|")
    return text if len(text) <= limit else text[:limit - 3] + "..."


def render_report(summary):
    lines = ["# ChronosML security audit %s" % summary["id"], "",
             "Generated by `security/audit/run_audit.py` at %s from the output of the tools it ran. No finding is "
             "written by hand." % summary["generated_at"], "", SYNTHETIC_NOTE, "",
             "## Verdict", "", "**%s** (mode %s): %s." % (summary["verdict"], summary["mode"], summary["verdict_reason"]),
             "", "The verdict is computed from the findings: any blocking finding gives FAIL. Pending items are never "
             "counted as passed.", ""]
    if summary.get("git_commit"):
        lines += ["Commit audited: `%s`." % summary["git_commit"], ""]
    lines += ["## Scope", "", "| Check | Tool | Status | Exit code | Note |", "|---|---|---|---|---|"]
    for c in summary["checks"]:
        lines.append("| %s | %s | %s | %s | %s |" % (cell(c["name"]), cell(c["tool"]), c["status"],
                                                    "n/a" if c["exit_code"] is None else c["exit_code"], cell(c["note"])))
    if not summary["checks"]:
        lines.append("| none | | | | |")
    lines += ["", "Not run:", ""]
    if summary["not_run"]:
        lines += ["- `%s`: %s" % (n["name"], n["reason"]) for n in summary["not_run"]]
    else:
        lines.append("- none")
    counts = summary["counts"]
    lines += ["", "## Findings", "",
              "Blocked: %d, pending: %d, excepted: %d, info: %d (total %d)." % (
                  counts["blocked"], counts["pending"], counts["excepted"], counts["info"], counts["total"]), "",
              "| Tool | Id | Severity | Location | Status |", "|---|---|---|---|---|"]
    for f in summary["findings"]:
        lines.append("| %s | %s | %s | %s | %s |" % (cell(f["tool"]), cell(f["id"]), f["severity"], cell(f["location"]),
                                                   f["status"]))
    if not summary["findings"]:
        lines.append("| none | | | | |")
    details = [f for f in summary["findings"] if f["detail"] and f["status"] in ("blocked", "pending")]
    if details:
        lines += ["", "Details of blocking and pending findings:", ""]
        lines += ["- `%s` %s (%s): %s" % (f["id"], cell(f["location"], 100), f["status"], cell(f["detail"], 240))
                  for f in details]
    lines += ["", "## Exceptions in force", ""]
    if summary["exceptions"]:
        lines += ["| Tool | Id | Path | Owner | Expires | State |", "|---|---|---|---|---|---|"]
        for e in summary["exceptions"]:
            lines.append("| %s | %s | %s | %s | %s | %s |" % (cell(e["tool"]), cell(e["rule_id"]),
                                                             cell(e["path"] + (" (%s)" % e["resource"] if e.get("resource") else "")),
                                                             cell(e["owner"]), cell(e["expires"]), e["state"]))
    else:
        lines.append("No exception is in force.")
    lines += ["", "## Mitigations", ""]
    if summary["mitigations"]:
        lines += ["| Tool | Control | Threats | Result |", "|---|---|---|---|"]
        for m in summary["mitigations"]:
            lines.append("| %s | %s | %s | %s |" % (m["tool"], cell(m["control"], 240), ", ".join(m["threats"]), m["result"]))
    else:
        lines.append("No tool ran.")
    lines += ["", "## Residual risks", ""]
    lines += ["- %s: %s" % (r["id"], r["text"]) for r in summary["residual_risks"]]
    pending = [f for f in summary["findings"] if f["status"] == "pending"]
    if pending:
        lines.append("- Pending: %d item(s) were reported as pending by their tool and are not counted as passed."
                     % len(pending))
    if summary["not_run"]:
        lines.append("- Not run in this audit: %s." % ", ".join(n["name"] for n in summary["not_run"]))
    if (summary.get("inputs") or {}).get("model_is_fixture"):
        lines.append("- The model checked is the committed fixture, not a champion model.")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ command line
def build_parser():
    p = argparse.ArgumentParser(description="ChronosML final security audit (SYNTHETIC demo repository)")
    p.add_argument("--quick", action="store_true", help="run semgrep, secrets, pin-check and modelscan only")
    p.add_argument("--only", help="comma separated checks: %s" % ", ".join(ALL_CHECKS))
    p.add_argument("--repo-root", default=str(REPO_ROOT), help="repository to audit (default: this repository)")
    p.add_argument("--output-dir", help="folder of the audit folders (default: <repo-root>/reports/security-audit)")
    p.add_argument("--id", help="audit id AUDIT-YYYYMMDD-NN (default: the next free one of today, UTC)")
    p.add_argument("--model-dir", action="append", default=[], help="model directory for modelscan (champion); "
                   "default: the committed fixture tests/fixtures/model")
    p.add_argument("--verify-image", action="append", default=[], help="image reference by digest to verify with cosign")
    p.add_argument("--verify-model", action="append", default=[], help="signed model directory to verify with cosign")
    p.add_argument("--cosign-public-key", help="cosign public key file (key mode)")
    p.add_argument("--cosign-mode", choices=("key", "keyless"), default="key")
    p.add_argument("--provenance-root", help="run directory for security/provenance/verify.py")
    p.add_argument("--docker-network", help="Docker network of the registry for cosign-verify (default: bridge)")
    p.add_argument("--keep-work", action="store_true", help="keep the temporary copy of the repository")
    p.add_argument("--keep-images", action="store_true", help="keep the images built for trivy-image")
    p.add_argument("--dry-run", action="store_true", help="print the plan and run nothing")
    return p


def select_checks(args):
    if args.only:
        names = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = [n for n in names if n not in ALL_CHECKS]
        if unknown or not names:
            raise AuditError("unknown check(s) %s; allowed: %s" % (", ".join(unknown) or "(none)", ", ".join(ALL_CHECKS)))
        if args.quick:
            raise AuditError("--quick and --only cannot be combined")
        return [n for n in ALL_CHECKS if n in names]
    return [n for n in ALL_CHECKS if n in QUICK_CHECKS] if args.quick else list(ALL_CHECKS)


def print_plan(selection, args, out=sys.stdout):
    out.write("# security audit plan (nothing is run)\n")
    out.write("mode: %s\n" % ("quick" if args.quick else "full"))
    for name in ALL_CHECKS:
        if name in selection:
            needs = "no Docker" if name in NO_DOCKER_CHECKS else "Docker"
            out.write("check %s (%s)\n" % (name, needs))
        else:
            out.write("not run: %s\n" % name)
    out.write("gate command: docker run --rm --network none -v <work copy>:/work -w /work <image> "
              "bash infrastructure/ci/run-gate.sh <gate>\n")
    out.write("output: <output-dir>/AUDIT-YYYYMMDD-NN/summary.json and SECURITY_REPORT.md\n")


def git_commit(root, runner):
    res = runner.host(["git", "-C", str(root), "rev-parse", "HEAD"], timeout=60)
    value = (res.stdout or "").strip()
    return value if res.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", value) else None


def main(argv=None, runner=None, now=None):
    args = build_parser().parse_args(argv)
    try:
        selection = select_checks(args)
        root = Path(args.repo_root).resolve()
        if not root.is_dir():
            raise AuditError("repository root %s is not a directory" % root)
        if args.id and not AUDIT_ID_RE.match(args.id):
            raise AuditError("--id must look like AUDIT-YYYYMMDD-NN")
        if args.dry_run:
            print_plan(selection, args)
            return 0
        for key in ("cosign_public_key", "provenance_root"):
            value = getattr(args, key)
            if value and not Path(value).exists():
                raise AuditError("%s does not exist: %s" % (key.replace("_", "-"), value))
        for directory in args.model_dir + args.verify_model:
            if not Path(directory).is_dir():
                raise AuditError("model directory does not exist: %s" % directory)
        runner = runner or Runner()
        now = now or datetime.datetime.now(datetime.timezone.utc)
        if any(name not in NO_DOCKER_CHECKS for name in selection):
            probe = runner.docker(["version"], timeout=120)
            if probe.returncode != 0:
                raise AuditError("Docker is required but 'docker version' failed: %s" % last_line(text_of(probe)))
        out_root = Path(args.output_dir) if args.output_dir else root / "reports" / "security-audit"
        audit_id = args.id or next_audit_id(out_root, now)
        out_dir = out_root / audit_id
        if out_dir.exists():
            raise AuditError("%s already exists" % out_dir)
        out_dir.mkdir(parents=True)
    except AuditError as exc:
        sys.stderr.write("ERROR: %s\n" % exc)
        return 2

    work = Path(tempfile.mkdtemp(prefix="chronosml-audit-work-"))
    audit = None
    try:
        copy_mode = snapshot(root, work, runner)
        options = {"model_dirs": args.model_dir, "verify_images": args.verify_image, "verify_models": args.verify_model,
                   "cosign_public_key": args.cosign_public_key, "cosign_mode": args.cosign_mode,
                   "provenance_root": args.provenance_root, "docker_network": args.docker_network}
        audit = Audit(root, work, out_dir, runner, now.date(), audit_id, options)
        checks, not_run, findings = audit.run(selection)
        inputs = dict(audit.inputs, snapshot=copy_mode, selection=list(selection))
        summary = build_summary(audit_id, now, "quick" if args.quick else "full", git_commit(root, runner), checks,
                                not_run, findings, audit.exceptions, inputs, audit.tool_images)
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                                              newline="\n")
        (out_dir / "SECURITY_REPORT.md").write_text(render_report(summary), encoding="utf-8", newline="\n")
    except AuditError as exc:
        sys.stderr.write("ERROR: %s\n" % exc)
        return 2
    except Exception as exc:  # fail closed: an unexpected error is never a verdict
        sys.stderr.write("ERROR: unexpected failure, no verdict: %s: %s\n" % (type(exc).__name__, exc))
        return 2
    finally:
        if audit is not None and not args.keep_images:
            for tag in audit.built_tags:
                runner.docker(["rmi", "-f", tag], timeout=300)
        if audit is not None and audit.image_dir is not None:
            remove_tree(audit.image_dir)
        if args.keep_work:
            sys.stderr.write("work copy kept: %s\n" % work)
        else:
            remove_tree(work)
    sys.stdout.write("%s: verdict %s (%s)\n" % (audit_id, summary["verdict"], summary["verdict_reason"]))
    counts = summary["counts"]
    sys.stdout.write("findings: blocked %d, pending %d, excepted %d, info %d\n" % (
        counts["blocked"], counts["pending"], counts["excepted"], counts["info"]))
    sys.stdout.write("summary: %s\nreport: %s\n" % (out_dir / "summary.json", out_dir / "SECURITY_REPORT.md"))
    return 0 if summary["verdict"] in ("PASS", "PASS_WITH_PENDING") else 1


if __name__ == "__main__":
    sys.exit(main())
