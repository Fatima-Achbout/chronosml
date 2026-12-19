# Promotion evaluation criteria

Owner: Engineer 2. Implements VP-5 of [../PROMOTION.md](../PROMOTION.md) ([ADR-0016](../../docs/decisions/0016-model-promotion-conventions.md), Proposed). All data is SYNTHETIC: the thresholds below are conservative demo values, not performance claims.

**Passing this evaluation is necessary but not sufficient.** Promotion also needs the E3 approval record (T-077), the other gates (Cleanlab, ModelScan, signature) and a clear VP-7 freeze check.

## Files

- `criteria.yaml`: thresholds, defined before any promotion automation.
- `evaluate.py`: `compare(candidate, champion_or_none, criteria)` returns `EvaluationResult(passed, checks, reasons)`. `load_criteria(path)` reads and validates the file. `score_metrics(y_true, y_score, threshold)` computes PR-AUC (average precision), recall and precision. `write_report(...)` writes the JSON report.

## Rules

The pipeline re-scores the candidate AND the champion on the same held-out test split. Stored numbers (for example metrics logged at training time) are never used.

| Check | Rule |
|---|---|
| `absolute_pr_auc` | candidate pr_auc >= `absolute.min_pr_auc` |
| `absolute_recall` | candidate recall at `threshold` (0.5) >= `absolute.min_recall` |
| `absolute_precision` | candidate precision at `threshold` >= `absolute.min_precision` |
| `relative_pr_auc` | candidate pr_auc >= champion pr_auc - `relative.pr_auc_tolerance` |
| `relative_recall` | candidate recall >= champion recall - `relative.recall_tolerance` |

Boundaries pass (>=). With no champion only the absolute rules run. Every check must pass.

## Fail closed

`compare` returns `passed=False` with a reason when a metric is missing, NaN, infinite, outside [0, 1] or an unknown key, and when the criteria are invalid. `load_criteria` raises `CriteriaError` for a missing, malformed or invalid file; the pipeline treats that as a failed gate.

## Why these values

Accuracy alone is misleading with a fraud share near 0.17 % (see [../../data/DATASET.md](../../data/DATASET.md)), so the rules use PR-AUC, recall and precision. The 0.5 minimums reject a model that is close to random on the rare class while staying reachable on the synthetic data. The 0.02 tolerances allow a candidate to lose about two points of PR-AUC or recall against the champion, which is within the noise of a test split with few positives, and no more. Both are demo choices to be revisited with real measurements; observed values are `TODO(measure)` until a run writes them to `reports/`.

## Report

`write_report` writes JSON with `passed`, `checks` (each `name`, `value`, `threshold`, `passed`), `reasons`, `candidate_metrics`, `champion_metrics`, `criteria`, `champion_present`, `generated_at`, `synthetic_data` and `note`. Its sha256 goes into the tag `chronosml.gate.evaluation.report_sha256`. Write it under `reports/` (gitignored).
