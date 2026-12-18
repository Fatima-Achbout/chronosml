# ChronosML minimum security rules

Owner: Engineer 3 (DevSecOps / SecMLOps). Sprint 1 deliverable (project.txt section 17, task 2). These are the minimum rules. Gates that enforce them are delivered by later tasks (see [THREAT_MODEL.md](THREAT_MODEL.md)). ChronosML is a demonstration on SYNTHETIC data and is not a certified system.

Gates fail closed (ADR-0013): a missing tool, input, report, signature or threshold gives a non-zero exit with a readable reason. Exit 0 only on an explicit pass. A failed critical check stops the release and keeps the last validated version running.

## 1. Branch rules

- `main` is protected. Changes arrive only by pull request.
- Each pull request needs a review by the owner of the changed folder, as declared in `docs/CODEOWNERS`. Changes to `docs/CONTRACT.md` need all three engineers.
- The required status checks are the nine jobs of CONTRACT section 9, in this order: `test`, `semgrep`, `build`, `trivy`, `cleanlab`, `modelscan`, `cosign-sign`, `verify`, `deploy`. Jobs `cleanlab` and `modelscan` run only when data or model files change or in the retraining pipeline. When they are not triggered they must still report a status, and a missing status counts as failed.
- No force push to `main`, no branch deletion of `main`, no bypass for administrators.
- Commits do not contain secrets (section 2). A pull request that adds one is rejected and the secret is rotated.

## 2. Secrets

- No secret in Git, in an image layer or in a log line. This covers passwords, tokens, private keys and `.env` files.
- Only the dev placeholders of `.env.example` and CONTRACT section 3 may be committed. They are public and used for the local demo only.
- Kubernetes secrets are stored as Sealed Secrets (ADR-0002, `gitops/secrets/README.md`). Plain `Secret` manifests with real values are not committed.
- Keys and fake secrets needed by tests are generated at test time in a temporary folder, never committed.
- Rotation: any secret that is exposed is rotated at once. Non-placeholder secrets are rotated at least when a team member leaves and at each final handover. The rotation is recorded in the pull request, without the value.
- Logs never print secret values. Services log references and names only.

## 3. Images

- Base images are pinned (version tag now, digest when `build` pins it) and never `:latest`.
- The container runs as `USER 10001`, not root (`docs/conventions/dockerfile-guidelines.md`).
- Trivy (`trivy` job) blocks on CRITICAL and HIGH vulnerabilities that have a fix. Unfixed findings are reported and reviewed but do not block.
- Images are signed by digest by `cosign-sign`, never by mutable tag.
- Only verified digests are deployed: the `verify` job must pass before `deploy` updates `gitops/`.

## 4. Model release

- Format: XGBoost native JSON (`model.json`) only. Pickle and joblib are forbidden (CONTRACT section 7).
- ModelScan passes (`modelscan` job) and the file format is on the allow-list (VP-4).
- Cleanlab passes on the training data (`cleanlab` job, VP-2). Dataset schema and provenance also pass (VP-1, VP-3).
- Evaluation criteria are met against the current champion on the same test set (VP-5). The thresholds are set before promotion is automated and live in the ADRs (ADR-0007).
- A Cosign signature exists and verifies (VP-6). The signature is stored next to the artifact as `model.json.sig`.
- The MLflow alias `champion` of `chronosml-fraud` is moved only by the gated pipeline, never by hand.
- The previous champion stays active on any failure of any check (CONTRACT section 7, failure rule).
- Promotion is frozen during an incident (VP-7).

## 5. Severity definitions

| Severity | Meaning | Action |
|---|---|---|
| CRITICAL | Remote code execution, exposed secret, unsafe model format, signature failure, or label-issue ratio above the Cleanlab threshold | Blocks the release. No exception without approval. |
| HIGH | Exploitable weakness with a fix available, or a failed evaluation criterion | Blocks the release when a fix exists. |
| MEDIUM | Weakness with limited impact or no fix | Reported. Fixed in the next sprint. Does not block. |
| LOW | Hardening or style finding | Reported. Does not block. |

Semgrep severity ERROR maps to blocking, as in CONTRACT section 9. The Semgrep rule set and critical-finding definition are delivered by T-052.

## 6. Exception process

A blocking finding may be accepted only through an exception entry in the exception file of the gate (for Trivy, `.trivyignore`, see T-061). Each entry has:

- the finding identifier (for example the CVE or rule id),
- an owner (a named engineer or team in `docs/CODEOWNERS`),
- a justification (why it is not exploitable here or why it cannot be fixed now),
- an expiry date, at most 90 days ahead.

The entry is approved by Engineer 3 in the pull request. An expired entry no longer applies, so the gate blocks again. Exceptions are never allowed for exposed secrets, unsafe model formats or signature failures. The list of active exceptions is reviewed at each sprint end.
