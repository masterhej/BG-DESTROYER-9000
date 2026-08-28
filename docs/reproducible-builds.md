# Reproducible unsigned builds

Release engineering compares unsigned artifacts across two clean builders before
signing. Signed installers are expected to differ because packaging embeds
signing metadata.

## Unsigned comparison scope

`scripts/reproducible-build/compare-unsigned-linux.sh` builds
`bg-destroyer-desktop` twice with:

- `SOURCE_DATE_EPOCH=946684800`
- `TZ=UTC`
- `LANG=C.UTF-8`
- separate `CARGO_TARGET_DIR` trees

It writes `dist/reproducible-build/linux-x64-unsigned-binary.json` and exits
non-zero when the release executables differ.

On 2026-08-27, two clean Linux x64 release builds produced the same SHA-256:
`a9aa57ef921aa838ccf25b9241d0076230f34637a3fcd31f058fba50c07ceab1`. A repeat
probe on 2026-08-28 after packaged-smoke changes produced
`bc18abcc8f3e57f2a59f20fcc8fd27a0113bccadab00d0002168cf91b4f1feb6`; a third probe on
2026-08-28 after golden-corpus smoke wiring produced
`f5e5d5051d92fa19e8f4046a07c2295cbd2c0dcf0b9cb3481f133b87118dec68`; a fourth probe on
2026-08-28 after TypeScript/formatting fixes matched
`6baf2395d799a0c2b52c8fadfc8b0d0a5ec7b951867427c29803564714b89795`. Hash drift
across application revisions is expected while the two-builder comparison must
still match within one revision.

`scripts/reproducible-build/compare-unsigned-windows.ps1` performs the same
comparison for `bg-destroyer-desktop.exe` and writes
`dist/reproducible-build/windows-x64-unsigned-binary.json`.

`scripts/reproducible-build/compare-unsigned-macos.sh` performs the same
comparison on macOS and writes `dist/reproducible-build/macos-unsigned-binary.json`.
CI job `reproducible-macos` runs it on `macos-15`.

## Intentionally non-reproducible final packages

These release bytes are allowed to differ across builders even when the unsigned
core is identical:

| Target | Artifact | Non-reproducible bytes |
| --- | --- | --- |
| Windows x64 | NSIS/MSI | Authenticode signature, timestamp countersignatures, installer metadata |
| macOS arm64 / x64 | `.app`/DMG | Apple Developer ID signature, hardened-runtime entitlements, notarization ticket, stapling |
| Linux x64 | `.deb`/RPM/AppImage | package build timestamps, maintainer scripts, AppImage runtime metadata, optional signing |

Unsigned local builds must remain possible. Protected release environments apply
signing only after the unsigned reproducibility check passes.
