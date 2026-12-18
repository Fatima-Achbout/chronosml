# mlops/dvc

Owner: Engineer 2. DVC versioning of the default **synthetic** dataset, with MinIO (bucket `data`) as the remote. The data contains no real transactions or personal data.

## Files

| File | Role |
|---|---|
| `Dockerfile` | `python:3.12-slim-bookworm`, git, pinned `dvc[s3]` and numpy, `USER 10001`. Entrypoint `dvc`. |
| `requirements.txt` | Pinned `dvc[s3]`, `dvc-s3`, numpy. The numpy pin equals `tests/requirements-app.txt`, so the regenerated dataset and its DVC md5 are identical to the host's. |
| `version_dataset.sh` | Generate, `dvc add`, `dvc push`. Fails with a readable reason when credentials, DVC config or generator are missing. |

Repository files: `.dvc/config` (remote `minio` = `s3://data`, endpoint `http://localhost:9000`), `.dvc/.gitignore`, `.dvcignore`, `data/creditcard.csv.dvc` (pointer), `data/.gitignore`.

## Credentials

Never in `.dvc/config`. DVC reads `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` from the environment (dev placeholders in `.env.example`; MinIO root user and password are the same values). The bucket `data` must exist (created by the `minio-init` service of Compose or with `mc mb`).

## Commands from the host

Build the image once, and load the credentials (PowerShell: `Get-Content .env | ...`; bash below):

```bash
docker build -t chronosml-dvc:local mlops/dvc
set -a; . ./.env; set +a
```

With the Compose stack running (MinIO on `localhost:9000`) use the host network endpoint of `.dvc/config`. Linux: add `--network host`. Docker Desktop (Windows, macOS): override the endpoint to `host.docker.internal`:

```bash
D="docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -v $PWD:/repo chronosml-dvc:local"
$D remote modify --local minio endpointurl http://host.docker.internal:9000   # Docker Desktop only
docker run --rm --entrypoint bash -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -v "$PWD:/repo" chronosml-dvc:local /app/version_dataset.sh
```

Inside the Compose or Kubernetes network use the service name instead:

```bash
dvc remote modify --local minio endpointurl http://minio:9000
```

`--local` writes `.dvc/config.local`, which is gitignored. Use `docker run --network <compose network>` with that command when running the image against the Compose stack.

Restore the dataset on another machine (after `git clone`) with `dvc pull`:

```bash
$D pull           # dvc pull: downloads data/creditcard.csv from MinIO (checks the md5 of the pointer)
$D status         # "Data and pipelines are up to date."
```

Publish a new version: regenerate or change the file, then `version_dataset.sh` (it runs `dvc add data/creditcard.csv` and `dvc push`), and commit the changed `data/creditcard.csv.dvc`.

## data_version

`data_version` is the DVC md5 of the dataset, the `md5:` line of `data/creditcard.csv.dvc`. It identifies the exact bytes of the training data.

1. `version_dataset.sh` prints it (`data_version (DVC md5): ...`).
2. The training step reads it from the pointer file and writes it as `data_version` into the artifact `metadata.json` (CONTRACT section 7).
3. The same value is logged as the MLflow tag `data_version` of the run and of the registered model version, so a model version is traceable to the dataset in MinIO.

Steps 2 and 3 are wired by the training and MLflow tasks; this folder only provides the value.

## Notes

- The synthetic dataset is generated with `python data/generate_dataset.py --out data/creditcard.csv` (defaults: 100000 rows, seed 42). Because the generator is deterministic, the pointer md5 can be checked by regenerating the file.
- The image only contains DVC and numpy. The repository is mounted at `/repo`; the container runs as uid 10001, so the mounted folder must be writable by it.
- Tested by `tests/ml/test_t063_dvc.py` (the live part runs MinIO in a temporary Docker network).
