# Secrets with SOPS + age

Secret files are encrypted with [SOPS](https://getsops.io/) using [age](https://age-encryption.org/) recipients defined in `../.sops.yaml`. Files matching `*.enc.yaml`, `*.enc.yml`, `*.enc.json`, or `*.enc.env` are encrypted to all three recipients. Private keys are never committed.

## Recipients

| Recipient | Private key location | Purpose |
|---|---|---|
| Workstation | `~/.config/sops/age/keys.txt` (mode `600`) on the operator Mac | Day-to-day editing and local deploys |
| Deploy | GitHub Actions repository secret `SOPS_AGE_KEY` | Automation and CI |
| Recovery | Bitwarden secure note `cheapchop SOPS age recovery key` | Break-glass if both workstation and CI keys are unavailable |

Public-key fingerprints (first 16 hex characters of SHA-256 of the recipient key):

- Workstation: `d3fdc29dea778bb8`
- Deploy: `a5f26a066d53fc5e`
- Recovery: `0e7ff3f3ac57328a`

The recipient model is **OR**, not threshold: any one private key decrypts everything encrypted to the recipient set. Redundancy protects against losing a key; it does not protect against a single key being compromised.

## Usage

Create or open an encrypted file for editing (SOPS launches `$EDITOR` and writes ciphertext back):

```sh
mkdir -p secrets
sops secrets/example.enc.yaml
```

Encrypt an existing plaintext file in place, then remove any plaintext copy:

```sh
sops --encrypt --in-place secrets/example.enc.yaml
```

Decrypt to stdout:

```sh
sops --decrypt secrets/example.enc.yaml
```

Use a specific identity file:

```sh
SOPS_AGE_KEY_FILE=/path/to/key.txt sops --decrypt secrets/example.enc.yaml
```

In GitHub Actions, pass the repository secret contents as `SOPS_AGE_KEY` (no file needed):

```yaml
env:
  SOPS_AGE_KEY: ${{ secrets.SOPS_AGE_KEY }}
run: sops --decrypt secrets/example.enc.yaml > /tmp/example.yaml
```

## Recovery drill

Verify the recovery note in Bitwarden decrypts a file without touching the workstation or CI keys:

```sh
SOPS_AGE_KEY_FILE=/path/to/extracted-recovery.key sops --decrypt secrets/example.enc.yaml
```

Each recovery test should use a throwaway copy of the extracted key and remove it afterwards.

## Rotation

If a recipient key is lost, add its replacement to `.sops.yaml`, run `sops updatekeys` on every encrypted file, and commit the re-encrypted files. If a recipient key is compromised:

1. Remove the compromised public key from `.sops.yaml` and add its replacement.
2. Run `sops updatekeys` on every encrypted file so future ciphertext no longer wraps the data key for it.
3. **Rotate the underlying secrets too.** Old git history still contains ciphertext encrypted to the old key, and `updatekeys` reuses the same data key.
4. Record the new recipient fingerprint here and update the key's storage location.
