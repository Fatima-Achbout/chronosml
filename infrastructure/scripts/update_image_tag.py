#!/usr/bin/env python3
"""Replace the image tag in a GitOps values file (CONTRACT.md section 9, job 9).

Only the value of the 'tag:' key under the top-level 'image:' block is changed.
Every other byte of the file is preserved (comments, quoting style, line endings).

Usage:
    python infrastructure/scripts/update_image_tag.py --file gitops/envs/local/values-producer.yaml --tag abc1234
    python infrastructure/scripts/update_image_tag.py --file <values.yaml> --tag v1.2.3 --dry-run

Exit codes: 0 success, 2 invalid tag, missing file or missing key.
Standard library only.
"""
import argparse
import difflib
import re
import sys

TAG_RE = re.compile(r"[0-9a-f]{7,40}|v?\d+\.\d+\.\d+")
REPO_RE = re.compile(r"[a-z0-9][a-z0-9._/-]*[a-z0-9]")
IMAGE_RE = re.compile(r"image:[ \t]*(#.*)?\r?")
TAG_LINE_RE = re.compile(r"([ \t]+tag:[ \t]*)('[^']*'|\"[^\"]*\"|[^\s#'\"]+)?(.*?)(\r?)")
REPO_LINE_RE = re.compile(r"([ \t]+repository:[ \t]*)('[^']*'|\"[^\"]*\"|[^\s#'\"]+)?(.*?)(\r?)")


class TagError(Exception):
    """Invalid tag, missing file or missing key."""


def validate_tag(tag):
    if tag is None or tag == "":
        raise TagError("tag must not be empty")
    if tag == "latest":
        raise TagError("tag 'latest' is refused")
    if not TAG_RE.fullmatch(tag):
        raise TagError(
            "tag %r is invalid: expected 7-40 lowercase hex characters or semver (v1.2.3)" % tag
        )


def _format_value(old_value, tag):
    if old_value and old_value[0] in "'\"":
        quote = old_value[0]
        return quote + tag + quote
    try:
        float(tag)
    except ValueError:
        return tag
    # An unquoted tag such as 1234567 or 1234e56 would be read as a YAML number.
    return "'" + tag + "'"


def replace_tag(text, tag):
    """Return text with the image.tag value replaced. Raise TagError if the key is missing."""
    validate_tag(tag)
    lines = text.split("\n")
    in_image = False
    for i, line in enumerate(lines):
        if not in_image:
            if IMAGE_RE.fullmatch(line):
                in_image = True
            continue
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            break  # next top-level key: the image block ended
        match = TAG_LINE_RE.fullmatch(line)
        if match:
            prefix, old_value, rest, cr = match.groups()
            lines[i] = prefix + _format_value(old_value, tag) + rest + cr
            return "\n".join(lines)
    if not in_image:
        raise TagError("top-level 'image:' block not found")
    raise TagError("key 'tag:' not found under the top-level 'image:' block")


def validate_repository(repository):
    if repository is None:
        return
    if not repository or not REPO_RE.fullmatch(repository):
        raise TagError("repository %r is invalid: expected lowercase image repository path" % repository)


def replace_repository(text, repository):
    """Return text with the image.repository value replaced. Raise TagError if the key is missing."""
    validate_repository(repository)
    lines = text.split("\n")
    in_image = False
    for i, line in enumerate(lines):
        if not in_image:
            if IMAGE_RE.fullmatch(line):
                in_image = True
            continue
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            break
        match = REPO_LINE_RE.fullmatch(line)
        if match:
            prefix, old_value, rest, cr = match.groups()
            lines[i] = prefix + _format_value(old_value, repository) + rest + cr
            return "\n".join(lines)
    if not in_image:
        raise TagError("top-level 'image:' block not found")
    raise TagError("key 'repository:' not found under the top-level 'image:' block")


def update_file(path, tag, dry_run=False, repository=None):
    """Update the file (or only compute the diff). Return the unified diff text."""
    validate_tag(tag)
    validate_repository(repository)
    try:
        with open(path, "rb") as fh:
            original = fh.read().decode("utf-8")
    except OSError as exc:
        raise TagError("cannot read %s: %s" % (path, exc.strerror or exc)) from exc
    updated = replace_tag(original, tag)
    if repository is not None:
        updated = replace_repository(updated, repository)
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=str(path),
            tofile=str(path),
        )
    )
    if not dry_run and updated != original:
        with open(path, "wb") as fh:
            fh.write(updated.encode("utf-8"))
    return diff


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--file", required=True, help="values file to update")
    parser.add_argument("--tag", required=True, help="new image tag (hex SHA or semver)")
    parser.add_argument("--repository", default=None, help="optional image repository to update")
    parser.add_argument("--dry-run", action="store_true", help="print a unified diff, do not write")
    args = parser.parse_args(argv)
    try:
        diff = update_file(args.file, args.tag, dry_run=args.dry_run, repository=args.repository)
    except TagError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.dry_run:
        sys.stdout.write(diff if diff else "no change\n")
    else:
        print("%s: image.tag -> %s" % (args.file, args.tag))
    return 0


if __name__ == "__main__":
    sys.exit(main())
