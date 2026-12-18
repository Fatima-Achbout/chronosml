# security/ci

Owner: Engineer 3. Gate entrypoints run by `bash infrastructure/ci/run-gate.sh <gate>` from the repository root (CONTRACT section 9, ADR-0013). Gates fail closed: exit 0 only on an explicit pass.

## semgrep (T-060)

- `semgrep.sh`: runs `semgrep scan --config security/semgrep/chronosml.yml --metrics=off --json` on the repository (plus the optional rule file `SEMGREP_EXTRA_CONFIG`), honouring the root `.semgrepignore`. It writes the raw JSON to `reports/semgrep/semgrep.json` and passes it to `semgrep_policy.py`. Exit 2 with `BLOCKED: semgrep not installed` when Semgrep is absent.
- `semgrep_policy.py` (standard library only): `ERROR` results block unless a valid, unexpired entry of `security/exceptions.json` covers them; `WARNING` and `INFO` are listed only; an invalid or expired entry blocks. Exit codes: 0 pass, 1 blocked, 2 input missing.
- `images/semgrep/Dockerfile`: the pinned Semgrep image (plus bash if missing), used by `tests/security/test_t060_semgrep_gate.py`.

Triage, exceptions and the CI artifact `report-semgrep`: [../semgrep/TRIAGE.md](../semgrep/TRIAGE.md).

Run locally with the pinned image from the repository root:

```bash
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash semgrep/semgrep:1.95.0 infrastructure/ci/run-gate.sh semgrep
```
