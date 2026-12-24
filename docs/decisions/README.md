# Decision log

Open decisions from project.txt section 9 and CONTRACT.md section 11, plus E1 assumptions. Each ADR restates facts from those documents and marks E1 proposals. Status values: Proposed, Accepted, Superseded. Nothing here changes CONTRACT.md; changes to the contract need a PR approved by all three engineers.

| ID | Title | Status | Decider | Contract ref |
|---|---|---|---|---|
| 0001 | [Local cluster: Kind vs K3s](0001-local-cluster-kind-vs-k3s.md) | Proposed | E1 | section 11 #1; project.txt section 9 |
| 0002 | [Secrets: Sealed Secrets vs Vault](0002-secrets-sealed-secrets-vs-vault.md) | Accepted | E1 + E3 | section 11 #2; section 3 |
| 0003 | [ML orchestration: Prefect vs Argo Workflows](0003-ml-orchestration-prefect-vs-argo-workflows.md) | Proposed | E2 | section 11 #3; section 1 (prefect, port 4200) |
| 0004 | [Forecast model: ARIMA with baseline fallback (Prophet vs ARIMA)](0004-forecast-model-prophet-vs-arima.md) | Proposed | E2 | section 11 #4; section 4 |
| 0005 | [Load generator: k6 vs Locust and traffic profile](0005-load-generator-k6-vs-locust.md) | Proposed | E1 | section 11 #5; section 4; project.txt sections 5 and 11 |
| 0006 | [Decision table retention](0006-decision-table-retention.md) | Proposed | All | section 11 #6; section 6 |
| 0007 | [Fraud and drift thresholds](0007-fraud-and-drift-thresholds.md) | Proposed | E2 | section 11 #7; section 2 |
| 0008 | [Image registry and GitHub repository URL](0008-image-registry-and-repository-url.md) | Accepted | E1 | section 11 #8; section 9 |
| 0009 | [Target environment](0009-target-environment.md) | Proposed | All | section 11 #9; project.txt section 9 |
| 0010 | [Cosign mode: keyless vs key pair](0010-cosign-mode.md) | Accepted | E3 | section 11 #10; section 9, jobs 7 and 8 |
| 0011 | [Dedicated chaos test namespace chronosml-test](0011-chaos-test-namespace.md) | Proposed | E1 (contract PR required) | section 8 rule 8; project.txt section 11 |
| 0012 | [Alert evaluation with vmalert](0012-alert-evaluation-vmalert.md) | Proposed | E1 (contract PR required) | section 1; project.txt section 8 sprint 4 |
| 0013 | [CI security gate entrypoint convention](0013-ci-security-gate-entrypoint.md) | Proposed | E3 to confirm | section 9; project.txt NF-03 |
| 0014 | [Metrics retention period for VictoriaMetrics](0014-metrics-retention-victoriametrics.md) | Proposed | E1 | section 4; section 8 |
| 0015 | [Kubernetes canary analysis thresholds](0015-canary-analysis-thresholds.md) | Proposed | E1 + E2 | section 2; section 9 job 9; project.txt section 11 |
| 0016 | [Model promotion tag and alias conventions](0016-model-promotion-conventions.md) | Proposed | E2 (gate tags with E3) | section 7; project.txt section 14 sprint 3 |
| 0017 | [Producer traffic profile and rate schedule variables](0017-producer-traffic-profile.md) | Proposed | E2 (contract PR required) | section 3; section 5; project.txt section 5 scenarios 1 and 2 |
| 0018 | [ML lifecycle metrics pushed by the drift monitor](0018-ml-lifecycle-metrics.md) | Proposed | E2 with E1 (contract PR required) | section 4; project.txt section 14 sprint 4 |
| 0019 | [Promotion freeze during an incident](0019-promotion-freeze-during-incident.md) | Proposed | E3 with E2 | section 3; section 7; project.txt section 17 sprint 5 |
| 0020 | [Container CPU and memory metrics from cAdvisor](0020-container-resource-metrics.md) | Proposed | E1 (contract PR required) | section 4; section 8 |
| 0021 | [Web console](0021-web-console.md) | Proposed | All (contract PR required) | sections 1, 3 and 8 |

Each ADR file is named NNNN-<slug>.md and has the headings: Status, Decider, Contract reference, Context, Options considered, Decision, Consequences, How to change.
