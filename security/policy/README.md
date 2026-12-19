# security/policy

Owner: Engineer 3. Promotion policy for a candidate model (project.txt section 15: never promote a model that has not passed the data and model checks and signing; CONTRACT section 7 failure rule). All data is SYNTHETIC and nothing here records a real scan or signature.

| File | Content |
|---|---|
| `promotion.yaml` | The policy. Its sha256 is recorded as `policy_sha256` in every approval. |
| `approve.py` | Decision command (stdlib and PyYAML). Reads gate reports, never trusts a claim. |

## Rules (`promotion.yaml`)

1. Required gates, each with status passed: `cleanlab`, `modelscan`, `cosign-sign`, `verify`. For each gate the report `<reports-dir>/<gate>/report.txt` must exist, the pipeline step recorded in `lineage.json` (`validate_data`, `scan_model`, `sign`, `verify`) must be `passed` with exit code 0, and its `report_sha256` must equal the sha256 of the report file (a report edited after the run is rejected). `cleanlab/summary.json` must say `decision: pass`, `modelscan/summary.json` `result: PASSED`, and the sign and verify reports must show `SIGNED model` / `VERIFIED model`.
2. Model identity: the sha256 of the candidate `model.json` must equal `model_sha256` of the modelscan summary (the scanned model), `model.json.sha256` (the signed bytes), any `model_sha256:` line a sign or verify report names, and `model.json.sig` must exist.
3. Data provenance: `lineage.json` `data_version` equals `metadata.json` `data_version` and the dataset hash (md5 or sha256) in the cleanlab summary.
4. Freshness: a report older than `max_report_age_seconds` (file modification time) is stale and denies the approval. A report dated more than `max_clock_skew_seconds` in the future is denied.
5. Signer identity (from [`../cosign/SIGNING.md`](../cosign/SIGNING.md)): the verify report must show an allowed mode (`keyless` only) with the pinned issuer and identity regexp of the policy. Key mode never satisfies the policy. Replace `CHANGE_ME_OWNER` once the owner is known (ADR-0008).
6. No exceptions: `allow_exceptions_for_model_gates` must stay `false` (any other value makes the policy invalid). `security/exceptions.json` is not read.

A policy that lacks one of the four mandatory gates, has an unknown key or a wrong type is invalid (exit 2).

## Command

```bash
python security/policy/approve.py --candidate-dir <model_dir> --lineage <lineage.json> --reports-dir reports \
  [--policy security/policy/promotion.yaml] [--out reports/policy/approval.json] [--candidate-version <n>]
```

Exit codes (fail closed): exit 0 approved, exit 1 denied (reasons listed), exit 2 missing or invalid input (policy, lineage, candidate files, reports directory, arguments).

Outputs: `approval.json` with `approved`, `candidate_version`, `model_sha256`, `checks` (name, passed, detail), `reasons`, `policy_sha256`, `decided_at`, and the readable `approval.txt` next to it (also printed). Both go to `reports/` (gitignored) by default.

## How the pipeline calls it

`mlops/pipeline` step `request_approval` runs the `approve` command of `mlops/pipeline/pipeline.yaml` and promotes only on exit 0 (interface of T-074). The gate reports are the files `run-gate.sh` writes to `reports/<gate>/report.txt`, which the pipeline hashes into `lineage.json` (`steps[].report_sha256`).

Interface note: the command in `pipeline.yaml` today passes `--model`, `--candidate-version`, `--evaluation` and `--out`. `approve.py` accepts these (`--model` is an alias of `--candidate-dir`, `--evaluation` is ignored) but also requires `--lineage`; without it the command exits 2 and blocks the promotion (fail closed). Engineer 2 must add `--lineage <lineage.json>` (written before the step runs) and, if the reports are not in `reports/`, `--reports-dir`.

## Tests

`python -m pytest tests/security/test_t077_promotion_policy.py` (host, fake reports generated in a temporary directory, no Docker, nothing written in the repository).
