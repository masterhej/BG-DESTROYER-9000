# Technology and model research record

Research baseline: August 2026. Revalidate version-sensitive findings before changing the architecture or release matrix. This document records why the current choices were made; `plan.md` is the execution authority.

## Decision summary

- Desktop: Tauri 2 native shell, Rust backend, React/TypeScript/Vite system-webview frontend.
- Production boundary: images stay as filesystem paths across IPC; decode through persistence lives in Rust.
- Inference: in-process ONNX Runtime, CPU execution provider mandatory, one reusable session, optional providers only after parity/performance gates.
- Runtime model today: U²-Net Portable as a small, known-working baseline.
- First Balanced candidate evaluated: the author's FP32 BiRefNet General Lite ONNX artifact. It is retained for research because its graphics/text gains are real, but the current exact-case diagnostic exposes orientation/translucency regressions and its roughly 6.4 GiB Linux peak RSS exceeds the planned ceiling. It is not a release model.
- Additional quality candidates: the author's official BiRefNet General and Matting ONNX release artifacts remain research candidates. This project's reproducibly exported Lite Matting artifact is retained as negative evidence after failing the current quality and resource preflight.
- Distribution: target-native builds for Windows x64, Linux x64, macOS arm64, and separately labeled legacy macOS x64. Models download on first use rather than inflating every installer.

## Desktop technology comparison

| Stack          | Executable/UI reality                                            | ML integration                                    | Desktop UX and packaging                                       | Main cost                                                         | Decision                             |
| -------------- | ---------------------------------------------------------------- | ------------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------- | ------------------------------------ |
| Tauri 2 + Rust | Native PE/Mach-O/ELF; UI uses the OS webview, not native widgets | Excellent Rust/C FFI, threads, and memory control | Official dialog/drop APIs; NSIS/MSI, app/DMG, deb/rpm/AppImage | Webview behavior varies by OS                                     | Selected                             |
| Qt 6/QML       | Native executable and mature widgets/custom rendering            | Excellent C++ integration                         | Strong dialogs, drag/drop, threading, and deployment tools     | LGPLv3/GPL compliance and Linux deployment need careful ownership | Best C++ alternative                 |
| Flutter        | Native runner with Flutter-rendered UI                           | Good C FFI                                        | Consistent rendering; usable desktop pickers/drop              | Bundled engine and fragmented installer tooling                   | Best if mobile reuse becomes primary |
| Electron       | Native shell with bundled Chromium                               | Native addons or sidecar                          | Excellent APIs and mature packaging                            | Very large runtime for a focused offline utility                  | Rejected                             |
| Avalonia/.NET  | Native .NET executable with custom-rendered UI                   | Good P/Invoke                                     | Good picker/drop; NativeAOT available                          | Linux/Wayland and unified OSS packaging are weaker                | Rejected                             |
| Slint          | Native compiled Rust/C++ UI                                      | Excellent                                         | Small and improving                                            | Younger ecosystem and licensing/product maturity                  | Revisit later                        |

Tauri wins because model/runtime bytes dominate the useful payload, while bundling a browser engine adds no inference value. Rust can call ONNX Runtime in-process without a Python runtime or sidecar. The system webview keeps shell overhead low and Tauri supplies a coherent native bundling/signing path.

### File-dialog policy

The desktop dialog plugin stays on Tauri 2.7.2, but its default GTK3 feature is
intentionally disabled. On Linux the application enables its `xdg-portal` feature
instead, which uses the running desktop's XDG file chooser. Plasma therefore
selects the KDE chooser with its normal location bar and options; other supported
Linux desktops select their own portal implementation. This is a local session-bus
request, not a hosted service or a network request. The application must not shell
out to Dolphin, `kdialog`, or another desktop-specific executable.

The same dialog integration retains RFD's modern Windows Common Item Dialog path
(`IFileDialog`) and the native macOS path. All three entry points use the same
Tauri dialog API and return only selected paths to the Rust pipeline. Dialog titles
name the requested action (`Add images`, `Add image folder`, or `Choose output
folder`) so the platform UI remains self-describing.

Primary references:

- Tauri [overview](https://v2.tauri.app/start/), [architecture](https://v2.tauri.app/concept/architecture/), [resources](https://v2.tauri.app/develop/resources/), [drag/drop API](https://v2.tauri.app/reference/javascript/api/namespacewebview/), and [dialog plugin](https://v2.tauri.app/plugin/dialog/)
- Qt [file dialog](https://doc.qt.io/qt-6/qfiledialog.html), [drag/drop](https://doc.qt.io/qt-6/examples-draganddrop.html), and [LGPL obligations](https://www.qt.io/development/open-source-lgpl-obligations)
- Flutter [desktop support](https://docs.flutter.dev/reference/supported-platforms) and [native code](https://docs.flutter.dev/platform-integration/bind-native-code)
- Electron [native modules](https://www.electronjs.org/docs/latest/tutorial/native-code-and-electron) and [packaging](https://www.electronjs.org/docs/latest/tutorial/tutorial-packaging)
- Avalonia [storage provider](https://docs.avaloniaui.net/docs/services/storage/storage-provider) and [NativeAOT](https://docs.avaloniaui.net/docs/deployment/native-aot)
- Slint [desktop platforms](https://docs.slint.dev/latest/docs/slint/guide/platforms/desktop/) and [licensing](https://slint.dev/terms-and-conditions)

## Inference runtime comparison

### ONNX Runtime

Selected because it offers one stable graph format, mature CPU kernels, C ABI/Rust bindings, and optional platform providers. The baseline links the current runtime statically into the executable, while model weights remain separately downloadable.

Provider policy:

1. CPU is the required correctness and support baseline everywhere.
2. Probe an optional provider, create the session, and run a real model validation—not merely enumerate provider names.
3. Record the provider in diagnostics without collecting or transmitting it.
4. On initialization or first-run failure, fall back once to CPU and retain the job.
5. Accelerated paths must pass the same alpha parity thresholds as CPU.

- Apple Silicon CoreML is the first acceleration candidate. Static shapes and compiled-model caching matter; test CPU/GPU/ANE behavior rather than assuming it.
- DirectML is a later Windows option. It is in sustained engineering and restricts session execution behavior, complicating batch concurrency.
- Linux CUDA/TensorRT/OpenVINO would multiply drivers and support combinations. Keep them optional rather than in the universal installer.
- Native WebGPU is promising but too new to be the only inference path.

References: ONNX Runtime [execution providers](https://onnxruntime.ai/docs/execution-providers/), [CoreML](https://onnxruntime.ai/docs/execution-providers/CoreML-ExecutionProvider.html), and [DirectML](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html).

### Qualification runtime identity

The production CPU session no longer relies on ORT's automatic device choice. It
selects exactly the ORT CPU EP device, enables its arena explicitly, uses level-3
graph optimization, and resolves intra-op threads as logical CPUs minus one clamped
to `1..=8`. The qualification runner queries the linked ORT version and build string
from the same process and records those facts with the `ort` crate version/API,
provider/device selection, provider and session options, target triple, Cargo
profile, Rust compiler, and exact runner hash/size.

### Runtime cancellation contract

Each desktop batch owns a fresh one-shot `InferenceCancellation` token. Immediately
before a model `Session::run`, the Rust inference layer creates a fresh ORT
`RunOptions`, registers it as that token's only active handle, and calls
`Session::run_with_options`. A user stop request first sets the durable token flag,
then calls `RunOptions::terminate` on that exact active run; ORT returns from graph
execution at its next supported interruption point. The inference layer treats a
set token as the typed `Cancelled` result even if the provider races to return a
normal result, so no cancelled model prediction proceeds to resize, encode, or
atomic persistence. The run handle is removed with RAII when the call unwinds, and
the token is never reset; a later batch gets a new token and cannot inherit an old
stop request. Decode, resize, and encoding remain non-interruptible boundary
operations, but the token is checked after each one and again after the temporary
file has been encoded and synced, immediately before atomic publication. Therefore
a stop that arrives during any of those stages may let local CPU work finish, but it
cannot publish a new final output after the cancellation is observed.

The pinned `ort` 2.0.0-rc.13 API exposes `RunOptions::terminate` specifically for
cross-thread termination of `Session::run_with_options`. The runtime smoke suite
therefore includes a real-model ignored test that waits for the run-specific handle
to become active before signalling it; ordinary CI runs it with the same verified
U²-Net artifact as the existing load-and-run smoke.

Runner-build-manifest v1 also distinguishes runtime source identity from the
application source identity. Promotion evidence requires a nonzero immutable
application revision, a release-profile runner, and complete ORT source/archive
locator, immutable revision, SHA-256, build flags, and `static` linkage embedded at
build time. The declared full ORT revision must agree with the queried
`git-commit-id`. The output retains the runner and manifest, and the evaluator
re-hashes them and requires baseline and candidate to use the exact same resolved
runner/runtime identity. Missing build metadata remains valid only as explicitly
unbound diagnostic evidence.

The current Linux x64 research distribution is the `ort`/Pyke ORT 1.28.0 static
archive at
`https://cdn.pyke.io/0/pyke:ort-rs/ms@1.28.0/x86_64-unknown-linux-gnu.tar.lzma2`,
SHA-256 `e454f710f8a49f53aa5b4ff51e3454ae1835777e431c6c35c5255ce6f205fd68`.
Its queried short commit `da9b5e3` agrees with full upstream revision
`da9b5e364c465de65c49d91e696cd6485270757f`; the extracted static library observed
on this host has SHA-256
`0bb8a9982b44df690195c2c34b75ca791c3b9f20070b8cecbd8f50c6264dd2e2`.
These Linux identities do not substitute for the required target-native runtime
evidence on Windows and both macOS architectures.

Release qualification must run after the executable bytes are finalized on an
isolated host where the runner, descriptor bundle, model, and corpus cache are
immutable for the full run. Re-hashing before and after use detects ordinary
mutation but cannot by itself defeat a same-user process replacing paths between
checks.

### Ordered image-operation pipeline

Desktop processing requests now emit `ImagePipeline` schema version 2 across IPC.
Schema version 1 remains accepted for backward-compatible removal-only,
straight-alpha PNG pipelines using legacy `sourceStemWithSuffix` naming and
`rename` or `replaceExistingOutput`. It rejects conversion-only operation, size
stages, v2 encoders/templates, and `skip`. The schema is structurally ordered rather
than accepting an arbitrary stage list: decode and EXIF orientation are mandatory
Rust prerequisites, followed by an optional background-removal slot, one mutually
exclusive resize-or-upscale slot, one explicit encode stage, and atomic persistence.
Unknown fields, unknown enum values, missing required stages, invalid dimensions,
unsafe naming literals, and unknown schema versions fail closed.

The current Rust executor accepts model-free conversion, optional background
removal, the reviewed resize stage, and explicit rename, skip, or replace-output
collision handling. It rejects the reserved AI-upscale shape instead of silently
ignoring it. Encode is an explicit PNG, JPEG, WebP, BMP, or TIFF choice; the selected
encoder supplies the output extension. Persistence contains a typed location and a
portable source-stem template: literal prefix, source stem, literal suffix, optional
underscore plus queue-order `u32` sequence, then the encoder extension. Sequence
padding is 1 through 9 digits and the start-plus-zero-based-request-index addition
fails on overflow.

Atomicity and input-overwrite rejection cannot be disabled by IPC. One batch plan
protects every input, canonical or symlink-aliased path, existing filesystem entry,
and earlier output reservation. Within a canonical destination directory, UTF-8
filenames are lowercased and NFC-normalized for conservative portable collision
detection; non-UTF-8 stems remain native/exact and are never lossily renamed. The
typed boundary rejects caller-supplied output directories containing `..`, because
lexical collapse is not filesystem-equivalent across a symlink. The planner
inventories each directory once. Active runs atomically lease every
non-skipped portable identity in a process-wide registry, and the lease releases on
all exits. Execution is privately bound to that exact request, pipeline,
protected-input set, and planned path, then rechecks portable occupancy and input
aliases before persistence. Another process can still win the final filesystem
race; rename/skip writes fail without clobbering, while explicit replace retains its
documented replacement semantics.

Every completed, skipped, failed, or cancelled terminal event carries the exact
validated pipeline snapshot. Only successful atomic persistence reports 100%; a
non-success terminal event reports 99 and carries no newly claimed output path. The
frontend may retain a prior successful output separately, but skipped items hide
inspector, output facts, and reveal actions until explicitly reset. The frontend
keeps the last attempted pipeline separately from the pipeline that produced a
recoverable prior output, so an unsuccessful reprocess cannot relabel old pixels
with new engine metadata. This same snapshot is the future history/re-run contract.

### Conversion, resize, and compression contract

The production codec API is pinned to `image` 0.25.10. Its locked codec stack
includes `image-webp` 0.2.4, `png` 0.18.1, `tiff` 0.11.3, and `zune-jpeg` 0.5.15 for
JPEG decoding. The supported output contract is deliberately narrower than what
those crates may expose:

| Output | Exact current encoder contract                                                                                                                                                                                                                     |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PNG    | Lossless RGBA8 with alpha. `fast`, `balanced`, and `smallest` select the encoder's Fast, Default, and Best compression presets with adaptive filtering; they are effort presets, not promised byte sizes.                                          |
| JPEG   | Lossy RGB8 at an integer quality from 1 through 100. Alpha is flattened over an explicit sRGB matte before encoding; quality 100 is still lossy. JPEG and the pipeline permit at most 65,535 pixels per side.                                      |
| WebP   | VP8L lossless RGBA8 with alpha. The pinned encoder has no lossy quality or effort control. Its format maximum is 16,384 pixels per side, but the current round-trip-safe application limit is 16,383; the UI must not offer a WebP quality slider. |
| BMP    | Uncompressed 32-bit BGRA in a V4 BMP with an alpha mask. There is no quality or compression control.                                                                                                                                               |
| TIFF   | Uncompressed straight RGBA8 through the pinned `tiff` 0.11.3 writer. The fourth sample is explicitly tagged `ExtraSamples=UnassociatedAlpha`; there is no exposed quality or compression control, and the writer requires a seekable destination.  |

The general pipeline limit is 65,535 pixels per side and 150,000,000 output pixels;
WebP's smaller limit is checked separately. `image-webp` 0.2.4's VP8L decoder
computes the parsed width and height as `(1 + header) & 0x3fff`, so an exact 16,384
wraps to zero and a valid file produced by its encoder cannot be re-imported. The
application therefore fails closed above 16,383 until a pinned upgrade fixes the
mask-before-add defect and boundary round-trip fixtures pass. Codec presets are
implementation hints, and encoded bytes are not a cross-version stability promise.
Any codec upgrade must remain pinned and re-run format, alpha, limit, atomic-write,
and interoperability fixtures before the contract changes.

`metadata: "strip"` is the only representable metadata policy. EXIF orientation is
applied to pixels during decode, and the writers receive no EXIF, ICC, XMP, comment,
or other source metadata. Raster color samples are treated as sRGB for the linear
operations below; the current pipeline neither applies nor preserves an input ICC
profile. Do not expose a preserve option until bounded metadata capture, orientation
tag reset/removal, ICC conversion, format compatibility, and adversarial-size tests
exist end to end.

Resize runs after orientation and optional removal. `fit` preserves aspect ratio and
returns the largest image contained by the requested box without padding; `fill`
preserves aspect ratio, covers the box, and center-crops it (an odd remainder stays
on the right or bottom); `stretch` returns the exact requested dimensions and may
distort. RGBA samples are converted from sRGB to scene-linear floating point,
premultiplied by **source** alpha, resized with Lanczos-3, unpremultiplied, and
converted back to sRGB. Fully transparent samples are canonical transparent black.
Intermediate fill dimensions and an estimated 1,500,000,000-byte working-set ceiling
are validated before allocation.

For an AI or legacy Graphics removal, source RGBA is resized with source alpha. A
`backgroundUnmixV1` or `backgroundUnmixV2` Graphics result instead resizes its cleaned render RGB against a
separate, strength-independent color-support alpha so a hidden fitted-background
color cannot bleed back into the antialiased edge. Source-alpha and removal-alpha
planes are resized separately with the non-negative Triangle filter. Final alpha is
the minimum of the resized removal mask, resized source-alpha plane, and resized
render-image alpha. Consequently removal strength changes only cutout alpha, its
render RGB stays byte-identical across strengths, and output alpha cannot exceed
source alpha. The aggregate 1,500,000,000-byte resize gate accounts for the optional
extra source-sized color-support plane.
AI strength 50 is byte-identical to the model mask; 0 multiplies non-endpoint
foreground odds by 9 and 100 divides them by 9, while exact zero and one remain
exact. The Graphics & Text method instead widens its accepted background-color
distance as strength rises. It has two orthogonal schema-v2 contracts. The
`graphicsBackgroundPolicy` is `allMatching` or `edgeConnected`; `allMatching` is
the historical connectivity default when an older snapshot omits that field, while
the desktop defaults new jobs to `edgeConnected`. The `graphicsMatteMode` is
`legacyDistance`, `backgroundUnmixV1`, or `backgroundUnmixV2`; a missing field retains exact legacy
distance-only alpha and source RGB, while new desktop Graphics jobs explicitly emit
`backgroundUnmixV2`. Schema v1 and non-Graphics engines reject either clean mode.

`backgroundUnmixV1` treats the fitted surface sample `B` and encoded pixel `P` as
8-bit sRGB samples. When every robust corner estimate for a channel is at least 240,
clean mode anchors that channel's fitted surface to 255; when every corner is at
most 15, it anchors the channel to zero. A remaining fitted value in the last seven
code values is also treated as its exact 0/255 endpoint during matte calculation.
These clean-mode-only rules keep tiny surface-fit excursions from becoming false
foreground; they do not alter `legacyDistance`. Each channel contributes `(B-P)/B` when `P <= B`, or
`(P-B)/(255-B)` otherwise, with guarded zero denominators. The maximum channel
contribution is matte `M`; `M >= 248/255` snaps to one. The existing weighted RGB
distance smoothstep remains the strength-controlled noise gate `G`. An encoded mark
whose three channels are all in the nearest 32-code endpoint band against a surface
whose channels are all in the opposite endpoint band is also exact foreground; this
keeps near-black/near-white solid artwork opaque and makes it a connectivity barrier
instead of misclassifying its encoding noise as partial coverage. Final alpha is
`round(sourceAlpha × M × G)`, never above source alpha. For `0 < M < 1`, removable
edge RGB is reconstructed as `clamp((P - (1-M)B) / M)`; exact foreground, protected
interiors, and hidden RGB under zero source alpha are left byte-for-byte unchanged.
That reconstruction is independent of strength. Its separate color-support alpha is
`round(sourceAlpha × M)` and is used for topology and alpha-safe RGB resampling.

To prevent `G` from eroding one-pixel rules and small lettering, a sample with
nonzero color support may restore final alpha from `round(sourceAlpha × M × G)` to
`round(sourceAlpha × M)` only when one of its eight neighbors has normalized color
support of at least 48/255. The current and supporting neighbor RGB deltas from
their fitted backgrounds must have a positive dot product and squared cosine of at
least 0.5. This rejects isolated fit noise and opposite-color fringes. It never
creates alpha where `M` is zero, enlarges source geometry, changes the
strength-independent cleaned RGB, or raises alpha above source alpha.

`backgroundUnmixV2` starts from that exact V1 surface, matte, distance gate, and
fine-line support, then constructs an explicitly one-sided solid-line result. A
sample whose color-support alpha is at least half its source alpha is hardened to
source alpha in both final and RGB-resampling planes; lower-coverage samples keep
the strength-gated exterior feather. In protected mode, background-side components
that are not frame-reachable are classified at a scale of
`max(1, min(width,height)/512)`: components spanning at least two scale units in
both dimensions and eight squared scale units in area are meaningful enclosed
regions, made fully opaque and flattened to the fitted surface. Smaller components
are raster pinholes, made fully opaque and filled from the average reconstructed
foreground around their boundary. After hardening, exterior connectivity is
recomputed in the same bounded map; any remaining partial alpha that cannot reach
the frame is an inward fade and is hardened to source alpha. Thus transparency
feathers only outward, never on both sides of a solid contour.

V2 also detects a narrowly defined monochrome endpoint. Among samples with at least
half color support, at least 96% must be neutral within 24 code values and point
toward dark (`max(P)<=160` against `B>=224` in all channels) or light
(`min(P)>=95` against `B<=31`). Only then are all non-protected reconstructed mark
samples normalized to exact black or white, eliminating sparse colored/white raster
noise in an otherwise monochrome line. A normal colored graphic does not meet that
vote and retains its reconstructed color. V2 intentionally may change opaque mark
RGB and protected background-side RGB under these rules; source alpha remains the
upper bound and RGB under zero source alpha remains byte-exact. V1 is not routed
through any V2 refinement, so saved V1 results remain reproducible.

`backgroundUnmixV3` is the current desktop default for Graphics & Text and starts
from the exact V1 surface, matte, strength gate, antialias support, and RGB
reconstruction. It reuses V2's strict 96% endpoint vote. If that vote does not
identify black-on-light or white-on-dark artwork, V3 returns the byte-exact V1
source RGB, final alpha, and RGB-resampling alpha. This fail-closed fallback keeps
colored graphics out of monochrome topology cleanup. Saved V1 and V2 pipelines
continue to select their prior code paths and V2's synthetic output identity is
locked by a whole-result SHA-256 regression.

For a detected monochrome endpoint in `edgeConnected`, V3 flood-fills only the
background half of color support (`2*support < sourceAlpha`) from the four-connected
outer frame. It then retains one eight-connected, partially covered foreground-half
ring beside that exterior region. Those two exterior classes keep the continuous V1
alpha ramp; they are never subject to V2's global half-coverage cutoff. Remaining
background-side components are protected interiors. At scale
`s=max(1,min(width,height)/512)`, a component is a pinhole only when its core is at
most `2*s^2`, its core width and height are each at most `2*s`, and the bounding
envelope formed by its adjacent partial-support pixels also fits `2*s` by `2*s`.
This last condition distinguishes a one-pixel raster defect from a tiny intentional
dot with a wider antialias footprint. Pinholes become the detected foreground
endpoint. Every larger protected region and one adjacent interior edge ring become
opaque at source alpha, with straight RGB replaced by the encoded-sRGB coverage mix
`round(F*M + B*(1-M))`. Thus inner black/white curves retain a smooth neutral RGB
ramp without translucent inward bleed.

All other non-exterior V3 partial samples are hardened to source alpha, after which
exterior connectivity is recomputed and any remaining enclosed partial alpha is
hardened. The source alpha ceiling and exact hidden RGB under zero source alpha are
unchanged. With `allMatching`, there is no protected topology: V3 retains the V1
alpha globally and applies endpoint RGB cleanup only when the strict vote succeeds.
The private badge regression fixes the Premium Audio circle at its source pixel
scale: its four antialiased marker dots remain, its interior has no partial-alpha
fade, and its exterior curve retains at least eight distinct alpha levels.

For V1 and V2 `edgeConnected`, the implementation flood-fills four-connected attenuated
color-support pixels from the outer image frame and restores source alpha/RGB and
color-support alpha everywhere that cannot be reached without crossing fully
retained artwork. In `allMatching`, the same clean matte is applied globally, so
enclosed matching background is intentionally removable while outer antialias RGB
is still unmixed.
This preserves background-colored lettering and fills enclosed by contrasting
artwork while still removing the exterior flat/gradient background. A gap through
the foreground remains connected and removable by design. The connectivity pass
uses a fallible one-byte-per-pixel map plus a bounded frontier under a 256 MiB
scratch ceiling; exhaustion is a typed per-file failure. AI and legacy Graphics
retain source RGB exactly; clean Graphics changes RGB only under its selected
versioned contract. A blurred-source composite always uses the untouched oriented
source rather than cleaned render RGB. These invariants survive resize. Transparent
outputs retain straight alpha; JPEG is the explicit exception because it has no alpha:
foreground and chosen matte sRGB samples are converted to linear light, composited
there, converted back to sRGB, and encoded opaque, so its final RGB properly reflects
the selected removal alpha.

Output names are fixed by the accepted batch plan before decode. Final dimensions
are deterministic once the oriented source dimensions are known, but compressed
PNG, JPEG, and WebP byte sizes are content-dependent. The product does not invent an
estimate from dimensions, quality, or an average compression ratio. The current
size calculation is user-initiated for one sample item and runs the exact production
decode/removal/resize/encode stages under the shared full-image gate while
redirecting persistence to a disposable directory. Its bytes, dimensions, and
format therefore describe that selected image and content settings, not the rest of
the batch, without touching the user's chosen destination. Completed items and batch
summaries likewise use actual input and atomically written output byte counts. Only
a format with a separately tested encoder-level formula may claim an exact size
without encoding, and automatic per-queue estimation must never fan out one full
decode per item.

Exact byte-budget JPEG is a **future contract, not a current feature**. Its request
must contain `maximumBytes` for the entire encoded file plus integer
`minimumQuality` and `maximumQuality` bounds within 1 through 100, with minimum not
greater than maximum; the ordinary explicit matte remains required. After all
orientation, removal, resize, and linear-light flattening, encode every integer
quality from maximum down to minimum. Inspect each real artifact's byte length and
accept the first at or below `maximumBytes`; this exhaustive descending search makes
no false monotonic-size assumption. Persist the exact accepted temporary artifact
without re-encoding it. If no quality fits, return a typed `targetUnattainable`
failure and never silently exceed the budget. A successful result records the
requested budget, resolved quality, actual bytes, and target-met status. Neither
this mode nor ordinary quality 100 may be described as visually lossless; such a
claim would require a separately frozen perceptual metric and corpus.

### AVIF and HEIC/HEIF are independent qualification tracks

AVIF can advance without HEVC and must not be held behind HEIC's legal blocker.
The production dependency graph and schema v2 remain unchanged while candidate
evidence is collected. A separate, non-runnable `codecs/candidates.json` registry
records immutable sources, a cross-target minimum of required upstream build
options, legal/security status, fixture and fuzz identities, and per-target package
attestations. Candidate-bound run descriptors separately hash each component's
complete ordered effective options for that target and derive coverage of the
candidate minimum; Linux-only generator, architecture, assembly, warning, and
toolchain flags are not imposed on Windows or macOS. Only a human-reviewed approved
record may be promoted, and promotion will introduce schema v3 in the same patch as
the production Rust adapter, discovery/picker changes, notices, SBOM, and all-target
package evidence. Candidate tools cannot register a format in the UI.

The pinned `image` 0.25.10 AVIF shortcut is rejected. A measured `irot=1` 3×2
fixture was correctly presented as 2×3 by `libavif` 1.4.2 but returned as raw 3×2
pixels by `image::codecs::avif::AvifDecoder`. Its quality-100 encoder also changed
RGB broadly and changed 134 alpha samples by one step on a deterministic 37×29 RGBA
fixture. Quality 100 is therefore neither an orientation-complete decode path nor a
lossless encode contract. The current AVIF decode candidate is direct `libavif`
1.4.2 with an immutable dav1d build. Direct `ravif` 0.13.0 was then tested with
unassociated dirty alpha, alpha quality 100, disabled assembly/own threading, and a
private one-thread pool; it produced stable bytes but changed 148/1,073 alpha
samples by one when decoded through libavif/dav1d. It remains pinned rejection
evidence. Qualification-only direct probes now exercise both preferred paths. The
decoder uses a project-owned Rust/C boundary over the exact decoder-only
`libavif`/dav1d stack, rejects declared Exif before native parsing, applies `irot`
then `imir` once, uses fallible full-size allocations, and caps all simultaneous
Rust-owned RGBA planes at 256,000,000 bytes. It also reads each logical AV1 sample
through the exact checked `iloc` extents, bounds and validates the low-overhead OBU
envelopes, isolates the sole at-most-4,096-byte Sequence Header, and uses pinned
dav1d's one-thread bounded `strict_std_compliance=1` context to accept that isolated
OBU before its public parser supplies profile/level/tier/depth/chroma/dimension/
range/CICP facts. Those facts must agree with `av1C`, `pixi`, `ispe`, `colr`, and
surfaced native facts before pixel decode. Extension/layer headers, metadata,
redundant-frame-header, tile-list, reserved OBUs, duplicate/late headers,
noncanonical sizes, non-reduced/non-still headers, timing info, and film grain fail
closed; the existing four-byte no-config-OBU `av1C` policy is unchanged. The
still/reduced restrictions deliberately narrow the AVIF specification's
interoperability `SHOULD`s for this deterministic v1 slice. Full frame/tile decode
still uses libavif's default non-strict dav1d context, and Temporal Delimiter, Tile
Group, and Padding ordering/payload syntax remains only partially validated. These
checks implement the relevant
[AVIF 1.1.0](https://aomediacodec.github.io/av1-avif/v1.1.0.html) and
[AV1-ISOBMFF](https://aomediacodec.github.io/av1-isobmff/) bindings without adding
a second AV1 syntax parser. The encoder uses the exact combined
`libavif`/libaom/dav1d stack, fixes 8-bit 4:4:4 full-range output, alpha quality 100,
quality 1–100, speed 10, and one worker, and independently rechecks its fixed limits
in C. On the deterministic 37×29 fixture, every integer quality from 1 through 100
produces two byte-identical encodes and preserves all 1,073 alpha samples through
the pinned dav1d test path; quality 100 still changes RGB. Its container test
structurally requires the expected alpha `auxl`/`auxC` topology.

The bounded decoder's compatible-brand policy is an exact ordered contract, not an
unnamed allowlist: `avif`, `mif1`, `miaf`, and `MA1A` are accepted; `avis`, `MA1B`,
and unknown/future compatible brands fail closed in this 8-bit qualification slice.

These probes are candidate diagnostics, not production adapters or promotion
evidence. The hardened decoder now has separate fail-closed `decoder-only-v1` and
`combined-candidate-v1` build profiles. Both run the same Rust/C preflight/decode
boundary and the same 45 Linux tests, including real `irot`, combined `irot`/`imir`,
dirty-alpha fixtures, and strict Sequence Header trailing-bit rejection. The
combined profile binds and links the exact 468,228-byte combined libavif,
7,372,012-byte libaom, and 2,036,884-byte dav1d artifacts and requires the runtime
codec inventory to be exactly dav1d decode plus AOM encode. This closes the earlier
probe-level missing-combined-execution gap, but it is not a production adapter,
external-corpus parity attestation, another target's result, or promotion evidence.
Candidate-agnostic fixture definitions and candidate-bound run/result contracts
keep definition completeness, target-specific execution evidence, and final
candidate promotion separate. The checked fixture corpus remains empty, and
complete item/extent/resource enforcement, independent parity, fuzzing, legal
review, notices/SBOM, and packages remain gates.

A parallel diagnostic v2 contract closes several evidence-shape gaps without
changing v1 or implementing a corpus/result-attestation runner. Fixture, run, and result roots are schema/id
v2; the first independent-decode receipt and runner-build document types honestly
use schema/id v1. Typed execution requests bind the exact entry point, input, and
encode options. Exact external source archives, executables, recipes, licenses,
containers, and planes are verified beneath descriptor-anchored roots. Every
accepted decode case binds an independent receipt from its exact input container to
the expected planes; every accepted encode fixture binds its exact expected
container to those planes; and every passing encode result adds a receipt from the
exact candidate container to the observed planes. Pixel-fact hashes, causal process
intervals, complete case coverage, candidate/runtime/runner-build identities, and
exact integer timing are cross-checked. Structural disjointness is derived against
candidate component IDs, names, roles, revisions, source-archive hashes, runner, and
native artifacts rather than trusted from a producer boolean, but named-human
independence review remains pending. All promotion flags remain false. The checked
repository contains schemas, anchored consumers, and one Linux-only diagnostic
single-case launcher—not synthetic evidence documents, a corpus executor, or a
result-attestation producer. An immutable canonical coverage matrix prevents a fixture from weakening
its own required classes, and the fixture/receipt consumer now requires the claimed
semantics to be nonvacuous: hidden-RGB cases must exercise and preserve nonzero RGB
beneath alpha zero, soft-alpha cases must contain partial alpha, and
`quality-100-lossy` must actually request quality 100 and observe bounded nonzero RGB
loss with exact alpha. Receipt duration cannot exceed the recorded invocation
timeout. Rejection stage and full-decode facts follow the same fail-closed safety
rules as v1, while accepted decode and encode-container generators must be
structurally disjoint from their independent decoder across family, revision,
source archive, executable, and recipe identities.

Several semantic class names still describe facts this static validator cannot
derive from the bound bytes, deterministic bounded-worker coverage needs repeated
fresh candidate processes, and safe RGB limits are not yet frozen. V2 therefore
rejects every `definition-complete` value under
`semantic-fixture-attestation-contract-pending` and fixes each coverage `complete`
value false. A reviewed successor must add content-addressed semantic attestations,
repeated-run evidence, and frozen numeric bounds before reopening that state. This
first v2 lane accepts AVIF media only and fixes HEIC/HEIF to `blocked-legal`.

One shared `bgd-codec-candidate-execution-contract-v1` projection is now consumed by
both run revisions, so v2 does not silently derive a different candidate hash or
depend on the entire v1 run validator. Runner-build evidence binds the exact 14
role/path-labeled shared modules, verified reader, registry/fixture/receipt/run/build
validators, and schemas under the canonical contract-set hash. Every bound source
must equal that canonical path's bytes in the executing application-revision
checkout; historical evidence requires its exact checkout. Before opening files,
the runner-build consumer caps its aggregate set at 80 unique files and 8 GiB. The
run descriptor separately caps its four direct inputs at 4 GiB, and result artifacts
at 40,000 files and 8 GiB. These are validation budgets, not a claim that a corpus
runner or result producer exists. The authoritative readers are intentionally Linux-only until equivalent
anchored readers are reviewed; registry records carrying legacy evidence bindings
fail closed rather than falling back to the v1 reader.

The external procedural encode-source input fixes a 37×29 straight-sRGBA8 plane
with all 256 alpha values and dirty hidden RGB: RGBA8
`4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1`
(4,292 bytes), alpha8
`eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8`
(1,073 bytes), and recipe
`a60d4beeeceb082f762a35205ab980cd24c8e3f9b35e70464f2ef1ef30b81afd`
(1,904 bytes). Two isolated `python3 -I -S` runs reproduced a 4,447-byte v2 report
with self-hash
`eaf39d73979147ad2af7e211f59714d34f1e114ec98c489294a327722595d101`
and raw-file hash
`f483f3a4603b9e6190bf13a739761297833bfa9f019fcecda9992255f5750b10`.
The producer binds `/proc/self/exe`, rechecks its module-start source snapshot,
publishes without overwrite, fsyncs, rolls back only tracked identities, and binds
the opened `artifacts/` child back to the live parent entry before/after verification
and after artifact publication. The Python runtime, loader's earlier source buffer,
network activity, and same-user check/use intervals are explicitly unproven; use a
stable isolated output parent. These bytes are definition input only—not licensed,
independently decoded, definition-complete, execution, or promotion evidence.

The native source lane is concrete. The selected libavif 1.4.2 archive is
14,677,263 bytes/SHA-256
`5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf`;
the official dav1d 1.5.3 tarball is 1,022,836 bytes/SHA-256
`732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011`;
the generation-pinned libaom 3.14.1 archive is 6,368,868 bytes/SHA-256
`44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5`.
Egress-disabled Linux builds used project-owned imported static targets and
disabled host codec discovery. Three decoder-only builds produced byte-identical
447,034-byte libavif (`72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0`)
and 2,036,884-byte dav1d
(`8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5`)
archives. The combined 468,228-byte libavif archive
(`d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7`)
uses the 7,372,012-byte libaom encoder archive
(`9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`),
reports dav1d decode and libaom encode, contains no libaom decoder symbol, and links
no dynamic codec library. Probe builds hash their accepted native archives and
headers and reject ambient discovery drift. The decoder now also pins the exact
GCC/ar/ranlib executables, rejects ambient compiler/archive/include/link/Rust flags,
uses no-follow same-file reads, and closes its verified snapshot at `0444`/`0555`.
The ordered decoder native-source-input-set identities (archives, headers, and
shim sources only) are
`8088cc953a40795754a1c9b58d10b68b586422f28288357c368bc33a18497de5`
for decoder-only and
`5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573`
for combined. The pinned GCC executable still dispatches unhashed `cc1`/specs and
an ambient-PATH-selected assembler; Cargo profile/default C flags, standard
headers/libraries, and the final Rust linker also remain outside those hashes.
Exact subordinate compiler/linker identities and clean-room target builds are not
yet pinned release evidence; the final linked binary hash/profile remains an
external evidence requirement. The offline Linux
builder now reports and hashes the complete target-effective option lists separately
from the candidate minimum. The Linux-only deltas include Meson/Ninja release setup,
x86-64/NASM selection, additional dependency/feature disables, warnings-as-errors,
and host-discovery isolation; exact values are enumerated in the qualification
README and enforced by tests. An effective-list hash is a binding, not proof that
the list is complete or correct, so the registry's source-build payload bridge and
top-level promotion interlock remain mandatory. Exact flags, artifact hashes,
discovery traps, legal texts, and remaining target evidence are in the detailed
decision record.

The final 2026-08-09 Linux diagnostic v4 binds candidate record
`c4f6735d55c23e4c36ecd0afce28f65d8811bc2802c719c54a7d323557d5e2a4` to a
15,940-byte source report
(`8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95`) and
58,183-byte native inventory
(`7904ea606890347de816625ec186a9d135bfe52486739d98792ec02e3f51253e`).
The candidate identity changed only because its blocker wording now agrees with
the already-enforced 64-extent ceiling; native archive bytes did not change. A
standalone fail-closed consumer validates the canonical report/inventory, current
candidate, producer and source inputs, exact Linux recipe/tool identities, 34
isolated commands with 68 aggregate-bounded logs, eight static archive instances,
two exact mode-`0500` ELF probe instances, observation contracts, cross-run bytes,
and negative promotion claims through a descriptor-anchored no-follow bundle
reader. It does not implement the registry promotion bridge. The report binds the
exact registry-validator and verified-file-reader source identities in addition to
the driver and native wrappers. The driver derives every artifact identity from the
copied destination bytes, points all four symbol inventories at those copies, and
enforces live 8 MiB per-stream plus 16 MiB aggregate output limits across both clean
runs. It kills and reaps the isolated command process group on overflow or timeout;
the accepted bundle's 68 logs total 604,972 bytes. The current consumer accepts this
v4 bundle, rejects the pre-cap v4 report on producer identity, and rejects v3 on
schema identity.

A separate path-free `bgd-codec-source-build-payload-descriptor-v1` now exposes a
small canonical projection of those validated raw facts: registry, candidate,
target, report, inventory, counts, runtime probe, and negative claims. The bridge
binds its exact six-source/schema consumer contract to the executing checkout.
Every use derives the report path from the recorded digest, re-runs the complete raw
v4 consumer over the external bundle, and compares all freshly derived facts; the
descriptor is therefore not a reusable validation receipt. The real final v4 bundle
passes this bridge. Forged or stale facts, consumer-contract drift, promotion
claims, a non-Linux target, and changed raw bytes fail closed. The source-build JSON
reader now also converts excessive parser recursion or memory depth into a typed
bounded-structure error, then applies the shared 256-level/1,000,000-node v2 JSON
limits. The descriptor fixes `registry_gate_effect` to `none`, satisfies no registry
payload bridge, and does not change the candidate registry interlock.

Two network-isolated runs reproduced the exact dav1d, libaom, decoder-only libavif,
and combined libavif identities above, plus a 7,904,344-byte combined-stack probe
with SHA-256
`c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114`.
The builder copies, re-hashes, executes, and inspects that exact recorded executable;
it performs a bounded fixed-memory 2×2 straight-RGBA8 AOM encode and dav1d decode
through the combined libavif public API, checks 8-bit YUV444 plus alpha, and verifies
all four exact alpha samples. This closes the earlier session-allocation-only
overclaim. It remains same-host, fixed-virtual-path/path-normalized,
non-path-independent, non-transitive, Linux-only diagnostic evidence. The tiny
same-stack smoke is not independent-decoder or color parity, an external-corpus
attestation, the production entry point, a package test, or another target's result.

A separate public-API cross-binding diagnostic passes all integer qualities 1–100
from the direct encoder into the bounded combined-profile decoder. Its fixed 37×29
dirty-hidden-RGB fixture preserves all 1,073 alpha samples at every quality and has
fingerprint `6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748`;
quality 100 remains lossy with observed maximum RGB delta 1 and aggregate error
1,037. Because both sides use the same libavif archive, this proves the project API
handoff rather than independent-decoder or corpus parity.

The next boundary remains intentionally smaller than a qualification result runner.
`tools/codec-probes/avif-case-worker` now has a pure default protocol library plus
an explicit Linux x64 `native-worker` feature. The feature requires its own
`qualification-only` sentinel, both direct-probe sentinels, exact
`combined-candidate-v1`, and the reviewed native host/target. Its binary consumes
one EOF-terminated path-free frame and emits one bounded response through the
existing direct decoder and encoder only. The protocol now also has a deterministic
description request that reports its fixed qualification identity without paths,
timestamps, PIDs, hostnames, users, or environment values. `decode_with_phase`
preserves the `BeforeFullDecode`/`FullDecodeEntered` boundary across
`avifDecoderNextImage`; malformed protocol or unprovable/invariant/resource errors
become worker errors, never cosmetic candidate rejections. The exact combined
native suite passes 19 library and 3 process tests in both debug and release; the
two clean v4 archive sets reproduce the same 8,521,608-byte release binary with
SHA-256 `c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`.
`ldd`/`readelf` show only normal libc/libm/libgcc loader dependencies, and `nm`
resolves the expected static AVIF/AOM/dav1d symbols. Missing-own-opt-in and
decoder-only-archive controls fail closed. A separately gated
`tools/codec-probes/avif-case-supervisor` starts only its own worker mode from
`/proc/self/exe`; its fixed CLI accepts descriptor-derived options and stdin bytes,
not paths, helper commands, or caller-selected environments. The child clears its
environment, receives a parent-death signal, address-space limit, user/network
namespace, uid/gid maps, and `no_new_privs`; a timeout, signal, malformed frame, or
worker error stays a launcher failure rather than a candidate rejection. The v2
launcher opens the descriptor-bound supervisor binary and fixture through anchored
file handles and executes one case. This is still Linux-only diagnostic execution,
not a corpus runner, v2 result producer, independent implementation, registry
bridge, production codec, or promotion artifact. Exact commands and the current
external v4 paths are recorded in `HANDOFF.md`.

Independent decoder research now selects `libgav1` only as a possible v2 diagnostic
verifier, not as a production codec. Its immutable Android-source commit
`7242c562cb83b18de96bd9a5df94bb1bff4fb329` is an Apache-2.0 AV1 decoder with a
caller-controlled C frame-buffer API, unlike the candidate's libavif/dav1d/libaom
stack. It has no AVIF/ISOBMFF reader or RGBA output, so a separate narrow extractor,
YUV-to-RGBA8 conversion contract, source-build evidence, and plane parity are
required before it can appear in a fixture or descriptor. `libheif` is not an
independent-decoder shortcut: its documented AVIF backends are dav1d and libaom,
which overlap the candidate source set. The full design and external archive
observation are in
[`docs/codec-qualification/independent-avif-decoder-research.md`](codec-qualification/independent-avif-decoder-research.md).

The accompanying Linux x64 source-build contract is now documented at
[`docs/codec-qualification/libgav1-source-build-contract.md`](codec-qualification/libgav1-source-build-contract.md).
Two fresh, network-unshared, path-normalized 8-bit static-library preflights
reproduced `libgav1.a` SHA-256
`4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` / 2,501,492
bytes, with one decoder thread and logging disabled.
`tools/codec-qualification/build_libgav1_linux.py` now turns that fixed procedure
into a fail-closed, content-addressed producer: it no-follow snapshots the exact
archive, verifies its flat topology, isolates both fresh builds in Bubblewrap with
an explicitly empty environment, captures bounded logs/tool identities/compile
commands, copies the archive and seven public headers, and requires the expected
static archive plus public C symbols before it writes a report. Its first external
report under the current producer identity is
`992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12` with
356,226 log bytes. This is only same-host source-build diagnostic evidence: it is
not an independent AVIF decode, a wrapper executable binding, a release dependency,
complete toolchain closure, or promotion evidence.

The independent probe's deliberately narrow container sub-profile, resource
budgets, C-API lifecycle, fixed-point BT.601 conversion, alpha semantics, and
required evidence are fixed before implementation in
[`docs/codec-qualification/independent-avif-probe-contract.md`](codec-qualification/independent-avif-probe-contract.md).
It applies only to the current candidate encoder's output. It explicitly does not
reuse the candidate parser or conversion implementation, and it must first prove
the emitted-container layout and integer colour bound before a native decoder exists.
The first candidate-side layout regression now proves that its deterministic 37×29
quality-80 output—and boundary qualities 1/50/100 at 1×1, 2×3, and 37×29—has
exactly `ftyp`, `meta`, and `mdat` top-level boxes, two AV1 items, and one bounded
`mdat` extent per item. It is candidate-output compatibility evidence only, never
independent decode evidence.

`tools/codec-probes/avif-libgav1` now contains the separately written pure Rust
extractor plus a separately gated public-C-API native wrapper. The default crate
still validates only the narrow container and returns checked borrowed primary and
alpha AV1 ranges with no native codec dependency. The `native-probe` feature is
Linux-x64-only and binds the sealed 14,148-byte source-build report, its exact
clean-1 archive/header snapshots, and the recorded GCC/binutils identities before
it compiles or links. Its one-thread callbacks reject format/depth/dimension/
stride/sequence drift and enforce the primary/alpha aggregate allocation budgets;
the wrapper lends raw planes until EOS. Debug and release callback/lifecycle tests
pass, as do missing-opt-in and tampered-archive rejection checks; the release test
binary has no AVIF/libaom/dav1d/libheif dynamic dependency or RPATH/RUNPATH.
The direct encoder's test-only dev dependency still proves only that real emitted
ranges are accepted across the frozen matrix. An ignored external smoke separately
fed the wrapper three retained 37×29 candidate outputs at quality 1/80/100;
all parsed, decoded primary/alpha samples, converted through the project-owned
integer path, and exposed alpha CICP 2/2/2, which the wrapper now requires.
That smoke is neither descriptor-bound nor a candidate-colour comparison: frozen
matrix coverage, plane/container cross-binding, and independent evidence remain
unimplemented.

The next narrow Linux diagnostic boundary now exists without changing the desktop
surface: `bg-avif-libgav1-independent` independently parses one candidate encode
response, decodes it through the sealed `libgav1` wrapper, and returns a path-free
hash-bound raw RGBA frame. The descriptor-only parent launches the exact fixture-
bound executable in a fresh empty-environment Bubblewrap network namespace with
`no_new_privs` and the descriptor's address-space limit, verifies the returned candidate/container/
sample/plane/RGBA bindings, and retains no output. Its runner-build contract now
binds both the candidate and independent-launcher sources (15 source roles).
Synthetic anchored-FD/sandbox coverage and one retained real response handoff pass;
the fixture manifest remains empty/incomplete, so this is not a receipt, colour
parity, corpus execution, structural-review conclusion, or promotion evidence.

The standalone executable is now also covered by a separate content-addressed
Linux x64 diagnostic build record rather than an ambient developer Cargo target.
`tools/codec-qualification/build_libgav1_independent_runner_linux.py` snapshots its
seven Rust/C build inputs, vendors and rehashes all 13 Cargo.lock registry packages
offline, rechecks the sealed `libgav1` source-build report/archive/headers before
and after each build, and runs two fresh `no_new_privs`, network-unshared,
empty-environment release test/build jobs at one virtual path. The first external
record is `a33736bb9379f3d8b7d278b3b0fe17a4f3d20f29a23723c9f156d775efea3085`
under `/tmp/bg-libgav1-independent-runner-build.7V4N2q`; both immutable runner
binaries are `b1d70686aa291d114d933639989eb4dbf6eae656616948b3c9996d8c7cc0aa85`
/ 2,526,552 bytes, with no RPATH/RUNPATH or dynamic AVIF/libaom/dav1d/libheif
dependency. This seals the current same-host executable/source relationship but
does not close the Rust/sysroot/linker toolchain, host-filesystem, fixture-license,
receipt, parity, package, or promotion gaps. The exact contract is in
[`libgav1-independent-runner-build-contract.md`](codec-qualification/libgav1-independent-runner-build-contract.md).

The candidate and independently written integer RGB paths now also have a bounded
all-domain Linux diagnostic. A feature-gated, fixed 4096×4096 direct-libavif batch
bridge accepts only three packed YUV444 planes, performs its reviewed full-range
CICP 1/13/6 conversion with `avoidLibYUV=true`, and has no container or production
API. The separate harness enumerates all 256³ ordered Y/U/V values and compares its
packed RGB stream with the `libgav1` probe's fixed-point BT.601 mapping. Its external
content-addressed record is
`4144728281914f3ee915bd20a5888eb85371ba7c75774c5b975a190bb8d5df19`: candidate
SHA-256 `cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, independent
SHA-256 `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`, maximum
channel delta one, first maximum `(20,78,178,G,1,2)`, and tie records
`R [0,0,0,0]`, `G [474,25,449,0]`, `B [17408,0,17408,0]`. The producer rejects
source/harness drift, RPATH/RUNPATH, and dynamic codec dependencies, executes once
in an empty-environment Bubblewrap network namespace, and holds all promotion
claims false. This records only one fixed CICP conversion compatibility observation;
it is not ICC/wide-gamut/transform/alpha parity, independent AVIF decoding, an
external fixture result, or a package/promotion decision. The contract is
[`avif-colour-parity-contract.md`](codec-qualification/avif-colour-parity-contract.md).
The deliberately separate
[`avif-colour-parity-runner-build-contract.md`](codec-qualification/avif-colour-parity-runner-build-contract.md)
is now implemented. Its current external Linux record
`fec9d62d982e59b05638ee909e089baee7b2baab12d81610984ab137c1b2423e` binds all
15 source inputs, the producer's shared bounded-command helper, both sealed native
source-build roots, rehashed vendored Cargo sources, exact tools, bounded logs, and
two fresh release builds. Both copied mode-`0500` harnesses reproduced SHA-256
`4d2ce1e4e899f4fcfcbdf89f4d3811dbd3856446e0d6725f20146c39a1dde1ba` /
8,349,408 bytes, passed the static-symbol and dynamic-dependency inventories, and
the rebuilt artifact produced exhaustive run record
`a52059eea5a05b70a842962de7824e4f718a309b107b31603dbb74b5bce1378a`. That
fail-closed consumer accepts only the canonical build root, validates the report's
current producer and source closure, rehashes both clean artifacts, and freshly
checks its dynamic and static-symbol inventories before execution. This is still
only same-host diagnostic evidence; descriptor-bound raw-plane/container work is
blocked on a named-human-approved external fixture rather than an invented one.

The target-independent source legal-file inventory is 17,993 bytes/SHA-256
`c83ec0cfb36ebb0b29debe873319dede193e956f56aeaa397680469527cba003` and
preserves 24 unique filename-selected payloads totaling 71,367 bytes from the exact
three archives. It deliberately makes no build-relevance, human-approval, license,
redistribution, patent, notice-completeness, SBOM, or promotion claim.

Qualification must cover exact transforms/dimensions/alpha, explicit color-profile
handling, strict resource limits, production-entry-point fuzzing, atomic pipeline
integration, and installed Linux x64, Windows x64, macOS arm64, and macOS x64
packages. Quality 100 remains explicitly lossy; any future lossless mode is a
separate type and exact-round-trip gate.

HEIC/HEIF is input-only and remains a legal stop. If a named human reviewer clears
HEVC patent distribution and LGPL-3.0-or-later packaging obligations, the technical
candidate is a narrowly built shared `libheif` 1.23.1 plus `libde265` 1.1.1 decoder
with plugin loading, encoders, unrelated codecs, experimental APIs, and OS codec
discovery disabled. The initial contract rejects HDR, sequences/video, unsupported
compression, unqualified grids/auxiliary items, and excessive resources. No HEIC
encoder is planned. Full evidence, exact versions, rejection probes, source links,
and promotion semantics are recorded in
[`docs/codec-qualification/avif-heif-decision.md`](codec-qualification/avif-heif-decision.md).

### Alternatives not selected

- PyTorch/libtorch: strongest reference/export environment but far too large and complex for the universal desktop runtime.
- Python sidecar: easiest research integration, but adds interpreter/environment packaging, subprocess IPC, crash/log management, and a second processing implementation.
- OpenCV DNN: useful image library, but ONNX operator coverage and model debugging are weaker for the selected networks.
- TensorFlow Lite: compact mobile-oriented runtime, but selected checkpoints and existing export paths are ONNX/PyTorch-first.
- NCNN/MNN: attractive mobile performance, but would add model conversion and separate parity/support ownership without a v1 benefit.

## Model research

| Model                               | Artifact/licensing status                                                                                                               | Strengths                                                                                                   | Blocking issue or role                                                                                                                                                        |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| U²-Net Portable                     | Apache-2.0 project; small ONNX mirrored by rembg; current ORT smoke passes                                                              | 4.36 MiB, quick first use, broad object segmentation                                                        | Lower edge/matting quality; selected baseline only                                                                                                                            |
| BiRefNet General Lite official ONNX | Author release, 224,005,088 bytes; Linux ORT 1.28 CPU inference and 20-case exact diagnostic pass operationally; repository code is MIT | Preserves the reported banner and strongly improves aggregate/graphics metrics under bilinear preprocessing | Reject as the current Balanced choice: about 6.4 GiB peak RSS plus observed orientation/translucency and absolute guardrail failures; legal/parity/platform gates also remain |
| BiRefNet General official ONNX      | Author release, 972,666,916 bytes, MIT repository; Linux ORT 1.28 CPU inference passes                                                  | Precision candidate for products, vehicles, graphics, and difficult topology                                | Approximately 973 MB plus memory/latency; same legal/platform/golden gates                                                                                                    |
| BiRefNet Matting official ONNX      | Author release, 972,667,742 bytes, MIT repository; Linux ORT 1.28 CPU inference passes                                                  | Soft-alpha candidate for hair, glass, shadows, and translucent edges                                        | Must prove it preserves solid interiors, typography, and product graphics; same resource/legal/platform gates                                                                 |
| BiRefNet-lite-matting               | MIT-declared immutable FP16 safetensors checkpoint; no official ONNX; deterministic FP32 research export recorded                       | Reproducible soft-alpha graph and 1024 input                                                                | Rejected current specialist/general engine: 2/20 exact guardrail cases passed, every represented category regressed, and Linux RSS reached about 10.85 GiB                    |
| BEN2 Base                           | MIT-declared safetensors plus official ONNX                                                                                             | Strong object completeness and useful reference                                                             | Current ORT 1.28 probes conflict; FP16 output, reference parity, export provenance, normalization, and geometry remain blocked; re-export only                                |
| MODNet                              | Permissive project and established ONNX exports                                                                                         | Fast portrait/human matting                                                                                 | Portrait-specialized; optional model pack, not general default                                                                                                                |
| IS-Net General Use                  | Author checkpoint observed and reproducibly exported to FP32 ONNX; checkpoint grant/training provenance unresolved                      | About 1.05 GiB Linux RSS, excellent preservation on the reported banner, close PyTorch/ORT parity           | Rejected: decisive exact-case graphics/completeness failures, min/max empty-scene amplification, and DIS5K/legal uncertainty                                                  |
| U²-Net full                         | Permissive code; established rembg ONNX without a complete source-weight/export chain                                                   | About 726 MiB Linux RSS and quick CPU inference                                                             | Rejected Balanced: a cloudy rectangular mask on the reported banner and only 82.08% dark-mark recall at luma below 150                                                        |
| S2DiNet                             | Paper reports a 48.7 MB ResNet18/shared-weight model, but the indexed code link is unrelated and no author checkpoint/export was found  | Best lightweight architecture watchlist item                                                                | Cannot preflight without immutable first-party weights and a reproducible implementation; paper reports DIS5K training                                                        |
| withoutBG Snap                      | Three compact FP32 ONNX graphs at one immutable Hugging Face revision                                                                   | Attractive total artifact size                                                                              | Provenance inquiry only: no current source/export/training recipe, no disclosed matting/refiner corpus, and an uncapped full-resolution refiner                               |
| FeyNoBg                             | New BiRefNet derivative                                                                                                                 | Potential general segmentation quality                                                                      | Roughly 1 GiB, binary-supervised, no official ONNX; insufficient maturity                                                                                                     |
| PDFNet                              | Depth-plus-patch pipeline                                                                                                               | Interesting high-resolution strategy                                                                        | Complex multi-model/64-patch pipeline; headline depth weights include noncommercial constraints                                                                               |
| withoutBG Open Weights              | Convenient ONNX                                                                                                                         | Easy integration                                                                                            | Custom composite license/use/attribution restrictions and only 448 input; excluded from v1                                                                                    |

Exact immutable checkpoint records, hashes, sizes, licenses, and known issues are in `models/candidates.json`. Those records intentionally separate source checkpoints, upstream reference artifacts, and release runtime artifacts.

### U²-Net Portable contract

The current artifact uses fixed `[1,3,320,320]` float32 NCHW input and returns multiple sigmoid masks; output index 0 is the primary mask. The implemented contract follows rembg's published session:

1. Apply EXIF orientation and convert to 8-bit RGB.
2. Stretch the oriented 8-bit RGB bytes to 320×320 with the contract's `lanczos3-u8` kernel.
3. Divide by the maximum channel value in the resized image (minimum divisor 1), then apply ImageNet RGB mean/std.
4. Take primary output channel, per-image min/max normalize with an epsilon guard, quantize to 8-bit, and resize to oriented source dimensions with Lanczos.
5. Multiply predicted alpha by source alpha, leaving straight/unpremultiplied RGBA for PNG encoding.

Reference: rembg [`U2netSession`](https://github.com/danielgatis/rembg/blob/main/rembg/sessions/u2net.py) and [`BaseSession.normalize`](https://github.com/danielgatis/rembg/blob/main/rembg/sessions/base.py).

### BiRefNet qualification contracts

- Source revision/checkpoint: recorded in `models/candidates.json`.
- Shared input: apply orientation, convert to 8-bit RGB, stretch those bytes to 1024×1024 with the contract's `bilinear-u8` kernel, divide by 255, convert to FP32 NCHW, and apply ImageNet normalization.
- Official General Lite output: `output_image`, FP32 `[1,1,1024,1024]` raw logits; apply sigmoid outside the graph, then `bilinear-f32` resize. No min/max normalization.
- Reproducibly exported Lite Matting output: `alpha`, FP32 `[1,1,1024,1024]`, final prediction only with sigmoid embedded; clamp, then `bilinear-f32` resize. No min/max normalization.
- Postprocess: a closed per-model contract selects normalization and resize. U²-Net preserves its historical min-max → model-resolution `uint8` → Lanczos-3 resize behavior; newer candidates use normalized float32 bilinear resize before one final quantization. Every path restores oriented source `[height,width]` and bounds output by source alpha.
- Lite Matting export: opset 17 with a pinned deform-convolution exporter and a canonical, deterministic graph. The author's General Lite binary still lacks an exact reproducible export chain.

Input resize is now serialized rather than inferred from a model family. In Rust,
`bilinear-u8` is the `image` crate's triangular bilinear filter; it is visually close
to the author's Pillow/torchvision bilinear path but is not assumed byte-identical.
Cross-framework parity must therefore exercise the frozen Rust contract. The
official handler performs 1024 stretch, tensor conversion, ImageNet normalization,
and final sigmoid. The upstream ONNX notebook uses opset 17 but requires a
third-party deform-convolution exporter. References: [model handler](https://huggingface.co/ZhengPeng7/BiRefNet_lite-matting/blob/99c33412e3f58e1f33187abdc8c435c645243690/handler.py) and [export notebook](https://github.com/ZhengPeng7/BiRefNet/blob/25cb9309bacf3dde954e4584594e16e142c51de5/tutorials/BiRefNet_pth2onnx.ipynb).

### Official BiRefNet ONNX candidate verification

The author publishes three relevant fixed-shape FP32 ONNX artifacts in the [BiRefNet v1 release](https://github.com/ZhengPeng7/BiRefNet/releases/tag/v1). Hashes below were computed from the complete downloaded files, and their graphs and full inference paths were exercised with ONNX Runtime 1.28.0 `CPUExecutionProvider` on the Linux x64 research host.

| Candidate              | Exact artifact identity                                                                                                                                                   | Tensor contract                                                                                  | ORT 1.28 Linux CPU evidence                                       |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------- |
| Balanced: General Lite | `BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx`; 224,005,088 bytes; SHA-256 `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333`; release asset 186739942 | Opset 17; `input_image` FP32 `[1,3,1024,1024]`; `output_image` FP32 `[1,1,1024,1024]` raw logits | Session creation and complete inference passed with finite output |
| Precision: General     | `BiRefNet-general-epoch_244.onnx`; 972,666,916 bytes; SHA-256 `58f621f00f5d756097615970a88a791584600dcf7c45b18a0a6267535a1ebd3c`; release asset 186740004                 | Same contract as General Lite                                                                    | Session creation and complete inference passed with finite output |
| Soft Alpha: Matting    | `BiRefNet-matting-epoch_100.onnx`; 972,667,742 bytes; SHA-256 `6065d27c615ea27308f5b88598dd8db116eb07436c7a323ca40d13b2866c309e`; release asset 202243782                 | Same contract as General Lite                                                                    | Session creation and complete inference passed with finite output |

All three inspected graphs use standard ONNX-domain nodes. Follow the author's
preprocessing intent: apply orientation, convert to 8-bit sRGB RGB, bilinearly
stretch to 1024×1024, divide by 255, convert to NCHW, and apply ImageNet mean/std.
The frozen Rust qualification contract names its byte-domain triangular filter
`bilinear-u8`. The artifacts return logits, so postprocessing applies sigmoid
outside the graph, resizes the soft mask to oriented source height/width, clamps to
`[0,1]`, and retains straight alpha. Do not add rembg-style per-image min/max
normalization: it is absent from the author's inference path, damages calibrated
soft alpha, and makes empty-scene behavior unstable.

#### General Lite provenance and license findings

The General Lite GitHub PTH asset 186298400 is 177,791,685 bytes with SHA-256
`6a1e050c6ec2697e5ed268455df544782b023acf8643ab771250979094875ab1`.
The immutable Hugging Face `ZhengPeng7/BiRefNet_lite` revision
`224e9022586dd42a45c71352fba5425b8447c9be` contains a 177,634,392-byte
`model.safetensors` with SHA-256
`4417d89795250e698c3cb0ae8df15743810065f646f48a694fdfa7ca052d0815`.
All 586 tensors compared exactly by name, shape, dtype, and value, establishing that
these two checkpoint containers carry the same parameters.

That does not yet reproduce the official ONNX. Of its 437 initializers, 328 had a
same-named checkpoint tensor; all 43,352,288 comparable bytes matched, but the
remaining graph transformations are not accounted for. The upstream export notebook
appeared after the release asset and leaves dependencies and its deform-convolution
exporter unpinned. Initializer agreement is useful corroboration, not an export
recipe or PyTorch/ORT parity result.

The GitHub code revision carries an MIT license, but the immutable Hugging Face
checkpoint revision has no actual license file or machine-readable card-license
metadata, and the GitHub release asset has no per-file weight grant. Training
provenance also conflicts: the GitHub materials describe a mixture including DIS5K,
DUTS, HRSOD, UHRSD, HRS10K, P3M, and human data, while the tensor-identical Hugging
Face card says DIS-TR only. These facts require written human review of exact-weight
redistribution and dataset provenance; an MIT code license is not sufficient by
itself.

#### General Lite Linux resource and reported-banner probes

A single Linux x64 ORT 1.28 CPU research-host probe completed the official graph at
level-3 optimization in 7.36 seconds with eight intra-op threads and approximately
6.43 GiB peak RSS. One thread took 15.57 seconds with approximately 6.42 GiB peak
RSS. Disabling graph optimization remained about 6.45 GiB, which points to
activation/workspace pressure rather than optimized-session storage. Disabling the
arena and memory patterns reduced the probe only to approximately 5.76 GiB; that is
not the production runtime contract and cannot be used to game qualification. This
single-host diagnostic is already far above the planned 3 GiB quality-model ceiling,
so General Lite is a likely resource rejection unless a controlled production-Rust
benchmark provides materially different evidence.

The user's private reported banner was also probed outside the repository. With the
author-correct bilinear input path, General Lite preserved all four text/rule groups;
the probe measured 99.9436% core-text recall, 95.8% recall over pixels with luma below
150, and 0.00644% bright-background pixels at alpha at least 128. Replacing input
bilinear with Lanczos created a visible false foreground cloud and raised that bright
background rate to 4.04%. Rust's triangular bilinear output was visually near the
Pillow result but not byte-identical, reinforcing the need for the explicit
`bilinear-u8` contract and formal parity. These private-image measurements are a
targeted regression diagnostic, not golden-corpus or promotion evidence; neither the
input nor generated outputs belong in the repository.

An ignored private-fixture regression now exercises the exact production Rust path
against the same image and official model. At strength 50 it retained 99.9927% of
dark headline pixels and 100% of the subtitle/date pixels, preserved source RGB,
and kept alpha source-bounded. With the deliberately broad luma-at-least-150
background definition, 0.5199% of pixels reached alpha 128; for clearly bright
luma-at-least-220 background pixels the measured rate was zero. This result locks
the reported text fix to Rust's actual triangular filter instead of relying on a
Pillow proxy, while leaving the broader quality/resource rejection intact.

The source-bound Linux release runner also completed a production Rust diagnostic
over all 20 currently materializable `exact-procedural-alpha` cases for both U²-Net
and General Lite. Both exporters produced 20/20 final alpha planes; the evaluator
correctly kept the run promotion-ineligible because the application revision was
the all-zero development identity, only 20/60 cases were available, and human
review was absent. General Lite improved aggregate SAD from 16.5355 to 6.7400,
group-balanced SAD to 38.05% of baseline, graphics/text SAD from 39.4180 to 8.2664,
and aggregate opaque recall from 0.87331 to 0.99999. It nevertheless exceeded the
1.05 exact-category regression ceiling for geometry/orientation (1.1676× baseline)
and translucency (1.0822×), and failed absolute guardrails on all eight orientation
cases, two graphics cases, and both soft-alpha cases. The content-addressed
identities and complete metric summary are recorded in `models/candidates.json`.
Together with the roughly 6.4 GiB peak RSS, this is evidence against General Lite as
the Balanced release model under the current contract—not grounds to weaken the
quality or memory gates. The remaining natural-corpus download requires a real
maintainer contact; none was fabricated for this diagnostic.

The reproducibly exported BiRefNet Lite Matting graph completed the same 20-case
production-Rust diagnostic operationally, with 20/20 final alpha planes and no
runner failure, but failed even more decisively as a release engine. It passed all
absolute guardrails on only 2/20 cases. Aggregate SAD regressed from 16.5355 for
U²-Net Portable to 48.0795, aggregate opaque recall fell from 0.87331 to 0.19974,
and group-balanced SAD was 1.9204× baseline rather than the required maximum of
0.8×. Every represented category regressed: empty 3.4959×, geometry/orientation
30.5534×, graphics/text 1.3629×, multiple objects 2.2645×, and translucent 1.7014×.
The observed Linux high-water RSS was 11,376,132 KiB (about 10.85 GiB), more than
3.6× the planned ceiling. This proves the export is runnable and reproducible; it
also proves that reproducibility alone does not make a model suitable. The current
Lite Matting graph is rejected as both a general-purpose engine and a specialist
under the present quality/resource contract, and remains outside the release
manifest.

#### Fail-fast Balanced-candidate sweep

IS-Net General Use is the clearest demonstration that the private banner is a
necessary regression but not a quality gate by itself. At immutable DIS code
revision `b6764e20381f6f42a70f83fa3324181529ed1403`, the observed author checkpoint
is 176,579,397 bytes with SHA-256
`9e1aafea58f0b55d0c35077e0ceade6ba1ba2bce372fd4f8f77215391f3fac13`.
Three clean FP32 opset-17 exports using the author architecture and a final-output
wrapper were byte-identical at 176,123,601 bytes / SHA-256
`03edb446375f76deb972aee5bda2795f6ffc51bc86b47d9edc20f84f74d2bd7e`.
ONNX checker passed, and one-image PyTorch versus ORT parity on the reported banner
was far inside the project thresholds: MAE `3.8864e-8`, p99.9 `8.9407e-7`, and max
`2.5332e-6`. The Linux ORT 1.28 diagnostic used about 1.05 GiB peak RSS and roughly
1.08 seconds for that image. At alpha at least 128 it retained 99.131% of source
pixels below luma 80 and 92.125% below luma 150.

That promising single image did not survive the available 20-case exact-procedural
preflight. With the author's per-image min/max output policy, an empty gradient had
5.37394% false foreground against the 0.1% limit, frame-touch opaque recall was
2.9696%, diagonal-line recall was zero, multi-object recall was 90.923%, and the
many-holes graphics case had 27.704% background false positives. Clamp-only/raw
sigmoid avoided min/max amplification on the four true empty scenes but did not fix
the major completeness and graphics failures. IS-Net is therefore rejected without
spending on a production-bound 60-case or four-platform run. Its legal evidence is
also insufficient: the [author repository](https://github.com/xuebinqin/DIS/tree/b6764e20381f6f42a70f83fa3324181529ed1403)
applies Apache-2.0 wording to code/evaluation, the
[DIS5K terms](https://github.com/xuebinqin/DIS/blob/b6764e20381f6f42a70f83fa3324181529ed1403/DIS5K-Dataset-Terms-of-Use.pdf)
are noncommercial and restrict distribution, the exact general-use training mix is
undisclosed, and no explicit checkpoint redistribution grant was found.

The full U²-Net graph also passed a lightweight resource probe but failed the
user-defining image. The rembg artifact is 175,997,641 bytes / SHA-256
`8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491`;
Linux ORT 1.28 used about 726 MiB peak RSS and 0.268 seconds, but produced a large
cloudy rectangle and retained only 85.10% of marks below luma 80 and 82.08% below
luma 150. Testing a reduced derivative cannot justify promotion after the full
model fails the defining regression.

No model in the current sweep qualifies as Balanced. S2DiNet is the most promising
lightweight watchlist architecture, but its paper's indexed repository is unrelated
and no immutable first-party checkpoint or reproducible export exists. withoutBG
Snap has an attractive three-graph footprint, but lacks a current source/export
recipe and disclosed training provenance and would require a hard full-resolution
refiner cap. MODNet remains eligible only for a future, clearly labeled portrait
pack. S3OD and withoutBG v10 embed DINOv3 custom terms; RMBG is noncommercial;
MVANet and InSPyReNet depend on academic-data/provenance and export paths that do
not meet this release contract. Exact immutable records and links live in
`models/candidates.json`.

These candidates are not release-manifest entries. The official release provides artifact identity but not a fully reproducible build recipe for each exact binary. Before promotion:

1. Reproduce or explicitly approve the release export provenance and compare it numerically with the source checkpoint.
2. Run the exact hashes on Windows x64, macOS arm64, legacy macOS x64, and Linux x64 under ORT 1.28 CPU. Separately load and execute every provider the UI advertises; provider enumeration alone is insufficient.
3. Measure cold load, peak RSS, inference latency, cancellation, recovery, and bounded batch concurrency. The two full models are approximately 973 MB before runtime allocations.
4. Approve redistribution. The author publishes the artifacts from an [MIT repository](https://github.com/ZhengPeng7/BiRefNet/blob/25cb9309bacf3dde954e4584594e16e142c51de5/LICENSE), but the release assets have no per-file license and the documented training mix includes datasets with their own terms. Archive the license and attribution, and complete weight-grant and training-data-provenance review.
5. Pass a frozen golden corpus covering standalone thin lettering, distressed text, logos and counters/holes, packaging graphics, vehicles with spokes/grilles/antennas, products against light and dark backgrounds, glass, hair, soft shadows and glow, subjects touching frame edges, empty scenes, multiple objects, portrait/landscape geometry, and source images with existing alpha. Compare all three candidates for false deletion of solid interiors as well as edge error.

The author's 2K HR General artifact is not a v1 fallback. `BiRefNet_HR-general-epoch_130.onnx` is 1,098,928,953 bytes with SHA-256 `db0217e99b25e0c4f6f4dca2892ff1f7ea7aba38fb6ad84f93122a4024be536a`, opset 17, and a fixed FP32 `[1,3,2048,2048]` to `[1,1,2048,2048]` logits contract. ORT 1.28 CPU session creation passed, but complete inference was killed under memory pressure on the qualification host. It remains excluded until explicit minimum-RAM, peak-RSS, concurrency, and cancellation gates pass on every target.

### BEN2 conflicting evidence and release rejection

The exact official artifact (`22cea621…`, 222,932,053 bytes, opset 15, PyTorch 2.5.1) passes ONNX checker and has conflicting current-runtime probes: an earlier production-path investigation failed around its FP32/FP16 Cast contract, while Python ONNX Runtime 1.28.0 on Linux CPU subsequently created the exact-hash session and returned finite FP16 output. This is not release compatibility: production expects FP32, the observed one-image comparison against current upstream code is outside the parity gate and is not reproducibly tied to the graph's export revision, and export provenance is incomplete. Its PyTorch implementation uses ImageNet normalization while its ONNX helper uses raw `[0,1]`; the graph contains no input normalization. The helper also reverses non-square width/height during interpolation. Revalidate the exact graph in production Rust; do not pin an obsolete runtime or silently accept an ambiguous tensor contract.

### BEN2 preflight stop (2026-08-10)

BEN2 is no longer the next experiment. The new pinned
`models/preflight/balanced-v1/ben2-base.json` record passes only immutable
identity, then blocks at checkpoint redistribution before a download, export,
runtime probe, private-banner run, or showcase can occur. The record is validated
by `tools/model-preflight/validate_balanced_preflight.py`, which pins the policy
and candidate snapshot and requires one ordered blocked gate; it rejects a claimed
later pass after an earlier failure. CI also proves that
`--require-export-eligible` exits nonzero for BEN2.

The upstream repository's MIT file grants rights for the repository's software,
but this project has no named written review that it covers redistribution of the
separately hosted immutable `model.safetensors` checkpoint. More importantly, the
author's own README says BEN2 used DIS5K plus a proprietary 22K-image segmentation
dataset. The required checkpoint-redistribution and training-data-provenance
dispositions are therefore both absent. Do not infer approval from the code license
or run an FP16 ONNX showcase while either disposition is unresolved.

Reopen only if both named written dispositions are approved and attached as
content-addressed local evidence. The preflight then requires deterministic FP32
export, current-ORT standard-operator evidence, the production preprocessing and
postprocessing contract, measured peak RSS no greater than 3 GiB on the defined
host, the private reported-banner regression, and all 20 raw-alpha
exact-procedural strength-50 guardrails before full parity. A preflight pass still
does not approve a release model. Otherwise retain the rejection and watch only for
first-party S2DiNet artifacts with an immutable checkpoint and usable licensing.

## Release matrix and platform constraints

| Platform                | Rust target                | Primary artifacts                    | Runtime policy                       |
| ----------------------- | -------------------------- | ------------------------------------ | ------------------------------------ |
| Windows 10/11 x64       | `x86_64-pc-windows-msvc`   | NSIS `.exe`, optional MSI            | CPU; system/bootstrap WebView2       |
| macOS 14+ Apple Silicon | `aarch64-apple-darwin`     | signed/notarized app + DMG           | CPU, later optional CoreML           |
| macOS Intel legacy      | `x86_64-apple-darwin`      | separate labeled app + DMG           | CPU; ORT 1.28 source build           |
| Linux x64               | `x86_64-unknown-linux-gnu` | `.deb` primary, AppImage portability | CPU; build on oldest supported glibc |

Build artifacts on their target OS. MSI tooling and Apple signing/notarization are native. Linux must use an old-enough glibc baseline. Pin explicit runner labels rather than `*-latest`.

Intel macOS needs explicit ownership:

- ONNX Runtime stopped publishing macOS x86_64 packages after 1.24.0/1.24.1-era support changes; `ort` also removed automatic Intel binaries.
- Rust still provides the target as Tier 2 with host tools.
- GitHub's `macos-15-intel` is the last hosted Intel image and is time-limited.
- Build ORT 1.28 from the pinned source commit, statically link it, sign/test the result, remain CPU-only, and establish a self-hosted runner before hosted retirement. See `docs/intel-mac-release-runner.md`.

References: ONNX Runtime [releases](https://github.com/microsoft/onnxruntime/releases), `ort` [releases](https://github.com/pykeio/ort/releases), Rust [Apple target policy](https://doc.rust-lang.org/rustc/platform-support/apple-darwin.html), and GitHub [hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

## Packaging, licensing, and supply chain

- Model download is the normal policy: smaller installers, clear first-use consent, easy model updates, and no accidental redistribution before license review. Offline-after-install is guaranteed once the model is verified. The store holds an OS advisory lock beside each model identity for the full verify/download/install transaction, so independent app processes serialize the same artifact rather than racing its cache. Interrupted bytes are retained only in a sibling partial file whose strict JSON sidecar binds schema, exact URL, SHA-256, expected size, and a strong ETag. Resume sends both `Range` and `If-Range`; a changed/missing/weak ETag, malformed range contract, stale sidecar, or wrong partial identity is discarded and restarts from byte zero. Every completed partial is synced, fully size/SHA-256 verified, and atomically installed without clobbering an existing artifact.
- A separately labeled full-offline Windows installer may embed the WebView2 offline runtime; this substantially increases its size. Do not silently make every installer large. See `docs/webview2-policy.md` for the default online-bootstrapper versus labeled offline installer split and clean-VM verification checklist.
- AppImage improves Linux portability but adds substantial runtime bytes; retain `.deb` as the lean primary artifact.
- Treat the repository root build launcher—not a direct Tauri CLI invocation—as the supported package boundary. It applies the explicit Linux `NO_STRIP=1` policy needed by linuxdeploy's older bundled `strip`; Cargo's release profile remains responsible for stripping the executable. The same policy belongs in native-package CI and release jobs so local and hosted builds do not diverge.
- Pin toolchains, packages, model revisions/hashes, and CI actions. Commit both lockfiles.
- Release produces unsigned reproducible outputs before signing, then checksums, SBOMs, complete notices, and model provenance. Signing keys live only in protected release environments.
- Reject GPL-incompatible, noncommercial, research-only, unknown, or custom-use-restricted runtime/model dependencies unless the project owner deliberately changes the application's distribution license and product scope.

Tauri distribution references: [Windows installers](https://v2.tauri.app/distribute/windows-installer/), [macOS signing](https://v2.tauri.app/distribute/sign/macos/), [Windows signing](https://v2.tauri.app/distribute/sign/windows/), and [AppImage](https://v2.tauri.app/distribute/appimage/).
