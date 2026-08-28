# Windows WebView2 policy

BG Destroyer 9000 uses the operating-system webview through Tauri 2. On Windows
10/11 x64 the shell requires Microsoft Edge WebView2. The project ships two
distinct installer families so users can choose download size versus offline
installability.

## Default installers (online bootstrapper)

**Artifacts:** `BG Destroyer 9000_*_x64-setup.exe` (NSIS) and
`BG Destroyer 9000_*_x64_en-US.msi` (WiX/MSI)

**Policy:** `downloadBootstrapper`

- Smallest installer footprint (no embedded runtime).
- If WebView2 is missing, the installer downloads and runs Microsoft's
  bootstrapper. This requires outbound HTTPS during installation only.
- After installation, the application itself does not require network access for
  normal image processing. Model download remains a separate, user-initiated
  first-use action.
- Configured in `apps/desktop/src-tauri/tauri.windows.conf.json`, merged
  automatically on Windows builds.

This is the default Windows release artifact published from tag builds and CI
`native-shell` Windows jobs.

## Full-offline installer (embedded runtime)

**Artifacts:** `BG Destroyer 9000 (Offline WebView2)_*_x64-setup.exe` and matching
MSI, built with `pnpm build:windows:offline`.

**Policy:** `offlineInstaller`

- Embeds Microsoft's offline WebView2 installer (~127 MiB additional size).
- Labeled separately in `productName` so users can distinguish it from the lean
  default installer.
- Does not require network during installation when WebView2 is absent.
- Configured in `apps/desktop/src-tauri/tauri.windows.offline.conf.json` and
  merged through `pnpm build:windows:offline`.

Do not replace the default online-bootstrapper installer with the offline build.
Both must remain available; the offline variant is opt-in by artifact name.

## Explicitly rejected modes

| Mode | Reason |
| --- | --- |
| `skip` | Leaves machines without WebView2 unable to launch the UI. |
| `fixedVersion` | Pins a vendored runtime revision and duplicates Microsoft's servicing channel. |
| Silent default-to-offline | Violates the lean-installer default in `docs/research.md`. |

## Build commands

```bash
# Default Windows NSIS + MSI (online bootstrapper when needed)
pnpm build -- --bundles nsis,msi

# Labeled offline WebView2 installer family
pnpm build:windows:offline
```

## Clean VM verification checklist

Run on a fresh Windows 10 and Windows 11 x64 VM without a preinstalled
WebView2 runtime. Record OS build, installer SHA-256, and pass/fail for each row.

| Step | Online bootstrapper installer | Offline WebView2 installer |
| --- | --- | --- |
| Copy installer to VM | yes | yes |
| Disconnect network before install | no (bootstrapper needs HTTPS) | yes |
| Install completes | pass | pass |
| Application launches to main window | pass | pass |
| No unexpected startup network sockets before user action | pass | pass |
| Uninstall removes application | pass | pass |

Automated helper: `scripts/packaged-smoke/windows-webview2-policy.ps1`

Evidence from these runs belongs in release QA notes; they are required before
calling the Windows release path stable.

## References

- Tauri Windows installer guide: <https://v2.tauri.app/distribute/windows-installer/>
- Product packaging notes: `docs/research.md` (Release matrix and platform constraints)
