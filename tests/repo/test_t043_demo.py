"""T-043: resettable demonstration environment script and demo runbook."""
import re

from tests._lib import paths, pwsh

SCRIPT = paths.REPO_ROOT / "infrastructure" / "scripts" / "demo.ps1"
RUNBOOK = paths.REPO_ROOT / "docs" / "runbooks" / "demo.md"
INDEX = paths.REPO_ROOT / "docs" / "runbooks" / "README.md"
HEADINGS = ["Purpose", "Prerequisites", "Steps", "Verification", "Abort or rollback", "Evidence"]
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z \[demo\] ", re.M)
REPO_PATH = re.compile(r"(?<![\w.])((?:infrastructure|tests|gitops|docs|observability)/[A-Za-z0-9_./-]+)")


def _run(*args):
    proc = pwsh.run_ps(SCRIPT, list(args))
    return proc, proc.stdout + proc.stderr


def _index_of(text, needle, start=0):
    pos = text.find(needle, start)
    assert pos >= 0, "missing %r after offset %d in:\n%s" % (needle, start, text)
    return pos


def test_script_parses():
    assert SCRIPT.is_file()
    assert pwsh.parse_ok(SCRIPT) == []


def test_compose_reset_requires_force_and_never_prints_down_v():
    proc, out = _run("-Target", "compose", "-Action", "reset", "-DryRun")
    assert proc.returncode == 1, out
    assert "down -v" not in out
    assert "Force" in out


def test_kind_reset_requires_force():
    proc, out = _run("-Target", "kind", "-Action", "reset", "-DryRun")
    assert proc.returncode == 1, out
    assert "kind delete" not in out and "terraform" not in out


def test_compose_reset_force_prints_reset_wait_seed_in_order():
    proc, out = _run("-Target", "compose", "-Action", "reset", "-Stubs", "-Force", "-DryRun")
    assert proc.returncode == 0, out
    down = _index_of(out, "down -v --remove-orphans")
    assert "--profile ui" in out[: down + 80]
    up = _index_of(out, "up -d --wait", down)
    wait = _index_of(out, "wait: all services healthy", up)
    wait_cmd = _index_of(out, "up -d --wait", wait)
    seed = _index_of(out, "--from-jsonl /events/sample.jsonl", wait_cmd)
    assert "infrastructure/stubs/compose.stubs.yml" in out
    assert "tests/fixtures/events" in out[wait_cmd:seed]
    for url in ("127.0.0.1:8080", "127.0.0.1:3000", "127.0.0.1:5000", "127.0.0.1:4200", "127.0.0.1:9001", "127.0.0.1:8880"):
        assert url in out[seed:], url
    assert len(TIMESTAMP.findall(out)) >= 4


def test_compose_reset_without_stubs_skips_seed():
    proc, out = _run("-Target", "compose", "-Action", "reset", "-Force", "-DryRun")
    assert proc.returncode == 0, out
    assert "--from-jsonl" not in out
    assert "compose.stubs.yml" not in out


def test_kind_reset_prints_kind_commands_and_argocd_bootstrap():
    proc, out = _run("-Target", "kind", "-Action", "reset", "-Force", "-DryRun")
    assert proc.returncode == 0, out
    delete = _index_of(out, "kind delete cluster --name chronosml")
    create = _index_of(out, "kind create cluster --config infrastructure/kind/kind-config.yaml", delete)
    boot = _index_of(out, "apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml", create)
    wait = _index_of(out, "wait -n argocd", boot)
    assert "Healthy" in out[wait:]
    pf = _index_of(out, "port-forward", wait)
    assert "svc/grafana" in out[pf:]
    assert len(TIMESTAMP.findall(out)) >= 4


def test_kind_reset_with_terraform_prints_destroy_then_apply():
    proc, out = _run("-Target", "kind", "-Action", "reset", "-Force", "-UseTerraform", "-DryRun")
    assert proc.returncode == 0, out
    destroy = _index_of(out, "terraform -chdir=infrastructure/terraform destroy")
    apply_ = _index_of(out, "terraform -chdir=infrastructure/terraform apply", destroy)
    _index_of(out, "gitops/argocd/root.yaml", apply_)
    assert "kind delete" not in out


def test_status_and_urls_dry_runs():
    proc, out = _run("-Target", "compose", "-Action", "status", "-DryRun")
    assert proc.returncode == 0, out
    assert " ps" in out
    proc, out = _run("-Target", "kind", "-Action", "status", "-DryRun")
    assert proc.returncode == 0, out
    assert "argocd app list" in out
    assert "get rollout,scaledobject -A" in out
    proc, out = _run("-Target", "compose", "-Action", "urls")
    assert proc.returncode == 0, out
    assert "127.0.0.1:8880" in out


def test_every_printed_repo_path_exists():
    runs = [
        ("-Target", "compose", "-Action", "reset", "-Stubs", "-Force", "-DryRun"),
        ("-Target", "compose", "-Action", "seed", "-Stubs", "-DryRun"),
        ("-Target", "kind", "-Action", "reset", "-Force", "-DryRun"),
        ("-Target", "kind", "-Action", "reset", "-Force", "-UseTerraform", "-DryRun"),
        ("-Target", "kind", "-Action", "status", "-DryRun"),
    ]
    seen = set()
    for args in runs:
        proc, out = _run(*args)
        assert proc.returncode == 0, out
        for token in REPO_PATH.findall(out):
            token = token.rstrip(".,)")
            seen.add(token)
            assert (paths.REPO_ROOT / token).exists(), (args, token)
    for expected in ("infrastructure/stubs/compose.stubs.yml", "tests/fixtures/events",
                     "infrastructure/kind/kind-config.yaml", "gitops/argocd/project.yaml",
                     "gitops/argocd/root.yaml", "infrastructure/terraform"):
        assert expected in seen, expected
    assert (paths.REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl").is_file()


def test_runbook_headings_and_content():
    text = RUNBOOK.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+?)\s*$", text, re.M)
    assert [h for h in headings if h in HEADINGS] == HEADINGS
    assert text.splitlines()[0].startswith("# ")
    for needle in ("demo.ps1", "-Force", "TODO(measure)", "Scenario 1", "Scenario 2", "Scenario 3",
                   "(scenario-3-predictive-scaling.md)", "(../evidence/scenario-1-poisoned-data.md)",
                   "(../evidence/scenario-2-drift-retraining.md)",
                   "(../evidence/scenario-3-predictive-scaling.md)", "(load-tests.md)", "(recover.md)"):
        assert needle in text, needle
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if "://" in target or target.startswith("#"):
            continue
        assert (RUNBOOK.parent / target.split("#", 1)[0]).resolve().exists(), target
    assert ":latest" not in text


def test_runbook_in_index():
    text = INDEX.read_text(encoding="utf-8")
    row = re.search(r"^\|\s*\[demo\.md\]\(demo\.md\)\s*\|(.+)\|(.+)\|\s*$", text, re.M)
    assert row, "no index row for demo.md"
    assert row.group(1).strip() and "Engineer" in row.group(2)


def test_scenario_actions_call_the_delivered_e2_e3_scripts():
    expected = {
        "scenario1": "security/scenarios/scenario1_poisoning.py --mode local",
        "scenario2": "mlops/demo/scenario2.py --mode local",
        "scenario3": "python mlops/demo/scenario3_forecast.py",
        "audit": "security/audit/run_audit.py --quick",
        "perf": "application/perf/measure_inference.py --profile baseline",
    }
    for action, needle in expected.items():
        args = ["-Target", "compose", "-Action", action, "-DryRun"]
        if action == "audit":
            args.append("-Quick")
        proc, out = _run(*args)
        assert proc.returncode == 0, (action, out)
        assert needle in out, (action, out)
        assert "--dry-run" in out or action in ("scenario3", "perf"), (action, out)
        assert len(TIMESTAMP.findall(out)) >= 2, action
        assert "down -v" not in out, action
    proc, out = _run("-Target", "compose", "-Action", "perf", "-DryRun")
    assert "application/perf/measure_e2e.py --profile baseline" in out, out


def test_scenario_mode_is_passed_through():
    proc, out = _run("-Target", "kind", "-Action", "scenario2", "-ScenarioMode", "stack", "-DryRun")
    assert proc.returncode == 0, out
    assert "scenario2.py --mode stack" in out
