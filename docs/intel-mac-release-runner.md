# Intel macOS legacy release runner

GitHub's hosted `macos-15-intel` image is the last public Intel macOS runner and
will retire. BG Destroyer 9000 must keep a separately labeled Intel CPU-only macOS
x64 release path after that retirement.

## Runner requirements

| Requirement | Value |
| --- | --- |
| Hardware | Intel Mac, macOS 14+ |
| Architecture | `x86_64` only (not Apple Silicon, not Universal 2) |
| Labels | `self-hosted`, `bg-destroyer-intel-mac`, `macOS`, `X64` |
| Xcode | Current stable toolchain capable of building ORT 1.28 from source |
| Network | Outbound HTTPS for dependency fetch during builds only |
| Secrets | Same Apple signing/notarization secrets as hosted release jobs |

## ORT build policy

Intel macOS packages must link ONNX Runtime 1.28 built from the pinned commit in
`scripts/build-ort-macos-intel.sh`. Do not rely on prebuilt Intel ORT binaries.

```bash
scripts/build-ort-macos-intel.sh "$RUNNER_TEMP/ort-build"
export ORT_LIB_LOCATION="$RUNNER_TEMP/ort-build/onnxruntime/build/MacOS/Release"
export ORT_LIB_PROFILE=Release
pnpm build -- --bundles app,dmg --target x86_64-apple-darwin
```

## Registration checklist

1. Install GitHub Actions runner software on the Intel Mac.
2. Register with repository labels `bg-destroyer-intel-mac`, `macOS`, `X64`.
3. Confirm `uname -m` reports `x86_64` on the runner host.
4. Run `.github/workflows/intel-mac-runner-smoke.yml` manually (`workflow_dispatch`).
5. Attach the workflow log and produced DMG SHA-256 to release QA evidence.

## Artifact labeling

Publish Intel builds as **legacy Intel CPU-only** support:

- Product remains `BG Destroyer 9000` with target triple `x86_64-apple-darwin`.
- Release notes must state Apple Silicon builds are separate and preferred.
- Do not ship Universal 2 binaries.

## Current status (2026-08-27)

- Hosted `macos-15-intel` remains configured in `.github/workflows/release.yml`.
- No self-hosted Intel runner is registered in this repository yet.
- Final completion requires a successful `intel-mac-runner-smoke` workflow on the
  registered host.
