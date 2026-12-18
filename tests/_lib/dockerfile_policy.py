"""Dockerfile policy check (CONTRACT.md section 8, rules 1-3, 6, 7).

Usage: python -m _lib.dockerfile_policy <Dockerfile or directory> ... (from tests/)
Exit code 0 when no violation is found, 1 otherwise, 2 on usage error.
"""

import re
import shlex
import sys
from pathlib import Path

SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN", "KEY")
_VAR = re.compile(r"\$(\w+)|\$\{(\w+)(?:[:\-][^}]*)?\}")


def _instructions(text):
    """Return a list of (line_number, KEYWORD, arguments) with continuations joined."""
    result = []
    current, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not current and (not line or line.startswith("#")):
            continue
        if current and line.startswith("#"):
            continue  # comment line inside a continued instruction
        if not current:
            start = number
        if line.endswith("\\"):
            current += line[:-1] + " "
            continue
        current += line
        parts = current.split(None, 1)
        result.append((start, parts[0].upper(), parts[1].strip() if len(parts) > 1 else ""))
        current = ""
    if current.strip():
        parts = current.split(None, 1)
        result.append((start, parts[0].upper(), parts[1].strip() if len(parts) > 1 else ""))
    return result


def _split_pairs(args):
    """Parse the arguments of ENV/ARG into (name, value or None) pairs."""
    try:
        tokens = shlex.split(args, posix=True)
    except ValueError:
        tokens = args.split()
    if not tokens:
        return []
    if "=" not in tokens[0]:  # legacy form: ENV NAME value with spaces
        name, _, rest = args.partition(" ")
        rest = rest.strip()
        return [(name, rest if rest else None)]
    pairs = []
    for token in tokens:
        name, sep, value = token.partition("=")
        pairs.append((name, value if sep else None))
    return pairs


def _is_secret_name(name):
    upper = name.upper()
    return any(word in upper for word in SECRET_WORDS)


def _check_from(args, arg_defaults):
    tokens = args.split()
    tokens = [t for t in tokens if not t.startswith("--")]
    if not tokens:
        return "FROM without image", None
    image = tokens[0]
    alias = tokens[2] if len(tokens) >= 3 and tokens[1].upper() == "AS" else None
    resolved = _VAR.sub(lambda m: arg_defaults.get(m.group(1) or m.group(2), m.group(0)), image)
    if "$" in resolved:
        return f"FROM '{image}' uses an unresolved variable; the tag cannot be verified", alias
    return resolved, alias


def _tag_problem(image, stages):
    if image.lower() == "scratch" or image in stages:
        return None
    if "@sha256:" in image:
        return None
    name = image.rsplit("/", 1)[-1]
    if ":" not in name:
        return f"FROM '{image}' has no explicit tag or digest"
    tag = name.split(":", 1)[1]
    if tag.lower() == "latest" or not tag:
        return f"FROM '{image}' uses the 'latest' tag"
    return None


def check(dockerfile_path):
    """Return the list of policy violations (strings) of one Dockerfile."""
    path = Path(dockerfile_path)
    violations = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{path}: cannot read Dockerfile: {exc}"]

    instructions = _instructions(text)
    arg_defaults = {}
    stages = set()
    last_user = None
    from_count = 0

    for number, keyword, args in instructions:
        where = f"{path.name}:{number}"
        if keyword == "ARG":
            for name, value in _split_pairs(args):
                if value is not None:
                    arg_defaults[name] = value
        if keyword == "FROM":
            from_count += 1
            last_user = None
            image, alias = _check_from(args, arg_defaults)
            if image.startswith("FROM"):
                violations.append(f"{where}: {image}")
            else:
                problem = _tag_problem(image, stages)
                if problem:
                    violations.append(f"{where}: {problem}")
            if alias:
                stages.add(alias)
        elif keyword == "USER":
            last_user = args.split()[0] if args.split() else ""
        elif keyword == "ADD":
            sources = [t for t in args.split() if not t.startswith("--")]
            if sources and re.match(r"https?://", sources[0], re.IGNORECASE):
                violations.append(f"{where}: ADD from a remote URL is forbidden (use COPY or verified download)")
        if keyword in ("ENV", "ARG"):
            for name, value in _split_pairs(args):
                if _is_secret_name(name) and value is not None and value.strip("\"' ") != "":
                    violations.append(f"{where}: {keyword} {name} has a non-empty default (secrets must not be in the image)")

    if from_count == 0:
        violations.append(f"{path.name}: no FROM instruction")
    elif last_user != "10001":
        shown = last_user if last_user is not None else "none"
        violations.append(f"{path.name}: final stage must set 'USER 10001' (numeric), found: {shown}")

    for number, raw in enumerate(text.splitlines(), 1):
        if raw.strip().startswith("#"):
            continue
        if "--privileged" in raw:
            violations.append(f"{path.name}:{number}: '--privileged' is forbidden")

    if not (path.parent / ".dockerignore").is_file():
        violations.append(f"{path.parent.as_posix()}: missing .dockerignore next to the Dockerfile")
    return violations


def find_dockerfiles(root):
    """Return all files named Dockerfile (or Dockerfile.*) under root.

    Files ending in '.dockerignore' (for example Dockerfile.dockerignore, a per-Dockerfile
    ignore file) are not Dockerfiles and are skipped.
    """
    root = Path(root)
    if root.is_file():
        return [root]
    return sorted(
        p for p in root.rglob("*")
        if p.is_file()
        and not p.name.endswith(".dockerignore")
        and (p.name == "Dockerfile" or p.name.startswith("Dockerfile."))
    )


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: python -m _lib.dockerfile_policy <Dockerfile|directory> ...", file=sys.stderr)
        return 2
    failed = False
    for arg in args:
        files = find_dockerfiles(arg)
        if not files:
            print(f"{arg}: no Dockerfile found", file=sys.stderr)
            failed = True
        for file in files:
            violations = check(file)
            if violations:
                failed = True
                for violation in violations:
                    print(f"FAIL {file}: {violation}")
            else:
                print(f"OK   {file}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
