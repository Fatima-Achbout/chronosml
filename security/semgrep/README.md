# Semgrep baseline

Local, offline Semgrep rules for ChronosML (T-052). The rules are in [chronosml.yml](chronosml.yml) and their tests in [chronosml.py](chronosml.py). The CI gate that runs them is `bash infrastructure/ci/run-gate.sh semgrep` (T-060, [../ci/semgrep.sh](../ci/semgrep.sh)); triage, severity mapping and exceptions are in [TRIAGE.md](TRIAGE.md). No rule is downloaded from the registry and metrics are off. The scan covers only the language of the rules (Python).

## Critical (blocking) finding

A critical finding is any result with severity `ERROR` of the rules in `chronosml.yml` (ids prefixed `chronosml.`). It blocks the `semgrep` job (CONTRACT section 9, [../POLICY.md](../POLICY.md)). No registry pack is blocking: a registry pack would count only if it were listed here explicitly, and none is.

`WARNING` and `INFO` results are reported only. They appear in the report and never fail the gate.

| Rule id | Severity | What it catches |
|---|---|---|
| `chronosml.python.unsafe-deserialization` | ERROR | `pickle`, `cPickle`, `joblib`, `dill`, `cloudpickle` and `torch` load or dump |
| `chronosml.python.yaml-unsafe-load` | ERROR | `yaml.load` without `SafeLoader`, `yaml.unsafe_load`, `yaml.full_load` |
| `chronosml.python.subprocess-shell-true` | ERROR | `subprocess` call with `shell=True` |
| `chronosml.python.eval-exec` | ERROR | `eval(...)` and `exec(...)` |
| `chronosml.python.sql-string-building` | ERROR | `execute` or `executemany` with an f-string, `.format` or `%` query |
| `chronosml.python.hardcoded-secret` | ERROR | string literal assigned to a name matching `password`, `secret`, `token` or `access_key`; the empty string and `change-me-dev-only` (the `.env.example` placeholder) are allowed |
| `chronosml.python.tls-verify-disabled` | ERROR | `requests` or `httpx` call with `verify=False` |
| `chronosml.python.tempfile-mktemp` | WARNING | `tempfile.mktemp` |
| `chronosml.python.uvicorn-debug-reload` | WARNING | `uvicorn.run` or `uvicorn.Config` with `reload=True` or `debug=True` |
| `chronosml.python.log-secret-env` | WARNING | a logging call that passes an environment variable whose name looks secret |

Known limits: the rules are syntactic. `sql-string-building` does not follow a query built in a variable and executed later, and `hardcoded-secret` matches by variable name only.

## Scope and `.semgrepignore`

[`.semgrepignore`](../../.semgrepignore) at the repository root excludes:

- `tests/`: test code builds hostile inputs on purpose (pickle payloads, literal fake passwords) and is not shipped in images. Scanning it would produce blocking findings that describe the test, not the product.
- `security/semgrep/`: the rule tests below contain deliberately bad code.
- `.agent-loop/` and `reports/`: local working and generated output, never shipped.

Everything else that exists (`application/`, `models/`, `mlops/`, `data/`, `security/`, `infrastructure/`, `gitops/`) is scanned.

## Run

All commands run from the repository root, with the pinned image of `tests/_lib/tools.py` (`PINNED_IMAGES["semgrep"]`):

```bash
semgrep --validate --config security/semgrep/chronosml.yml
semgrep --test security/semgrep
semgrep scan --config security/semgrep/chronosml.yml --metrics=off --error application models mlops data security infrastructure
```

Add `--json` for a machine-readable report. Every command runs with metrics off and without network access, except `semgrep --validate`: semgrep 1.95.0 always runs its registry pack `p/semgrep-rule-lints` (a checker for rule files) and fails without network. That is the single documented exception; it scans no code and no ChronosML rule comes from the registry. `semgrep --test` also rejects invalid rules and runs fully offline. The automated check is `python -m pytest tests/security/test_t052_semgrep_rules.py`.

## How to add a rule

1. Add the rule to `chronosml.yml`. The id starts with `chronosml.`. Set `severity` (`ERROR` only for a finding that must block a release), `message` (what is wrong and what to do instead), `languages`, and `metadata` with `cwe` or `category`.
2. Add tests to `chronosml.py` (or a file with the same base name as the rule file for another language): at least one line preceded by `# ruleid: <rule-id>` and at least one preceded by `# ok: <rule-id>`. Keep every value obviously fake (for example `"fake-value-for-test"`) and never shaped like a real credential (no `AKIA`-style keys, PEM blocks or `ghp_` tokens); a test checks this.
3. Add a bad code sample for the rule to `BAD_SNIPPETS` in `tests/security/test_t052_semgrep_rules.py`.
4. Run `semgrep --validate` and `semgrep --test` as above, then the pytest file. Fix every `ERROR` the new rule reports in the repository, or refine the rule if it is a false positive, before merging.
5. Add the rule to the table in this README.

## Exceptions

A finding is suppressed only with a comment `# nosemgrep: <rule-id>` on the line, and only together with an entry in `security/exceptions.json` that records the rule id, the file, the owner, the justification and the expiry date (schema in [TRIAGE.md](TRIAGE.md)). A `nosemgrep` comment without an entry, or with an expired entry, fails the gate (the gate scans with `--disable-nosem`). Exceptions are reviewed by the security owner (Engineer 3).

## Triage for T-060

Result of the gate run on the repository (`bash infrastructure/ci/run-gate.sh semgrep` in the pinned image, `tests/` and the rule tests excluded by `.semgrepignore`): No ERROR finding, so there is no false positive to refine, no true finding to fix in `application/` and no exception to record; `security/exceptions.json` is `{"exceptions": []}`. The live test `test_gate_passes_on_the_repository` fails when a later change adds an ERROR result. A true finding is then listed here as `path:rule-id`, fixed in the owning folder, and recorded in `KNOWN_TRUE_FINDINGS` in `tests/security/test_t052_semgrep_rules.py` until fixed.
