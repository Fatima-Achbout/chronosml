# ChronosML threat model

Owner: Engineer 3 (DevSecOps / SecMLOps). Sprint 1 deliverable (project.txt section 17, tasks 1 and 4). Related: [POLICY.md](POLICY.md), [CHECKLIST.md](CHECKLIST.md), [VALIDATION_POINTS.md](VALIDATION_POINTS.md), [docs/CONTRACT.md](../docs/CONTRACT.md) sections 7 and 9.

ChronosML is a demonstration on SYNTHETIC, simulated transactions (data/generate_dataset.py). There are no real banking systems, payments or personal data. This model describes how the demo platform would resist the threats it is meant to show. It is not a certification and claims no real-world protection level. No measurement or scan result is recorded here: gate results come from real runs and are written to `reports/` or CI artifacts.

## Reading the control column

A control names the CONTRACT section 9 job (`semgrep`, `trivy`, `cleanlab`, `modelscan`, `cosign-sign`, `verify`, `deploy`, `test`, `build`) or the file that implements it. A path in backticks is either an existing path, or a planned path followed by `(planned T-0xx)`, where T-0xx is a task of `scripts/tasks.json`. Planned paths live under `application/`, `data/`, `models/`, `mlops/` or `security/`. Validation points VP-1 to VP-7 are defined in [VALIDATION_POINTS.md](VALIDATION_POINTS.md). A planned control is not yet in force. Gates fail closed (ADR-0013): a missing tool, input, report, signature or threshold blocks.

## Scope and assets

| Asset | Where it lives | Why it matters |
|---|---|---|
| Training data and DVC remote | `data/`, MinIO bucket `data` | Poisoned or mislabelled rows degrade the model (project.txt problem A). |
| Model artifacts | MLflow registry `chronosml-fraud`, MinIO bucket `mlflow`, `model.json`, `model.json.sha256`, `metadata.json`, `model.json.sig` | A tampered artifact changes every decision. Format rules are in CONTRACT section 7. |
| Container images | `ghcr.io` registry, built by the `build` job | Vulnerable or unsigned images run in the cluster. |
| Git repository and CI | GitHub branch `main`, `.github/workflows/ci.yml` | Anyone who changes the workflow or its actions controls the release path. |
| Secrets | `.env.example` placeholders, Sealed Secrets in `gitops/secrets/`, CI secrets | Leaked credentials give access to MinIO, PostgreSQL, MLflow and the registry. |
| Kafka topics | Redpanda topics for transactions and the dead-letter queue (CONTRACT section 1 and 5) | Forged or malformed events reach the model and the decisions table. |
| Decisions table | PostgreSQL `decisions` (CONTRACT section 6) | Audit trail of every score. Integrity and traceability (NF-04, NF-05). |
| Forecast signal | Metric `chronosml_forecast_requests_per_second{horizon="5m"}` read by KEDA | Drives pod count. A wrong value causes cost or starvation. |

## Trust boundaries

1. Contributor to repository: pull requests are untrusted until reviewed by the owner in `docs/CODEOWNERS` and until the nine CI jobs pass.
2. Repository to CI runner: workflow code, third-party actions and base images are pulled from outside and are untrusted until pinned.
3. CI to registry and GitOps: only images and models that passed the gates and carry a verified signature cross this boundary.
4. Data source to training: datasets from DVC or the producer are untrusted until schema, label and provenance checks pass.
5. Training to registry alias: a candidate model is untrusted until the gated pipeline moves `champion`.
6. Producer to Redpanda to inference API: events are untrusted input and are validated against the schema v1.
7. Forecaster to KEDA: the signal is untrusted until range, freshness and bounds are applied.
8. Cluster namespaces: workloads run with least privilege, user 10001, and only secret references.

## Threats

| ID | Threat | Asset | Entry point | Impact | Control | Gate/check | Owner | Test |
|---|---|---|---|---|---|---|---|---|
| TM-01 | Poisoned training data: flipped labels or injected rows shift the model | Training data and DVC remote | Dataset change in `data/`, DVC remote write, retraining input | Degraded or fooled model; missed fraud (project.txt problem A) | Schema check `data/schema.json`; Cleanlab label-issue check `security/cleanlab_check.py` (planned T-075) with threshold VP-2; provenance check `security/provenance/data_version.py` (planned T-092) for VP-3; schema validation VP-1 via `data/prepare.py`; promotion blocked, `champion` unchanged | `cleanlab` job, VP-1, VP-2, VP-3 | E3 (gate), E2 (dataset) | `tests/ml/test_t047_dataset.py`; poisoning scenario T-080 and T-093 |
| TM-02 | Vulnerable dependencies and base images | Container images | `requirements.txt`, Dockerfile base image, third-party images | Known CVE exploited in a running service | Trivy blocks CRITICAL/HIGH with a fix via `security/ci/trivy.sh` (planned T-061); pinned base and USER 10001 per `docs/conventions/dockerfile-guidelines.md`; Semgrep scan via `security/ci/semgrep.sh` (planned T-060) | `trivy` job, `semgrep` job | E3 (policy), E1 (job) | `tests/static/test_t015_dockerfile_policy.py`; gate tests T-061 |
| TM-03 | Exposed secrets in Git, images or logs | Secrets | Commit of a key, `.env`, image layer, log line | Unauthorised access to MinIO, PostgreSQL, registry | Dev placeholders only in `.env.example`; Sealed Secrets per ADR-0002 in `gitops/secrets/README.md`; secret scan `security/ci/secrets.sh` (planned T-062); handling in `docs/runbooks/secrets.md` | `test` job, secret scan T-062, `build` job | E3 | `tests/static/test_t021_secrets.py`; gate tests T-062 |
| TM-04 | Tampered or unsafe model artifact: pickle or joblib payload that runs code on load, or a swapped file | Model artifacts | MLflow upload, MinIO write, artifact download in the inference API | Remote code execution in the inference API or silently altered decisions | XGBoost JSON only (`models/artifact/chronosml_artifact.py`); ModelScan via `security/ci/modelscan.sh` (planned T-076) and format allow-list (VP-4); signing via `security/ci/cosign-sign.sh` (planned T-067); signature check via `security/ci/verify.sh` (planned T-067) (VP-6); checksum `model.json.sha256` | `modelscan` job, `cosign-sign` job, `verify` job, VP-4, VP-6 | E3 (gates), E2 (artifact format) | `tests/ml/test_t049_artifact.py`; rejected-candidate tests T-080 |
| TM-05 | Forged or malformed Kafka events | Kafka topics and decisions table | Any client able to publish to Redpanda; a faulty producer | Garbage or adversarial inputs scored and stored; consumer crash; skewed drift and metrics | Schema v1 validation `application/schemas/chronosml_schemas.py`, JSON schema `application/schemas/json/transaction-event.v1.schema.json`; invalid events go to the dead-letter queue and are not scored `application/inference-api/` (planned T-056); VP-1 shares the schema; Redpanda reachable only inside the platform network | `test` job, VP-1 | E2 (consumer, schema), E1 (network), E3 (review) | `tests/app/test_t048_schemas.py`; consumer tests T-056 |
| TM-06 | Forecast signal manipulation: inflated value forces scale-out abuse, deflated or missing value causes starvation | Forecast signal | Write access to the forecaster metric or VictoriaMetrics; stale or NaN value | Cost and resource exhaustion on a 16 GB host, or saturation before reaction | KEDA scaler bounds and stale-signal fallback `infrastructure/helm/chronosml-service/templates/scaledobject.yaml` (min and max replicas, freshness check); forecaster output validation `mlops/forecast/` (planned T-082); hostile-signal tests (planned T-086) | `deploy` job, `test` job | E1 (KEDA), E2 (forecaster), E3 (fallback review) | `tests/static/test_t034_keda.py`; fail-safe tests T-086 |
| TM-07 | Unauthorised promotion: moving alias `champion` to an unchecked or unsigned model, or during an incident | Model artifacts and registry alias | MLflow UI or API, a script run by hand, a compromised credential | Untrusted model serves all traffic; rule in CONTRACT section 7 broken | Alias moved only by the gated pipeline `security/promotion_policy.py` (planned T-077); evaluation against champion (VP-5); signature verified first (VP-6); promotion freeze (VP-7) via `security/ci/promotion-freeze.sh` (planned T-087); the `verify` job precedes `deploy` | `verify` job, `deploy` job, VP-5, VP-6, VP-7 | E3 (policy), E2 (evaluation) | `tests/ml/test_t050_training.py`; rejected-candidate tests T-080 |
| TM-08 | CI supply chain: unpinned actions and images, a modified workflow, a poisoned third-party action | Git repository and CI | Pull request changing `.github/workflows/ci.yml`, a moved action tag, a changed base image tag | Attacker code runs with CI secrets and signs or deploys artifacts | Branch rules and CODEOWNERS review in POLICY.md; workflow structure `.github/workflows/ci.yml` with gates called through `infrastructure/ci/run-gate.sh`; pin actions by commit SHA and images by digest in `security/ci/pin-check.sh` (planned T-069); missing gate script blocks (ADR-0013) | `test` job, `build` job, `trivy` job | E1 (workflow), E3 (policy) | `tests/static/test_t022_ci_workflow.py`; wiring tests T-069 |

## Residual risks

- The workflow in `.github/workflows/ci.yml` still references actions by version tag, not by commit SHA. TM-08 stays open until the pin check of T-069 is in place.
- Most gate scripts are planned. Until each planned task is merged, the matching control is a rule on paper. The fail-closed rule means a missing gate script blocks, it does not pass.
- Cleanlab detects label noise and some poisoning. A subtle poisoning that stays under the threshold, or a clean-label attack, is not detected. The threshold is calibrated on synthetic data only and may not transfer.
- ModelScan reduces the risk of unsafe formats. It does not prove the model behaves correctly. Evaluation (VP-5) checks the metrics on one test set only.
- Cosign proves who signed and that the bytes are unchanged. It does not prove the signed content is good. A compromised signing key or CI identity defeats VP-6 (mode is open in ADR-0010).
- Branch protection and owner review rely on GitHub settings and on the real team handles replacing the placeholders in `docs/CODEOWNERS`. These cannot be checked from the repository.
- Redpanda has no authentication in the local demo. TM-05 is mitigated by network isolation and validation only.
- The forecast bounds limit the damage of a bad signal but a signal inside the bounds can still cause a wrong replica count within that range.
- Dev placeholder credentials in `.env.example` are public by design. Anyone who reuses them outside the demo is exposed.
- Reports and thresholds are accepted exceptions only through the process in [POLICY.md](POLICY.md); an approved exception is a known and temporary residual risk.
