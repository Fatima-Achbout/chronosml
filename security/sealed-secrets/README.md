# Sealed Secrets verification

Owner: Engineer 3. Confirms ADR-0002.

- [POLICY.md](POLICY.md): scope, who may seal, expected SealedSecret per namespace, controller key backup and rotation, residual risk.
- `check_sealed.py`: static check of every manifest under `gitops/` (PyYAML only).

```bash
python security/sealed-secrets/check_sealed.py
```

Exit 0: pass (missing sealed files are printed as `PENDING: seal with the cluster key` while `gitops/secrets/` only holds its README). Exit 1: plaintext or policy violation, each with its file and reason (values are never printed). Exit 2: input missing (fail closed).

Test: `python -m pytest tests/security/test_t068_sealed_secrets.py`.
