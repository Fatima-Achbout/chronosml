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

## Incident freeze (T-087, ADR-0019)

7. `incident_alerts` lists alert names of `observability/alerts/chronosml-rules.yml` (`InferenceHighErrorRate`, `InferenceLatencyP99AboveObjective`, `ConsumerLagHigh`). `approve.py` queries VictoriaMetrics (`--vm-url` or env `VM_URL`, endpoint `/api/v1/query`) for `ALERTS{alertstate="firing",alertname=~"..."}`. Env `CHRONOSML_PROMOTION_FREEZE=true` is a manual freeze.
8. During an incident every new candidate is denied with the reason `incident: ...` (check `incident freeze` in `approval.json`).
9. Fail closed: a missing or invalid `VM_URL`, an unreachable VictoriaMetrics or an unexpected answer is denied with the reason `incident check unavailable: ...`.
10. `--rollback` together with the recorded previous champion identity (`--previous-champion-version` and/or `--previous-champion-sha256`, tag `chronosml.previous_champion` of ADR-0016) exempts the candidate from the freeze only when its version and/or model sha256 equals that identity. A missing or mismatched identity is denied with `incident: rollback target is not the recorded previous champion ...`. The compared identity is recorded in the `incident freeze` check. Every other check applies, including the signature verification of that model. A verified rollback also proceeds when VictoriaMetrics is unreachable or `VM_URL` is missing; any other candidate is denied then.

The pipeline `approve` command passes `--vm-url={vm_url}` (`$VM_URL`), `--rollback=false` and empty previous champion identities: the retraining pipeline always promotes a new candidate, so no config key can exempt it. The local setups of T-079 and T-080 start the pinned VictoriaMetrics image without any `ALERTS` series, so no incident is firing there.

Test: `python -m pytest tests/security/test_t087_incident_freeze.py` (fake VictoriaMetrics on an ephemeral port; the live case imports `ALERTS` series into the pinned image and needs Docker).

## Command

```bash
python security/policy/approve.py --candidate-dir <model_dir> --lineage <lineage.json> --reports-dir reports \
  [--policy security/policy/promotion.yaml] [--out reports/policy/approval.json] [--candidate-version <n>] \
  [--vm-url http://victoriametrics:8428] [--rollback --previous-champion-version <n> --previous-champion-sha256 <hex>]
```

Exit codes (fail closed): exit 0 approved, exit 1 denied (reasons listed), exit 2 missing or invalid input (policy, lineage, candidate files, reports directory, arguments).

Outputs: `approval.json` with `approved`, `candidate_version`, `model_sha256`, `checks` (name, passed, detail), `reasons`, `policy_sha256`, `decided_at`, and the readable `approval.txt` next to it (also printed). Both go to `reports/` (gitignored) by default.

## How the pipeline calls it

`mlops/pipeline` step `request_approval` runs the `approve` command of `mlops/pipeline/pipeline.yaml` and promotes only on exit 0 (interface of T-074). The gate reports are the files `run-gate.sh` writes to `reports/<gate>/report.txt`, which the pipeline hashes into `lineage.json` (`steps[].report_sha256`).

Interface note: the command in `pipeline.yaml` today passes `--model`, `--candidate-version`, `--evaluation` and `--out`. `approve.py` accepts these (`--model` is an alias of `--candidate-dir`, `--evaluation` is ignored) but also requires `--lineage`; without it the command exits 2 and blocks the promotion (fail closed). Engineer 2 must add `--lineage <lineage.json>` (written before the step runs) and, if the reports are not in `reports/`, `--reports-dir`.

## Rejection evidence (T-080)

`python -m pytest tests/security/test_t080_rejected_candidate.py -m live` (Docker needed) runs the pipeline in the runner image with a sqlite MLflow store, an `mlflow server --serve-artifacts` on it and cosign in key mode (keys generated at test time). Champion v1 comes from clean SYNTHETIC data. Each case produces this evidence in `pytest`'s temporary directory (the `reports/` tree of the container); nothing is committed and nothing is written in the repository:

| Case | Gate output | Lineage (`lineage.json`) | Registry |
|---|---|---|---|
| Poisoned data (5 percent flipped labels) | `reports/cleanlab/summary.json` with `decision: block`, `exit_code: 1` | `validate_data` failed with exit code 1, later steps skipped, a reason naming cleanlab, no candidate version | No new version, alias `champion` = 1 |
| Inert malicious pickle in the artifact directory (added by a step hook, never unpickled) | `reports/modelscan/summary.json` with `result: BLOCKED`, `exit_code: 1` | `scan_model` failed with exit code 1, `sign` to `promote` skipped | New version tagged `chronosml.gate.modelscan=failed`, `chronosml.stage=rejected`, alias = 1 |
| `model.json` modified after signing | `verify` report `BLOCKED: signature of .../model.json is invalid` | `verify` failed with exit code 1, `request_approval` skipped. `approve.py` called directly on the tampered candidate exits 1 (denied) | New version tagged `chronosml.gate.signature=failed`, `chronosml.stage=rejected`, alias = 1 |
| Approval command cannot read its reports (nonexistent `--reports-dir`) | `approve.py` exit 2 | `request_approval` failed with exit code 2, `promote` skipped | New version tagged `chronosml.stage=rejected`, alias = 1 |

After every case the test loads the resolver of the inference API (`application/inference-api/chronos_inference/registry.py`) and resolves `models:/chronosml-fraud@champion` against the MLflow server: it still returns version 1 and the sha256 of the v1 `model.json`. A blocked run has `status: failed` and `decision: keep_champion` in the lineage (the value `blocked` is not used: T-074 and T-079 fix the two decision values).

## Tests

`python -m pytest tests/security/test_t077_promotion_policy.py` (host, fake reports generated in a temporary directory, no Docker, nothing written in the repository).
