<div align="center">

<img src="BGDESTROYER9000_LOGO.png" alt="BG Destroyer 9000" width="180" />

# BG DESTROYER 9000

**Fast, private, 100% local desktop background removal, format conversion, and batch image resizing — built in Rust + Tauri 2 + ONNX Runtime.**

[![License: AGPL v3](https://img.shields.io/badge/License-GNU%20AGPLv3-ff6618.svg?style=for-the-badge)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platforms-Linux%20%7C%20macOS%20ARM64%20%7C%20Windows%20x64-21beff.svg?style=for-the-badge)](https://github.com/masterhej/BG-DESTROYER-9000/releases)
[![Built With Rust](https://img.shields.io/badge/Core-Rust%20%2B%20ONNX%20Runtime-101923.svg?style=for-the-badge&logo=rust&logoColor=white)](Cargo.toml)
[![Privacy](https://img.shields.io/badge/Privacy-Zero%20Uploads%20%C2%B7%20Zero%20Telemetry-1b6e4a.svg?style=for-the-badge)](#privacy--security-contract)
[![CYBER FRACTURE](https://img.shields.io/badge/CYBER%20FRACTURE-cyberfracture.com-ff6618.svg?style=for-the-badge)](https://cyberfracture.com)

<br />

<img src="docs/screenshots/workbench-queue.png" alt="BG Destroyer 9000 Desktop Workbench" width="940" />

</div>

---

## Why BG Destroyer 9000?

Most background removers upload your images to cloud servers, cap resolution behind subscriptions, or ship brittle wrapper scripts. **BG Destroyer 9000** runs every decode, AI mask, edge unmix, resize, composite, and atomic write **strictly locally in native Rust**:

- **Zero cloud uploads. Zero accounts. Zero telemetry. Zero watermarks.**
- **Three specialized processing modes** in one fixed-viewport workbench:
  1. **Photo / Product (AI)** — Local CPU ONNX Runtime inference using the pinned, SHA-256-verified Apache-2.0 **U²-Net Portable** model with a continuous `0–100` strength control (`50` = byte-exact model baseline).
  2. **Logo / Text (`Graphics & Text` V3)** — Instant, model-free cubic RGB border-surface estimation with **`backgroundUnmixV3`** halo removal, enclosed-detail protection (`PROTECT ENCLOSED`), and monochrome smooth-curve reconstruction—purpose-built for emblems, lettering, dealership marks, and graphics on flat or gradient backgrounds.
  3. **Format / Resize (Zero-Model)** — Skip background removal completely to batch-convert formats, resize in scene-linear alpha-safe color, or apply solid/blurred/custom backdrops with zero AI downloads or network access.

---

## Feature Highlights

| Capability | What You Get |
| --- | --- |
| **Input & Batch Queue** | Drag-and-drop, native OS file/folder pickers (XDG Desktop Portal on Linux, native macOS/Windows choosers), recursive folder discovery without following symlinks, canonical deduplication, per-item error isolation, bulk **RETRY** & **CLEAR DONE**, **Pause / Resume**, and live **ORT Run Termination** on **STOP BATCH**. |
| **5 Production Codecs** | Read & write **PNG** (Fast / Balanced / Smallest), **JPEG** (quality 1–100 with explicit linear-light solid matte), **Lossless WebP**, **BMP** (V4 RGBA alpha mask), and **TIFF** (explicit unassociated straight alpha). Metadata stripped cleanly by default. |
| **Scene-Linear Resize & Backdrops** | Aspect-aware `fit`, center-cropped `fill`, or `stretch` resizing with premultiplied scene-linear resampling; optional opaque **Solid Color**, **Blurred Source** (radius 1–64), or **Custom Image** saved backgrounds. |
| **Collision-Safe Naming & Atomic Writes** | Prefix + source stem + suffix + optional deterministic numbering, live Rust-planned filename previews, explicit **Rename / Skip / Replace** policies, lowercase+NFC UTF-8 collision identity, process-wide destination leases, input-overwrite immunity, and sibling-temp flush+sync atomic persistence. |
| **Result Inspector** | Side-by-side **Split**, **Result**, and **Original** comparison over Checker / White / Black / Custom preview mats, 50–200% zoom & pan, one-click folder reveal, and **Run New Variant** (`V2`, `V3`, …) preserving prior outputs. |
| **System Tools Drawer** | Explicit opt-in **Watch Folders** (stability debounce, output-loop guard, failure quarantine + reset), **Standard / Performance** bounded parallel I/O throughput, reversible OS **"Open with / Process with"** integration, and **Ed25519-signed manual update checks**. |
| **Opt-In Workflow History & Presets** | Path-free versioned user presets (`presets-v1.json`) plus quick `1080×1080`, `1920×1080`, and `1080×1350` exact templates; opt-in local history ledger (30 days / 100 runs / 20,000 results / 16 MiB cap) with JSON export and strict path + model SHA-256 revalidation before exact re-run. |

<details>
<summary><strong>More Screenshots (Landing Drop Zone & 1020×780 Compact Window)</strong></summary>

<br />

<p align="center">
  <img src="docs/screenshots/workbench-empty.png" alt="Landing drop zone and three-mode Target Type selector" width="880" />
</p>
<p align="center"><em>Zero-clutter landing workbench with all primary controls immediately visible.</em></p>

<br />

<p align="center">
  <img src="docs/screenshots/workbench-compact.png" alt="Compact 1020x780 minimum window layout" width="760" />
</p>
<p align="center"><em>Minimum 1020×780 native window—single-line topbar, zero clipped controls, zero document scroll.</em></p>

</details>

---

## Downloads & Installation

Grab the latest native installer from **[GitHub Releases](https://github.com/masterhej/BG-DESTROYER-9000/releases/latest)**:

| Platform | Package | Notes |
| --- | --- | --- |
| **Linux x64** | `.AppImage` · `.deb` · `.rpm` | Built on Ubuntu 24.04 (`glibc 2.39`) for broad distro portability across Ubuntu, Debian, Fedora, and Arch. |
| **macOS Apple Silicon (ARM64)** | `.dmg` | Native `aarch64-apple-darwin` build linked strictly against Apple system frameworks; drag **BG Destroyer 9000.app** into Applications. |
| **Windows x64** | `.exe` (NSIS) · `.msi` (WiX) · Offline WebView2 | Standard installers use WebView2 Evergreen; separately labeled **(Offline WebView2)** builds embed the runtime for air-gapped machines. |

### Verify Downloads (SHA-256)

Every release ships with `SHA256SUMS.txt`, per-target checksums, CycloneDX 1.5 SBOMs (`sbom-cargo.json`, `sbom-pnpm.json`), license inventories, and an Ed25519-signed [`releases/stable-update-manifest.json`](releases/stable-update-manifest.json):

```bash
# Linux / macOS
sha256sum -c SHA256SUMS.txt   # or: shasum -a 256 -c SHA256SUMS.txt
```

```powershell
# Windows PowerShell
Get-FileHash -Algorithm SHA256 ".\BG-Destroyer-9000_*_x64-setup.exe"
```

> **Note on unsigned / ad-hoc-signed community builds:** Pre-built release binaries are currently unsigned (Windows/Linux) or ad-hoc signed (macOS). On macOS, open via *Right-click → Open* (or clear quarantine with `xattr -dr com.apple.quarantine "/Applications/BG Destroyer 9000.app"`). On Windows SmartScreen, choose *More info → Run anyway* after verifying the SHA-256 hash.

---

## Keyboard Shortcuts

| Scope | Shortcut | Action |
| --- | --- | --- |
| **Global** | `Ctrl/Cmd + O` | Add image files |
| **Global** | `Ctrl/Cmd + Shift + O` | Add folder recursively |
| **Global** | `Ctrl/Cmd + Enter` | Start batch (`DESTROY BACKGROUNDS` / `PROCESS IMAGES`) |
| **Global** | `Esc` | Close open drawer or engine menu |
| **Queue** | `↑` / `↓` / `Home` / `End` | Navigate queue items |
| **Queue** | `Enter` | Open Result Inspector for selected completed image |
| **Queue** | `R` | Retry failed/skipped/cancelled item, or run new variant on completed item |
| **Queue** | `Delete` / `Backspace` | Remove selected item from queue |
| **Inspector** | `1` / `2` / `3` | Switch view: **Split** / **Result** / **Original** |
| **Inspector** | `+` / `-` / `0` or `Ctrl/Cmd + Wheel` | Zoom in / zoom out / reset 100% |
| **Inspector** | Hold `Space` | Temporarily peek at Original image |
| **Inspector** | `Esc` | Close inspector |

---

## Architecture & Processing Pipeline

Only typed paths, pipeline options, stage progress, and bounded preview thumbnails cross Tauri IPC—full-resolution pixels never leave Rust.

```mermaid
flowchart LR
  UI["React + TypeScript Workbench"] -- "Typed ImagePipeline v2 (IPC)" --> Plan["Rust Batch Planner & Destination Leases"]
  Plan --> Gate["ImageWorkCoordinator (Bounded Memory Gate)"]
  Gate --> Decode["EXIF-Oriented Bounded Decode (<=1 GiB / 150 MP)"]
  Decode --> Mode{"Target Mode"}
  Mode -- "Photo / Product" --> AI["ONNX Runtime CPU (Verified U2-Net Portable)"]
  Mode -- "Logo / Text" --> Gfx["Graphics & Text (backgroundUnmixV3)"]
  Mode -- "Format / Resize" --> Bypass["Zero-Model Pass-Through"]
  AI --> Size["Optional Scene-Linear Alpha-Safe Resize"]
  Gfx --> Size
  Bypass --> Size
  Size --> Comp["Optional Saved Composite (Solid / Blur / Image)"]
  Comp --> Enc["Format-Specific Encode (PNG / JPEG / WebP / BMP / TIFF)"]
  Enc --> Persist["Sibling Temp Flush + Sync -> Atomic Persist"]
```

### Workspace Layout

```text
apps/desktop/             React/TypeScript workbench and thin Tauri 2 adapter
crates/bg-core/           Versioned ImagePipeline v1/v2 types, semver, Ed25519 update manifest
crates/bg-io/             No-symlink discovery, collision-safe naming, atomic codec encoders
crates/bg-inference/      Model catalog/store, SHA-256 resumable downloads, ONNX & Graphics V3
crates/bg-pipeline/       Shared production executor, destination leases, cross-platform QA suite
crates/bg-qualification/  Content-addressed production alpha-plane exporter for model evaluation
models/                   Release manifest (runnable only), candidate provenance, benchmark policies
codecs/                   Non-runnable research/qualification contracts (isolated from production)
scripts/                  Build launchers, license audit, CycloneDX SBOMs, packaged smoke harnesses
```

---

## Privacy & Security Contract

- **Zero startup network activity:** Verified on Linux (Bubblewrap `--unshare-net`), macOS (`lsof`), and Windows (`Get-NetTCPConnection`).
- **Explicit network boundaries only:** Network calls happen *solely* when you click **Download and verify** for an AI model, open an upstream model-source link, or click **Check for updates**.
- **Verified model acquisition:** Model weights are never bundled in installers. Downloads stream to a sibling temporary file under an OS file lock and verify exact byte size and SHA-256 before activation; cached models are re-verified before every use and symlinks are rejected.
- **Hard decoder limits:** Rejects files over 1 GiB encoded, dimensions over 65,535 px per side, or over 150 megapixels before full allocation.
- **No input overwrite:** Atomic persistence protects every batch input, custom background image, and symlink alias from accidental overwrite.
- **Signed updates:** Manual update checks verify an Ed25519 signature over canonical manifest JSON before displaying release notes or download links, and never auto-download or auto-execute binaries.

---

## Build From Source

### Prerequisites

- **Rust 1.97.1** (auto-selected via `rust-toolchain.toml`)
- **Node.js 24+** and **pnpm 11.20.0**
- Tauri 2 [platform prerequisites](https://v2.tauri.app/start/prerequisites/)

On Debian / Ubuntu:

```bash
sudo apt-get install -y \
  libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev patchelf
```

### Develop & Verify

```bash
pnpm install --frozen-lockfile
pnpm dev                     # Launch live desktop app in development mode

# Full verification suite
pnpm check                   # TypeScript + Cargo workspace check
pnpm test                    # Frontend Vitest + Rust workspace + QA matrix + policy tests
pnpm lint                    # TypeScript + Cargo Clippy (-D warnings)
pnpm format:check            # Prettier + rustfmt
pnpm release:audit-licenses  # First-party AGPLv3 + strictly permissive third-party audit
```

### Build Native Packages

```bash
# Linux (.AppImage, .deb, .rpm — applies linuxdeploy NO_STRIP=1 safely)
pnpm build:linux

# macOS Apple Silicon (.app & .dmg)
pnpm build -- --target aarch64-apple-darwin

# Windows x64 (NSIS .exe & WiX .msi)
pnpm build -- --target x86_64-pc-windows-msvc --bundles nsis,msi

# Windows x64 (Separately labeled Offline WebView2 installers)
pnpm build:windows:offline

# Generate CycloneDX 1.5 SBOMs, license notices, and checksums
pnpm release:evidence target/release/bundle
```

> **Note:** Always use Tauri's build commands (`pnpm build` / `pnpm --dir apps/desktop tauri build --no-bundle`) rather than raw `cargo build --release` so the frontend assets and custom desktop protocol are embedded properly.

---

## License & Copyright

**BG Destroyer 9000** is free software licensed under the **[GNU Affero General Public License v3.0 (`AGPL-3.0-only`)](LICENSE)**.

> **Copyright © 2026 ALEKSANDR ORESHKIN and CYBER FRACTURE ([cyberfracture.com](https://cyberfracture.com))**

See [LICENSE](LICENSE) for the full GNU AGPLv3 text, [COPYRIGHT](COPYRIGHT) for the copyright notice, and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for third-party libraries and model artifacts (all third-party Rust/JS dependencies are strictly audited permissive licenses compatible with GNU AGPLv3).
