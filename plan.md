# BG Destroyer 9000 implementation plan

Status: `x` verified in this repository, `~` implemented but needs external/platform evidence, ` ` not implemented. Work top-to-bottom unless an item explicitly depends on an external credential or review.

## Active workstream — independent Orenvo public-feature benchmark

User priority: audit every publicly documented Orenvo/BatchPix release before extending the product, then implement stronger equivalents without copying or reverse-engineering its proprietary application. Evidence is limited to the public documentation-only GitHub repository, official website/screenshots, GitHub releases, the complete public itch.io development log, and public third-party notices. Keep the source map and adopt/improve/defer/reject rationale in `docs/orenvo-benchmark.md` current whenever a checkbox changes.

### Changelog and product coverage

- [x] Audit the complete public chronology: BatchPix v1.1 (auto rename), v1.2 (basic DDS export), v1.3 (overwrite/skip and drag/drop), v1.4.1 (DDS import/orientation/round-trip fixes), v1.5 (file/folder batches, resize, controls, output selection, Windows/Linux/macOS packages), v1.6 Free/v2.0 Plus (format tiers), Orenvo v5.0 (AI/workflow rebuild), and v5.1 (DDS input, independent HEIC/HEIF, typed errors, update-banner comparison). The later GitHub metadata is not treated as the complete chronology and the public repository contains no application source.
- [x] Map v1.1–v1.3 file workflow changes into first-class contracts: naming templates must preview prefix/numbering; collision policy is explicit `rename`/`skip`/`overwrite`; drag/drop and native pickers feed the same bounded discovery path; overwrite must never target an input.
- [x] Map v1.2/v1.4.1 DDS lessons into codec qualification: the old product exported DDS, fixed dropped DDS items, vertical flips, and round-trip errors, while current v5.1 is deliberately DDS-input-only. Any implementation here needs orientation and round-trip fixtures and will add bounded DDS input before considering export.
- [x] Map v1.5 controls honestly: resize/output-folder/naming belong in the shared typed pipeline; Pause/Resume requires a real worker state machine and current-run termination support; Stop keeps the present “after current image” wording until inference is interruptible. Reject “no size limit” wording because decoder limits protect memory and availability.
- [x] Map v1.5/v1.6-v2.0 packaging and format claims into evidence gates: prior AppImage/DMG/Windows artifacts and later Windows/macOS Free/Plus builds are historical claims, not proof that current Orenvo is cross-platform. BG remains one unrestricted MIT edition and claims a platform only after its native package smoke passes.
- [x] Map v5.0 background removal (single/batch, Standard/High Res, edge refinement) to the existing catalog-driven single/batch engine selector, U²-Net Portable baseline, Graphics & Text method, and independently designed 0–100 removal strength. Orenvo's undisclosed refinement is not assumed equivalent. Additional quality models remain behind section 2 rather than appearing as unqualified choices.
- [x] Map every other v5.0 item into the roadmap: 2×/4×/8× photo/art upscaling, smart compression, watch folders, social presets, before/after preview, OS context actions, history/re-run, and standard/performance batch modes.
- [x] Map every v5.1 item into the roadmap: DDS input for common BC1/BC2/BC3/BC4/BC5 and uncompressed 2D variants across preview/processing, independent HEIC/HEIF decode, explicit unsupported-variant errors, and correct installed-versus-latest version comparison. DDS output was not claimed and is not planned until separately justified.
- [x] Preserve this project's stronger baseline differentiators: MIT application source, no account/license/heartbeat/usage-limit network calls, Linux/Windows/macOS target matrix, checksum-verified model acquisition, typed per-item failures, atomic output, model qualification evidence, and the explicit graphics/text path proven on the reported banner.

### Delivery sequence and handoff checkpoints

- [x] Replace the scrolling marketing-style desktop page with the fixed-viewport BG DESTROYER 9000 workbench requested on 2026-08-10: a compact queue plus destroy rail, on-demand output controls, no document scroll at the existing 900×620 minimum, focused hover/focus explanations, and a private user-supplied brand asset for the app/executable icon. Preserve every Rust pipeline and catalog contract; do not publish, change licensing, or register OS image-file associations. The supplied 1254×1254 source remains private at the repository root (SHA-256 `a9fda6c0d8caa81fd8a8a792fe27f335ec3411fa8112b8619f4eacf7b77c9e85`); full artwork drives Tauri bundle assets and a fixed crop drives small launcher marks. On 2026-08-10, UI follow-up removed the compressed artwork from both UI surfaces, put header tooltips below the command bar, replaced the generic header with a sharp CSS BG DESTROYER 9000 lockup, removed the checksum badge, and replaced the native engine select with a styled, keyboard-accessible engine menu. A subsequent window-fit pass enlarged the `9000` lockup, opens at 1240×800, enforces a 1020×720 native minimum, and switches to the compact control drawer below 980px wide or 680px tall before the workbench can clip. The 2026-08-10 panel-state follow-up represents Output and Background as one exclusive state: opening either closes the other, each header trigger toggles its own panel, and right-cluster tooltips anchor inward within the window. A compact-height regression subsequently proved that the output drawer inherited the off-canvas background rail's transform and visibility; `output-open` now keeps that parent inert but viewport-anchored so Output Settings opens at every supported window size. Full frontend/Rust/codec verification passed. The Linux x64 AppImage was rebuilt at `target/release/bundle/appimage/BG Destroyer 9000_0.1.0_amd64.AppImage`, remained healthy for six seconds from an isolated config directory without localhost/fatal output, and is copied to `/home/user/Desktop/BG-Destroyer-9000-Modern-UI.AppImage` (SHA-256 `c2dc799159ff15f96dfab61f6198142e4df4a4fffa3df43e52288dc88f894efa`). Handoff note: the cached Tauri `linuxdeploy` bundled an older `strip` that rejects this host's RELR-linked libraries; the package was produced only after a temporary extraction substituted `/usr/bin/llvm-strip`. Repair that toolchain mismatch before treating the ordinary `tauri build --bundles appimage` path as release-ready.
- [x] Use the modern platform file chooser for every native picker: desktop dialog requests are titled for their action, Linux builds disable the plugin's GTK3 default and opt into XDG Desktop Portal so Plasma uses the KDE chooser, while Windows retains the modern Common Item Dialog and macOS retains its native chooser. Do not shell out to a particular file manager; all selected paths continue through the shared Rust discovery path. The 2026-08-10 UI follow-up also removes the redundant Background/Armed conversion toggle, makes Output Settings a labelled edge-attached panel, preserves mutually exclusive panel state, prevents the brand wordmark from clipping, and squares the workbench to the desktop frame.
- [x] Make Linux AppImage packaging immune to the cached `linuxdeploy` RELR/old-`strip` mismatch. All root Tauri build commands now use the cross-platform `scripts/tauri-build.mjs` launcher; it sets linuxdeploy's supported `NO_STRIP=1` only on Linux, while Cargo still strips the release executable. The unmodified repository command `pnpm build:linux` completed `.deb`, `.rpm`, and AppImage packaging on 2026-08-10 without extracting or replacing linuxdeploy. The AppImage launched for six seconds from an isolated configuration directory without localhost/fatal output; its SHA-256 is `f1772e87b25791ed63653cb9b361f237440a19174972b05c017608ee7a62abba`.
- [x] Replace the private bundled application artwork with the user-supplied 1254×1254 `BGDESTROYER9000_LOGO.png` (SHA-256 `8dfbd1e4fe82fa5e6453a64575bff7636947777525b93690bbf6a2b5cb4afe49`), superseding the earlier source hash. Regenerate every Tauri desktop bundle icon from this source; the root artwork remains private and is not rendered inside the workbench.
- [x] Make the background-control trigger self-evident: the persistent top-bar action now reads `DESTROY`, uses a high-contrast crosshair treatment, and keeps the existing exclusive/toggle/Escape panel contract. The compact 200%-zoom shell retains an icon-only form only where the text cannot fit.
- [x] Build a bounded on-demand result inspector before adding more processing breadth: original/result/split views, draggable and keyboard-operable comparison, checker/white/black/custom preview backgrounds, 50–200% zoom with scroll/drag pan, output reveal, and safe reprocess. Rust fixes preview dimensions, serializes all full-image memory work, and drops superseded requests before decode. Frontend/Rust tests, a real 200% visual pass, keyboard review, production Tauri build, and direct AppImage launch/no-startup-network smoke passed on 2026-08-08; browser-level interaction automation remains part of the broader accessibility item.
- [x] Make the fundamental source-type choice explicit before the exact engine selector: `Photo or product` selects the catalog-default AI model, while `Logo, text, or graphic` selects the built-in graphics method. This prevents high-contrast dealership artwork from being sent through the photo model while preserving the full catalog selector and 0–100 strength control. On 2026-08-10 the exact private `111.png` case retained all lettering/rules through `Graphics & Text`; the requested Ranger photo ran through U²-Net Portable. Both outputs were written atomically beside their inputs, and a production AppImage containing this UI was built and copied to `/home/user/Desktop/BG-Destroyer-9000.AppImage`.
- [ ] Promote multiple AI background models only through section 2. General Lite and the reproducibly exported Lite Matting graph have now failed the current exact-case/resource preflight and remain candidate-only; do not substitute a worse model merely to populate the selector. Expose only a future approved artifact through the existing catalog. Do not reproduce Orenvo's BEN2/HR labels without current-ORT, memory, provenance, and all-platform evidence.
- [x] Introduce a typed, ordered image-operation pipeline before converter/upscaler/watch work. `ImagePipeline` fixes mandatory oriented decode → optional background removal → one mutually exclusive resize/upscale slot → explicit encode → atomic persist. Strict serde rejects unknown/missing/unsafe fields. The frontend emits schema v2; schema v1 remains executable only for backward-compatible removal-to-transparent-PNG pipelines with legacy suffix naming and `rename` or `replaceExistingOutput`, while schema v2 executes model-free conversion and reviewed resize/codec stages and rejects reserved upscale shapes before model preparation. Frontend IPC sends the versioned pipeline, input overwrite is invariant, and every terminal result records the exact attempted pipeline without relabeling a recoverable older output after failed reprocessing.
- [x] Add conversion/resize/compression as one shared Rust pipeline: model-free or removal-first PNG, JPEG, lossless WebP, BMP, and TIFF; format-specific quality/effort/alpha contracts; `fit`/center-cropped `fill`/`stretch`; strip-only metadata policy; Rust filename preview; exact user-initiated one-sample encode; per-item output facts; and exact completed-batch byte/format summaries. Resize is scene-linear and source-alpha-premultiplied, removed alpha remains source-bounded, memory is serialized and aggregate-capped, TIFF declares unassociated alpha, and WebP is conservatively capped at the pinned decoder's 16,383-pixel round-trip limit. Future byte-budget JPEG is specified as an exhaustive real-encode search with typed unattainable failure; no “visually lossless” claim is made.
- [x] Add a single naming/collision layer used by every operation: schema-v2 literal-safe prefix/suffix plus optional queue-order `u32` numbering and exact Rust preview; explicit rename/skip/replace; lowercase-plus-NFC collision identity for UTF-8 names and native-exact identity for non-UTF-8 names; one-scan destination inventories; RAII reservation across concurrent active jobs; batch-input and symlink-alias protection; parent-traversal rejection; pre-write occupancy rechecks; and atomic final persistence. Skipped items are terminal at 99%, never decode, never claim/reveal the pre-existing path, and can be explicitly reset for retry.
- [x] Establish a qualification-only codec lane without widening the release surface: strict `codecs/candidates.json`/schema plus a fail-closed standard-library validator and tests; content-addressed evidence, named legal review, hidden-RGB/alpha/color/resource contracts, and exact four-target status; a CI guard that audits the desktop normal/build graph on all release targets for known candidate packages, native links, `image` AVIF features, and OS codec APIs; and measured rejection evidence for the unchanged `image` 0.25.10 AVIF shortcut. The registry is intentionally non-runnable and now contains one AVIF research candidate with its promotion interlock closed. Candidate-agnostic external fixture definitions remain empty/incomplete, while candidate-bound run/result contracts, native probes, and the offline Linux source-build diagnostic remain qualification tooling only; none adds a production dependency, schema-v3 option, picker extension, or UI support.
      A parallel static v2 evidence lane now replaces free-form execution intent with typed fixture requests and exact verified generator/source/license/media bindings; requires an independent decode receipt for every accepted decode container, accepted encode expected container, and passing encode candidate container; binds exact pixel facts, causal integer timing, candidate/runtime/runner-build identity, and an immutable coverage matrix; derives structural independence instead of trusting a boolean; and fixes every promotion/review claim false. The fixture and receipt validators now fail closed when a semantic class is vacuous or contradicted: hidden-RGB cases must contain and exactly preserve nonzero hidden RGB, soft-alpha cases must contain partial alpha, `quality-100-lossy` must request quality 100 and observe bounded nonzero RGB loss with exact alpha, receipt duration cannot exceed its invocation timeout, rejected stages cannot misstate whether full decode began, and accepted container generators must be structurally disjoint from their independent decoders. V2 now explicitly rejects `definition-complete` under `semantic-fixture-attestation-contract-pending`; a reviewed successor must add content-addressed semantic attestations, repeated fresh-process determinism, and frozen numeric bounds before reopening that state. The shared candidate-contract module gives v1 and v2 one canonical execution-contract projection. Runner-build manifests bind the exact 15 role/path-labeled shared modules, readers, validators, schemas, and two descriptor launchers to the executing application-revision checkout, then preflight at most 80 unique build-bound files and 8 GiB before opening them; direct run-descriptor inputs are separately capped at four unique files and 4 GiB. Fixture/run/result roots use schema/id v2, while the first receipt and runner-build types honestly use schema/id v1. V2 currently accepts AVIF only, fixes HEIC/HEIF to `blocked-legal`, rejects legacy registry evidence before the v1 path reader, and uses Linux-only descriptor-anchored consumers. No v2 evidence document or runner is checked in; contract tests are validation scaffolding, not truthful execution evidence.
- [ ] Qualify AVIF input and output independently. Decode through a project-owned bounded wrapper over immutable `libavif` 1.4.2/dav1d sources; encode through direct `libavif` with an immutable libaom backend, explicit 8-bit 4:4:4, unassociated dirty alpha, alpha quality 100, quality 1–100, reviewed effort mappings, and bounded workers. Direct pinned `ravif` 0.13.0 is retained only as deterministic rejection evidence after its controlled path changed 148/1,073 alpha samples by one. Require archive identities/offline builds, parse-before-decode limits, transform/premultiplication/color parity, exact alpha evidence, production-entry-point fuzzing, notices/SBOM/patent review, and installed Linux x64, Windows x64, macOS arm64, and macOS x64 package smokes before adding schema v3 or UI support. The final 2026-08-09 Linux x64 diagnostic v4 has two fresh network-isolated builds bound to candidate record `c4f6735d55c23e4c36ecd0afce28f65d8811bc2802c719c54a7d323557d5e2a4`: content-addressed source report `8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95` / 15,940 bytes and native inventory `7904ea606890347de816625ec186a9d135bfe52486739d98792ec02e3f51253e` / 58,183 bytes. V4 binds the exact driver, registry validator, verified-file reader, wrapper CMake, and probe sources; derives artifact identities from copied destination bytes; runs all four symbol inventories against those copies; and copies, re-hashes, executes, and inspects the exact combined-stack executable recorded in each run. Both runs reproduced exact dav1d (`8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5` / 2,036,884), libaom (`9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4` / 7,372,012), decoder-only libavif (`72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0` / 447,034), combined libavif (`d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7` / 468,228), and combined probe (`c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114` / 7,904,344) identities at a fixed virtual path. Each exact mode-`0500` probe performs a bounded fixed-memory 2×2 straight-RGBA8 AOM encode and dav1d decode through the combined libavif public API, checks the decoded 2×2 8-bit YUV444-plus-alpha contract and all four exact alpha samples, and reports `fixed-rgba8-2x2-aom-encode-dav1d-decode-ok`. This closes the prior wrapper-allocation/session-only overclaim; it is still a tiny same-stack smoke, not independent-decoder, color-parity, external-corpus, production-entry-point, or package evidence.
      The driver now enforces live 8 MiB per-stream and 16 MiB aggregate command-log limits across both clean runs, kills and reaps the isolated process group on overflow or timeout, persists logs before use, and emits no successful report after a bounded-command failure; the accepted bundle has 68 logs totaling 604,972 bytes. The standalone descriptor-anchored consumer validates the current registry/candidate binding, canonical report and inventory, producer sources, source snapshots, exact Linux recipe/tool identities, 34 isolated commands, 8 static artifact instances plus 2 probe instances, copied-artifact symbol targets, runtime/dependency observations, cross-run bytes, and every negative non-promotion claim. Current validation accepts the final v4 bundle, rejects the pre-log-cap v4 bundle on producer identity, and rejects v3 on schema identity. A new path-free `bgd-codec-source-build-payload-descriptor-v1` and validator expose only the freshly derived registry/candidate/target/report/inventory/count/probe/negative facts. Each validation recomputes the report path from its hash and reconsumes the complete raw v4 bundle; the descriptor cannot be reused as a trust receipt, fixes its registry gate effect to `none`, and satisfies an empty registry-payload-bridge list. The real final v4 bundle passes this bridge, while forged/stale descriptors, checkout-contract drift, promotion claims, and bounded-JSON recursion fail closed. This is a typed aggregation boundary only, not the still-missing registry promotion bridge. The decoder probe retains exact `decoder-only-v1` and `combined-candidate-v1` profiles with source-input-set identities `8088cc953a40795754a1c9b58d10b68b586422f28288357c368bc33a18497de5` and `5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573`; both run the same 45 Linux preflight/decode tests. A separate public-API quality 1–100 diagnostic preserves all 1,073 alpha samples for fixture fingerprint `6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748`, but same-libavif decode is not independent parity and quality 100 remains lossy. The hardened procedural definition-input generator independently fixes raw RGBA8 `4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1` / 4,292 bytes and alpha8 `eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8` / 1,073 bytes; two isolated `python3 -I -S` runs reproduced v2 report self-hash `eaf39d73979147ad2af7e211f59714d34f1e114ec98c489294a327722595d101` and raw report hash `f483f3a4603b9e6190bf13a739761297833bfa9f019fcecda9992255f5750b10` / 4,447 bytes. An independent audit caught and fixed a child-directory replacement gap: generation and verification now rebind the opened `artifacts/` device/inode to its live parent entry before and after verification and after each artifact publication, with adversarial regressions and scoped rollback. Linux `/proc`, the transitive Python/runtime and loader buffer, runtime network activity, and same-user check/use intervals remain explicitly unproven; a stable isolated output parent is required. The tool remains definition input only—not a licensed, independently decoded, definition-complete, execution, or promotion artifact. The target-independent source-legal inventory (`c83ec0cfb36ebb0b29debe873319dede193e956f56aeaa397680469527cba003` / 17,993 bytes) still provides no license, redistribution, patent, notice-completeness, SBOM, or promotion approval. The registry promotion bridge remains deliberately unimplemented; path independence, transitive toolchain closure, isolated-host evidence, complete resource bounds, fuzzing, independent parity, legal review, and the other three target-native/package results remain blockers.
      The isolated `tools/codec-probes/avif-case-worker` now keeps its pure protocol default and adds a feature-gated Linux x64 binary that requires its own and both dependency `qualification-only` opt-ins plus exact `combined-candidate-v1`. It has no path or filesystem protocol field, reuses `decode_with_phase` and `encode_rgba8` without copying image stages, maps only provable candidate failures to rejections, and turns malformed/unprovable/invariant/resource errors into worker errors. A deterministic description request discloses the fixed qualification identity without path, clock, host, user, PID, or environment facts. The default protocol suite passes 12 tests; combined native clean-1 debug and clean-2 release runs pass 18 library and 3 process tests, reproduce a byte-identical 8,521,608-byte worker SHA-256 `c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`, reject missing-own-opt-in and decoder-only archive controls, and have no dynamic AVIF/AOM/dav1d/RPATH dependency. There is still no immutable supervisor, corpus runner, v2 result producer, independent implementation, registry bridge, or promotion evidence. `HANDOFF.md` records the exact next order and current external v4 paths.

- [ ] Add decode-only HEIC/HEIF only after a named human provides written HEVC-patent and LGPL packaging clearance. If cleared, qualify security-reviewed shared `libheif` 1.23.1 plus `libde265` 1.1.1 with plugins, encoders, unrelated codecs, and OS codec discovery disabled; strict native limits; apply-once transforms/color/alpha fixtures; application-path sanitizer fuzzing; replacement/relinking compliance; and clean four-target installed-package smokes. Do not add HEIC encoding or rely on an optional OS codec pack.
- [ ] Add DDS import through a bounded Rust decoder only after BC1–BC5/uncompressed fixtures, mip/array/cubemap rejection rules, decompression-size limits, alpha semantics, and actionable per-variant errors pass. Feed decoded pixels into the same preview/background/upscale pipeline; keep DDS export out of scope initially.
- [ ] Add saved solid-color, blurred-source, and custom-image background composites only after inspector preview parity is proven. Make flattening explicit, define output alpha/format behavior, orient both images first, specify crop/fit and color-space policy, and test preview pixels against exported pixels.
- [ ] Qualify open-source photo and illustration upscalers independently. Require immutable weights, reproducible conversion, tile/overlap contracts, CPU and optional-provider parity, memory limits, 2×/4×/8× composition policy, anti-halo golden metrics, and cross-platform package smokes before manifest promotion.
- [ ] Add presets only as versioned, inspectable option bundles. Begin with user presets and exact-dimension templates; place dated social-platform presets behind a data revision so stale dimensions are visible and testable.
- [ ] Add opt-in workflow history with a documented retention policy, schema migration, clear/delete/export, per-file results, settings snapshot, storage delta, and re-run that revalidates missing inputs/models. Default to no retained input paths until the user enables history.
- [ ] Add watch folders only after the shared pipeline/history contracts exist. Require explicit roots, startup state, recursive policy, file-stability debounce, output-loop prevention, deduplication, failure quarantine, sleep/wake recovery, and a visible pause control; never run as a hidden service by default.
- [ ] Add OS-native “Open with/Process with” integrations per platform instead of a Windows-only registry assumption: Windows Explorer verbs, macOS Finder/Shortcuts integration, and Linux desktop actions where supported. Installation/removal must be explicit and reversible.
- [ ] Add bounded parallelism only after per-engine peak-RSS/latency benchmarks. Separate decode/encode concurrency from heavyweight inference concurrency, expose truthful Standard/Performance descriptions, preserve output order, and retain cancellation/error isolation.
- [ ] Add Pause/Resume only with an explicit queue state machine, durable scheduling boundaries, and race tests for pause/stop/retry. Do not imply that a running ONNX call is paused; current inference needs a proven termination handle first.
- [ ] Add a signed, opt-in update channel only with release-manifest signatures, strict semantic-version parsing/comparison tests (including prereleases and malformed metadata), version/channel display, release notes, rollback guidance, and no silent background download. Manual update checks remain acceptable; no licensing or device fingerprinting will be introduced.

### Recorded monetization brainstorm — not an active feature

Keep the application unrestricted and free. A possible later revenue path is a first-party project/service promotion strip shown only below the empty-queue drop target, removed as soon as an image is queued, plus voluntary honor-system supporter mode that hides the strip and shows a supporter badge. Each release would carry a default creative; a user-initiated update check could later retrieve a signed replacement creative and its destination, while an unavailable network would show bundled offline artwork. This is explicitly not approval to add an ad network, feature gate, account, analytics, device identifier, silent request, or any network behavior today. Treat the signed manual-update prerequisite above as the earliest dependency before revisiting this idea.

Active handoff: the shipped schema-v2 conversion/resize/compression/naming pipeline remains complete; AVIF remains an unfinished diagnostic-only qualification task. Its checked fixture manifest is empty, and no schema-v3 option, picker/IPC value, production dependency, or release-package support has been added. The static v2 lane rejects vacuous semantics and false definition-complete claims. Its runner-build identity now binds the exact 15-source checkout closure, including the candidate-supervisor and independent-join launchers. The Linux-only independent handoff validates a descriptor, runs the candidate in its existing sandbox, opens only the descriptor-bound independent executable through an inherited FD, and returns a verified path-free result without persistence. It is not a fixture receipt, corpus run, colour-parity conclusion, structural-review conclusion, registry bridge, or promotion evidence. All product and cross-platform package gates remain as recorded below and in `HANDOFF.md`.

**AVIF checkpoint correction (2026-08-09):** The older active-handoff sentence
below that calls the case worker “pure … 11/11 tests and no native feature, build
script, or binary” is superseded. The isolated worker now has a pure default
protocol library (12 tests) and an explicitly opt-in Linux x64 `native-worker`
binary. It requires its own and both probe sentinels plus the exact combined profile,
uses the phase-bearing direct decoder and direct encoder rather than duplicating
image stages, and passes 19 library plus 3 process tests in clean-1 debug and
clean-2 release builds. Its reproducible release binary is 8,521,608 bytes with
SHA-256 `c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`.
It remains a one-case transport only: no supervisor, corpus execution, v2 result,
independent decode, registry bridge, or promotion evidence exists.

**AVIF supervisor checkpoint correction (2026-08-09):** The preceding historical
statement that no supervisor or v2 runner exists is superseded in this narrow sense:
the default worker protocol now has 13 tests, and the separately gated
`tools/codec-probes/avif-case-supervisor` launches one fresh copy of its own native
worker on Linux x64. The worker now passes 19 library and 3 process tests in the
combined debug/release builds. It accepts only fixed descriptor-derived decode/encode CLI
terms and stdin, streams the exact fixture bytes through the canonical worker
frame, clears the child environment, installs a parent-death signal, address-space
limit, user/network namespace, uid/gid maps, and `no_new_privs`, and treats timeout,
signal, malformed output, or worker error as a supervisor failure. The 15-source
v2 runner-build contract now binds a descriptor-driven launcher that opens the
verified supervisor binary and fixture handles, runs exactly one bound case, and
retains no artifacts. This remains Linux-only diagnostic execution, not a corpus
runner, v2 result-attestation producer, independent decoder, registry bridge,
production codec, or promotion evidence.

**AVIF independent-decoder research checkpoint (2026-08-09):** The next unblocked
subtask is not a second use of libavif/dav1d/libaom. `libheif` is rejected for this
role because its documented AVIF decoder backends overlap the candidate. An external
Apache-2.0 `libgav1` source candidate at immutable commit
`7242c562cb83b18de96bd9a5df94bb1bff4fb329` is the first structurally disjoint AV1
decoder candidate. It cannot yet verify AVIF: it needs a separately implemented
narrow container extractor, deterministic YUV-to-RGBA8/alpha/color contract, sealed
source build, exact plane parity, and reviewed structural relation. Details and the
external archive observation are in
`docs/codec-qualification/independent-avif-decoder-research.md`; no fixture,
descriptor, attestation, desktop dependency, or promotion state changed.

**`libgav1` source-build contract checkpoint (2026-08-09):**
`docs/codec-qualification/libgav1-source-build-contract.md` fixes a Linux x64,
network-unshared, virtual-path-normalized 8-bit static build: source archive
`5c2a7b733392a31f4182644abb1e83c32d1aa2027efdd1915ba16bf6a294d731`, explicit
standard-mutex/one-thread/no-logging definitions, no examples/tests, and no ambient
flags. Two fresh preflights reproduced `libgav1.a`
`4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` / 2,501,492
bytes, with all 117 C++ commands carrying the required definitions. This does not
yet create a build-report producer, native probe, AVIF extractor, source/color
parity evidence, fixture/receipt, package support, or promotion state.

**Independent probe contract checkpoint (2026-08-09):**
`docs/codec-qualification/independent-avif-probe-contract.md` now confines the
future independent stage to candidate-encoded AVIF output, requires a separately
written bounded single-extent extractor and public-C-API libgav1 lifecycle, and
fixes the 8-bit full-range BT.601 integer conversion plus straight dirty alpha
semantics. Candidate-side regressions now prove the exact
`ftyp`/`meta`/`mdat`, two-item, single-extent layout at qualities 1/50/100 and
dimensions 1×1, 2×3, and 37×29 with all alpha classes. The explicit remaining order
is resource/callback adversarial tests, exhaustive integer colour bound, raw
sample/plane cross-binding, then descriptor integration. The new
The default `tools/codec-probes/avif-libgav1` pure Rust extractor independently
validates this narrow profile and lends only checked primary/alpha AV1 ranges; its
synthetic adversarial cases and a one-way candidate-test integration pass. The
default build has no native codec/candidate-crate dependency and does not decode
AV1. The later 2026-08-10 native-wrapper checkpoint below supersedes the earlier
absence of native linkage/callback/conversion work; fixture evidence, receipt, and
release behavior remain absent.

**`libgav1` source-build producer checkpoint (2026-08-10):**
`tools/codec-qualification/build_libgav1_linux.py` now turns the sealed source
recipe into a fail-closed Linux x64 diagnostic producer. It requires the immutable
archive by SHA-256/size, validates its exact flat topology, no-follow snapshots it,
uses two fresh network-unshared Bubblewrap builds at the fixed virtual path with
only the documented six environment variables, rejects warnings/unused CMake cache
variables, checks all 117 C++ compile commands for the four required definitions,
and preserves read-only static/header snapshots plus a bounded command log and
symbol inventory in an external content-addressed report. The first report is
external `/tmp` evidence
`992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12`; both
archives were byte-identical at the recorded `4a426…cf4b` / 2,501,492 bytes. This
on its own closes neither wrapper linkage, AV1 decode/parity, a receipt, a fixture,
a transitive toolchain closure, a release target, nor a promotion gate.

**`libgav1` native-wrapper checkpoint (2026-08-10):**
`tools/codec-probes/avif-libgav1` now has a default-off `native-probe` feature
that accepts only the sealed external source-build report
`992f59…b12`, its report-root clean-1 `libgav1.a`/seven-header snapshot, and the
recorded GCC/ar/ranlib identities. The separate C boundary uses only libgav1's
public C API, configures one thread/no frame parallelism, owns all callback
allocations, checks dimensions/depth/format/borders/stride/allocation sums before
allocation, lends raw planes only while its decoder remains live, requires no
second frame and successful EOS, and rejects ambient compiler/pkg-config controls.
Default extractor tests still pass; sealed debug/release native callback and
lifecycle suites pass, while missing sentinel and a deliberately tampered copied
archive fail closed. The release test executable has only C/C++ runtime dynamic
dependencies and no RPATH/RUNPATH or AVIF/libaom/dav1d/libheif dynamic lookup.
An ignored external smoke then joined the extractor to the wrapper for three
retained 37×29 candidate containers at quality 1/80/100. Each reached sequential
primary/alpha decode, project-owned BT.601 conversion, raw plane/container/RGBA
hashing, and observed full-range alpha CICP 2/2/2, now frozen in the wrapper. It
is not descriptor-bound or colour-parity evidence; fixture-matrix coverage,
receipt-level plane/container cross-binding, package, and promotion behavior remain
absent.

**`libgav1` descriptor-handoff checkpoint (2026-08-10):** The native feature now
also builds a path-free `bg-avif-libgav1-independent` executable. It independently
parses only a canonical successful candidate `Encoded` response, checks its payload
hash and EOF, runs the narrow container/extractor/public-API decoder/fixed-point
conversion path, and emits a fixed `BGDLGJ01` result that binds candidate-response,
container, sample, visible-plane, RGBA, and alpha identities. The new Linux-only
`run_avif_independent_join_v2.py` uses one already-validated v2 descriptor context,
calls the existing candidate supervisor, opens only the independent fixture
generator's verified executable through an inherited FD, and runs it fresh with an
empty environment, Bubblewrap network namespace, `no_new_privs`, and descriptor address-space
limit. It validates the independent result before forwarding it and creates no
artifact or receipt. The runner-build source contract now has 15 exact roles and
binds both launchers. Synthetic descriptor/FD/sandbox tests and a real retained
quality-1 candidate-response handoff pass. The checked fixture remains incomplete,
so there is no actual descriptor evidence, frozen-matrix colour comparison,
independent receipt, corpus run, or promotion change.

**External fixture prerequisite (2026-08-10):** The next planned real accepted
encode fixture cannot be written truthfully yet. V2 requires every independent
generator to carry externally cached, named-human-approved license evidence, while
the repository deliberately has no fixture manifest or external media/cache to
bind. Do not synthesize an approval or check in a fake descriptor. The independent
unblocked precursor was a content-addressed build record for the actual
`bg-avif-libgav1-independent` executable and recipe; only then can a human-reviewed
external fixture bind that exact decoder.

**Independent executable build checkpoint (2026-08-10):**
`tools/codec-qualification/build_libgav1_independent_runner_linux.py` now produces
the separately documented `bgd-libgav1-independent-runner-build-linux-x64-v1`
record. It no-follow snapshots the exact seven Rust/C build inputs, invokes
`cargo vendor --locked --offline --versioned-dirs` in a network-unshared empty
environment, rehashes all 13 vendored registry packages against the snapped lock,
then builds/tests the sealed native feature twice from fresh sources at a fixed
virtual path. Each run rechecks the sealed external libgav1 source-build
report/archive/headers before and after, preserves bounded command logs and exact
tool identities, and fails on RPATH/RUNPATH or dynamic AVIF/libaom/dav1d/libheif
dependencies. The first external report is
`a33736bb9379f3d8b7d278b3b0fe17a4f3d20f29a23723c9f156d775efea3085`; both
`bg-avif-libgav1-independent` artifacts matched
`b1d70686aa291d114d933639989eb4dbf6eae656616948b3c9996d8c7cc0aa85` /
2,526,552 bytes. It is deliberate same-host diagnostic evidence only: Cargo's
vendored source closure is rehashed, but the Rust/sysroot/linker closure and host
filesystem remain unproven, and no fixture, receipt, colour parity, package, or
promotion state changed. The fixture remains blocked on named-human license
approval; do not fabricate it. The next independent AVIF foundation is the required
exhaustive integer colour-conversion bound against the candidate implementation.

**Independent integer baseline checkpoint (2026-08-10):** The native-only
`fixed_bt601_rgb8` routine now owns the project's YUV444-to-RGB integer formula and
the production conversion loop calls it directly. A 16,777,216-tuple ordered
`Y,U,V` exhaustive test freezes its packed RGB SHA-256 at
`0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`. This closes
only independent implementation drift. The separate fixed-size candidate-libavif
batch bridge and external `avif-colour-parity` harness now compared all 16,777,216
tuples and recorded `4144728281914f3ee915bd20a5888eb85371ba7c75774c5b975a190bb8d5df19`:
candidate packed RGB SHA-256
`cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, independent
SHA-256 unchanged, maximum channel delta one, first maximum `(20,78,178,G,1,2)`,
and rounding-tie records `R [0,0,0,0]`, `G [474,25,449,0]`,
`B [17408,0,17408,0]`. The runner binds exact source/binary/dynamic-dependency
identities, rehashes source and harness after execution, uses a network-unshared
bounded Bubblewrap process, and fixes every fixture/release/promotion claim false.
This closes only the narrow integer conversion comparison; it does not establish
arbitrary AVIF colour management, independent decoder parity, fixture evidence,
or package support. The exact standalone harness now also has a content-addressed,
two-clean-build record bound to both sealed native source-build inputs and its
rehashed vendored Rust dependencies: external Linux evidence
`/tmp/bg-avif-colour-parity-runner-build-bound.mJpZLh/evidence/avif-colour-parity-runner-build-report.fec9d62d982e59b05638ee909e089baee7b2baab12d81610984ab137c1b2423e.json`
(54,684 bytes). Its producer additionally binds the shared bounded-command helper.
The two mode-`0500` artifacts are byte-identical at SHA-256
`4d2ce1e4e899f4fcfcbdf89f4d3811dbd3856446e0d6725f20146c39a1dde1ba` /
8,349,408 bytes; both retain only the ordinary ELF runtime dependencies, no
RPATH/RUNPATH or dynamic AVIF/AOM/dav1d/libgav1/libheif dependency, and all three
required candidate native symbols. `run_avif_colour_parity.py` now rejects an
arbitrary executable and accepts only a canonical, current-source-bound build root;
it rehashes both clean harnesses, rechecks the report and source identities before
and after running, and freshly verifies `readelf` and `nm` inventories. Its external
record `a52059eea5a05b70a842962de7824e4f718a309b107b31603dbb74b5bce1378a`
(5,978 bytes) binds the runner-build report and relative clean-1 artifact, with the
same exhaustive result. This remains same-host Linux diagnostic evidence: it does
not close the Rust/sysroot/linker toolchain, host filesystem, fixture, receipt,
package, legal, or promotion gaps. Descriptor-bound raw-plane/container
cross-binding is now blocked on an externally cached, named-human-approved fixture;
until that external evidence exists, do not fabricate it or relax the gate.

## 1. Runnable privacy-first baseline

- [x] Bootstrap a pinned Rust workspace and React/Tauri 2 desktop application under the MIT license.
- [x] Implement file and recursive-folder discovery, supported-extension filtering, canonical-path deduplication, native pickers, and whole-window drag/drop.
- [x] Implement a typed queue with per-job states, progress events, retry/removal, batch continuation after errors, and cancellation between images.
- [x] Keep decode, EXIF orientation, RGB/NCHW normalization, ONNX inference, contract-selected alpha postprocessing/resize, source-alpha multiplication, and PNG encoding in Rust.
- [x] Reuse one optimized CPU session per batch and run the batch outside the async UI thread.
- [x] Write transparent PNGs atomically, default to `_no_bg`, avoid collisions with numbered names, and allow explicit overwrite.
- [x] Download the pinned Apache-2.0 U²-Net Portable baseline on first use, verify size and SHA-256 before installation, verify the cache before reporting ready/use, and exclude weights from Git.
- [x] Provide a current ONNX Runtime 1.28 smoke test that loads the real graph and returns a correctly sized alpha image.
- [x] Provide an offline interface with no remote scripts/fonts, no telemetry, an explicit model disclosure, local-processing status, output selection, and source/license link.
- [x] Replace the singular model assumption with a typed, catalog-driven removal-engine selector. Pass the selected engine through batch IPC, reject unknown IDs before inference, and surface every release-qualified manifest model automatically.
- [x] Add a bounded 0–100 removal-strength control with 50 as the exact AI baseline, monotonic foreground-odds refinement, stable zero/one mask endpoints, and engine-specific help text.
- [x] Add an explicit built-in `Graphics & Text` method for high-contrast lettering and rules on smooth backgrounds. Fit a robust cubic border-color surface, retain source RGB/alpha bounds, cover thin marks with a synthetic test, and keep the supplied private regression image outside the repository.

Acceptance: `pnpm --dir apps/desktop build`, `cargo test --workspace`, and the manifest-pinned runtime smoke test pass. One input produces a decodable same-size RGBA PNG and no temporary file remains.

## 2. Quality model qualification — release blocker

- [~] Create `tools/model-export/` with a locked Python environment and container digest. Export the exact BiRefNet-lite-matting checkpoint in `models/candidates.json` as FP32 opset 17 with fixed `[1,3,1024,1024]` NCHW `input_image` and `[1,1,1024,1024]` FP32 `alpha`; embed sigmoid in the wrapper and export only the final prediction. The locked host workflow and pinned container base are implemented and the real export passes; Docker and Podman are absent on the qualification host, so the final built-container image ID still needs external evidence.
- [x] Record the exporter OS/container, Python, PyTorch, ONNX, opset, deform-convolution exporter revision, complete command, source hashes, produced byte size, SHA-256, and ONNX checker result. Two clean exports must be byte-identical. If they are not, document graph-level equivalence and make graph canonicalization deterministic before continuing. Three clean Linux-host exports are byte-identical at `9a76e3d01ae507a79e4f83a7f24a1e2760b1de1ed93fc86bca8d507c01e4419c` / `223748620` bytes; see `docs/model-qualification/birefnet-export.md`.
- [x] Record the author-published BiRefNet General Lite, General, and Matting ONNX artifacts as candidate-only entries with exact hashes/sizes, tensor contracts, and Linux ORT 1.28 CPU inference evidence. Keep all three out of the release manifest until export provenance, licensing, golden quality, resource limits, and every supported platform pass.
- [~] Build a permissively redistributable golden set with at least 60 images: portraits/hair, fur, products, thin structures, translucent edges, multiple objects, empty/background-only, square, portrait, landscape, RGBA, and EXIF orientations 2–8. The external-cache materializer verifies 60 cases/159 artifacts, all 40 independent natural identities, every category/aspect/orientation/RGBA minimum, deterministic procedural and linear-light composite contracts, fail-closed hash-pinned downloads, an executable content-addressed metric policy, a content-addressed exact-alpha attestation registry, and per-item license evidence. It remains incomplete because 39 Commons records await human legal sign-off, their live binary URLs need immutable approved mirrors, the corpus sits exactly at several minima with no rejection buffer, and their estimated/binary mattes are diagnostic rather than automatic promotion ground truth. The exact-alpha registry contract is implemented but intentionally empty; promotion remains blocked until exact evidence covers every category and includes at least eight independently reviewed exact-recomposited sources.
- [~] Bind every qualification run to the producer and runtime that created it. The runner requires the descriptor revision to match `BG_DESTROYER_BUILD_REVISION`; unbound builds accept only an all-zero diagnostic revision, label the report, and cannot be promoted. `describe-build` emits a content-addressed runner build manifest containing the runner hash/size, target, profile, full compiler identity, queried ORT version/build identity, crate/API version, explicit CPU execution-provider and session settings, and exact ORT source locator/revision/hash/build flags/linkage. A source-bound release runner requires complete static-linkage metadata. The descriptor pins the runner and manifest, the output retains both, and the evaluator re-hashes and cross-compares the complete resolved identity. Linux source-bound diagnostics pass; final promotion evidence still requires a nonzero application revision, an isolated immutable-input host, and equivalent target-specific evidence.
- [~] Freeze and diagnose the author-published BiRefNet General Lite ONNX (`5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333` / `224005088` bytes) with raw-logit `output_image`, external sigmoid, float32 bilinear resize, and source-alpha bounding. The qualification-only contract, current-ORT Rust smoke, private reported-banner regression, and strength-50 comparison over all 20 currently materializable exact cases are complete. General Lite improves group-balanced SAD to 0.3805× U²-Net and preserves the reported lettering, but fails geometry/orientation and translucent category ceilings, fails 12/20 absolute guardrail cases, and uses roughly 6.4 GiB peak RSS. It is rejected as the current Balanced release choice. The unavailable 40 natural cases and human review remain external evidence gaps, not a reason to weaken the observed rejection.
- [x] Establish and automate a fail-fast preflight for the next Balanced candidate before full parity work: immutable weight identity and plausible redistribution rights; disclosed training provenance; reproducible FP32 export; standard operators on current ORT; production-equivalent preprocessing/postprocessing; peak RSS below 3 GiB on the defined host; preservation of the private reported banner; and all 20 exact-procedural guardrails. `models/preflight/balanced-v1/policy.json` fixes the ordered contract; the standard-library validator pins it, the candidate snapshot, the catalog reference, and any later local evidence. Its BEN2 record is valid only as a `blocked-before-export` decision at `checkpoint-redistribution-rights`; CI proves a request for export permission fails. BEN2 must not be downloaded, exported, benchmarked, or promoted until named written checkpoint-redistribution and proprietary-22K training-data dispositions are approved. The rejection is recorded in `models/candidates.json` and `docs/research.md`; absent approval, watch only for first-party S2DiNet artifacts. A one-image showcase cannot bypass the 20-case strength-50 raw-alpha gate.
- [ ] Compare PyTorch FP32 and ORT CPU alpha tensors before PNG quantization for the next candidate that survives preflight. Required across the golden set: mean absolute error ≤ `1e-4`, 99.9th-percentile absolute error ≤ `1e-3`, max error ≤ `1e-2`, identical oriented output dimensions, finite values, and alpha in `[0,1]` after clamp. `bg-inference` exposes the production normalized float model plane and verifies exact graph tensor names/shapes/types; do not spend full-corpus parity effort on an already rejected candidate. Blocked: no candidate survives the preflight as of 2026-08-10.
- [ ] Benchmark the next surviving candidate against U²-Net Portable using ground-truth SAD, MSE, gradient, and connectivity metrics where mattes exist. It must improve group-balanced mean SAD by at least 20%, show no exact-category regression over 5%, meet absolute opaque/empty-scene guardrails, and pass a content-addressed human review for hair, fur, thin structures, and empty scenes. General Lite completed a 20-case diagnostic but failed category/resource gates; exported Lite Matting regressed every represented category, passed only 2/20 absolute guardrail cases, and reached about 10.85 GiB RSS. Neither is promotion evidence. A full qualifying comparison and real reviewer attestation remain outstanding.
- [ ] Obtain written release review that the immutable model-card MIT declaration and upstream MIT text cover redistribution of the exact checkpoint; record training-data provenance concerns. Without approval, distribute the manifest for user acquisition rather than bundling, or reject the model.
- [ ] Run session-create plus one-image inference with current ORT on Linux x64, Windows x64, macOS arm64, and the source-built macOS x64 runtime. Reject unsupported operators; do not downgrade ORT.
- [ ] After every gate passes, place only approved artifacts in `models/manifest.json`, retain U²-Net Portable as a “Fast/Portable” choice, expose the additions through the existing catalog-driven selector, choose the evidence-backed default, and run migration tests for an existing baseline cache.
- [ ] If BEN2's written weight/training-data disposition permits the bounded experiment, revalidate its official graph only as a diagnostic, then execute a strict-load FP32 opset-17 final-output re-export twice from the immutable safetensors checkpoint. Use ImageNet normalization, correct `[height,width]` resize ordering, run parity before quality, reject above 3 GiB RSS, and benchmark `official-minmax-v1` against clamp-only with an epsilon-safe empty-scene rule over the private banner and all 20 exact cases. Never ship the official BEN2 ONNX reference.

Acceptance: a model release report contains immutable provenance, deterministic artifact identity, parity tables, quality tables, timings, license disposition, and green packaged smoke results on all four targets.

## 3. Batch hardening and performance

- [x] Add decoder limits: reject files over 1 GiB encoded, dimensions over 65,535 per side, or over 150 megapixels before full allocation. Surface a per-item typed error and continue.
- [x] Replace coarse progress constants with timed stages and batch ETA; keep progress monotonic and never report 100% before atomic persistence. The Rust pipeline now reports measured decode, preprocess, inference, alpha, resize, encode, and post-sync pre-persist boundaries with elapsed time; the terminal completion event carries the actual elapsed duration only after atomic persistence succeeds. The UI shows the current stage with live elapsed time, uses an indeterminate stage rail rather than a guessed per-item percentage, advances the batch rail only on saved outputs, caps a mixed/failed/cancelled batch at 99%, and derives ETA only from completed atomically saved items in the current batch. It truthfully says it is calibrating until the first such sample exists.
- [x] Add an ORT run-termination handle so cancellation can interrupt the current inference safely. Each batch now owns a fresh one-shot `InferenceCancellation` token. Immediately before a model run, the production Rust path registers a fresh ORT `RunOptions`; a stop request first persists the batch cancellation flag, then calls `RunOptions::terminate` on that exact active invocation. The token is RAII-cleared when the run unwinds and never reset, so an old stop cannot reach a later image or batch. Cancellation is typed through the pipeline, prevents any cancelled prediction from reaching resize/encode/persist, and cancels the remaining queue without turning it into failures. Decode, resize, and encode remain non-interruptible work boundaries, but cancellation is checked between them and by the atomic writer after encoding and sync, immediately before publication; a late stop can never publish a new final output. The stop control now says `STOP BATCH`. Unit tests prove active-handle release, pre-decode suppression, and synced-temporary cleanup; the verified pinned U²-Net Linux runtime smoke waits for a live run before terminating it and passed on 2026-08-10.
- [x] Add resumable model downloads with an ETag/revision guard, while retaining full size/hash verification before install. Add concurrent-download locking across two app processes. The model store now holds a standard-library OS advisory lock beside each model identity for the entire cache verify/download/install transaction. A sibling partial plus strict sidecar binds schema, URL, strong ETag, SHA-256, and byte size; a resume sends `Range` and `If-Range`, and an ETag/range/state mismatch is discarded rather than appended. A no-ETag response may finish but cannot later resume. The final partial is synced, reverified by exact size/SHA-256, and `persist_noclobber` installed. Local HTTP contract tests prove interrupted resume, ETag-change clean restart, and serialization of concurrent callers without duplicate fetches.
- [ ] Benchmark CPU thread counts `1, 2, 4, 8` on a defined 8-core/16-GB reference machine. Select the lowest median latency that keeps peak RAM under 3 GiB for the quality model; persist no hardware identifier.
- [ ] Evaluate CoreML on Apple Silicon behind a runtime capability probe. Gate it on parity thresholds from section 2 and median latency improvement ≥25%; fall back once to CPU on session creation or first-run failure.
- [ ] Evaluate DirectML and OpenVINO only after CoreML. Keep each in an optional build/provider module; never make an accelerator required for a job.

Acceptance: a 500-image mixed batch does not grow memory unbounded, duplicate names never overwrite unexpectedly, corrupt inputs do not stop the batch, cancellation is truthful, and accelerator failure retains the job on CPU.

## 4. Native release engineering

- [x] Pin Rust, Node, pnpm, frontend packages, Rust crates, model revision/hash, and GitHub Actions commit SHAs; commit both lockfiles.
- [x] Add CI for TypeScript build/tests, Rust format/lint/tests, the real model smoke test, and native-shell compilation on Linux x64, Windows x64, and macOS arm64.
- [~] Turn the native-shell check into a release-path package preflight: all three primary target runners now install the pinned Node/pnpm dependencies and build target-native packages through the root launcher; Linux builds `.deb`/RPM/AppImage, then launches the AppImage headlessly from an isolated configuration directory and rejects development-server/fatal output. Release jobs apply the same Linux `NO_STRIP=1` policy even when the Tauri release action invokes its CLI directly. The workflow definition is syntax-validated locally; its first hosted Windows/macOS/Linux package runs are still required before this becomes release evidence.
- [~] Add native tag builds for `.deb`/AppImage, NSIS/MSI, Apple Silicon app/DMG, and a separately labeled Intel app/DMG. Intel builds ORT 1.28 from pinned source; the workflow must run successfully on `macos-15-intel` before this item becomes complete.
- [ ] Configure protected release environments and Windows Authenticode plus Apple Developer ID signing, hardened runtime, notarization, and stapling. Unsigned local builds must remain possible.
- [ ] Add a packaged smoke harness per target: install/launch, assert no startup network, download/verify the model, process portrait and landscape golden inputs, decode outputs, cancel a batch, and uninstall. A manual final-AppImage Linux launch/window/no-socket check passes; it does not replace automated install/uninstall, processing/cancellation, transient-network tracing, or Windows/macOS package evidence.
- [ ] Generate CycloneDX SBOMs for Cargo and pnpm, complete license notices from both lockfiles, model provenance, artifact SHA-256 files, and a release manifest. Fail release on forbidden/noncommercial/unknown licenses.
- [ ] Produce unsigned reproducible artifacts before signing. Compare hashes across two clean builders, then document which signing/notarization bytes make final packages intentionally non-reproducible.
- [ ] Document WebView2 policy: online bootstrapper for normal Windows installers and a separately labeled full-offline installer with the offline runtime. Test both on a clean Windows 10/11 VM.
- [ ] Establish a self-hosted Intel Mac release runner before GitHub removes `macos-15-intel`; keep Intel CPU-only and publish it as legacy support rather than Universal 2.

Acceptance: a protected tag creates signed/notarized draft artifacts for all four targets, checksums/SBOM/notices accompany them, and every installed package passes its golden offline smoke test.

## 5. Stable-release UX and accessibility

- [x] Add keyboard-first queue selection/removal/retry, visible focus validation, screen-reader live announcements that do not spam per-percent progress, and 200% zoom tests at the minimum window size. Queue rows are roving-focus list items: Arrow keys/Home/End select, Delete/Backspace removes, `R` retries terminal work, and Enter opens a stable result. Mouse controls retain shortcut-bearing hover hints. A dedicated polite live region announces queue changes and terminal job transitions only; stage/progress events never enter it. At the 1020×720 native minimum viewed at 200% (about 510×360 CSS pixels), a compact fixed shell keeps the command bar visible and confines overflow to the queue/drawers rather than the document. Component tests exercise selection/removal/retry and non-spam terminal announcements; a stylesheet contract test locks the compact breakpoint.
- [x] Add before/after inspection with a checkerboard, split view, zoom/pan, and original/result reveal. Load previews through fixed Rust-bounded data URLs only; do not expand the asset protocol filesystem scope.
- [x] Add output background preview without mutating exports. PNG, lossless WebP, BMP, and TIFF retain straight alpha; an explicitly selected JPEG encode flattens over its selected solid matte in linear light.
- [x] Persist non-sensitive preferences (naming template and numbering, collision policy, output format/codec options, resize settings, and model choice) in the platform config directory. Never retain recent input paths without an explicit opt-in. Versioned strict preferences live only in the platform app-config directory, validate every option before use, and publish atomically. The current CPU-only provider is mandatory rather than user-selectable, so there is no provider preference to store. Queue/input/output paths, history, image bytes, and identifiers are structurally absent.
- [ ] Localize user-facing strings only after copy stabilizes; include pseudo-localization and long-path tests first.
- [ ] Complete Windows 10/11, macOS 14+, Ubuntu 22.04/24.04, and current Fedora manual QA covering Unicode paths, network loss, read-only destinations, low disk, corrupt model cache, sleep/wake, and multi-monitor scaling.

Acceptance: no critical WCAG 2.2 AA findings in the primary flow, all failures are actionable per item, privacy claims match observed network behavior, and manual QA is signed off per platform.
