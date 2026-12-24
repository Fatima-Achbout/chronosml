# Scenario 2 run SC2-20261224-01

> SYNTHETIC demo data. The numbers are computed by the code of this repository during the run, on this machine only. They are not real-world performance and not a guarantee.

- Mode: stack
- Runner image: `chronosml-demo/runner:local`
- Decision: **promoted** (champion alias 1 -> 2, candidate version 2)
- Reasons: all steps passed
- Drift detected: True, data-quality alerts: 0, share of drifted columns: 0.3333
- Prefect flow runs: drift check `9f38643c-855f-4990-8a4c-411ae8df4c8c` (Completed), retraining `029dbdd2-fc45-4e4b-829a-2162b878a602` (Completed)
- Data: reference 20000 rows (champion training and drift reference), retraining data 10000 recent normal rows + 10000 seasonal rows (disjoint from the reference), current window 3000 seasonal rows, fraud rate 0.03 (SYNTHETIC; seeds 42, 43, 44, 45)

## Metric comparison (candidate and champion on the same test set)

| Metric | Champion | Candidate | Delta |
|---|---|---|---|
| pr_auc | 0.9324 | 0.9653 | 0.0329 |
| recall | 0.8969 | 0.9278 | 0.0309 |
| precision | 0.7500 | 0.7692 | 0.0192 |

Criteria (`mlops/promotion/criteria.yaml`):

| Check | Value | Threshold | Passed |
|---|---|---|---|
| absolute_pr_auc | 0.9653 | 0.5000 | True |
| absolute_recall | 0.9278 | 0.5000 | True |
| absolute_precision | 0.7692 | 0.5000 | True |
| relative_pr_auc | 0.9653 | 0.9124 | True |
| relative_recall | 0.9278 | 0.8769 | True |

## Rolling the inference API onto the new champion

```
Rolling the inference API onto the champion of this run (SYNTHETIC demo)

The alias champion moved from version 1 to version 2: the inference API must load it.

Compose (the service reads MODEL_URI=models:/chronosml-fraud@champion at start, CONTRACT section 7; set it in .env):
  docker compose up -d --force-recreate inference-api
  curl -s http://127.0.0.1:8000/ready    # model_version must be the new champion

Kubernetes (Argo Rollouts canary, the Engineer 1 procedure of docs/runbooks/scenario-2-progressive-model-rollout.md, section Platform steps):
  1. commit the new image tag or model version to gitops/envs/local/values-inference-api.yaml (the CI deploy job does it)
  2. argocd app get chronosml-inference-api
  3. kubectl argo rollouts get rollout inference-api -n chronosml-app --watch
  4. kubectl get analysisrun -n chronosml-app
Abort: kubectl argo rollouts abort inference-api -n chronosml-app. Rollback: docs/runbooks/upgrade-rollback.md.
```

## Expected-output check (`scenario2.expected.json`)

Verdict of the check: **ok**

| Check | Result | Detail |
|---|---|---|
| evidence_files_present | ok | all present |
| synthetic_data_flag | ok | scenario2.json and lineage.json must both say synthetic_data true |
| drift_detected | ok | drift_detected=True |
| no_data_quality_alert | ok | data_quality_alerts=0 |
| candidate_trained_and_evaluated | ok | train step 'passed', evaluate step report sha256 present |
| candidate_registered | ok | decision=promoted, candidate_version='2', registered versions after the run: ['1', '2'] |
| decision_allowed | ok | decision=promoted, allowed=promoted, rejected_by_criteria |
| decision_has_reasons | ok | reasons=['all steps passed'] |
| alias_matches_lineage | ok | mlflow before/after='1'/'2', lineage before/after='1'/'2' |
| champion_changes_only_when_promoted | ok | alias '1' -> '2', decision=promoted, candidate='2' |
| promotion_requires_criteria_and_approval | ok | evaluation passed=True, approval approved=True |
| metric_comparison | ok | candidate and champion metrics (pr_auc, recall, precision) in evaluation.json |
| model_evaluation_report | ok | champion and candidate scored on one test set (sha256 recorded) in model-evaluation/report.json |
| prefect_runs | ok | drift run '9f38643c-855f-4990-8a4c-411ae8df4c8c' and retraining run '029dbdd2-fc45-4e4b-829a-2162b878a602' listed with state type COMPLETED |
| rollout_command | ok | rollout-command.txt names the Compose and the Kubernetes procedure |
| summary_consistent | ok | scenario2.json agrees with the primary evidence |

## Environment

- docker_server: 29.9.2
- git_sha: 15764c0c361bbf338d4254c819b1285292c69bd5
- image_id: sha256:a2d880c16f56b0f6f11c8f59c73978f4781ae1e70229b2f4322d9e4b2ef17e68
- os: Windows-10-10.0.26300-SP0
- python: 3.11.9
- start_utc: 2026-12-24T11:36:11Z

Copy values into `docs/evidence/scenario-2-drift-retraining.md` by hand, only from a real run.
