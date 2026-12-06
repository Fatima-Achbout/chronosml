#!/usr/bin/env python3
"""Roll a service image tag back in gitops/envs/local/values-<service>.yaml.

The tag is rewritten with the logic of update_image_tag.py. The script never pushes:
pushing the rollback commit is a manual step of the operator.

Usage:
    python infrastructure/scripts/gitops_rollback.py --service inference-api --previous --dry-run
    python infrastructure/scripts/gitops_rollback.py --service inference-api --to-tag abc1234 --commit
    python infrastructure/scripts/gitops_rollback.py --service inference-api --previous --commit

--previous looks in the Git history of the values file for the closest earlier image.tag that differs
from the current one. --dry-run prints the diff and changes nothing. --commit creates the commit
'rollback: <service> <old> -> <new>' (it never pushes).

Exit codes: 0 success, 2 invalid input, unknown service, no previous tag or Git failure.
Standard library and the git CLI only.
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_image_tag as uit  # noqa: E402  (same folder, reuses the tag logic)

SERVICE_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
VALUES_DIR = "gitops/envs/local"


class RollbackError(Exception):
    """Invalid input, unknown service, missing history or Git failure."""


def _git(root, *args):
    try:
        proc = subprocess.run(
            ["git", "-C", root] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise RollbackError("cannot run git: %s" % exc) from exc
    if proc.returncode != 0:
        raise RollbackError("git %s failed: %s" % (args[0], proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout.decode("utf-8", "replace")


def extract_tag(text):
    """Return the image.tag value of a values file text, or None."""
    in_image = False
    for line in text.split("\n"):
        if not in_image:
            if uit.IMAGE_RE.fullmatch(line):
                in_image = True
            continue
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            return None
        match = uit.TAG_LINE_RE.fullmatch(line)
        if match:
            value = match.group(2)
            return value.strip("'\"") if value else None
    return None


def previous_tag(root, rel_path, current):
    """Closest earlier tag in the history of rel_path that differs from current."""
    log = _git(root, "log", "-p", "--format=commit %H", "--", rel_path)
    # Walk the patches newest first. Removed tag lines ('-') are older values.
    for line in log.splitlines():
        if line.startswith("-") and not line.startswith("---"):
            tag = extract_tag("image:\n" + line[1:])
            if tag and tag != current:
                return tag
    raise RollbackError("no previous distinct image.tag found in the history of %s" % rel_path)


def rollback(root, service, to_tag=None, previous=False, dry_run=False, commit=False):
    """Return (old, new, diff)."""
    if not SERVICE_RE.fullmatch(service or ""):
        raise RollbackError("invalid service name %r" % service)
    rel_path = "%s/values-%s.yaml" % (VALUES_DIR, service)
    path = os.path.join(root, *rel_path.split("/"))
    if not os.path.isfile(path):
        raise RollbackError("unknown service %r: %s does not exist" % (service, rel_path))
    with open(path, "rb") as fh:
        old = extract_tag(fh.read().decode("utf-8"))
    if old is None:
        raise RollbackError("no image.tag found in %s" % rel_path)
    if previous:
        new = previous_tag(root, rel_path, old)
    else:
        new = to_tag
    uit.validate_tag(new)
    if new == old:
        raise RollbackError("image.tag is already %s" % new)
    diff = uit.update_file(path, new, dry_run=dry_run)
    if commit and not dry_run:
        _git(root, "add", "--", rel_path)
        _git(root, "commit", "-m", "rollback: %s %s -> %s" % (service, old, new), "--", rel_path)
    return old, new, diff


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--service", required=True, help="service name (values-<service>.yaml)")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--to-tag", help="tag to restore (hex SHA or semver)")
    target.add_argument("--previous", action="store_true", help="restore the previous distinct tag from Git history")
    parser.add_argument("--dry-run", action="store_true", help="print the diff, change nothing")
    parser.add_argument("--commit", action="store_true", help="commit the change (never pushes)")
    parser.add_argument("--repo-root", default=".", help="repository root (default: current directory)")
    args = parser.parse_args(argv)
    try:
        root = _git(args.repo_root, "rev-parse", "--show-toplevel").strip()
        old, new, diff = rollback(
            root, args.service, to_tag=args.to_tag, previous=args.previous,
            dry_run=args.dry_run, commit=args.commit,
        )
    except (RollbackError, uit.TagError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    sys.stdout.write(diff if diff else "no change\n")
    if args.dry_run:
        print("dry run: %s %s -> %s (nothing written)" % (args.service, old, new))
    elif args.commit:
        print("committed: rollback: %s %s -> %s. Not pushed: push it manually." % (args.service, old, new))
    else:
        print("updated %s %s -> %s. Review, commit and push manually." % (args.service, old, new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
