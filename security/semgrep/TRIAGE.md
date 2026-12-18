# Semgrep triage, severity mapping and exceptions

Owner: Engineer 3 (approver of every exception). The gate is `bash infrastructure/ci/run-gate.sh semgrep` (CI job `semgrep`, CONTRACT section 9 job 2, ADR-0013). It runs `security/ci/semgrep.sh`, which scans the repository with `security/semgrep/chronosml.yml` (metrics off, no registry pack) and passes the JSON to `security/ci/semgrep_policy.py`. All results concern the synthetic demo repository only.

## Where the report is

- CI: the artifact `report-semgrep` of the `semgrep` job contains `reports/semgrep/report.txt` (the readable summary) and `reports/semgrep/semgrep.json` (the raw Semgrep JSON).
- Locally: the same two files under `reports/semgrep/` (the folder is gitignored and excluded from the scan).

## Severity mapping

| Semgrep severity | Gate behaviour |
|---|---|
| `ERROR` | Blocks (exit 1) unless a valid, unexpired entry of `security/exceptions.json` covers it. |
| `WARNING` | Listed in the summary only. |
| `INFO` | Listed in the summary only. |
| Unknown severity, Semgrep scan error, unreadable report | Blocks (fail closed). Missing Semgrep exits 2 with `BLOCKED: semgrep not installed`. |

The scope is set by the repository-root `.semgrepignore` (`tests/`, `security/semgrep/` rule tests, `.agent-loop/`, `reports/`). The gate never overrides or bypasses that file. Reasons are in [README.md](README.md).

## Review process

1. Run the gate (CI, or locally with the pinned image `semgrep/semgrep:1.95.0`) and open the summary. Each finding shows the rule id, `file:line` and the message.
2. Decide for each blocking finding, in this order:
   1. True finding: fix the code in the owning folder (for `application/`, Engineer 2 fixes it). The gate then passes without any exception.
   2. False positive of a rule: refine the rule in `chronosml.yml`, add a `# ruleid:` and a `# ok:` test in `chronosml.py`, run `semgrep --test security/semgrep`, and document the change in [README.md](README.md). Do not weaken a rule to hide a true finding.
   3. Neither (accepted risk, or no fix possible yet): add an exception.
3. Exceptions and rule refinements are reviewed and approved by Engineer 3 in the pull request. CODEOWNERS routes `security/` to Engineer 3.

## Exceptions

`security/exceptions.json` is `{"exceptions": []}` and stays empty unless a finding is accepted. Entry schema (all fields are required strings; no other field is allowed):

| Field | Meaning |
|---|---|
| `tool` | `semgrep`. Entries of other tools sharing the file are not judged by this gate. |
| `rule_id` | The rule id, for example `chronosml.python.unsafe-deserialization`. Matches the end of Semgrep's `check_id`. |
| `path` | Repository-relative path of the file, with `/` separators. One entry covers one file (no wildcards). |
| `justification` | Why the finding is acceptable. Not empty. |
| `owner` | The person or role accountable for removing the exception (for example `E2`). |
| `expires` | Last valid day, `YYYY-MM-DD` (UTC). An entry is valid through that day. |

```json
{
  "exceptions": [
    {
      "tool": "semgrep",
      "rule_id": "chronosml.python.unsafe-deserialization",
      "path": "application/example/loader.py",
      "justification": "Input is a locally generated file verified by SHA-256 before loading; ticket link",
      "owner": "E2",
      "expires": "2027-03-31"
    }
  ]
}
```

(The example is illustrative; the committed file is empty.)

Rules enforced by `semgrep_policy.py`:

- An `ERROR` result is covered only by a valid entry with the same rule id and path.
- An invalid entry (missing or empty field, unknown field, bad date) or an expired entry blocks the gate, even when it matches no finding. Remove or renew it in a reviewed pull request.
- `# nosemgrep: <rule-id>` comments do not suppress anything by themselves: the gate runs Semgrep with `--disable-nosem`, so the finding still needs an entry in `exceptions.json`.
- Keep expiry dates short (a few weeks) and renew only with a new justification.

## Triage result (T-060)

The gate was run on the repository files. See "Triage for T-060" in [README.md](README.md) for the findings and what was done. No exception is committed.
