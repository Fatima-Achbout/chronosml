# security/trivy

Owner: Engineer 3. Trivy policy of the CI gate `trivy` (CONTRACT section 9 job 4, ADR-0013, T-061). The entrypoint is [../ci/trivy.sh](../ci/trivy.sh); CI runs `bash infrastructure/ci/run-gate.sh trivy <image-ref>`.

Files:

- `trivy.yaml`: severity `CRITICAL,HIGH`, `ignore-unfixed: true`, `exit-code: 1`, filesystem scanners `vuln,secret`.
- `.trivyignore`: the exceptions (none today). Format below.

## What blocks

- Image scans (`trivy.sh <image-ref>`, `trivy.sh --input <image.tar>`): any CRITICAL or HIGH vulnerability that has a fixed version. Only the vulnerability scanner runs on images.
- Filesystem scans (`trivy.sh --fs <dir>`): the same vulnerabilities in dependency files (for example `requirements.txt`), and any secret found by Trivy's secret scanner, whatever its severity.
- An invalid or expired `.trivyignore` entry, a missing `trivy` binary, a missing input or a missing report. These fail closed (exit 1 for a bad exception, exit 2 when the gate cannot run).

## What is reported only

- MEDIUM and LOW vulnerabilities, and vulnerabilities without a fixed version. They never change the exit code. `reports/trivy/trivy-full.txt` lists every severity, unfixed included, for the review.
- Gate output: `reports/trivy/trivy.json` (gating scan), `reports/trivy/trivy.txt` (table of the same scan) and `reports/trivy/report.txt` (written by `run-gate.sh`). The CI job uploads `reports/trivy/` as the artifact `report-trivy-<service>`.

## Vulnerability database update and caching

Trivy downloads its vulnerability database (about tens of MB) at the start of every scan, so CI needs network access to the Trivy DB registry. Trivy keeps the database in its cache directory (`TRIVY_CACHE_DIR`) and only refreshes it when it is older than its update interval. To reuse it between runs, persist the cache directory (for example with `actions/cache`). Offline runs need `TRIVY_SKIP_DB_UPDATE=true` and an already populated cache. If the database cannot be downloaded and no cache exists, the scan produces no report and the gate exits 2: it never passes without a database.

The tests cache the database in the named Docker volume `chronosml-test-trivy-cache`, mounted on `/cache` of the image built from `security/ci/images/trivy`. The tests download the database into it once (a failed download fails the tests) and then scan offline. The volume is kept on purpose between runs. Remove it with `docker volume rm chronosml-test-trivy-cache` to force a fresh download.

## Exceptions (`.trivyignore`)

One vulnerability or rule id per line. The line directly above each entry must be:

```
# owner=<name> justification=<text> expires=YYYY-MM-DD
CVE-YYYY-NNNN
```

`trivy.sh` validates the file before scanning and exits 1 when an entry has no such comment, no owner, an empty justification, an invalid date, or an expiry date before today (an exception is valid through its expiry date). Other comment lines and blank lines are allowed, but a blank line between the comment and the entry breaks the pairing.

### Approval

1. Fix first: update the dependency pin or the base image. An exception is the last resort, for example when no fix is usable and the vulnerable code path is not reachable.
2. The requester opens a pull request that adds the entry with the owner, a specific justification (why it is not exploitable here, what the follow-up is) and an expiry date at most 90 days ahead.
3. Engineer 3 (security policy owner) approves it in review; no blanket ignores and no ignoring of whole severities.
4. Expired entries block the gate. Renewing needs a new review with an updated justification; otherwise remove the entry.

### Review cadence

- Every sprint, Engineer 3 reviews `reports/trivy/trivy-full.txt` (MEDIUM/LOW, unfixed) and the open exceptions.
- At least every 30 days, and whenever the gate fails on a new CVE, re-triage: bump the pins in `application/*/requirements.txt` and the base images, then remove exceptions that are no longer needed.

## Tests depend on date and CVE database

`tests/security/test_t061_trivy_gate.py` includes tests that require 'the image scan exits 0' (the built producer and inference-api images) and 'the exception has not expired' (a justified exception suppressing a finding). These tests depend on the current date and the CVE database: a CVE published after the last pin update, or an exception reaching its expiry date, makes them fail. They will start failing over time. This is intended: re-triage, update the pins or the base image, or renew a justified exception. Never fix such a failure with a blanket ignore.
