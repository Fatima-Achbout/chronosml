"""Run a security gate through infrastructure/ci/run-gate.sh inside a pinned image (T-060)."""
from pathlib import Path

from tests._lib import images
from tests._lib.tools import PINNED_IMAGES, docker_run, require_docker, run


def run_gate(gate, image, args, repo_dir):
    """Run 'bash infrastructure/ci/run-gate.sh <gate> <args>' in `image`.

    `repo_dir` is a writable copy of the repository (see images.repo_copy); it is
    mounted read-write at /work and is the working directory, so the gate writes
    reports/ there and never in the real repository. `image` is a key of
    tools.PINNED_IMAGES (for example 'bash') or a local image tag built with
    images.build_image. The network is disabled.

    Returns (exit_code, stdout, report_text); report_text is reports/<gate>/report.txt
    of the copy, or '' when the gate wrote none.
    """
    require_docker()
    repo_dir = Path(repo_dir)
    command = ["bash", "infrastructure/ci/run-gate.sh", gate, *[str(a) for a in args]]
    if image in PINNED_IMAGES:
        res = docker_run(
            image, command, mounts=[(repo_dir, "/work", "rw")],
            workdir="/work", entrypoint="", network="none", timeout=1800,
        )
    else:
        cmd = [
            "docker", "run", "--rm", "--network", "none", "--label", images.TEST_LABEL,
            "-v", f"{repo_dir.as_posix()}:/work:rw", "-w", "/work", "--entrypoint", "",
            image, *command,
        ]
        res = run(cmd, timeout=1800)
    report = repo_dir / "reports" / gate / "report.txt"
    text = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
    return res.returncode, res.stdout, text
