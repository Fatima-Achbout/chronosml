# Data and model validation points

Owner: Engineer 3 (DevSecOps / SecMLOps), agreed with Engineer 2 (project.txt section 14 Sprint 1 and section 17 Sprint 1, task 4). Each point can block promotion. A blocked candidate never changes the alias `champion` (CONTRACT section 7). Data is SYNTHETIC. Thresholds are set in the gates and ADRs (ADR-0007) and calibrated on synthetic data only, so no result here claims real-world performance. Evidence artifacts are produced by real runs into `reports/` or CI artifacts and are never committed.

Gates fail closed: a missing input, report, tool or threshold blocks with a readable reason.

| ID | Validation point | Owner | Where it runs | Input | Blocking condition | Evidence artifact |
|---|---|---|---|---|---|---|
| VP-1 | Dataset schema validation | E2 (schema), E3 (gate) | CI job `cleanlab` (first step) and the retraining pipeline data step | Dataset file and `data/schema.json` | A column is missing, has the wrong type or range, a label is not 0 or 1, or the schema file is missing | `schema-report.json` |
| VP-2 | Cleanlab label-issue threshold | E3 | CI job `cleanlab` and the retraining pipeline check step | Training data after VP-1 | Share of suspected label issues above the configured threshold, or the report is missing | `cleanlab-report.json` |
| VP-3 | Data provenance: DVC md5 equals metadata `data_version` | E2 (metadata), E3 (gate) | CI job `cleanlab` and the retraining pipeline before training | DVC md5 of the dataset and `data_version` in `metadata.json` | The two values differ, or either one is missing | `provenance-report.json` |
| VP-4 | ModelScan plus format allow-list | E3 | CI job `modelscan` and the retraining pipeline model check step | Candidate model files | Any ModelScan finding, a file that is not `model.json` XGBoost JSON, or ModelScan missing | `modelscan-report.json` |
| VP-5 | Evaluation criteria versus champion | E2 (metrics), E3 (approval) | Retraining pipeline evaluation step | Candidate metrics, champion metrics, same test set | Candidate fails the configured criteria (precision, recall, F1, PR-AUC) against the champion, or a metric is missing | `evaluation-report.json` |
| VP-6 | Cosign signature verification | E3 | CI jobs `cosign-sign` then `verify`, and the promotion step | `model.json`, `model.json.sig`, verification key or identity | The signature is missing, does not match the artifact digest, or the public key or identity is not configured | `verify-report.txt` |
| VP-7 | Promotion freeze during an incident | E3 (policy), E1 (incident flag) | Promotion step of the retraining pipeline and the `deploy` job | Incident freeze flag | The freeze flag is set, or its state cannot be read | `promotion-freeze.json` |

## Order

VP-1, VP-3 and VP-2 check the data before training. VP-4 and VP-5 check the candidate after training. VP-6 checks the signature, and VP-7 is the last guard before the alias moves.

## Implementing tasks

## Proof by test (T-080)

`tests/security/test_t080_rejected_candidate.py` runs the retraining pipeline in the MLOps runner image (`mlops/runner`) against a champion v1 trained from clean SYNTHETIC data. After each rejected candidate it checks the lineage, the registry alias `champion` (still 1) and that the resolver of the inference API still resolves `models:/chronosml-fraud@champion` to version 1 and the sha256 of its `model.json`. These tests are marked `live` (Docker needed).

| VP | Test | Rejected candidate | What blocks it |
|---|---|---|---|
| VP-1, VP-2 | `test_live_poisoned_data_is_blocked_by_cleanlab_and_champion_stays` | Retraining data with 5 percent flipped labels | `validate_data` exits 1 (cleanlab `decision: block`), no model is trained or registered |
| VP-4 | `test_live_unsafe_pickle_in_the_artifact_is_blocked_by_modelscan` | An inert malicious pickle added to the candidate artifact directory by a step hook (never unpickled) | `scan_model` exits 1 (modelscan `BLOCKED`), candidate tagged `chronosml.gate.modelscan=failed` and `chronosml.stage=rejected` |
| VP-6 | `test_live_model_modified_after_signing_fails_verify_and_approval_is_denied` | `model.json` modified after signing | `verify` exits 1, the approval command exits 1 (denied), candidate tagged `chronosml.gate.signature=failed` |
| policy (all VPs the approval rechecks) | `test_live_approval_exit_2_for_missing_reports_denies_promotion` | Approval command cannot read its reports (exit 2) | `request_approval` fails, `promote` is skipped |

VP-3, VP-5 and VP-7 have no rejection test here (VP-7 arrives with T-087). Host tests in the same file cover the step hooks and the inert payload. In the lineage, a block shows as `status: failed`, `decision: keep_champion`, a failed gate step and a reason naming the gate (for example `validate_data: cleanlab gate exited with 1`).


VP-1 and VP-3 are delivered with T-075 and T-092, VP-2 with T-075 and T-078, VP-4 with T-076 and T-078, VP-5 with T-073, VP-6 with T-067, VP-7 with T-087. Task numbers come from `scripts/tasks.json`.

## Agreement

Engineer 2 supplies the dataset, `metadata.json` and the metrics. Engineer 3 owns thresholds, reports and blocking conditions. A change to a point is made by a pull request approved by both.
