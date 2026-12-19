# Retraining pipeline steps, registry and lineage

Owner: Engineer 2. Implements project.txt section 14 Sprint 4 tasks 3 to 5. All data is SYNTHETIC and no metric produced here is a real-world result. Committed docs hold no measured values; a run writes its output (including `lineage.json`) under `reports/pipeline/<run_id>/` (gitignored).

## Files

| File | Content |
|---|---|
| `pipeline.yaml` | Commands (argv lists, never shell strings), paths and gate report locations. Placeholders such as `{model_dir}` are filled per argv element. |
| `steps.py` | The ten steps, the `Context`, the default runner `run_command` (no shell) |
| `registry.py` | `Registry` interface, `MlflowRegistry` (MLflow client created lazily) and `InMemoryRegistry` (tests). Tags and alias follow [ADR-0016](../../docs/decisions/0016-model-promotion-conventions.md) |
| `lineage.py` | `LineageRecord`, written as `lineage.json` and as an MLflow artifact |
| `pipeline.py` | `load_config` and `run_pipeline(root, config, registry, runner=...)`; the Prefect flows of [../flows](../flows/README.md) call it, one task per step (`PipelineRun`) |

## Steps (in order)

| Step | What it does |
|---|---|
| `prepare_clean_data` | `data/prepare.py` validates the dataset and writes the train and test split |
| `validate_data` | data gate: `bash infrastructure/ci/run-gate.sh cleanlab --data <train.csv>`; exit code and report sha256 recorded |
| `train` | `models/training/train.py` (no MLflow registration inside the step) |
| `evaluate` | `models/training/evaluate.py metrics` for the candidate and for the champion on the same test split, then `mlops/promotion/evaluate.py` |
| `register_candidate` | `Registry.register` creates a version tagged `chronosml.stage=candidate` (no alias) and writes the gate tags known so far |
| `scan_model` | `run-gate.sh modelscan --model <dir>` |
| `sign` | `run-gate.sh cosign-sign --model <dir>` |
| `verify` | `run-gate.sh verify --model <dir>`; exit code and report sha256 recorded; sets `chronosml.gate.signature` |
| `request_approval` | `python security/policy/approve.py ...` (E3, T-077). Interface only here; exit code 0 approves, anything else blocks. Passes `--vm-url={vm_url}` (env `VM_URL` of the pipeline process), `--rollback=false` and empty previous champion identities for the incident freeze of [ADR-0019](../../docs/decisions/0019-promotion-freeze-during-incident.md): a config key `rollback` has no effect, and without `VM_URL`, or while an incident alert fires, the new candidate is denied |
| `promote` | moves the alias `champion` only when evaluation passed AND approval exited 0; records the previous champion in `chronosml.previous_champion` |

## Failure rule

Any failure (non-zero exit code, a missing command, program or report, a registry error, an unexpected exception) stops the later steps, which are recorded as `skipped`. The alias `champion` is not moved (CONTRACT section 7), and a registered candidate gets `chronosml.stage=rejected`. A gate that exits 0 without a report file counts as failed (fail closed). Gates not yet delivered (for example modelscan) answer exit 2 through `run-gate.sh` and therefore block.

## Lineage

`lineage.json` keys: `run_id`, `started_at`, `finished_at`, `git_sha` (env `GIT_SHA`), `data_path`, `data_version` (DVC md5 from `data/creditcard.csv.dvc`), `data_sha256`, `params`, `candidate_version`, `champion_before`, `champion_after`, `status` (`promoted` or `failed`), `steps` (each with `name`, `status`, `exit_code`, `report_sha256`, `reason`), `decision` (`promote` or `keep_champion`), `reasons`, `synthetic_data`.

## Notes

- `PipelineRun` and `run_pipeline` accept `hooks={step name: callable(ctx)}`, run right after that step passed and before the next one. Tests use them to alter the candidate between two steps (an unsafe file in the artifact directory, `model.json` edited after signing; T-080). A hook that raises fails the step. Production code passes none.
- A failed gate step names its gate in the reason (for example `validate_data: cleanlab gate exited with 1`).
- The model version number is assigned at registration, after training, so `metadata.json` of the artifact keeps the training version (`0`). The registry version is recorded in the lineage and in the tags.
- Training and evaluation need xgboost: point the `train` and `evaluate_*` commands of `pipeline.yaml` at the training image (`docker run ...` as an argv list) when the host has no xgboost.
- The pipeline never reads stored metrics: both models are re-scored on the same test split.

## Tests

`python -m pytest tests/ml/test_t074_pipeline_steps.py` (host, fake runner and `InMemoryRegistry`, no Docker, nothing written in the repository).
