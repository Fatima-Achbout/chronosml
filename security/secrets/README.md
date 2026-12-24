# security/secrets

Owner: Engineer 3. `check_secrets.py` (standard library only) is the secret scanning gate of T-062 (NF-03). The inventory of the secrets is in [../SECRETS.md](../SECRETS.md). The gate entrypoint is [../ci/secrets.sh](../ci/secrets.sh).

```bash
python security/secrets/check_secrets.py [--root DIR]
python security/secrets/check_secrets.py --image <ref>
bash infrastructure/ci/run-gate.sh secrets [--image <ref>]
```

## Repository scan

The files are the output of `git ls-files`. When the root is not the top of a git work tree, or git is not installed (for example in the pinned python image), the scanner walks the files instead, skipping `.git`, `reports`, `.terraform`, `node_modules` and `__pycache__`. A directory that holds only tracked files (such as the test copy) is scanned in full. Binary files and files over 2 MB are skipped.

| Rule | Finding |
|---|---|
| `private-key` | A private key block in any text file. |
| `aws-key-id` | An AWS access key id pattern. |
| `high-entropy` | A literal of at least 20 characters, with letters and digits and a Shannon entropy of at least 3.5 bits per character, assigned to a key whose name contains secret, password, token, api key, access key or private key. References (`${...}`, `{{...}}`, `$(...)`), URLs, absolute paths, code expressions and phrase-like sentinel values are not literals. |
| `k8s-secret` | A Kubernetes `Secret` with `data` or `stringData` (YAML, templates, JSON). A `SealedSecret` is allowed: its values in `encryptedData` are skipped only when they have the kubeseal ciphertext format. |
| `env-file` | A tracked `.env` file other than `.env.example`. |
| `contract-value` | A value of `POSTGRES_USER`, `POSTGRES_PASSWORD`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` or `GRAFANA_ADMIN_PASSWORD` that differs from the `.env.example` placeholder, in Compose files (`*compose*.yml`), `infrastructure/helm/`, `gitops/` and Dockerfiles. Interpolations and Helm expressions are fine. A default inside `${VAR:-default}` is checked like a literal. |

## Image scan

`--image <ref>` needs Docker and a local image. It reports `image-env` for a secret-named variable with a value in `Config.Env`, and `image-history` for a secret-named `KEY=value` assignment (`ENV`, `ARG`, `RUN`) in `docker history --no-trunc`. Private key blocks and AWS key ids in the history text are also reported (`private-key`, `aws-key-id`). Names ending in `_FILE`, `_PATH`, `_DIR`, `_URL` or `_URI` are ignored.

## Report and exit codes

One `FINDING <file>:<line>: [<rule>] <message>` line per finding, then a `PASS` or `BLOCKED` summary. The report names files, lines and keys. It never prints a secret value.

| Exit | Meaning |
|---|---|
| 0 | clean (exit 0 only on an explicit `PASS`) |
| 1 | at least one finding |
| 2 | error: unreadable root, no Docker or unknown image in `--image` mode, bad usage |

`ci/secrets.sh` returns 2 as well when python or the scanner is missing (fail closed).

## Limits

The scan finds common patterns, not every possible secret. A low-entropy password in an unrelated key name is not detected. A false positive is fixed by using a reference instead of a literal; exceptions are not supported on purpose.

Tests: `python -m pytest tests/security/test_t062_secrets.py`.
