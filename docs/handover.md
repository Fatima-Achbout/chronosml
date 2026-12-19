# Handover checklist

Owner: Engineer 1 (Platform / DevOps). Implements project.txt section 8 (Sprint 6) and section 12 step 7 (final handover).

## Purpose

Map each handover item and each sprint exit milestone (S1 to S6) to the repository files that deliver it, with an honest status. This page records no measurement and no real run. Everything runs on simulated data.

## Status values

| Status | Meaning |
|---|---|
| Done (static) | Files exist and are validated by automated static tests (lint, template, schema, documentation checks). No real cluster, pipeline or load run happened. |
| Pending manual run | The files exist, but an operator must run the procedure on a real environment and fill in the evidence template. |
| Pending E2/E3 deliverable | Needs code from Engineer 2 or Engineer 3 that is not in the repository yet (see [Stub status in the README](../README.md#stub-status)). |

## Handover items

### Runbooks

| Item | Files | Status |
|---|---|---|
| Deploy | [deploy.md](runbooks/deploy.md), [local-compose.md](runbooks/local-compose.md), [kind-cluster.md](runbooks/kind-cluster.md), [gitops-release.md](runbooks/gitops-release.md) | Done (static); a real Kind and ArgoCD deploy is Pending manual run |
| Inspect | [inspect.md](runbooks/inspect.md), [alerts](observability/alerts.md) | Done (static) |
| Scale | [scale.md](runbooks/scale.md), [load-tests.md](runbooks/load-tests.md) | Done (static); a real KEDA scaling run is Pending manual run |
| Rollback | [upgrade-rollback.md](runbooks/upgrade-rollback.md) | Done (static); a real rollback rehearsal is Pending manual run |
| Recover | [recover.md](runbooks/recover.md), [chaos.md](runbooks/chaos.md) | Done (static); a real chaos run is Pending manual run |

The index of all runbooks is [runbooks/README.md](runbooks/README.md).

### Resettable demo, dashboards, evidence

| Item | Files | Status |
|---|---|---|
| Resettable demonstration environment | [demo.md](runbooks/demo.md), `infrastructure/scripts/demo.ps1` | Done (static); a real reset is Pending manual run |
| Dashboards | [platform](../observability/grafana/dashboards/chronosml-platform.json), [ML lifecycle](../observability/grafana/dashboards/chronosml-ml-lifecycle.json), [predictive autoscaling](../observability/grafana/dashboards/chronosml-autoscaling.json), [observability README](../observability/README.md) | Done (static); display of real data is Pending manual run |
| Evidence pack conventions | [evidence/README.md](evidence/README.md) | Done (static) |
| Scenario 1 (poisoned data blocked): runbook and template | [scenario-1-blocked-release.md](runbooks/scenario-1-blocked-release.md), [scenario-1-poisoned-data.md](evidence/scenario-1-poisoned-data.md) | Pending E2/E3 deliverable (data checks, signing, retraining flow) |
| Scenario 2 (drift and retraining): runbook and template | [scenario-2-progressive-model-rollout.md](runbooks/scenario-2-progressive-model-rollout.md), [scenario-2-drift-retraining.md](evidence/scenario-2-drift-retraining.md) | Pending E2/E3 deliverable (drift detection, retraining) |
| Scenario 3 (predictive scaling): runbook and template | [scenario-3-predictive-scaling.md](runbooks/scenario-3-predictive-scaling.md), [scenario-3-predictive-scaling.md](evidence/scenario-3-predictive-scaling.md) | Pending manual run (runs on the forecaster stub; the real forecaster is an E2 deliverable) |
| Load test and chaos templates | [load-test-report.md](evidence/load-test-report.md), [chaos-experiment-report.md](evidence/chaos-experiment-report.md) | Pending manual run |

## Sprint exit milestones

| Milestone | Meaning | Repository files | Status |
|---|---|---|---|
| S1 | Runnable baseline and agreed interfaces | [CONTRACT.md](CONTRACT.md), [CODEOWNERS](CODEOWNERS), [deployment-view.md](architecture/deployment-view.md), [docker-compose.yml](../docker-compose.yml), [README.md](../README.md) | Done (static). Approval of the contract by all three engineers is not recorded in the repository. |
| S2 | Transaction scored and decision persisted locally | [compose.stubs.yml](../infrastructure/stubs/compose.stubs.yml), [stubs README](../infrastructure/stubs/README.md), [local-compose.md](runbooks/local-compose.md) | Pending E2/E3 deliverable. The path runs on E1 stubs only (fixed model `stub-0`); producer, inference API, schema and dataset are E2 deliverables. |
| S3 | Versioned app/model release deploys repeatably | [ci.yml](../.github/workflows/ci.yml), [gitops/README.md](../gitops/README.md), [gitops-release.md](runbooks/gitops-release.md), [deploy.md](runbooks/deploy.md) | Pending manual run (Kind, ArgoCD and a CI run). Real security gates and signing policy are Pending E2/E3 deliverable. |
| S4 | Drift detected; candidate evaluated without unsafe promotion | [alerts.md](observability/alerts.md), [ML lifecycle dashboard](../observability/grafana/dashboards/chronosml-ml-lifecycle.json), [scenario-2-progressive-model-rollout.md](runbooks/scenario-2-progressive-model-rollout.md) | Pending E2/E3 deliverable. Metrics backend, dashboards and alerts are Done (static). |
| S5 | Traffic spike scenario measured and scaling demonstrated | [load-tests.md](runbooks/load-tests.md), [chaos.md](runbooks/chaos.md), [scale.md](runbooks/scale.md), [scenario-3-predictive-scaling.md](runbooks/scenario-3-predictive-scaling.md) | Pending manual run. No latency or scaling measurement exists in the repository. |
| S6 | Three scenarios demonstrated; handover complete | This page, [demo.md](runbooks/demo.md), [evidence/README.md](evidence/README.md), [runbooks/README.md](runbooks/README.md) | Pending manual run for all three scenarios; scenarios 1 and 2 also Pending E2/E3 deliverable. The handover documents are Done (static). |

## Open items

### Architecture decisions still Proposed

All ADRs except ADR-0002 (Sealed Secrets, confirmed by E3 in T-068; the sealed files themselves are still pending a cluster) and ADR-0010 (Cosign mode, Accepted by E3 in T-067) have the status Proposed. The listed ADRs have not been accepted by their deciders.

| ADR | Title | Status |
|---|---|---|
| ADR-0001 | [Local cluster: Kind vs K3s](decisions/0001-local-cluster-kind-vs-k3s.md) | Proposed |
| ADR-0003 | [ML orchestration: Prefect vs Argo Workflows](decisions/0003-ml-orchestration-prefect-vs-argo-workflows.md) | Proposed |
| ADR-0004 | [Forecast model: ARIMA with baseline fallback (Prophet vs ARIMA)](decisions/0004-forecast-model-prophet-vs-arima.md) | Proposed |
| ADR-0005 | [Load generator: k6 vs Locust and traffic profile](decisions/0005-load-generator-k6-vs-locust.md) | Proposed |
| ADR-0006 | [Decision table retention](decisions/0006-decision-table-retention.md) | Proposed |
| ADR-0007 | [Fraud and drift thresholds](decisions/0007-fraud-and-drift-thresholds.md) | Proposed |
| ADR-0008 | [Image registry and GitHub repository URL](decisions/0008-image-registry-and-repository-url.md) | Proposed |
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

### Contract pull requests needed

- ADR-0011 (chaos test namespace `chronosml-test`): needs a pull request to `docs/CONTRACT.md` approved by all three engineers.
- ADR-0012 (alert evaluation with vmalert): needs a pull request to `docs/CONTRACT.md` approved by all three engineers.
- ADR-0017 (producer variables `PRODUCER_PROFILE` and `PRODUCER_RATE_SCHEDULE`): needs a pull request to `docs/CONTRACT.md` section 3 approved by all three engineers.
- ADR-0019 (env variables `VM_URL` and `CHRONOSML_PROMOTION_FREEZE` read by `security/policy/approve.py`): needs a pull request to `docs/CONTRACT.md` section 3 approved by all three engineers.
- ADR-0018 (drift metrics `chronosml_drift_*` and `chronosml_data_quality_alerts`, pushed by `mlops/drift`): needs a pull request to `docs/CONTRACT.md` section 4 approved by all three engineers; E1 then adds dashboard panels and alert rules.

### Missing Engineer 2 and Engineer 3 deliverables

- Engineer 2: `application/producer`, `application/inference-api` (XGBoost), `application/db/init.sql`, `data/` dataset, `models/` artifacts, `mlops/` retraining, MLflow and Prefect flows (drift detection exists since T-071 in `mlops/drift`), and the real forecaster. Stubs stand in for the producer, the inference API and the forecaster.
- Engineer 3: `security/` gates (Semgrep, Trivy, Cleanlab, ModelScan), signing policy. The Cosign mode is decided (ADR-0010, Accepted) and `security/ci/cosign-sign.sh` and `verify.sh` exist since T-067 (what is signed: [security/cosign/SIGNING.md](../security/cosign/SIGNING.md)); they have not run against real GitHub OIDC, and the `cosign-sign` and `verify` jobs of `ci.yml` still need `PUSH_IMAGE` in their environment (E1). The CI entrypoint convention is ADR-0013 (still Proposed; `security/ci/semgrep.sh`, `trivy.sh`, `secrets.sh`, `cosign-sign.sh` and `verify.sh` follow it, the Cleanlab and ModelScan gates are not delivered).

### Live evidence not yet captured

- No scenario, load test or chaos run has been executed on a real environment. All evidence templates in [evidence/README.md](evidence/README.md) are empty and measurement fields stay `TODO(measure)`.
- No GitHub Actions run, ArgoCD sync, Argo Rollouts canary, KEDA scaling event or Chaos Mesh experiment has been observed. The automated tests validate files only, plus live Docker tests of the stubs and the Compose path.
- The latency target (below 20 ms), the 5-minute forecast horizon and the x10 peak are demonstration objectives, not results.
