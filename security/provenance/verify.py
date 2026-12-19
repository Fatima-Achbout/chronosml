"""ChronosML provenance verifier (T-092, NF-04, NF-05). SYNTHETIC data only.

    python security/provenance/verify.py --root <run dir> [--provenance <run dir>/provenance.json]

Recomputes every hash recorded in provenance.json from the files under --root, verifies provenance.json.sig
and the model.json.sig with security/ci/verify.sh, and checks the chain: approval model sha == model sha
scanned by modelscan == signed sha (the signature covers the current model.json bytes) == model.json.sha256
== provenance model sha; data_version in metadata.json == lineage.json == provenance == the dataset hash of
the cleanlab report.

Environment: COSIGN_MODE, COSIGN_PUBLIC_KEY as for security/ci/verify.sh.
Output: one 'ok <link>' or 'BROKEN LINK <link>: <reason>' line per check, then the result.
Exit codes: 0 verified; 1 a link is broken (named in the output), including a missing signature;
2 a required input is missing or invalid, or cosign/bash cannot run (fail closed).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provchain as chain  # noqa: E402
from provchain import InputError  # noqa: E402

TOP_KEYS = ("schema_version", "model", "mlflow", "data", "gates", "approval", "images", "files")


class Report:
    def __init__(self):
        self.links = []
        self.cannot_run = []

    def ok(self, name, detail):
        self.links.append((name, True, detail))

    def broken(self, name, detail):
        self.links.append((name, False, detail))

    def check(self, name, passed, detail_ok, detail_broken):
        (self.ok if passed else self.broken)(name, detail_ok if passed else detail_broken)
        return passed

    @property
    def broken_names(self):
        return [name for name, ok, _ in self.links if not ok]

    def render(self):
        lines = ["ChronosML provenance verification. " + chain.SYNTHETIC_NOTE]
        for name, ok, detail in self.links:
            lines.append(("ok   %s: %s" if ok else "BROKEN LINK %s: %s") % (name, detail))
        for message in self.cannot_run:
            lines.append("BLOCKED: %s" % message)
        if self.cannot_run:
            lines.append("result: NOT VERIFIED (a tool cannot run, exit 2)")
        elif self.broken_names:
            lines.append("result: BROKEN (%s)" % ", ".join(self.broken_names))
        else:
            lines.append("result: VERIFIED")
        return "\n".join(lines) + "\n"

    @property
    def code(self):
        if self.cannot_run:
            return chain.EXIT_INPUT
        return chain.EXIT_BROKEN if self.broken_names else chain.EXIT_OK


def _last_line(output):
    lines = [l for l in output.splitlines() if l.strip()]
    return lines[-1] if lines else "no output"


def _check_signature(report, name, blob, verify_blob):
    """Verify blob with its signature; a missing signature is a broken link (exit 1)."""
    missing = [p.name for p in chain.signature_files(blob) if not p.is_file() or p.stat().st_size == 0]
    if missing:
        report.broken(name, "signature missing: %s" % ", ".join(missing))
        return False
    code, output = verify_blob(blob)
    if code == 0:
        report.ok(name, "signature verifies %s" % Path(blob).name)
        return True
    if code == 1:
        report.broken(name, "signature of %s does not verify (%s)" % (Path(blob).name, _last_line(output)))
        return False
    report.cannot_run.append("verify.sh could not run for %s (exit %d): %s" % (Path(blob).name, code, _last_line(output)))
    return False


def _load_files(root, files, report):
    """Resolve and re-hash every recorded file. Raise InputError when one is missing."""
    paths = {}
    for role, entry in sorted(files.items()):
        rel = entry.get("path") if isinstance(entry, dict) else None
        path = chain.resolve_rel(root, rel)
        if path is None:
            report.broken(role, "recorded path %r is not a safe relative path" % (rel,))
            continue
        if not path.is_file() and role.endswith(".sig"):
            continue  # a missing signature is a broken link, reported by the signature check (exit 1)
        if not path.is_file():
            raise InputError("%s: file %s not found" % (role, path))
        actual = chain.sha256_file(path)
        recorded = entry.get("sha256")
        report.check(role, actual == recorded, "sha256 %s" % actual,
                     "%s changed after collection (recorded %s, actual %s)" % (rel, recorded, actual))
        paths[role] = path
    return paths


def _json_of(paths, role, report):
    if role not in paths:
        return None
    try:
        data = chain.read_json(paths[role], role)
    except InputError as exc:
        report.broken(role, "not readable JSON: %s" % exc)
        return None
    if not isinstance(data, dict):
        report.broken(role, "must hold a JSON object")
        return None
    return data


def _equal(values):
    return len({json.dumps(v, sort_keys=True) for v in values.values()}) == 1


def _show(values):
    return ", ".join("%s=%s" % (k, v) for k, v in values.items())


def verify(root, provenance_path, verify_blob=chain.verify_blob):
    """Run every check; return the Report. Raise InputError on a missing or invalid required input."""
    root = Path(root)
    provenance_path = Path(provenance_path)
    if not provenance_path.is_file():
        raise InputError("%s not found" % provenance_path)
    report = Report()
    _check_signature(report, "provenance.json.sig", provenance_path, verify_blob)
    try:
        prov = chain.read_json(provenance_path, "provenance.json")
    except InputError as exc:
        report.broken("provenance.json", str(exc))
        return report
    if not isinstance(prov, dict) or any(k not in prov for k in TOP_KEYS) or prov.get("schema_version") != chain.SCHEMA_VERSION:
        report.broken("provenance.json", "not a provenance record of schema_version %d" % chain.SCHEMA_VERSION)
        return report
    try:
        return _verify_chain(root, prov, report, verify_blob)
    except (KeyError, TypeError, AttributeError) as exc:
        report.broken("provenance.json", "malformed record (%s: %s)" % (type(exc).__name__, exc))
        return report


def _verify_chain(root, prov, report, verify_blob):
    files = prov["files"]
    if not isinstance(files, dict) or not files:
        report.broken("provenance.json", "no recorded files")
        return report
    paths = _load_files(root, files, report)
    for role in ("model.json", "metadata.json", "model.json.sha256", "model.json.sig", "lineage.json", "approval.json"):
        if role not in files:
            report.broken("provenance.json", "required file %s is not recorded" % role)
            return report
    if "model.json" in paths:
        _check_signature(report, "model.json.sig", paths["model.json"], verify_blob)

    metadata = _json_of(paths, "metadata.json", report)
    lineage = _json_of(paths, "lineage.json", report)
    approval = _json_of(paths, "approval.json", report)
    summaries = {g: _json_of(paths, "gate:%s:summary" % g, report) for g in ("cleanlab", "modelscan")}

    # gates: status recomputed from the reports, never trusted from the record
    texts = {}
    for gate in chain.GATES:
        role = "gate:" + gate
        if role not in paths:
            report.broken(role, "gate report is not recorded")
            continue
        texts[gate] = chain.read_text(paths[role], role)
        status = chain.evaluate_gate(gate, texts[gate], summaries.get(gate))
        recorded = prov["gates"].get(gate, {}).get("status")
        report.check("gate:%s status" % gate, status == "passed" and recorded == "passed",
                     "passed (recomputed from the report)",
                     "recomputed %s, recorded %s: the gate did not pass" % (status, recorded))

    # model sha256 chain
    model_sha = chain.sha256_file(paths["model.json"]) if "model.json" in paths else None
    sidecar_text = chain.read_text(paths["model.json.sha256"], "model.json.sha256") if "model.json.sha256" in paths else ""
    sidecar = sidecar_text.split()[0].lower() if sidecar_text.split() else None
    values = {"model.json": model_sha, "provenance.json": prov["model"].get("sha256"),
              "model.json.sha256": sidecar,
              "approval.json": approval.get("model_sha256") if approval else None,
              "modelscan": summaries["modelscan"].get("model_sha256") if summaries["modelscan"] else None}
    report.check("chain:model_sha256", _equal(values) and model_sha is not None,
                 "approval == scanned == signed == model sha256 %s" % model_sha,
                 "model sha256 differs between links: %s" % _show(values))

    # approval
    if approval is not None and lineage is not None:
        versions = {"approval.json": approval.get("candidate_version"), "lineage.json": lineage.get("candidate_version"),
                    "provenance.json": prov["mlflow"].get("candidate_version")}
        versions = {k: (None if v is None else str(v)) for k, v in versions.items()}
        report.check("chain:approval", approval.get("approved") is True and _equal(versions) and None not in versions.values(),
                     "approved, candidate version %s" % versions["approval.json"],
                     "approval is negative or candidate version differs: approved=%r, %s" % (approval.get("approved"), _show(versions)))

    # data chain
    cleanlab = summaries["cleanlab"]
    if metadata is not None and lineage is not None:
        versions = {"metadata.json": metadata.get("data_version"), "lineage.json": lineage.get("data_version"),
                    "provenance.json": prov["data"].get("data_version")}
        okay = _equal(versions) and isinstance(versions["metadata.json"], str) and bool(versions["metadata.json"])
        if cleanlab is not None:
            hashes = {cleanlab.get("data_md5"), cleanlab.get("data_sha256")} - {None}
            okay = okay and versions["metadata.json"] in hashes
            versions["cleanlab"] = "md5 %s / sha256 %s" % (cleanlab.get("data_md5"), cleanlab.get("data_sha256"))
        report.check("chain:data_version", okay, "data_version %s equals the cleanlab dataset hash" % versions["metadata.json"],
                     "data_version differs between links: %s" % _show(versions))
        shas = {"provenance.json": prov["data"].get("dataset_sha256")}
        if cleanlab is not None:
            shas["cleanlab"] = cleanlab.get("data_sha256")
        if lineage.get("data_sha256"):
            shas["lineage.json"] = lineage.get("data_sha256")
        if "dataset" in paths:
            shas["dataset"] = chain.sha256_file(paths["dataset"])
        report.check("chain:dataset_sha256", _equal(shas) and bool(shas["provenance.json"]),
                     "dataset sha256 %s" % shas["provenance.json"],
                     "dataset sha256 differs between links: %s" % _show(shas))

    # images
    if prov["images"]:
        verify_text = texts.get("verify", "")
        for entry in prov["images"]:
            status = chain.image_status(verify_text, entry.get("ref"))
            report.check("image:%s" % entry.get("name"), status == "verified" and entry.get("verification") == "verified",
                         "%s verified by the verify gate" % entry.get("ref"),
                         "%s: verify report says %s, record says %s" % (entry.get("ref"), status, entry.get("verification")))
    return report


def build_parser():
    parser = argparse.ArgumentParser(description="ChronosML provenance verifier (SYNTHETIC data).")
    parser.add_argument("--root", required=True, help="run directory holding the recorded files")
    parser.add_argument("--provenance", default=None, help="default: <root>/provenance.json")
    return parser


def main(argv=None, verify_blob=chain.verify_blob):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return chain.EXIT_INPUT if exc.code else chain.EXIT_OK
    provenance = Path(args.provenance) if args.provenance else Path(args.root) / "provenance.json"
    try:
        report = verify(args.root, provenance, verify_blob)
    except InputError as exc:
        print("BLOCKED (exit 2, fail closed): %s" % exc)
        return chain.EXIT_INPUT
    sys.stdout.write(report.render())
    return report.code


if __name__ == "__main__":
    sys.exit(main())
