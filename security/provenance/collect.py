"""ChronosML provenance collector (T-092, NF-04, NF-05). SYNTHETIC data only.

    python security/provenance/collect.py --root <run dir> [--dataset <csv>] [--image role=repo@sha256:...]

Builds <root>/provenance.json for one model version from the files of a run and signs it with
security/ci/cosign-sign.sh (writes provenance.json.sig). Every input must be inside --root, and every file
is recorded as a path relative to --root with its sha256, so a run directory can be moved and verified
elsewhere with security/provenance/verify.py.

Inputs (defaults under --root):
  model/            model.json, metadata.json, model.json.sha256, model.json.sig
  lineage.json      MLflow version, champion alias history, git sha, data_version of the pipeline run
  reports/<gate>/   report.txt of cleanlab, modelscan, cosign-sign and verify; summary.json of cleanlab, modelscan
  approval.json     decision of security/policy/approve.py
  digests/*.txt     (optional) '<image> <sha256:digest>' lines written by the CI build job
  --image role=ref  (optional, repeatable) other image digests, for example the training or runner image
The verification result of each image is read from the verify gate report ('VERIFIED image <ref>').

Environment: COSIGN_MODE, COSIGN_KEY, COSIGN_PASSWORD as for security/ci/cosign-sign.sh.
Exit codes: 0 provenance.json and provenance.json.sig written; 1 refused (a gate failed, the approval is
negative or signing failed); 2 missing or invalid input, or cosign/bash unavailable (fail closed).
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provchain as chain  # noqa: E402
from provchain import InputError  # noqa: E402


def _file_entry(root, path):
    path = Path(path)
    if not path.is_file():
        raise InputError("%s not found" % path)
    return {"path": chain.rel_path(root, path), "sha256": chain.sha256_file(path)}


def _digest_images(root, digests_dir, files):
    """Image entries from the CI digest files ('<image> <digest>' per line)."""
    entries = []
    directory = Path(digests_dir)
    if not directory.is_dir():
        return entries
    for path in sorted(directory.glob("*.txt")):
        text = chain.read_text(path, "digest file")
        found = 0
        for line in text.splitlines():
            if not line.strip():
                continue
            parts = line.split()
            if len(parts) != 2:
                raise InputError("%s: expected '<image> <digest>', got %r" % (path, line))
            image, digest = parts
            last = image.rsplit("/", 1)[-1]
            if ":" in last:  # drop the tag: images are verified by digest only
                image = image[: len(image) - len(last)] + last.split(":", 1)[0]
            ref = "%s@%s" % (image, digest)
            if not chain.IMAGE_REF.match(ref):
                raise InputError("%s: %r is not an image reference by digest" % (path, ref))
            entries.append({"name": path.stem, "ref": ref, "source": "digests:" + path.stem})
            found += 1
        if not found:
            raise InputError("%s holds no image digest" % path)
        files["digests:" + path.stem] = _file_entry(root, path)
    return entries


def _option_images(specs):
    entries = []
    for spec in specs:
        role, sep, ref = spec.partition("=")
        if not sep or not re.match(r"^[A-Za-z0-9_.-]+$", role) or not chain.IMAGE_REF.match(ref):
            raise InputError("--image must be <role>=<repo>@sha256:<64 hex>, got %r" % spec)
        entries.append({"name": role, "ref": ref, "source": "argument"})
    return entries


def build(args, now=None):
    """Return the provenance dict (not yet written). Raise InputError or Refused."""
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise InputError("the root directory %s does not exist" % root)
    model_dir = Path(args.model_dir) if args.model_dir else root / "model"
    lineage_path = Path(args.lineage) if args.lineage else root / "lineage.json"
    reports = Path(args.reports_dir) if args.reports_dir else root / "reports"
    approval_path = Path(args.approval) if args.approval else root / "approval.json"
    digests_dir = Path(args.digests_dir) if args.digests_dir else root / "digests"

    files = {}
    for role, path in (("model.json", model_dir / "model.json"), ("metadata.json", model_dir / "metadata.json"),
                       ("model.json.sha256", model_dir / "model.json.sha256"),
                       ("model.json.sig", model_dir / "model.json.sig"),
                       ("lineage.json", lineage_path), ("approval.json", approval_path)):
        files[role] = _file_entry(root, path)
    if (model_dir / "model.json.sig").stat().st_size == 0:
        raise InputError("%s is empty: the model is not signed" % (model_dir / "model.json.sig"))
    model_sha = files["model.json"]["sha256"]

    metadata = chain.read_json_object(model_dir / "metadata.json", "metadata")
    lineage = chain.read_json_object(lineage_path, "lineage")
    approval = chain.read_json_object(approval_path, "approval")

    gates = {}
    summaries = {}
    for gate in chain.GATES:
        report = reports / gate / "report.txt"
        files["gate:" + gate] = _file_entry(root, report)
        text = chain.read_text(report, "gate report")
        summary = None
        if gate in ("cleanlab", "modelscan"):
            summary_path = reports / gate / "summary.json"
            files["gate:%s:summary" % gate] = _file_entry(root, summary_path)
            summary = chain.read_json_object(summary_path, "%s summary" % gate)
            summaries[gate] = summary
        gates[gate] = {"status": chain.evaluate_gate(gate, text, summary)}
    failed = sorted(g for g, v in gates.items() if v["status"] != "passed")
    if failed:
        raise Refused("gate(s) not passed: %s" % ", ".join(failed))
    if approval.get("approved") is not True:
        raise Refused("approval.json does not approve the candidate (approved=%r)" % (approval.get("approved"),))

    data_version = metadata.get("data_version")
    if not isinstance(data_version, str) or not data_version:
        raise InputError("metadata.json has no data_version")
    dataset_sha = None
    if args.dataset:
        files["dataset"] = _file_entry(root, args.dataset)
        dataset_sha = files["dataset"]["sha256"]
    else:
        dataset_sha = lineage.get("data_sha256") or summaries["cleanlab"].get("data_sha256")
    if not isinstance(dataset_sha, str) or not chain.SHA256.match(dataset_sha):
        raise InputError("no dataset sha256: pass --dataset or record data_sha256 in lineage.json or the cleanlab summary")

    run_id = args.mlflow_run_id or metadata.get("mlflow_run_id") or lineage.get("mlflow_run_id") or lineage.get("run_id")
    if not run_id:
        raise InputError("no MLflow run id: pass --mlflow-run-id or record run_id in lineage.json")
    git_sha = args.git_sha or lineage.get("git_sha") or os.environ.get("GIT_SHA")
    if not git_sha:
        raise InputError("no git sha: pass --git-sha, record git_sha in lineage.json or set GIT_SHA")
    candidate = lineage.get("candidate_version")
    if candidate is None or str(candidate) == "":
        raise InputError("lineage.json has no candidate_version")

    images = _digest_images(root, digests_dir, files) + _option_images(args.image or [])
    verify_text = chain.read_text(reports / "verify" / "report.txt", "verify report")
    for entry in images:
        entry["verification"] = chain.image_status(verify_text, entry["ref"])

    history = [h for h in (lineage.get("alias_history") or []) if isinstance(h, dict)]
    history.append({"alias": "champion", "before": lineage.get("champion_before"),
                    "after": lineage.get("champion_after"), "candidate_version": str(candidate),
                    "decision": lineage.get("decision")})
    moment = now or datetime.now(timezone.utc)
    return {
        "schema_version": chain.SCHEMA_VERSION,
        "synthetic_data": True,
        "created_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cosign_mode": os.environ.get("COSIGN_MODE", "keyless"),
        "model": {"name": metadata.get("model_name"), "version": metadata.get("version"), "sha256": model_sha,
                  "train_date": metadata.get("train_date")},
        "mlflow": {"run_id": str(run_id), "candidate_version": str(candidate), "alias_history": history},
        "data": {"data_version": data_version, "dataset_sha256": dataset_sha},
        "git_sha": str(git_sha),
        "gates": gates,
        "approval": {"approved": True, "model_sha256": approval.get("model_sha256"),
                     "candidate_version": approval.get("candidate_version")},
        "images": images,
        "signatures": {"model": files["model.json.sig"]["path"], "provenance": "provenance.json.sig"},
        "files": files,
    }


class Refused(Exception):
    """The evidence is complete but negative (failed gate, denied approval): exit code 1."""


def write_provenance(path, record):
    path = Path(path)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")


def build_parser():
    parser = argparse.ArgumentParser(description="ChronosML provenance collector (SYNTHETIC data).")
    parser.add_argument("--root", required=True, help="run directory; every input must be inside it")
    parser.add_argument("--model-dir", default=None, help="default: <root>/model")
    parser.add_argument("--lineage", default=None, help="default: <root>/lineage.json")
    parser.add_argument("--reports-dir", default=None, help="default: <root>/reports")
    parser.add_argument("--approval", default=None, help="default: <root>/approval.json")
    parser.add_argument("--digests-dir", default=None, help="default: <root>/digests (optional)")
    parser.add_argument("--dataset", default=None, help="dataset file whose sha256 is recorded (inside root)")
    parser.add_argument("--image", action="append", default=[], metavar="ROLE=REF",
                        help="extra image digest, for example training=repo@sha256:<64 hex> (repeatable)")
    parser.add_argument("--mlflow-run-id", default=None)
    parser.add_argument("--git-sha", default=None)
    parser.add_argument("--out", default=None, help="default: <root>/provenance.json")
    return parser


def main(argv=None, sign=chain.sign_blob, now=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return chain.EXIT_INPUT if exc.code else chain.EXIT_OK
    try:
        record = build(args, now)
    except Refused as exc:
        print("REFUSED: %s" % exc)
        return chain.EXIT_BROKEN
    except InputError as exc:
        print("BLOCKED (exit 2, fail closed): %s" % exc)
        return chain.EXIT_INPUT
    out = Path(args.out) if args.out else Path(args.root) / "provenance.json"
    try:
        write_provenance(out, record)
    except OSError as exc:
        print("BLOCKED (exit 2, fail closed): cannot write %s: %s" % (out, exc))
        return chain.EXIT_INPUT
    code, output = sign(out)
    if code != 0:
        for stale in (out, out.with_name(out.name + ".sig"), out.with_name(out.name + ".pem"),
                      out.with_name(out.name + ".bundle")):
            if stale.exists():
                stale.unlink()  # never leave an unsigned provenance.json behind
        sys.stdout.write(output)
        print("BLOCKED: signing %s failed (gate exit %d)" % (out, code))
        return chain.EXIT_INPUT if code == 2 else chain.EXIT_BROKEN
    print("provenance written: %s (model sha256 %s, MLflow version %s, run %s)"
          % (out, record["model"]["sha256"], record["mlflow"]["candidate_version"], record["mlflow"]["run_id"]))
    print("provenance signed: %s.sig" % out)
    return chain.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
