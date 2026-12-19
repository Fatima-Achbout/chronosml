# security/modelscan

Owner: Engineer 3. ModelScan gate for CONTRACT section 7 (pickle and joblib are forbidden) and section 9 job 6, validation point VP-4. Entrypoint: [`../ci/modelscan.sh`](../ci/modelscan.sh), run with `bash infrastructure/ci/run-gate.sh modelscan [--model] [<model_dir> ...]` from the repository root (ADR-0013).

## Files

| File | Purpose |
|---|---|
| `modelscan_policy.py` | Standard-library decision logic called by `modelscan.sh`: format allow-list, reading the modelscan JSON, `result.txt` and `summary.json`. |
| `chronosml_artifact.py` | Vendored copy of `models/artifact/chronosml_artifact.py` (identical content, checked by `tests/security/test_t076_modelscan.py`; update it whenever the source changes). |
| `Dockerfile`, `requirements.txt`, `.dockerignore` | Image `python:3.12-slim-bookworm` with the pinned modelscan `0.8.1` and its pinned dependencies, `USER 10001`. |

## What the gate checks

Model directories: the arguments (the `--model <dir>` form of `mlops/pipeline` is accepted), else the environment variable `MODEL_DIR`, else `tests/fixtures/model`. The default fixture is for CI runs that have no candidate model; the gate prints that it is checking the fixture. A missing directory exits 2.

1. Format allow-list (`verify_artifact` of the vendored module). Only `model.json`, `model.json.sha256`, `metadata.json` and the signature files (`model.json.sig`, `.bundle`, `.pem`) may exist. Any other file, any forbidden extension (`.pkl`, `.pickle`, `.joblib`, `.dill`, `.pt`, `.h5` and the others of CONTRACT section 7) or a sub-directory blocks. `model.json` must be a JSON object with the XGBoost `learner` key, its sha256 must equal `model.json.sha256`, and `metadata.json` must have the contract keys.
2. `modelscan -p <dir> -r json -o reports/modelscan/modelscan-<n>.json`, always run, so that the report names an unsafe global even when check 1 already blocks.

Both checks are independent: either one blocks. The model files are only read as bytes and JSON and are never unpickled or executed.

## Policy and severities

| Finding | Decision |
|---|---|
| modelscan issue with severity `CRITICAL`, `HIGH` or `MEDIUM` | blocks |
| issue with an unknown severity | blocks (fail closed) |
| issue with severity `LOW` | listed in the report, does not block |
| any entry in the `errors` list of the modelscan report (unreadable file, missing optional dependency) | blocks, even when modelscan exits 3 |
| format allow-list violation, sha256 mismatch, invalid `metadata.json` | blocks |
| modelscan exit code that contradicts its report (for example exit 0 with an issue) | blocks |
| "No supported files" (modelscan exit 3, nothing scanned, no error) | passes only when check 1 passed and `model.json` parses as XGBoost JSON |
| modelscan not installed, no python, no readable JSON report, exit code 4 or an unknown code, missing directory | cannot decide: exit 2 |

modelscan 0.8.1 uses its built-in settings (no `modelscan-settings.toml`). Its default scanners cover pickle, joblib, dill, numpy and Keras/TensorFlow/H5 files. The H5, Keras and TensorFlow scanners need optional extras that the image does not install: such a file is reported as a `DEPENDENCY` error, which blocks (and the allow-list forbids those extensions anyway).

## Exit codes

modelscan 0.8.1 (verified by running it in the image, see `test_live_modelscan_exit_codes_match_the_documented_mapping`):

| modelscan exit | Meaning | Gate |
|---|---|---|
| `0` | files scanned, no issue | pass when check 1 passed and the report is consistent |
| `1` | issues found | decided by severity (above) |
| `2` | scan errors while some file was scanned | blocks (exit 1) |
| `3` | no supported files (also returned for a missing path, and when the only scanned files raised errors) | pass only as described above, else blocks |
| `4` | usage error (unknown option) | cannot decide (exit 2) |

Gate exit codes:

| Gate exit | Meaning |
|---|---|
| `0` | every directory passed: `RESULT: PASSED` |
| `1` | blocked: `RESULT: BLOCKED (<reason>)` |
| `2` | the gate cannot run or decide (fail closed): `RESULT: BLOCKED (<reason>)` |

Exit codes of modelscan are not used on their own: the gate parses the JSON report, because modelscan returns 3 both for "nothing to scan" and for "only errors".

## Reports

Written under `reports/modelscan/` (gitignored), removed at the start of every run so a stale result is never read:

- `result.txt`: readable report (the gate output without its first status line); the last line is `RESULT: PASSED` or `RESULT: BLOCKED (<reason>)`. `run-gate.sh` also tees the output to `report.txt`.
- `summary.json`: `gate`, `result` (`PASSED` or `BLOCKED`), `reason`, `exit_code`, `modelscan_version`, `model_sha256` and `models[]` (per directory: result, reasons, `model_sha256`, modelscan exit code, issue counts, format problems). `model_sha256` is the sha256 computed from the bytes of `model.json` when exactly one directory was scanned (null for several directories or when `model.json` is missing). The promotion policy (`security/policy/approve.py`, T-077) compares it with the sha256 of the model it approves, so a scan result cannot be reused for another model.
- `modelscan-<n>.json` and `modelscan-<n>.log`: raw modelscan output per directory.

## Run it

```bash
docker build -t chronosml-modelscan security/modelscan
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash chronosml-modelscan \
  infrastructure/ci/run-gate.sh modelscan --model <dir>
```

`tests/security/test_t076_modelscan.py` generates an inert malicious pickle at test time in a temporary directory: an object whose `__reduce__` returns `(os.system, ('echo inert-test-payload',))` serialised with `pickle.dumps`. It is never unpickled and never committed. On Windows the global is recorded as `nt.system`, on Linux as `posix.system`.

modelscan reduces the risk of unsafe model formats. It does not prove that the model behaves correctly (VP-5 evaluates it) and it is not a certification.
