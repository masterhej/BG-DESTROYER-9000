# Release signing and protected environments

Unsigned local builds must remain possible. Signing, notarization, and stapling run
only in protected GitHub release environments with restricted secrets.

## GitHub environments

Create a `release` environment with:

- Required reviewers before deployment (at least one human)
- Branch restriction to version tags matching `v*.*.*`
- No secret inheritance from the default environment

## Required secrets

| Secret | Platform | Purpose |
| --- | --- | --- |
| `APPLE_CERTIFICATE` | macOS | Base64 `.p12` signing certificate |
| `APPLE_CERTIFICATE_PASSWORD` | macOS | Certificate export password |
| `APPLE_SIGNING_IDENTITY` | macOS | Keychain signing identity name |
| `APPLE_ID` | macOS | Notarization Apple ID |
| `APPLE_PASSWORD` | macOS | App-specific notarization password |
| `APPLE_TEAM_ID` | macOS | Developer team identifier |
| Windows Authenticode cert | Windows | Configure through `tauri.conf.json` / `certificateThumbprint` or `signCommand` once provisioned |

`GITHUB_TOKEN` remains the only token used for draft release uploads. Do not store
model weights, user images, or signing private keys in the repository.

## Workflow contract

`.github/workflows/release.yml` already:

- audits dependency licenses before packaging
- builds per-target artifacts through `tauri-action`
- builds labeled offline WebView2 Windows installers on Windows hosts
- uploads checksums and release-evidence tarballs

Completion requires:

1. Populate the protected `release` environment and map jobs to it:

```yaml
jobs:
  build:
    environment: release
```

2. Configure Windows Authenticode signing for NSIS/MSI outputs.
3. Verify Apple signing, hardened runtime, notarization, and stapling on both macOS
   targets.
4. Confirm unsigned `pnpm build` / `cargo build` still work locally without secrets.

Until signing secrets are provisioned, tag builds remain draft uploads without
enforced reviewer gates.

## Unsigned reproducibility gate

Run `scripts/reproducible-build/compare-unsigned-linux.sh` and
`scripts/reproducible-build/compare-unsigned-windows.ps1` before signing. Signed
bytes are intentionally non-reproducible; see `docs/reproducible-builds.md`.
