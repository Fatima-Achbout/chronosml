# ADR 0010: Cosign mode: keyless vs key pair

## Status

Accepted

## Decider

E3

## Contract reference

CONTRACT.md section 11 #10; section 9, jobs 7 and 8

## Context

CONTRACT section 9 has the cosign-sign and verify jobs. E3 sets the key or keyless setup. E1 wires the jobs. CI runs on GitHub Actions, which provides an OIDC identity to each job. Local and offline use (tests, a laptop without internet) cannot reach Fulcio or Rekor.

## Options considered

- Keyless signing with GitHub OIDC (Fulcio certificate, Rekor transparency log).
- Key pair (a private key kept in a secret, handled per ADR 0002).
- Both, selected by configuration.

## Decision

Both modes, selected by the environment variable `COSIGN_MODE`, implemented in `security/ci/cosign-sign.sh` and `security/ci/verify.sh`:

- `keyless` (default, used in CI): signing uses the GitHub OIDC token of the `cosign-sign` job (the only job with `id-token: write`). Verification pins the issuer `https://token.actions.githubusercontent.com` and a certificate identity regexp for `.github/workflows/ci.yml` of this repository on `refs/heads/main` (override with `CHRONOSML_SIGNER_IDENTITY_REGEXP`). The repository URL keeps the ADR-0008 placeholder `CHANGE_ME_OWNER` until the owner is known.
- `key` (local, offline and test use): `COSIGN_KEY` (private key file) and `COSIGN_PASSWORD` (from a secret) sign, `COSIGN_PUBLIC_KEY` verifies. Transparency log upload is disabled. Keys are generated per environment and never committed.

What is signed, what is not, where signatures live and where they are verified: `security/cosign/SIGNING.md`.

## Consequences

No signing key is stored in Git or in CI secrets for the CI path. Signatures made in key mode are not valid for the CI policy, and keyless signatures cannot be produced outside GitHub Actions. An empty input is only accepted when `PUSH_IMAGE` is explicitly `false` (pull requests push no images); otherwise the gates fail closed.

The job `.github/workflows/ci.yml` must expose `PUSH_IMAGE` to the `cosign-sign` and `verify` jobs (E1 wiring). The keyless path has not been run against real GitHub OIDC in this repository; it is validated by review of the commands only.

## How to change

E3 updates this ADR and `security/cosign/SIGNING.md`. Switching CI to key mode needs a secret handled per ADR 0002 and `COSIGN_MODE=key` in the workflow.
