"""Builds the online demonstration: a static copy of the interface with a recording of the platform.

    python application/console/demo/build.py <empty or existing output folder>

The folder can be published as it is on any static host (see README.md). It needs no server and holds no secret.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE.parent / "chronos_console" / "static"
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self';"
          " base-uri 'none'; form-action 'none'")
HEADERS = f"""/*
  Content-Security-Policy: {POLICY}; frame-ancestors 'none'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
"""


def build(out: Path) -> None:
    target = out / "static"
    target.mkdir(parents=True, exist_ok=True)
    for source in STATIC.iterdir():
        if source.name != "index.html":
            shutil.copyfile(source, target / source.name)
    for name in ("demo.js", "record.json"):
        shutil.copyfile(HERE / name, target / name)
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    script = '<script type="module" src="static/app.js"></script>'
    if script not in page:
        raise SystemExit("index.html no longer loads app.js as expected")
    # demo.js comes first: modules run in the order of the page.
    page = page.replace(script, '<script type="module" src="static/demo.js"></script>\n' + script)
    # Some hosts (GitHub Pages) ignore _headers: the page carries the policy too.
    charset = '<meta charset="utf-8">'
    page = page.replace(charset, charset + f'\n<meta http-equiv="Content-Security-Policy" content="{POLICY}">'
                        '\n<meta name="referrer" content="no-referrer">', 1)
    (out / "index.html").write_text(page, encoding="utf-8", newline="\n")
    (out / "_headers").write_text(HEADERS, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    build(Path(sys.argv[1]))
