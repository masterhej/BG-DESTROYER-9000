# BG Destroyer 9000

A private, open-source desktop application for removing image backgrounds, converting formats, and resizing images one at a time or in batches. It builds native packages for Linux x64 (`.AppImage`, `.deb`, `.rpm`), macOS Apple Silicon (`.dmg`), and Windows x64 (NSIS `.exe`, WiX `.msi`), with an operating-system webview interface through Tauri. Unsigned/ad-hoc-signed native packages for Linux x64, macOS Apple Silicon (`aarch64-apple-darwin`), and Windows x64 (`x86_64-pc-windows-msvc`) have passed native hardware packaged-smoke checks (offline startup with zero network sockets, pinned golden-fixture processing, model SHA-256 verification, and inference cancellation). Release code signing/notarization, Debian/RPM install-uninstall checks, offline-WebView2 Windows installers, and legacy Intel macOS (`x86_64-apple-darwin`) packages remain open before calling a release stable.

The application performs inference locally. Images are never uploaded, no account is required, and there is no telemetry.

## What works

- Drag-and-drop, multi-file picker, recursive folder import, local watch folders, and OS "Open with" integration
- PNG, JPEG, WebP, BMP, and TIFF input
- Deduplicated batch queue with pause/resume, cancellation between images, bulk retry, completed-item cleanup, and bounded parallel I/O throughput modes
- Dedicated Target Type selector: **Photo / Product** (AI removal), **Graphics & Text** (model-free border-unmix removal), and **Format / Resize** (zero-model local format conversion, saved backgrounds, and aspect-aware `fit` / `fill` / `stretch` resize) through one Rust pipeline
- PNG, JPEG, lossless WebP, BMP, and TIFF output beside each original or in one selected directory
- Explicit PNG effort, JPEG quality and solid matte, saved transparent/solid/blurred backgrounds, metadata stripping, exact on-request sample-size calculation, and atomic writes
- Literal prefix/suffix plus optional queue-order numbering, Rust-planned filename previews, explicit Rename/Skip/Replace behavior, lowercase-plus-NFC collision checks for UTF-8 names, native-exact handling for non-UTF-8 names, and active-batch output reservations
- Side-by-side / split / single-frame result inspector with `1`/`2`/`3` view switches, `+`/`-`/`0` and `Ctrl/Cmd+Wheel` zoom, and `Space` original peek
- Opt-in local workflow history with bounded ledger, JSON export, and strict path/model revalidation on exact re-run
- Dedicated **System** drawer for watch folders (with quarantine reset), batch throughput, OS integration, and manual signed update checks
- Completed per-item output dimensions/bytes and exact completed-batch byte summaries
- A catalog-driven removal-engine selector: U²-Net Portable for photo subjects and a built-in Graphics & Text method for high-contrast marks on smooth backgrounds
- A 0–100 removal-strength control with one-click 50% reset; 50 preserves the current AI mask exactly, lower values retain more uncertain foreground, and higher values remove more
- First-use model download with pinned revision, byte size, and SHA-256 verification
- EXIF orientation, RGB preprocessing, CPU ONNX Runtime inference, contract-selected alpha postprocessing/resize, and source-bounded cutout alpha before any explicitly selected JPEG flattening
- Native build configuration for Linux x64, Windows x64, macOS arm64, and legacy macOS x64

AVIF and HEIC/HEIF are intentionally not advertised yet. AVIF is the current,
still-unchecked qualification track. `codecs/candidates.json` contains one
non-runnable direct `libavif`/dav1d decode and `libavif`/libaom encode candidate.
Strict candidate-agnostic fixture and candidate-bound run/result contracts,
fail-closed validators, a closed promotion interlock, direct native probes, and an
offline Linux source-build diagnostic bind immutable source identities and build
options, accepted compatible brands (`avif`, `mif1`, `miaf`, `MA1A`), resource and
transform policy, alpha/color obligations, target evidence, and content hashes.
They are qualification-only: schema v2, file pickers, IPC, production dependencies,
and release packages remain unchanged. The external fixture manifest still has no
cases, and the production runner/evidence bridges, complete container/resource
enforcement, independent parity, fuzzing, legal/notices/SBOM review, and four
installed-package smokes remain open. The tempting `image` 0.25.10 shortcut failed
measured orientation/pre-decode-limit checks, and direct `ravif` failed the exact
soft-alpha gate. HEIC/HEIF is a separate, later decode-only track and remains
blocked before technical qualification pending written HEVC-patent and LGPL
packaging review from a named human. Candidate work cannot enter the desktop
dependency graph without tripping the CI guard. See
[`docs/codec-qualification/avif-heif-decision.md`](docs/codec-qualification/avif-heif-decision.md).

The current default is the compact Apache-2.0 U²-Net Portable baseline. It is deliberately small and dependable; it is not the final quality target. Choose **Graphics & Text** for banners, logos, lettering, or rules on a smooth flat/gradient background; it avoids asking an object-saliency model to decide whether disconnected words are a subject. It is not a text detector, so artwork that touches the frame or barely contrasts with the background needs careful strength adjustment.

The selector automatically exposes every release-qualified model in `models/manifest.json`. Research records remain in `models/candidates.json`, never in the release UI. BiRefNet General Lite preserves the reported lettering but fails current exact-category/resource gates; the reproducibly exported Lite Matting graph fails both quality and memory gates. General and Matting remain unqualified research artifacts. No replacement Balanced model is currently approved. BEN2 is only the next bounded experiment: its official FP16 ONNX is not shippable, its current-ORT evidence conflicts, and a reproducible FP32 export, parity, memory, quality, training-provenance, licensing, and all-platform checks must all pass before promotion.

## Run locally

Prerequisites:

- Rust 1.97.1 (automatically selected by `rust-toolchain.toml`)
- Node.js 24 and pnpm 11.20.0
- Tauri's [platform prerequisites](https://v2.tauri.app/start/prerequisites/)

On Debian/Ubuntu, install the desktop libraries first:

```bash
sudo apt-get install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev patchelf
```

Then:

```bash
pnpm install --frozen-lockfile
pnpm dev
```

The model is downloaded only when the user requests an AI removal operation. Conversion-only, resize-only, and the built-in Graphics & Text method require no model or network. After a model is installed, processing is fully offline.

Useful checks:

```bash
pnpm check
pnpm test
pnpm build
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings
```

Create a native executable without installers:

```bash
pnpm --dir apps/desktop tauri build --no-bundle
```

The clickable executable is then `target/release/bg-destroyer-desktop` on Linux. Use the Tauri command above—not a plain `cargo build --release`—because Tauri's production build embeds the frontend and enables its custom application protocol. A plain Cargo build can retain the development `localhost` URL and show “connection refused” when no Vite server is running.

Create the platform's native installers:

```bash
pnpm build
```

On Linux, always use the repository build commands rather than invoking Tauri's AppImage bundler directly. The commands and native-package CI apply linuxdeploy's supported `NO_STRIP=1` policy, while Cargo continues to strip the release executable. This makes the AppImage build independent of whether a host library uses modern RELR sections. Use:

```bash
pnpm build:linux
```

The directly clickable Linux build is then `target/release/bundle/appimage/BG Destroyer 9000_0.1.0_amd64.AppImage`; Debian and RPM installers are emitted beside it under `target/release/bundle/deb` and `target/release/bundle/rpm`.

Release artifacts must be built on the target operating system. The tag-triggered release workflow creates Linux packages, Windows installers, and separate Apple Silicon and Intel macOS artifacts. Intel macOS builds ONNX Runtime 1.28 from its pinned source commit because upstream no longer publishes Intel binaries.

## Architecture

```text
apps/desktop/             React/TypeScript interface and Tauri command boundary
crates/bg-core/           Stable IPC/domain types and validation
crates/bg-io/             Discovery, filename primitives, and atomic codec writes
crates/bg-inference/      Model store, verification, preprocessing, and ONNX inference
crates/bg-pipeline/       Shared removal/resize/encode executor and batch output planner
crates/bg-qualification/  Production alpha-plane exporter for qualification evidence
codecs/candidates.json    Non-runnable codec candidate contracts and evidence status
codecs/fixtures/v1/       Candidate-agnostic external codec-corpus definitions
codecs/qualification/v1/  Candidate-bound run/result evidence contracts
models/manifest.json      Only release-runnable model artifacts
models/candidates.json    Provenance and blockers for model candidates
models/qualification/     Strict candidate/baseline runtime contracts; not release entries
tools/codec-qualification/ Strict codec contract/evidence validation; never production
tools/codec-probes/       Independent pinned codec experiments; never release dependencies
tools/model-export/       Reproducible BiRefNet export, ONNX checks, and parity evidence
```

Only paths, options, progress, and job results cross Tauri IPC. Decode, inference, compositing, and persistence stay in Rust. The session is reused across a batch and processing runs on a blocking worker so the UI remains responsive.

Processing options cross IPC as a versioned `ImagePipeline`, not as an unordered
bag of converter flags. Its type fixes the sequence: mandatory oriented decode →
optional background removal → one optional resize/upscale slot → explicit encode →
atomic persistence. The frontend emits schema v2; schema v1 remains accepted only
for backward-compatible removal-to-transparent-PNG jobs with legacy suffix naming
and Rename or Replace. Schema v2 executes model-free conversion, reviewed
scene-linear alpha-safe resize, PNG/JPEG/lossless-WebP/BMP/TIFF encoding, portable
filename templates, and explicit Rename/Skip/Replace persistence. Reserved AI
upscale still fails closed. A batch-wide Rust plan protects every input, uses
lowercase-plus-NFC collision identity for UTF-8 names and native-exact identity for
non-UTF-8 names, and leases every non-skipped path across active jobs before the
first decode. Caller-supplied output directories containing `..` fail before
planning. Execution rechecks the planned destination before every write. Completed,
skipped, failed, and cancelled queue events retain the exact validated pipeline
snapshot. Atomicity and the rule that an input can never be overwritten are Rust
invariants rather than caller-controlled switches.

## Model and privacy policy

- A model cannot enter `models/manifest.json` without an immutable URL, exact size, SHA-256, SPDX license, provenance, and a current-ORT smoke test.
- Downloaded bytes are streamed into a sibling temporary file. Size and SHA-256 are checked before the file is installed.
- Cached models are verified again before they are reported ready and before use. Symlinked artifacts are rejected.
- Runtime contracts use closed typed fields and exact tensor names, shapes, element types, opset, normalization, activation, and resize policy. The graph is checked against that contract before inference.
- Model weights and user images are excluded from version control.
- The application makes one model-download request and model-source links can be opened only when the user asks. There are no other network paths.

See [AGENTS.md](AGENTS.md) before modifying the project, [docs/research.md](docs/research.md) for the architecture/model evidence, and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for primary runtime/model notices.

The rejected Lite Matting candidate's locked export workflow is documented in [tools/model-export/README.md](tools/model-export/README.md). Generated weights and reports remain local and never enter the release manifest automatically. The fail-fast candidate evidence and watchlist are maintained in [docs/research.md](docs/research.md).

## License

Application source is licensed under the [MIT License](LICENSE).

Copyright (c) 2026 **ALEKSANDR ORESHKIN** and **CYBER FRACTURE** ([cyberfracture.com](https://cyberfracture.com)).

Third-party libraries and model artifacts retain their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
