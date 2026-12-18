# Promotion path: training output to candidate and champion

Owner: Engineer 2. Conventions: [ADR-0016](../docs/decisions/0016-model-promotion-conventions.md) (Proposed). Contract: CONTRACT section 7. Validation points: [security/VALIDATION_POINTS.md](../security/VALIDATION_POINTS.md). All data is SYNTHETIC and no metric here is a real-world result. Thresholds are set in [ADR-0007](../docs/decisions/0007-fraud-and-drift-thresholds.md) and the gates, before any automation.

## Stages

1. Training output: a local artifact (`model.json`, `metadata.json`) from `models/training/train.py`. VP-1, VP-3 and VP-2 check the data before training.
2. MLflow run: parameters, metrics and artifacts are tracked (see [mlflow/README.md](mlflow/README.md)).
3. Registered version: the version is created in model `chronosml-fraud` and tagged `chronosml.stage=candidate`. No alias is set. VP-4 (ModelScan and format allow-list) checks the model files.
4. Gate tags: the pipeline writes `chronosml.gate.cleanlab`, `chronosml.gate.modelscan`, `chronosml.gate.evaluation` and `chronosml.gate.signature` with the value `passed` or `failed`, plus `chronosml.gate.<name>.report_sha256`. VP-5 (evaluation against the champion) and VP-6 (Cosign signature) are recorded here.
5. E3 approval: an approval record in `security/policy` (T-077) is required.
6. Alias: the alias `champion` is moved only by the pipeline, after VP-7 (promotion freeze) is clear. The previous champion version is stored in the tag `chronosml.previous_champion`. Rollback moves the alias back to that version.
7. Deployment: the inference API loads `models:/chronosml-fraud@champion` at start. A new champion takes effect through a rollout restart, as an Argo Rollouts canary ([scenario 2 runbook](../docs/runbooks/scenario-2-progressive-model-rollout.md)). There is no hot reload in v1.

```mermaid
sequenceDiagram
    participant T as Training (E2)
    participant M as MLflow registry
    participant P as Promotion pipeline
    participant E3 as E3 approval
    participant R as Rollout (E1)
    T->>M: run, metrics, artifacts
    T->>M: register version, tag chronosml.stage=candidate
    P->>P: VP-1, VP-3, VP-2 data checks
    P->>P: VP-4 ModelScan, VP-5 evaluation, VP-6 signature
    P->>M: gate tags and report_sha256 tags
    E3->>P: approval record (security/policy)
    P->>P: VP-7 freeze check
    P->>M: tag chronosml.previous_champion, move alias champion
    R->>M: restart loads models:/chronosml-fraud@champion
```

## Validation points by stage

| Stage | Validation points |
|---|---|
| Before training | VP-1, VP-2, VP-3 |
| Candidate checks | VP-4, VP-5 |
| Signature | VP-6 |
| Before the alias moves | VP-7 |

## Who may do what

| Actor | Allowed |
|---|---|
| E2 (training, registration) | Run training, register a version, tag `chronosml.stage=candidate`. Never sets an alias. |
| Promotion pipeline | Write gate tags, tag `chronosml.previous_champion`, move the alias `champion`. The only actor that moves it. |
| E3 | Own the gates, thresholds and the approval record. |
| E1 | Roll out the new champion (canary), set the incident freeze flag, roll back. |

## Failure rule

If any gate fails, a report or tool is missing, the approval is absent or VP-7 reports a freeze, the alias `champion` is not changed and the previous model keeps serving (CONTRACT section 7). The version keeps its failed gate tag and gets `chronosml.stage=rejected`.

## Tags

| Tag | Set by | Value |
|---|---|---|
| `chronosml.stage` | registration step, then the pipeline | `candidate` at registration, `rejected` when a gate fails |
| `chronosml.gate.cleanlab` | pipeline | `passed` or `failed` |
| `chronosml.gate.modelscan` | pipeline | `passed` or `failed` |
| `chronosml.gate.evaluation` | pipeline | `passed` or `failed` |
| `chronosml.gate.signature` | pipeline | `passed` or `failed` |
| `chronosml.gate.<name>.report_sha256` | pipeline | sha256 of the report of gate `<name>` |
| `chronosml.previous_champion` | pipeline, on the new champion version | MLflow version number that held `champion` before |

Metric values for a promotion are `TODO(measure)` until a real run produces them in `reports/`.
