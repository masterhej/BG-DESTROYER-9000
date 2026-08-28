# AGENTS.md — implementation contract

Read this file and `plan.md` completely before changing code. Consult `docs/research.md` before changing the desktop stack, runtime, model, provider, or release matrix. This repository is a privacy-first native image tool, not a hosted service. Preserve the invariants below even when a local shortcut looks convenient.

## Product contract

- The app accepts one image, many files, or directories through drag/drop and native pickers.
- All image decode, preprocessing, inference, compositing, and writes happen locally in Rust.
- No telemetry, analytics, account system, image upload, remote inference, or silent network request is allowed.
- Network access is limited to a user-initiated model download and user-initiated model-source links.
- Workflow history is local and opt-in, with no retained input/output/custom-background paths by default. Its strict ledger is bounded to 30 days, 100 runs, 20,000 file results, and 16 MiB; disabling pauses recording but does not imply deletion. Exact re-run must revalidate every path, current capabilities, and the retained AI model version/SHA-256/size before queueing any file. See `docs/workflow-history-contract.md`.
- Windows x64, Linux x64, macOS arm64, and macOS x64 must build native executables. Tauri uses a system webview; do not describe it as a native-widget UI.
- Supported inputs are PNG, JPEG, WebP, BMP, and TIFF. The current frontend emits schema v2. Schema v1 remains accepted only for backward-compatible removal-to-transparent-PNG pipelines using legacy `sourceStemWithSuffix` naming and `rename` or `replaceExistingOutput`; schema v2 can also write JPEG, lossless WebP, BMP, or TIFF under the explicit codec contracts in `docs/research.md`.
- Current naming is a portable literal prefix + source stem + literal suffix + optional deterministic sequence. Collision behavior is explicit `rename`, `skip`, or `replaceExistingOutput`; UTF-8 names use lowercase-plus-NFC collision identity, non-UTF-8 names remain native-exact, all batch inputs participate in planning, and active batches lease non-skipped destinations until they finish. Reject parent-directory (`..`) traversal in caller-supplied output directories before planning.
- A failed item must not stop the remaining batch. Cancellation takes effect between images; never label the current non-interruptible inference as cancelled.
- Removal choices are catalog-driven. The release UI may show every qualified model in `models/manifest.json` plus reviewed built-in methods; never make the Tauri adapter silently choose one hard-coded model.
- `Graphics & Text` is an explicit model-free method for high-contrast marks on smooth flat or gradient backgrounds. It estimates a robust cubic RGB surface from the outer border. New desktop jobs use versioned `backgroundUnmixV3` smooth monochrome cleanup; saved `backgroundUnmixV1`, `backgroundUnmixV2`, and historical snapshots without a matte mode remain exactly executable. Do not silently apply it to ordinary photos, and warn that border-touching or low-contrast artwork can be mistaken for background.
- Removal strength is an integer from 0 through 100 with 50 as the stable default. For AI masks, 50 must be byte-identical to the model baseline; lower values multiply foreground odds by as much as 9, higher values divide them by as much as 9, and exact zero/one endpoints stay exact. For the graphics method, strength widens the accepted background-color distance. AI and `legacyDistance` preserve source straight RGB. `backgroundUnmixV1` retains its exact documented exterior-antialias reconstruction. `backgroundUnmixV2` retains its exact foreground-half hardening, endpoint normalization, enclosed-region flattening, and scale-bounded pinhole behavior. `backgroundUnmixV3` applies only after the same strict 96% monochrome endpoint vote; otherwise it falls back byte-for-byte to V1. In protected mode V3 lets only the background half flood from the frame, retains one adjacent foreground-side ring as the continuous V1 exterior antialias, makes every non-exterior edge opaque, encodes protected interior antialias as a neutral foreground/background RGB coverage ramp, and fills only microscopic components whose core and partial-support envelope both fit the scale bound. Partial alpha is permitted only when connected to the exterior, zero-source-alpha hidden RGB remains exact, and no cleanup may remove antialiased intentional microdetails merely because their exact-background core is tiny. These V2/V3 refinements are strength-independent, while the exterior low-coverage gate remains strength-controlled. No method permits cutout alpha above source alpha. A later explicit resize may resample RGB independently of strength, and JPEG may explicitly composite that cutout over its selected matte.

## Repository boundaries

- `apps/desktop`: React UI and the thin Tauri adapter. IPC carries paths, typed options, progress, and results—never full-resolution image bytes. Bounded thumbnail and on-demand inspector-preview data URLs are the only image payload exceptions; their maximum dimensions are fixed in Rust rather than caller-controlled.
- `crates/bg-core`: serializable domain types and validation with no Tauri dependency.
- `crates/bg-io`: traversal, naming, and atomic persistence. Do not follow directory symlinks. Never overwrite an input. Preserve collision-safe behavior unless overwrite was explicitly selected.
- `crates/bg-inference`: model catalog/store, download verification, EXIF-aware decode, preprocessing, ONNX session, mask postprocessing, and alpha application. It must not depend on Tauri.
- `crates/bg-pipeline`: the non-Tauri production executor and output planner. It owns optional removal, scene-linear alpha-safe resize, format validation, portable collision inventory, process-wide output leases, batch-wide name reservation, and calls into `bg-io` for atomic persistence. Every full-image entry point must use it rather than duplicating the production sequence.
- `crates/bg-qualification`: non-Tauri evidence exporter only. It consumes a strict content-addressed run descriptor, invokes `bg-inference` production stages at strength 50, and atomically writes raw final alpha planes plus prediction-index/run-report JSON. Never duplicate decode, preprocessing, resize, inference, or alpha application here.
- `models/manifest.json`: release-runnable artifacts only. `models/candidates.json`: non-runnable provenance and research findings. A candidate with null runtime hash/size must never be copied to the release manifest.
- `models/qualification`: strict baseline/candidate runtime contracts used to identify qualification runs. These files are not downloadable or release-runnable entries and must remain byte-identical to their recorded identities.
- `codecs/candidates.json` and `codecs/candidates.schema.json`: strict, non-runnable codec research records. The desktop must never read this registry. Candidate tooling and evidence cannot add an extension, picker choice, IPC enum, dependency, or packaged library.
- `codecs/fixtures/v1` and `codecs/qualification/v1`: candidate-agnostic external-corpus definitions plus candidate-bound run/result contracts. Fixture definition status is never execution status. A validator is not a runner, and neither a fixture definition nor an individual target run can claim candidate promotion.
- `codecs/fixtures/v2` and `codecs/qualification/v2`: parallel diagnostic schemas that do not alter v1. Fixture/run/result documents use schema/id v2; the first independent-decode receipt, runner-build, and source-build-payload types use their honest first semantic version, v1. Do not check in synthetic-looking v2 evidence, call a validator a runner, accept a receipt without exact container/plane cross-binding, trust a producer-supplied independence boolean, weaken the immutable coverage matrix, or set any promotion/review claim true. Fixture v2 must remain definition-incomplete under `semantic-fixture-attestation-contract-pending` until a reviewed successor binds semantic attestations, repeated determinism, and frozen numeric bounds. Runner-build manifests bind the exact 13-source canonical checkout contract and preflight aggregate evidence before opening it; no qualification runner exists yet. The path-free source-build payload descriptor is a subordinate diagnostic bridge that must revalidate the complete raw v4 bundle on every use, has no registry gate effect, and satisfies no registry payload bridge. The current v2 consumers are Linux-only descriptor-anchored readers, accept AVIF media only, and keep HEIC/HEIF `blocked-legal`.
- **Current v2 runner correction:** The earlier historical wording that says the runner-build contract has 13 sources and “no qualification runner exists yet” is superseded. It now binds 14 sources, including the descriptor-driven AVIF supervisor launcher. That launcher is Linux-only, executes one fresh candidate worker through the descriptor-bound runner binary, and is diagnostic-only; it cannot write a v2 result attestation or change any promotion gate.
- `tools/codec-qualification` and `tools/codec-probes`: qualification-only validators and pinned probe workspaces. They remain outside the production Cargo workspace and may not duplicate the production image pipeline. Generated media, native sources, evidence bundles, and probe `target` directories stay outside version control.
- `quality/golden/v1`: metadata, schemas, generator contracts, and license evidence only. Golden-corpus media belongs in an external cache. Catalog fragments are relative-path and SHA-256 pinned; changing a fragment requires updating its manifest hash in the same patch.

## Non-negotiable codec gate

AVIF and HEIC/HEIF are independent promotion decisions. Schema v2 and the current five-format release contract remain frozen during qualification. An AVIF/HEIF candidate may enter production only in one reviewed schema-v3 promotion patch after its registry record is `promotion-ready` and all of these pass:

1. Immutable source revisions, source-archive SHA-256/size, complete transitive lock, build flags/toolchains, license and patent review, notices, and SBOM.
2. Bounded pre-decode probing; checked encoded, dimension, pixel, item, extent, metadata, allocation, and decode-time limits; typed rejection of every unsupported container/codec/profile.
3. Production-entry-point malformed-input fuzzing with required sanitizers and retained content-addressed regressions. Upstream fuzzing alone is insufficient.
4. Exact dimensions, orientation/mirroring/crop applied once, straight-alpha and hidden-RGB semantics, ICC/CICP precedence, sRGB conversion, and explicit HDR/wide-gamut policy against independent decoders.
5. Installed, offline Linux x64, Windows x64, macOS arm64, and macOS x64 packages with dependency inventories, decode/encode fixtures, batch continuation, cancellation/atomic-write checks, no optional OS codec, and clean uninstall.

Fixture and execution evidence must remain distinct. A promotion-eligible codec result must bind the raw candidate registry and record, the raw definition-complete fixture manifest and verified external fixture-root identity, an immutable non-diagnostic producer revision and runner/toolchain identity, canonical execution options, every required case result, and all output artifacts. Accepted cases are judged against the fixture's expected accepted output, even when a narrower candidate would prefer to reject them. One passing target-specific attestation is evidence for that run only; it is never candidate promotion by itself.

The unchanged `image` 0.25.10 AVIF path is rejected: its decoder discards `irot`, `imir`, and premultiplied-alpha facts and decodes before caller limits; its quality-100 wrapper is not a lossless contract. Direct `ravif` 0.13.0 is also rejected for the exact-alpha contract after changing 148/1,073 soft-alpha samples by one in the pinned probe. Qualify direct `libavif`/dav1d decode and direct `libavif`/libaom encode instead. AVIF color quality 100 remains lossy unless a separate identity-matrix lossless mode is explicitly selected, and alpha quality 100 needs exact round-trip proof across the full corpus.

HEIC/HEIF is decode-only and must remain absent until a named human provides written HEVC-patent and LGPL packaging clearance. If cleared, start from security-reviewed `libheif` 1.23.1 plus `libde265` 1.1.1 with shared-library replacement obligations preserved, plugins/encoders/unrelated codecs disabled, and no OS codec discovery. Do not add x265 or an HEIC encoder.

## Non-negotiable model gate

For every runtime artifact, require all of the following in the same change:

1. Immutable upstream revision and source checkpoint SHA-256/size.
2. Reproducible export toolchain with pinned versions and a recorded export command.
3. Runtime artifact filename, SHA-256, exact byte size, opset, precision, input/output names, shapes, layout, normalization, activation, and resize policy.
4. License URLs plus written review of checkpoint redistribution and training-data provenance. OSI-approved code licensing alone does not prove weight redistribution.
5. PyTorch/reference versus current ONNX Runtime numerical parity on portrait, landscape, square, RGB, RGBA, and EXIF-rotated inputs.
6. Session-create and one-image smoke tests on every supported target. CPU is mandatory. Optional accelerators must fall back once to CPU and retain the job.
7. Golden quality and empty-scene tests. Never hide a model failure with a cosmetic postprocess change.

Automatic quality promotion may use only `exact-procedural-alpha` and `exact-recomposited-alpha` cases. Published estimated mattes, binary masks, and qualitative cases remain diagnostic and human-review evidence; they must never improve an automatic gate. Compare raw production-pipeline alpha at removal strength 50. Prediction indexes must pin the app revision, root corpus-manifest hash, model and model-manifest hashes, ORT/runtime identity, preprocessing/postprocessing contracts, strength, plane hashes, dimensions, and dtype. Build the qualification runner with `BG_DESTROYER_BUILD_REVISION`; an unbound development runner accepts only the all-zero diagnostic revision and its output is never promotion-eligible.

The root corpus manifest must content-address the executable metric contract and the exact-alpha attestation registry. An `exact-recomposited-alpha` case is invalid without a unique canonical registry record that cross-binds its source/result artifacts, exact derivation, immutable tool/recipe/compositor parameters, provenance/license, and independent named review. Numeric quality status is explicitly numeric-only. Final promotion also requires a content-addressed human-review attestation bound to the exact candidate index/model/corpus/producer revision and covering every hair, fur, thin-structure, and empty-scene case; missing or failed review cannot be called approval.

Known traps are recorded in `models/candidates.json` and `docs/orenvo-benchmark.md`: BEN2 has conflicting current-ORT probes, an FP16 output contract, unacceptable reference parity, conflicting normalization, and a helper that swaps width/height; BiRefNet-lite has no official ONNX and needs a deform-convolution-aware export. Revalidate BEN2 in the production Rust runtime and prefer a reproducible FP32 re-export. Do not pin an obsolete runtime or weaken parity gates to make it load.

## Engineering rules

- Preserve user changes and keep patches scoped. Do not commit model weights, user images, signing files, caches, or build products.
- Rust: safe code by default, structured errors at crate boundaries, no panics on user input, `PathBuf` end-to-end, blocking decode/inference off the async UI runtime, and a reusable bounded session.
- Serialize full-image memory work through the shared image-work gate: thumbnail/comparison decode, session construction, inference, resize, and format-specific atomic encoding while its full-size RGBA result is live. Preview request IDs are monotonic; a superseded or closed comparison must exit after acquiring the gate and before decoding. Never fan out one full decode per queue item.
- Frontend: strict TypeScript, accessible buttons/labels/focus, reduced-motion support, no remote fonts/scripts/content, and no optimistic “complete” state before the Rust completion event.
- History records terminal per-file facts only, derives batch/storage summaries from those facts, and never calls an output-size reduction “freed disk” while inputs remain. Delete/clear/export are explicit local actions; a history persistence warning must never relabel completed image outputs.
- IPC processing options use the versioned `ImagePipeline`. Decode/orientation and atomic input-safe persistence are invariants, not caller stages. The current adapter must call `validate_current_capabilities()` before model preparation; schema v2 accepts model-free conversion, reviewed resize, the five explicit encoders, and all three collision policies, while reserved upscale shapes fail closed. Terminal results retain the exact pipeline snapshot; a failed, cancelled, or skipped reprocess must not relabel an older output with its attempted pipeline.
- Inspect only stable terminal results. A queued/loading/processing/saving item may retain a previous output for recovery, but must not open a preview that can be relabeled with in-flight engine metadata.
- Write completed outputs through a sibling temporary file and persist only after format-specific encoding, flush, and sync succeed.
- Validate naming affixes, sequence bounds, and collision policy on both sides of IPC. Treat files, model graphs, and manifest fields as untrusted input.
- Keep Rust, Node, pnpm, Tauri, ORT, models, and CI actions pinned. Update lockfiles intentionally and include compatibility evidence for ORT/model changes.
- Do not add a second processing implementation in TypeScript, Python, or a sidecar. Export/benchmark tools may use Python, but production inference remains in-process Rust.
- Do not copy corpus images into the repository, silently accept a changed download, or mark an automated license audit as human approval. Development validation may expose pending records; release validation must reject them.

## Required verification

Run the smallest relevant set during development, then all of these before handoff:

```bash
pnpm install --frozen-lockfile
pnpm --dir apps/desktop check
pnpm --dir apps/desktop test
pnpm --dir apps/desktop build
pnpm --dir apps/desktop format:check
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
cargo check -p bg-destroyer-desktop
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s tools/codec-qualification -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 python3 tools/codec-qualification/validate_registry.py \
  codecs/candidates.json
PYTHONDONTWRITEBYTECODE=1 python3 tools/codec-qualification/validate_fixture_manifest.py \
  codecs/fixtures/v1/manifest.json
python3 scripts/check-production-codecs.py
CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-ravif-target \
  cargo fmt --manifest-path tools/codec-probes/avif-ravif/Cargo.toml -- --check
CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-ravif-target \
  cargo clippy --manifest-path tools/codec-probes/avif-ravif/Cargo.toml \
  --locked --all-targets -- -D warnings
CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-ravif-target \
  cargo test --manifest-path tools/codec-probes/avif-ravif/Cargo.toml --locked
```

For a direct native AVIF probe change, also run the exact opt-in build documented in that probe's README with a repository-external target directory. Verify warning-free Clippy and debug/release tests, no-opt-in and tampered-identity rejection, and the final dynamic-dependency/symbol inventory. These Linux diagnostics never replace installed-package evidence on the four release targets.

For inference or manifest changes, also run:

```bash
scripts/fetch-model.sh /tmp/bg-destroyer-u2netp.onnx
BG_DESTROYER_TEST_MODEL=/tmp/bg-destroyer-u2netp.onnx \
  cargo test -p bg-inference --test runtime_smoke \
  current_ort_loads_and_runs_the_pinned_model -- --ignored
```

For release changes, build a package on each affected target. A compile-only check is insufficient. Inspect that the model is not bundled, the app launches without network, the first-use download verifies, a golden image produces a decodable alpha PNG, cancellation leaves no partial file, and the installer can be removed normally.

## Work order and definition of done

Take the earliest unblocked unchecked item in `plan.md`. Do not start acceleration before the quality model passes its CPU gate. Do not call a release “stable” while signing, notarization, SBOM, complete notices, or packaged smoke tests remain unchecked.

A task is done only when behavior, tests, documentation, and relevant platform configuration land together. If a task is blocked, update `plan.md` with reproducible evidence and continue with the next independent item; never silently weaken an acceptance gate.

## Agent handoff

End every handoff with this exact information:

- Outcome: user-visible behavior now available.
- Files: the small set of important paths changed.
- Verification: commands run and their results, including skipped platform checks.
- Decisions: contracts or manifest semantics introduced.
- Risks/blockers: concrete evidence and owner/action needed.
- Next task: the exact earliest unblocked `plan.md` checkbox.

Do not hand off vague “mostly done” work. Leave the tree compiling, or identify the exact failing command and error.
