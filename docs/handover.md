# Handover checklist

Owner: Engineer 1 (Platform / DevOps). Implements project.txt section 8 (Sprint 6), section 12 step 7 (final handover) and section 20 (final acceptance checklist), and maps the sprint outputs of Engineer 2 (section 14) and Engineer 3 (section 17) to the repository.

## Purpose

Map each handover item, each sprint output of Engineers 2 and 3 and each sprint exit milestone (S1 to S6) to the repository files that deliver it, with an honest status. Measured values are only in the recorded runs linked from this page and in the [final report](RAPPORT_FINAL.md). Everything runs on simulated, SYNTHETIC data.

## Status values

| Status | Meaning |
|---|---|
| Done (static) | Files exist and are validated by automated static tests (lint, template, schema, documentation checks). No real cluster, pipeline or load run happened. |
| Done (automated tests) | The code exists and its automated tests pass on the host or in pinned Docker images (unit, integration and scripted scenario checks on SYNTHETIC data). It is not a real run on Kind, on GitHub Actions or under real load. |
| Recorded run | An operator ran the procedure on 2026-12-24 on one laptop, on Docker Compose or on a local Kind cluster. The evidence and the verdict are in the linked folder. On Kind, ArgoCD read a local clone of this repository, except in [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md), which deploys from `main` on GitHub. |
| Pending manual run | The files exist, but an operator must run the procedure on a real environment (live Kubernetes, GitHub Actions on GitHub, real load and scaling measurements) and fill in the evidence template. |
| Pending E2/E3 deliverable | Needs code from Engineer 2 or Engineer 3 that is not in the repository. No item has this status since T-095. |

## Handover items

### Runbooks

| Item | Files | Status |
|---|---|---|
| Deploy | [deploy.md](runbooks/deploy.md), [local-compose.md](runbooks/local-compose.md), [kind-cluster.md](runbooks/kind-cluster.md), [gitops-release.md](runbooks/gitops-release.md) | Recorded run on a local Kind cluster: [E2E-20261224-02](evidence/runs/E2E-20261224-02/summary.md); deployment from `main` on GitHub: [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md) |
| Inspect | [inspect.md](runbooks/inspect.md), [alerts](observability/alerts.md) | Done (static) |
| Scale | [scale.md](runbooks/scale.md), [load-tests.md](runbooks/load-tests.md) | Recorded run: [SC3-20261224-06](evidence/runs/SC3-20261224-06/summary.md), [SC3-20261224-08](evidence/runs/SC3-20261224-08/summary.md), [LOAD-20261224-01](evidence/runs/LOAD-20261224-01/summary.md), [LOAD-20261224-02](evidence/runs/LOAD-20261224-02/summary.md) |
| Rollback | [upgrade-rollback.md](runbooks/upgrade-rollback.md) | Recorded run: automatic abort and Git rollback in [E2E-20261224-02](evidence/runs/E2E-20261224-02/summary.md) and [SC2-20261224-03](evidence/runs/SC2-20261224-03/summary.md) |
| Recover | [recover.md](runbooks/recover.md), [chaos.md](runbooks/chaos.md) | Recorded run: [CHAOS-20261224-01](evidence/runs/CHAOS-20261224-01/summary.md), [CHAOS-20261224-02](evidence/runs/CHAOS-20261224-02/summary.md). The full recovery after a loss of the cluster is Pending manual run |

The index of all runbooks is [runbooks/README.md](runbooks/README.md).

### Resettable demo, dashboards, evidence

| Item | Files | Status |
|---|---|---|
| Resettable demonstration environment | [demo.md](runbooks/demo.md), `infrastructure/scripts/demo.ps1` (reset, seed, status, urls, and the scenario, audit and perf actions that call the E2 and E3 scripts) | Done (static); a real reset is Pending manual run |
| Dashboards | [platform](../observability/grafana/dashboards/chronosml-platform.json), [ML lifecycle](../observability/grafana/dashboards/chronosml-ml-lifecycle.json), [predictive autoscaling](../observability/grafana/dashboards/chronosml-autoscaling.json), [container resources](../observability/grafana/dashboards/chronosml-resources.json), [observability README](../observability/README.md) | Recorded run: screenshots in the evidence folders |
| Evidence pack conventions | [evidence/README.md](evidence/README.md) | Done (static) |
| Scenario 1 (poisoned data blocked): runbook, script and template | [scenario-1-blocked-release.md](runbooks/scenario-1-blocked-release.md), [scenario1.ps1](../security/scenarios/scenario1.ps1), [scenario-1-poisoned-data.md](evidence/scenario-1-poisoned-data.md) | Recorded run: [SC1-20261224-01](evidence/runs/SC1-20261224-01/summary.md), [SC1-20261224-02](evidence/runs/SC1-20261224-02/summary.md). The variant blocked by GitHub Actions is Pending manual run |
| Scenario 2 (drift and retraining): runbook, script and template | [scenario-2-progressive-model-rollout.md](runbooks/scenario-2-progressive-model-rollout.md), [scenario2.ps1](../mlops/demo/scenario2.ps1), [scenario-2-drift-retraining.md](evidence/scenario-2-drift-retraining.md) | Recorded run: [SC2-20261224-01](evidence/runs/SC2-20261224-01/summary.md), [SC2-20261224-03](evidence/runs/SC2-20261224-03/summary.md) |
| Scenario 3 (predictive scaling): runbook, script and template | [scenario-3-predictive-scaling.md](runbooks/scenario-3-predictive-scaling.md), [scenario3_forecast.py](../mlops/demo/scenario3_forecast.py), [scenario-3-predictive-scaling.md](evidence/scenario-3-predictive-scaling.md) | Recorded run: [SC3-20261224-06](evidence/runs/SC3-20261224-06/summary.md), [SC3-20261224-08](evidence/runs/SC3-20261224-08/summary.md) |
| Load test and chaos templates | [load-test-report.md](evidence/load-test-report.md), [chaos-experiment-report.md](evidence/chaos-experiment-report.md) | Recorded run: [LOAD-20261224-01](evidence/runs/LOAD-20261224-01/summary.md), [LOAD-20261224-02](evidence/runs/LOAD-20261224-02/summary.md), [CHAOS-20261224-01](evidence/runs/CHAOS-20261224-01/summary.md), [CHAOS-20261224-02](evidence/runs/CHAOS-20261224-02/summary.md) |

## Engineer 2 sprint outputs (project.txt section 14)

Rows E2-S1 to E2-S6 follow the sprints of section 14. A row is Done (automated tests) when its code and tests are in the repository. Real measurements are always a manual step; the templates keep `TODO(measure)` and the recorded runs hold the values.

| Sprint | Output (section 14) | Repository files | Status |
|---|---|---|---|
| E2-S1 | Prepared dataset, baseline XGBoost model and metrics, event schema, artifact format | [data/README.md](../data/README.md), [DATASET.md](../data/DATASET.md), [generate_dataset.py](../data/generate_dataset.py), [prepare.py](../data/prepare.py), [train.py](../models/training/train.py), [ARTIFACT.md](../models/artifact/ARTIFACT.md), [schemas README](../application/schemas/README.md) | Done (automated tests): tests/ml/test_t047_dataset.py, tests/ml/test_t049_artifact.py, tests/ml/test_t050_training.py, tests/app/test_t048_schemas.py |
| E2-S2 | Producer, inference API, Redpanda and PostgreSQL path | [producer README](../application/producer/README.md), [inference-api README](../application/inference-api/README.md), [db README](../application/db/README.md), [init.sql](../application/db/init.sql), [test_t058_real_mvp.py](../tests/e2e/test_t058_real_mvp.py) | Done (automated tests): tests/app/test_t054_producer.py, test_t055_inference_api.py, test_t056_inference_consumer.py, tests/e2e/test_t058_real_mvp.py |
| E2-S3 | DVC, MinIO and MLflow artifact workflow, promotion path to a candidate | [dvc README](../mlops/dvc/README.md), [mlflow README](../mlops/mlflow/README.md), [PROMOTION.md](../mlops/PROMOTION.md), [export_model.py](../models/export/export_model.py), [tracking.py](../models/training/tracking.py) | Done (automated tests): tests/ml/test_t063_dvc.py, test_t064_mlflow.py, test_t065_model_uri.py, test_t066_promotion_doc.py |
| E2-S4 | Drift detection and Prefect retraining workflow with lineage and promotion criteria | [drift README](../mlops/drift/README.md), [flows README](../mlops/flows/README.md), [monitoring README](../mlops/monitoring/README.md), [promotion README](../mlops/promotion/README.md), [pipeline README](../mlops/pipeline/README.md) | Done (automated tests): tests/ml/test_t071_drift.py, test_t072_monitoring.py, test_t073_promotion_criteria.py, test_t074_pipeline_steps.py, test_t079_prefect_flow.py |
| E2-S5 | Workload forecast signal and measured inference performance | [forecaster README](../application/forecaster/README.md), [perf README](../application/perf/README.md), [measure_inference.py](../application/perf/measure_inference.py) | Done (automated tests): tests/app/test_t081_forecast_core.py, test_t082_forecaster_service.py, test_t083_perf_measure.py. A real measurement under load is Pending manual run |
| E2-S6 | Model evaluation, end-to-end performance report and demo scripts for the scenarios | [report.py](../models/evaluation/report.py), [REPORT_TEMPLATE.md](../models/evaluation/REPORT_TEMPLATE.md), [measure_e2e.py](../application/perf/measure_e2e.py), [demo README](../mlops/demo/README.md), [scenario2.ps1](../mlops/demo/scenario2.ps1) | Done (automated tests): tests/ml/test_t088_eval_report.py, tests/app/test_t089_e2e_perf.py, tests/ml/test_t090_scenario2.py, tests/ml/test_t091_scenario3.py. Real evaluation and latency numbers are Pending manual run |

## Engineer 3 sprint outputs (project.txt section 17)

| Sprint | Output (section 17) | Repository files | Status |
|---|---|---|---|
| E3-S1 | Threat model, Semgrep baseline and security checklist | [THREAT_MODEL.md](../security/THREAT_MODEL.md), [CHECKLIST.md](../security/CHECKLIST.md), [POLICY.md](../security/POLICY.md), [VALIDATION_POINTS.md](../security/VALIDATION_POINTS.md), [chronosml.yml](../security/semgrep/chronosml.yml) | Done (automated tests): tests/security/test_t051_threat_model.py, test_t052_semgrep_rules.py |
| E3-S2 | Semgrep and Trivy checks, baseline secret handling, scan triage | [semgrep README](../security/semgrep/README.md), [TRIAGE.md](../security/semgrep/TRIAGE.md), [trivy README](../security/trivy/README.md), [trivy.yaml](../security/trivy/trivy.yaml), [secrets README](../security/secrets/README.md), [SECRETS.md](../security/SECRETS.md) | Done (automated tests): tests/security/test_t060_semgrep_gate.py, test_t061_trivy_gate.py, test_t062_secrets.py |
| E3-S3 | CI security gates, secrets handling, Cosign signing and verification | [ci README](../security/ci/README.md), [cosign-sign.sh](../security/ci/cosign-sign.sh), [verify.sh](../security/ci/verify.sh), [SIGNING.md](../security/cosign/SIGNING.md), [sealed-secrets README](../security/sealed-secrets/README.md) | Done (automated tests): tests/security/test_t067_cosign.py, test_t068_sealed_secrets.py, test_t069_ci_security_wiring.py. A run on GitHub Actions with real OIDC is Pending manual run |
| E3-S4 | Data and model scanning controls, promotion policy and rejection evidence | [cleanlab README](../security/cleanlab/README.md), [modelscan README](../security/modelscan/README.md), [policy README](../security/policy/README.md), [approve.py](../security/policy/approve.py) | Done (automated tests): tests/security/test_t075_cleanlab.py, test_t076_modelscan.py, test_t077_promotion_policy.py, test_t078_ci_ml_gates.py, test_t080_rejected_candidate.py |
| E3-S5 | Security and fail-safe evidence under load | [config README](../security/config/README.md), [verify_release.py](../security/deploy/verify_release.py), [FAILSAFE.md](../security/FAILSAFE.md) | Done (automated tests): tests/security/test_t084_config_scan.py, test_t085_deploy_verify.py, test_t086_forecast_failsafe.py, test_t087_incident_freeze.py. Behaviour under a real load run is Pending manual run |
| E3-S6 | Final security report, poisoning scenario and signature and provenance evidence | [SECURITY_REPORT.md](../security/SECURITY_REPORT.md), [scenarios README](../security/scenarios/README.md), [provenance README](../security/provenance/README.md), [audit README](../security/audit/README.md) | Done (automated tests): tests/security/test_t092_provenance.py, test_t093_scenario1.py, test_t094_audit.py. A real audit run and its findings are Pending manual run |

## Sprint exit milestones

| Milestone | Meaning | Repository files | Status |
|---|---|---|---|
| S1 | Runnable baseline and agreed interfaces | [CONTRACT.md](CONTRACT.md), [CODEOWNERS](CODEOWNERS), [deployment-view.md](architecture/deployment-view.md), [docker-compose.yml](../docker-compose.yml), [README.md](../README.md) | Done (static). Approval of the contract by all three engineers is not recorded in the repository. |
| S2 | Transaction scored and decision persisted locally | [docker-compose.yml](../docker-compose.yml), [local-compose.md](runbooks/local-compose.md), [test_t058_real_mvp.py](../tests/e2e/test_t058_real_mvp.py), [compose.stubs.yml](../infrastructure/stubs/compose.stubs.yml) | Done (automated tests): the real producer, inference API and decision table run in the live test; the stubs stay for platform tests. A manual start from a clean checkout is Pending manual run. |
| S3 | Versioned app/model release deploys repeatably | [ci.yml](../.github/workflows/ci.yml), [gitops/README.md](../gitops/README.md), [gitops-release.md](runbooks/gitops-release.md), [deploy.md](runbooks/deploy.md) | Recorded run on a local Kind cluster ([E2E-20261224-02](evidence/runs/E2E-20261224-02/summary.md)); CI run [51565368234](https://github.com/Fatima-Achbout/chronosml/actions/runs/51565368234) succeeded on GitHub; the run of `main` after the merge, [51641669789](https://github.com/Fatima-Achbout/chronosml/actions/runs/51641669789), succeeded and its images are deployed in [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md). The security gates and the signing policy are Done (automated tests). |
| S4 | Drift detected; candidate evaluated without unsafe promotion | [alerts.md](observability/alerts.md), [ML lifecycle dashboard](../observability/grafana/dashboards/chronosml-ml-lifecycle.json), [scenario-2-progressive-model-rollout.md](runbooks/scenario-2-progressive-model-rollout.md), [mlops README](../mlops/README.md) | Done (automated tests) for drift detection, evaluation and gated promotion; dashboards and alerts are Done (static). Display of real drift data is Pending manual run. |
| S5 | Traffic spike scenario measured and scaling demonstrated | [load-tests.md](runbooks/load-tests.md), [chaos.md](runbooks/chaos.md), [scale.md](runbooks/scale.md), [scenario-3-predictive-scaling.md](runbooks/scenario-3-predictive-scaling.md) | Recorded run on a local Kind cluster, including the objectives that were missed; the run of `main` after the merge, [51641669789](https://github.com/Fatima-Achbout/chronosml/actions/runs/51641669789), succeeded and its images are deployed in [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md). |
| S6 | Three scenarios demonstrated; handover complete | This page, [demo.md](runbooks/demo.md), [evidence/README.md](evidence/README.md), [runbooks/README.md](runbooks/README.md) | Recorded run for the three scenarios on a local Kind cluster; the live demonstration from the merged `main` branch is Pending manual run. |

## Open items

### Architecture decisions still Proposed

All ADRs except ADR-0002 (Sealed Secrets, confirmed by E3 in T-068; the sealed files were generated on 2026-12-24), ADR-0008 (registry and repository URL, now known) and ADR-0010 (Cosign mode, Accepted by E3 in T-067) have the status Proposed. The listed ADRs have not been accepted by their deciders. ADR-0016 to ADR-0019 were written by Engineers 2 and 3 for conventions the contract leaves open.

| ADR | Title | Status |
|---|---|---|
| ADR-0001 | [Local cluster: Kind vs K3s](decisions/0001-local-cluster-kind-vs-k3s.md) | Proposed |
| ADR-0003 | [ML orchestration: Prefect vs Argo Workflows](decisions/0003-ml-orchestration-prefect-vs-argo-workflows.md) | Proposed |
| ADR-0004 | [Forecast model: ARIMA with baseline fallback (Prophet vs ARIMA)](decisions/0004-forecast-model-prophet-vs-arima.md) | Proposed |
| ADR-0005 | [Load generator: k6 vs Locust and traffic profile](decisions/0005-load-generator-k6-vs-locust.md) | Proposed |
| ADR-0006 | [Decision table retention](decisions/0006-decision-table-retention.md) | Proposed |
| ADR-0007 | [Fraud and drift thresholds](decisions/0007-fraud-and-drift-thresholds.md) | Proposed |
| ADR-0009 | [Target environment](decisions/0009-target-environment.md) | Proposed |
| ADR-0011 | [Dedicated chaos test namespace chronosml-test](decisions/0011-chaos-test-namespace.md) | Proposed |
| ADR-0012 | [Alert evaluation with vmalert](decisions/0012-alert-evaluation-vmalert.md) | Proposed |
| ADR-0013 | [CI security gate entrypoint convention](decisions/0013-ci-security-gate-entrypoint.md) | Proposed |
| ADR-0014 | [Metrics retention period for VictoriaMetrics](decisions/0014-metrics-retention-victoriametrics.md) | Proposed |
| ADR-0015 | [Kubernetes canary analysis thresholds](decisions/0015-canary-analysis-thresholds.md) | Proposed |
| ADR-0016 | [Model promotion tag and alias conventions](decisions/0016-model-promotion-conventions.md) | Proposed |
| ADR-0017 | [Producer traffic profile and rate schedule variables](decisions/0017-producer-traffic-profile.md) | Proposed |
| ADR-0018 | [ML lifecycle metrics pushed by the drift monitor](decisions/0018-ml-lifecycle-metrics.md) | Proposed |
| ADR-0019 | [Promotion freeze during an incident](decisions/0019-promotion-freeze-during-incident.md) | Proposed |
| ADR-0020 | [Container CPU and memory metrics from cAdvisor](decisions/0020-container-resource-metrics.md) | Proposed |
| ADR-0021 | [Web console](decisions/0021-web-console.md) | Proposed |

### Contract pull requests needed

`docs/CONTRACT.md` is not edited by these tasks. The following changes need a pull request approved by all three engineers.

- ADR-0011 (chaos test namespace `chronosml-test`): needs a pull request to `docs/CONTRACT.md`.
- ADR-0012 (alert evaluation with vmalert): needs a pull request to `docs/CONTRACT.md`.
- ADR-0017 (producer variables `PRODUCER_PROFILE` and `PRODUCER_RATE_SCHEDULE`): needs a pull request to `docs/CONTRACT.md` section 3.
- ADR-0018 (drift metrics `chronosml_drift_*` and `chronosml_data_quality_alerts`, pushed by `mlops/drift`): needs a pull request to `docs/CONTRACT.md` section 4. E1 then adds dashboard panels and alert rules.
- ADR-0019 (env variables `VM_URL` and `CHRONOSML_PROMOTION_FREEZE` read by `security/policy/approve.py`): needs a pull request to `docs/CONTRACT.md` section 3.
- ADR-0020 (container CPU and memory metrics): needs a pull request to `docs/CONTRACT.md` section 4.
- ADR-0021 (service `console`): needs a pull request to `docs/CONTRACT.md` sections 1, 3 and 8.

### Engineer 2 and Engineer 3 deliverables: what is still manual

The code of Engineer 2 (`application/`, `data/`, `models/`, `mlops/`) and Engineer 3 (`security/`) is delivered and tested, see the sprint output tables above. The E1 stubs in `infrastructure/stubs/` stay for platform tests only. What remains:

- Engineer 2: accept or change the parameters measured on the Kaggle data ([KAGGLE.md](../data/KAGGLE.md)) and review the new forecast rule (ADR-0004). `params.v3.yaml` is a candidate to evaluate again with more frauds.
- Engineer 3: calibrate the Cleanlab thresholds on real data, because the gate refuses the Kaggle training split ([security/cosign/SIGNING.md](../security/cosign/SIGNING.md) lists what is signed).
- Engineer 3: move Cosign from 2.4.1 to 3.x in the runner image, the gates and CI. The audit of 2026-12-24 found 78 fixable HIGH or CRITICAL vulnerabilities in the runner image: 75 in the Cosign binary, 3 in Starlette 0.41.3. Version 3 changes the signature format, so the signing tests must be run again.
- Team: replace the placeholder teams of [CODEOWNERS](CODEOWNERS) by GitHub user names.
- Team: the topic has 3 partitions for at most 4 replicas, so a fourth replica consumes nothing. Changing it needs a contract pull request.
- Engineers 2 and 3 review the Proposed ADRs 0016 to 0019 listed above.

### Final acceptance checks

`tests/repo/test_t096_final.py` checks the repository state for the final acceptance: a test file for every task T-046 to T-095, complete evidence runs without a placeholder and no tracked `reports/` file, `data/creditcard.csv` untracked and ignored, no tracked pickle-like file, the Dockerfile policy for `application/`, `models/`, `mlops/` and `security/`, `docs/CONTRACT.md` unchanged since the T-045 merge, and every Proposed ADR listed on this page. The full suite is `python -m pytest tests` (Docker required). With a warm Docker build cache it should take about 15 minutes or less; the first run builds the local images and takes longer. [tests/README.md](../tests/README.md) explains how the long-running live tests are grouped and how to run subsets. A passing suite validates files, scripts and Docker-based checks on SYNTHETIC data. It does not replace the manual runs listed below.

### Live evidence not yet captured

- ArgoCD deployed from `main` on GitHub in [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md). The three scenarios were recorded earlier, with a local clone inside the cluster.
- The 7 sealed files are encrypted for the cluster of [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md). After a new cluster, run `seal-secrets.ps1` again and commit the files.
- The signatures made without a key by GitHub Actions were not checked against the deployed images. The runs signed the models in key mode.
- Each scaling configuration was measured once on the corrected version. One run is not enough to compare latency or scaling delays statistically.
- The templates in [evidence/README.md](evidence/README.md) stay empty with their `TODO(measure)` fields, ready for the next run. Generated reports go to `reports/` (gitignored); only the selected evidence is copied to `docs/evidence/runs/`.
- The latency target (below 20 ms), the 5-minute forecast horizon and the x10 peak are demonstration objectives. The recorded runs say which ones were reached.
