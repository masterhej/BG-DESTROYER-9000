# AVIF and HEIC/HEIF qualification decision

Status: research and qualification only, recorded 2026-08-09. None of the
libraries or formats below are part of the production dependency graph, native
picker, discovery filter, IPC schema, or release package.

## Decision

AVIF and HEIC/HEIF are separate workstreams even though both use ISO-BMFF-derived
containers:

- Qualify AVIF input and output first with current `libavif`. AVIF is not blocked
  on an HEVC decoder or HEVC patent-pool decision.
- Treat HEIC/HEIF as input-only. Do not implement HEIC encoding.
- Do not distribute an HEVC decoder until a named human reviewer provides a
  written decision covering HEVC patents in every release jurisdiction and the
  LGPL obligations of the exact packaged libraries.
- Keep all candidates outside the production workspace and release package until
  the complete semantic, resource, fuzz, and four-target package gates pass.

`codecs/candidates.json` is the non-runnable evidence registry. A record there is
not a supported-format declaration and cannot drive the application UI. Promotion
requires one patch that adds the reviewed production adapter, schema-v3 types,
picker/discovery support, notices/SBOM data, and package evidence together.

## Rejected shortcut: `image` 0.25.10 AVIF features

The production workspace pins `image` 0.25.10. Enabling its `avif-native` decoder
and `avif` encoder looks attractive, but a local Linux x64 probe found two release
blocking failures.

### Container transform is ignored

A 3×2 opaque fixture used six unique pixels:

```text
red     green    blue
yellow  magenta  cyan
```

`avifenc` 1.4.2 encoded it losslessly with an `irot=1` item transform. The
resulting 380-byte AVIF has SHA-256
`09dc4189997e2db03ed209108fce0acc5cc7b465e0e89c07a2b93aee0c876e03`.
The same `libavif` build reports the transform and writes the expected 2×3 PNG.
`image::codecs::avif::AvifDecoder`, however, reports 3×2 and returns the unrotated
pixel order. Source review agrees with the observation: although its `mp4parse`
context exposes rotation, mirroring, and premultiplied-alpha facts, the decoder
retains only decoded color, decoded alpha, and ICC bytes. It also sends complete
color and alpha bitstreams through dav1d in its constructor before a caller can set
`image` limits. Adding the Cargo feature would therefore regress both the app's
oriented-decode contract and its pre-decode resource gate.

The measured commands were:

```bash
avifenc --lossless --irot 1 original.png rotated.avif
avifdec --info rotated.avif
avifdec rotated.avif reference.png
cargo run --bin bg-avif-probe -- rotated.avif
```

The probe dependency was exactly:

```toml
image = { version = "=0.25.10", default-features = false, features = ["avif", "avif-native", "png"] }
```

### Quality 100 is not lossless

The same `image` version's `AvifEncoder::new_with_speed_quality(..., 10, 100)`
encoded a deterministic 37×29 RGBA8 pattern to 6,924 bytes. The source PNG has
SHA-256 `756c8554ee31b047027ed7ede07a2ca6be31602e46c740b5f645081b1b61bd88`;
the AVIF has SHA-256
`7e131d8602299d24b4af1c1b70740275670fa1ed88db820bdbc79739b42fa76b`.
After `image`/dav1d decode, changed-sample counts for R/G/B/A were
`867/861/895/134`, with maximum absolute deltas `109/148/96/1`. Independent
`libavif`/dav1d decode gave `861/857/890/134` and the same maxima. In particular,
quality 100 changed alpha in 134 pixels. It must not be labeled lossless or used as
evidence for a fixed lossless-alpha contract.

The deterministic source pattern was:

```rust
Rgba([
    (x * 47 + y * 11) as u8,
    (x * 13 + y * 53) as u8,
    (x * 29 + y * 31) as u8,
    (x * 7 + y * 17) as u8,
])
```

These are focused rejection probes, not a complete codec corpus. Generated media
remains outside the repository; the qualification fixture manifest must pin its
own licensed generators, artifacts, and expected pixel results.

## AVIF candidate

The current decode candidate is
[`libavif` 1.4.2](https://github.com/AOMediaCodec/libavif/releases/tag/v1.4.2),
upstream commit `c5240fc79fe5c2407e10afd35f5505ef6333ea49`, statically linked to
an exact reviewed dav1d revision behind one project-owned RAII wrapper. Upstream's
local-dependency recipe currently identifies dav1d 1.5.3 by tag; the qualification
recipe must resolve and pin a commit and archive hash rather than fetch a mutable
tag. Direct `libavif` dispatch is preferred over a high-level global `image` hook
because the app must inspect container facts, enforce limits before parse/decode,
apply transforms once, and produce typed unsupported-variant errors.

Direct `ravif` 0.13.0 was the first encode candidate because it exposes alpha mode,
alpha quality, bit depth, color, and thread controls. The qualification probe sets
8-bit 4:4:4, `UnassociatedDirty`, alpha quality 100, color quality 80, speed 10,
and runs the complete call inside a private one-thread Rayon pool. It produces
stable bytes and keeps hidden RGB observable to the encoder, but it fails the
exact-alpha gate: libavif 1.4.2/dav1d 1.5.4 changed 148 of 1,073 alpha samples,
each by one byte. That is rejection evidence, not a tolerance to adopt silently.

The current encode candidate is direct `libavif` 1.4.2 with an immutable `libaom`
backend. A local diagnostic using libaom 3.14.1, color quality 80, alpha quality 100,
8-bit YUV444, full range, CICP 1/13/6, speed 10, and one worker changed lossy RGB as
expected but preserved every alpha byte. Its separate `--lossless` identity-matrix
path round-tripped every RGBA byte exactly. Those small probes justify
qualification, not promotion: the project still needs a direct C-API adapter, exact
target-native toolchains/build identities, a full hidden-RGB/every-quality corpus,
fuzzing, resource evidence, and four target-native packages.

A second deterministic 37×29 dirty-alpha fixture kept alpha exact at sampled color
qualities 1, 25, 50, 75, and 100 while alpha quality stayed 100. Quality 100 still
changed 405/257/515 RGB samples with maximum deltas 1/1/2 because the selected
YUV/CICP conversion is not an identity-matrix lossless mode. Two quality-80 encodes
were byte-identical at SHA-256
`f4b60ae9227ca8837354532fb40f5f5d6de83f7006ef4c59099c46fe4f363815`.
Changing only RGB beneath alpha zero changed the resulting AVIF bytes, confirming
that hidden RGB remained observable to this encoder path. These local samples
support the proposed contract but do not replace the content-addressed corpus or
independent-decoder gate.

### Fixture and execution-evidence bridge

The checked v1 fixture manifest remains empty and the v1 execution runner remains
unimplemented. A parallel diagnostic v2 schema/consumer lane now makes the missing
bridge precise without changing v1 or creating synthetic evidence. Typed case
requests bind the exact candidate entry point, input, transform policy, and encode
options. Accepted decode cases require an independent receipt from the exact input
container to the expected RGBA8/alpha8 planes; accepted encode fixtures require a
receipt from the exact expected container; and a passing encode result requires a
fresh receipt from its exact candidate container. Exact external source archives,
executables, recipes, license evidence, containers, planes, pixel-fact hashes,
integer timings, causal process intervals, complete case coverage, and the
candidate/runtime/runner-build identity are cross-bound. Structural independence is
derived against the candidate's component IDs, names, roles, revisions, source
archives, runner, and native artifacts, but it remains
`structurally-disjoint-review-pending` until a named human reviews shared lineage.
All promotion flags are fixed false. A canonical immutable coverage matrix prevents
a fixture from weakening required classes. The consumer also rejects vacuous or
contradicted semantic labels: hidden-RGB and soft-alpha cases must exercise their
named pixels, hidden RGB must be exact, and `quality-100-lossy` must request quality
100 and observe bounded nonzero RGB loss with exact alpha. Receipt duration may not
exceed the invocation timeout; rejection stages may not misstate whether full decode
began; and accepted input/expected-container generators must be structurally
disjoint from their independent decoders.

V2 cannot yet derive every named container semantic, prove repeated fresh-process
determinism, or select safe frozen RGB bounds. It therefore rejects
`definition-complete` under `semantic-fixture-attestation-contract-pending` and
fixes every coverage-complete value false. A reviewed successor needs
content-addressed semantic attestations, repeated-run evidence, and frozen numeric
bounds. V2 accepts AVIF media only and fixes HEIC/HEIF to `blocked-legal`.

One shared candidate-contract module now supplies the exact v1 and v2 execution
hash. Runner-build evidence binds the exact 14 role/path-labeled shared modules,
readers, validators, and schemas plus their canonical set hash, and each binding
must match its canonical bytes in the executing application-revision checkout.
Aggregate runner-build inputs are preflight-capped at 80 unique files and 8 GiB;
the run descriptor separately caps its four direct inputs at 4 GiB. These contracts
do not create a corpus/result-attestation runner. A Linux-only descriptor-driven
launcher may execute one fresh guarded candidate worker, but retains no evidence and
cannot produce a result attestation. Fixture/run/result roots use v2; the first receipt and
runner-build document types use their honest first semantic version, v1. Consumers
are Linux-only descriptor-anchored readers for now, and a registry with legacy
evidence bindings fails closed rather than using the v1 path reader.

The hardened external procedural source producer freezes raw straight-sRGBA8
`4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1`
(4,292 bytes), alpha8
`eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8`
(1,073 bytes), and recipe
`a60d4beeeceb082f762a35205ab980cd24c8e3f9b35e70464f2ef1ef30b81afd`
(1,904 bytes). Two exact `python3 -I -S` runs reproduced a 4,447-byte v2 report
with self-hash
`eaf39d73979147ad2af7e211f59714d34f1e114ec98c489294a327722595d101`
and raw-file hash
`f483f3a4603b9e6190bf13a739761297833bfa9f019fcecda9992255f5750b10`.
After an independent review exposed a replaceable-child gap, generation and
verification now rebind the opened `artifacts/` device/inode to the live parent
entry before/after verification and after artifact publication; adversarial tests
cover both paths and scoped rollback. The producer binds `/proc/self/exe` and its
rechecked source snapshot, while explicitly leaving the transitive Python runtime,
loader source buffer, runtime network behavior, and same-user check/use intervals
unproven. This bundle is definition input only, not licensed or independently
decoded reference, definition-complete fixture, execution, or promotion evidence.

| Component        | Qualification identity                                                                                                                                                                                                                                           | License / role                                    |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------- |
| `libavif`        | 1.4.2, commit [`c5240fc79fe5c2407e10afd35f5505ef6333ea49`](https://github.com/AOMediaCodec/libavif/commit/c5240fc79fe5c2407e10afd35f5505ef6333ea49); chosen archive 14,677,263 bytes, SHA-256 `5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf` | BSD-2-Clause native container API                 |
| `dav1d`          | 1.5.3, commit `b546257f770768b2c88258c533da38b91a06f737`; official tarball 1,022,836 bytes, SHA-256 `732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011`                                                                                           | BSD-2-Clause native AV1 decoder                   |
| `libaom`         | 3.14.1, commit `03087864cf4bea6abb0d28f95cf7843511413d8f`; generation-pinned archive 6,368,868 bytes, SHA-256 `44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5`                                                                                 | BSD-2-Clause native AV1 encoder plus AOM terms    |
| `ravif`          | 0.13.0 crate, 18,719 bytes, SHA-256 `e52310197d971b0f5be7fe6b57530dcd27beb35c1b013f29d66c1ad73fbbcc45`                                                                                                                                                           | BSD-3-Clause encode probe; exact-alpha gate fails |
| `avif-serialize` | 0.8.9 crate, 16,499 bytes, SHA-256 `e7178fe5f7d460b13895ebb9dcb28a3a6216d2df2574a0806cb51b555d297f38`                                                                                                                                                            | BSD-3-Clause AVIF serialization                   |
| `rav1e`          | 0.8.1, commit `1fe82de02510767539e89b2ee6fa846920ae2686`, crate 1,465,215 bytes, SHA-256 `43b6dd56e85d9483277cde964fd1bdb0428de4fec5ebba7540995639a21cb32b`                                                                                                      | BSD-2-Clause AV1 encoder plus AOM patent terms    |

Archive identities in this table are evidence inputs, not permission to add the
dependency. The complete transitive lock, offline source bundle, notices, toolchain,
and all target-native outputs must be content-addressed before approval.

### Reproduced decoder-only native build

The chosen libavif and dav1d sources were downloaded twice, extracted into
path-separated trees, and built without egress on Linux x64. Three builds produced
identical static artifacts:

| Artifact     |     Bytes | SHA-256                                                            |
| ------------ | --------: | ------------------------------------------------------------------ |
| `libdav1d.a` | 2,036,884 | `8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5` |
| `libavif.a`  |   447,034 | `72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0` |

The diagnostic executable had no dynamic libavif/dav1d dependency. This is Linux
research evidence only: the observed toolchain was CMake 4.4.2, Meson 1.11.2,
Ninja 1.13.2, NASM 3.02, pkg-config 3.0.5, and GCC 16.1.1, none of which is yet the
release-pinned toolchain. Windows and both macOS architectures remain unbuilt.

The final 2026-08-09 source-build diagnostic v4 binds candidate record
`c4f6735d55c23e4c36ecd0afce28f65d8811bc2802c719c54a7d323557d5e2a4` to a
15,940-byte source report with SHA-256
`8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95` and a
58,183-byte native inventory with SHA-256
`7904ea606890347de816625ec186a9d135bfe52486739d98792ec02e3f51253e`.
The candidate identity changed only because its blocker text now accurately
acknowledges the already-enforced 64-extent ceiling; the four native artifact
identities did not change. A standalone fail-closed consumer independently checks
the current candidate binding, canonical report/inventory, producer inputs, three
source snapshots, exact Linux recipe and tool identities, 34 isolated commands and
68 aggregate-bounded logs, eight static archive instances, two exact mode-`0500`
ELF probe instances, observation contracts, cross-run bytes, and every
non-promotion claim through a descriptor-anchored no-follow bundle reader. It is
not the still-missing registry promotion bridge. V4 also binds the exact
registry-validator and verified-file-reader source files
used to validate the candidate input, alongside the driver and wrapper sources. It
derives artifact identity from copied destination bytes and runs all four symbol
inventories against those copies. Live collection is limited to 8 MiB per stream
and 16 MiB across both clean runs; overflow or timeout kills and reaps the isolated
process group. The accepted bundle's 68 persisted logs total 604,972 bytes. The
current consumer accepts this report, rejects the earlier pre-cap v4 report on
producer identity, and rejects v3 on schema identity.

The separate path-free `bgd-codec-source-build-payload-descriptor-v1` records only
the freshly validated registry/candidate/target/report/inventory/count/probe and
negative facts. Its validator binds six exact consumer sources/schemas to the
executing checkout, derives the report path from its digest, and reconsumes the
complete raw v4 bundle every time; the descriptor is not a reusable trust receipt.
The real final v4 bundle passes this bridge. Forged or stale facts, contract drift,
promotion claims, and altered raw evidence fail closed. Excessively recursive raw
source-build JSON is converted to a typed bounded-structure error and then remains
subject to the shared v2 depth/node limits. The descriptor fixes
`registry_gate_effect=none`, satisfies zero registry payload bridges, and leaves the
registry promotion interlock closed.

Two network-isolated runs reproduced dav1d
`8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5`
(2,036,884 bytes), libaom
`9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`
(7,372,012 bytes), decoder-only libavif
`72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0`
(447,034 bytes), and combined libavif
`d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7`
(468,228 bytes), and the exact combined-stack executable
`c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114`
(7,904,344 bytes). The builder copies, re-hashes, executes, and inspects each exact
recorded executable. That executable performs a bounded fixed-memory 2×2
straight-RGBA8 AOM encode and dav1d decode through the combined libavif public API,
checks the decoded 8-bit YUV444-plus-alpha contract, and verifies all four alpha
samples exactly. This corrects the earlier wrapper-allocation/session-only claim.
It is same-host, fixed-virtual-path/path-normalized Linux-only diagnostic evidence,
not path-independent reproducibility, a transitive toolchain closure, independent
decoder/color/corpus parity, the production entry point, a packaged smoke, or
evidence for Windows or either macOS architecture.

The candidate registry now calls its per-component lists
`required_build_options`: they are the sorted cross-target minimum, not a claim to
be any target's complete build. A run descriptor repeats and hashes that exact
minimum, then separately records and hashes the complete ordered non-path configure
options effective for its producer target. The validator derives minimum coverage,
rejects duplicate/conflicting option keys, and permits target-specific additions.
The offline Linux builder records the exact Linux deltas enumerated in
`tools/codec-qualification/README.md`; they include the generator/release mode,
x86-64/NASM selection, additional feature disables, warning policy, and package
discovery isolation. Those flags must not be presented as the Windows or macOS
recipes. The registry promotion interlock remains closed even though the raw
consumer and zero-effect subordinate descriptor validate this exact source-build
payload: the versioned registry promotion bridge and equivalent target-native
evidence remain unimplemented.

Build dav1d separately into an isolated staging prefix with static PIC, 8-bit-only
for the initial contract, tools/examples/tests/docs off, wrap downloads disabled,
and assembly off in sanitizer builds. Configure libavif against only that prefix:

```text
BUILD_SHARED_LIBS=OFF
AVIF_CODEC_DAV1D=SYSTEM
AVIF_CODEC_AOM=OFF
AVIF_CODEC_AOM_DECODE=OFF
AVIF_CODEC_AOM_ENCODE=OFF
AVIF_CODEC_LIBGAV1=OFF
AVIF_CODEC_RAV1E=OFF
AVIF_CODEC_SVT=OFF
AVIF_CODEC_AVM=OFF
AVIF_ZLIBPNG=OFF
AVIF_JPEG=OFF
AVIF_LIBYUV=OFF
AVIF_LIBSHARPYUV=OFF
AVIF_LIBXML2=OFF
AVIF_GTEST=OFF
AVIF_FUZZTEST=OFF
AVIF_BUILD_APPS=OFF
AVIF_BUILD_TESTS=OFF
AVIF_BUILD_EXAMPLES=OFF
FETCHCONTENT_FULLY_DISCONNECTED=ON
FETCHCONTENT_UPDATES_DISCONNECTED=ON
```

Here `SYSTEM` means the project-controlled staging prefix, never an OS package.
Constrain `PKG_CONFIG_LIBDIR` to its `lib/pkgconfig`; a diagnostic otherwise
reported host dav1d 1.5.4 while linking the pinned 1.5.3 archive. Do not use
libavif's `LOCAL` dav1d mode because it can fetch by tag. Windows needs a
project-owned imported `STATIC` CMake target because libavif's finder recognizes
only `.a`, not MSVC `.lib`, as static. Despite disabling every encoder backend,
libavif still compiles public encoder symbols; describe this artifact as
decoder-backend-only and enforce decode-only through the Rust wrapper.

Generated GitHub/GitLab archive bytes are not guaranteed permanently stable. Mirror
the selected verified archives into a project-controlled SHA-addressed source cache;
never silently accept newly compressed bytes from the same upstream URL.

The qualification-only Rust decode probe now rejects every `Exif` declaration in
`iinf` before constructing libavif, including an item whose `iloc` points into an
external `mdat`. The native decoder independently uses `ignoreExif=true`. Other
metadata item declarations, including XMP, are outside the accepted item slice and
rejected; native `ignoreXMP=true` remains defense in depth. This prevents libavif
from materializing an externally stored Exif payload before the project has defined
Exif/container-transform precedence.

The same probe checks one 256,000,000-byte aggregate ceiling for Rust-owned RGBA
planes before `avifDecoderNextImage`. Images with any non-identity `irot`/`imir`
need two full planes and are therefore limited to 32 million pixels by that ceiling;
rotation and mirroring compose into one fallibly allocated output plane. This is not
an aggregate native-memory claim. Libavif/dav1d parser, compressed-sample, and YUV
allocations remain unbounded as a total, and decode time is not interruptible.

The Rust preflight now accepts `iloc` versions 0, 1, and 2 with checked integer
widths and arithmetic, cross-binds exactly one location record to every `iinf`
item, caps aggregate extents at 64, and requires each nonempty, non-overlapping
extent to lie wholly inside one external `mdat` payload. It rejects inline `idat`,
nonzero construction methods, external data references, and indexed extents. The
only accepted item graph is one primary `av01`, or two `av01` items with exactly
one `auxl` edge from the non-primary item to the primary. The real libavif 1.4.2
dirty-alpha/`irot` fixture has the latter shape and passes.

The compatible-brand policy is now concrete and fail-closed: the major brand must
be `avif`, and each compatible brand must be exactly `avif`, `mif1`, `miaf`, or
`MA1A`. The reviewed libavif 1.4.2 fixture emits those four compatible brands.
`avis`, `MA1B`, and unknown/future compatible brands are rejected. This is an
intentional 8-bit qualification slice, not a claim that `MA1B` is malformed.

The Rust boundary now also parses one strict property topology before libavif. One
`iprp` must contain a leading `ipco` followed by one `ipma` v0/v1 table with flags
0/1. Counts are capped at 32 properties, 16 associations per item, and 32 total.
Every accepted coded item must appear once in increasing ID order; indexes must be
nonzero, in range, unique per item, and collectively use every property. Each item
has one bounded `ispe`, 8-bit `pixi`, and essential four-byte `av1C`. The primary
alone has one nonessential `nclx colr` restricted to CICP `1/13/0` or `1/13/6`;
the auxiliary alone has the exact nonessential alpha `auxC` URN, one alpha channel,
matching dimensions, and matching essential `irot`/`imir`. `clap`, `pasp`, ICC,
unknown/opaque properties, invalid essentiality, duplicates, and ambiguous ownership
fail before native parsing.

After native parse and again after decode, Rust cross-checks the independently
parsed width, height, 8-bit depth, YUV format/range, CICP, alpha presence, and
transform flags/values against libavif's surfaced facts. Real libavif 1.4.2
dirty-alpha fixtures prove the expected eight-property, ten-association `irot`
graph and nine-property, twelve-association combined `irot`/`imir` graph with exact
RGBA results. This establishes alpha topology only for this narrow graph. Otherwise
representable multiple-`ipma` layouts, property-index-zero no-op associations,
unassociated or unknown nonessential properties, extended `pixi`, config OBUs,
initial-presentation-delay data, auxiliary subtypes, and multiple `colr` types
remain intentionally rejected.

The Rust boundary now carries each item's exact ordered `iloc` extents and reviewed
property contract into a bounded low-overhead AV1 OBU scanner before constructing
libavif. The scanner reads the logical sample without copying the full item, caps
each item at 1,024 OBUs, requires canonical at-most-eight-byte LEB128 sizes, and
requires exactly one at-most-4,096-byte Sequence Header before exactly one primary
Frame Header or Frame OBU. Forbidden/reserved header bits, extension headers,
metadata, redundant-frame-header, tile-list, and reserved OBU types fail closed;
only the final OBU may omit its size and consume the logical remainder. The four-
byte `av1C` policy remains unchanged, so no config OBUs or initial-presentation-
delay payloads enter the accepted contract.

Only the bounded Sequence Header OBU is copied. Pinned dav1d 1.5.3 must first
accept it through a one-thread, no-grain, 64-million-pixel context with
`strict_std_compliance=1`; its public `dav1d_parse_sequence_header` then supplies
fields. Rust requires one operating point and cross-checks profile, level, tier,
bit depth, monochrome/subsampling/chroma sample position, pixel layout, maximum
dimensions, range, and CICP against `av1C`, `pixi`, `ispe`, and `colr`. Maximum
Sequence Header dimensions may exceed `ispe` but may not be smaller and remain
under the existing dimension/pixel limits. Alpha must be monochrome, full range,
and the same bit depth as the primary. The narrow v1 slice also requires
`still_picture=1`, `reduced_still_picture_header=1`, no timing info, and no film
grain. The AOM AVIF document makes the first two interoperability `SHOULD`s;
rejecting other values is a deliberate deterministic qualification limit, not a
claim that all such AVIF files are malformed. A Sequence Header CICP value of 2 is
unspecified and may be overridden by `nclx`; every explicit value must match.
Primary depth/layout/range/explicit CICP and actual-dimension bounds are checked
again against libavif before decode and after decode. This split keeps duplicate/
order/envelope policy project-owned while avoiding a second AV1 syntax
implementation. It follows the AOMedia
[AVIF 1.1.0 specification](https://aomediacodec.github.io/av1-avif/v1.1.0.html)
and [AV1-ISOBMFF binding](https://aomediacodec.github.io/av1-isobmff/).

The preflight also rejects `idat` construction, nonzero external data references
or extent indexes, more than 64 extents, shared/overlapping payload ranges, more
than two coded items, metadata item declarations, derived grids, and additional
item-reference graphs. The strict context above validates only the isolated
Sequence Header. Full frame/tile decode still uses libavif's default non-strict
dav1d context; Temporal Delimiter, Tile Group, and Padding ordering is only
partially envelope/count checked, and the scanner deliberately does not parse
Frame Header, Tile Group, or Padding payload syntax. Production-entry malformed-
input fuzzing and sanitizers, retained regressions, independent parser parity over
the external corpus, total native-resource limits, and package evidence remain
explicit promotion blockers.

The decoder probe now has separate exact `decoder-only-v1` and
`combined-candidate-v1` profiles. Both use the same Rust/C boundary and pass the
same 45 Linux tests, including real dirty-alpha transform fixtures and strict
Sequence Header rejection. The combined profile links the exact 468,228-byte
libavif, 7,372,012-byte libaom, and 2,036,884-byte dav1d artifacts, while the
decoder-only profile retains the exact 447,034-byte libavif identity. This closes
the earlier direct-probe execution gap; it remains diagnostic rather than a
production adapter, external-corpus parity attestation, or cross-target result.
The source builder also still emits separate decoder/AOM/combined locations rather
than one closed builder-owned combined stage.

A standalone public-API cross-binding package now passes the direct encoder's bytes
at every integer quality 1–100 into the bounded `combined-candidate-v1` decoder. Its
fixed 37×29 dirty-hidden-RGB fixture preserves every one of 1,073 alpha samples at
every quality and has diagnostic fingerprint
`6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748`.
Quality 100 is still lossy: this fixture observed maximum RGB delta 1 and aggregate
absolute error 1,037. Both public APIs link the same exact combined libavif archive,
so this closes the project-owned container/API handoff only; it is not an
independent-decoder comparison, formal runner result, or corpus attestation.

### Reproduced encoder-only native build

The chosen libaom 3.14.1 source is the generation-pinned
[`libaom-3.14.1.tar.gz`](https://storage.googleapis.com/aom-releases/libaom-3.14.1.tar.gz?generation=1779477091458380).
Its annotated tag peels to commit `03087864cf4bea6abb0d28f95cf7843511413d8f`.
The release tar's uncompressed bytes are identical to `git archive` of that commit
with the same prefix. Its `LICENSE` is 1,316 bytes/SHA-256
`4764a286d8b2faeaf42f4418e7d7a28d58fc8fd4d00a3d0a7f44b0a4099de7f2`;
its `PATENTS` is 5,701 bytes/SHA-256
`661fb8e504744e95587b556b94a58343448300606a41bea8c7a9b97125696e61`.
Both belong in notices and the legal evidence bundle.

An egress-disabled Linux x64 build disabled the AV1 decoder, high bit depth,
external libyuv/WebM, tools/tests/examples/docs, ccache/distcc/goma, and optional
quality libraries; enabled only the 8-bit AV1 encoder, PIC, runtime CPU detection,
and bounded multithreading support; and used project-owned imported static CMake
targets for both libaom and dav1d. The result reported `dav1d [dec]:1.5.3, aom
[enc]:v3.14.1`; automatic selection chose dav1d for decode and aom for encode.
`aom_codec_av1_cx` was present and the decoder symbol was absent.

The Linux `libaom.a` is 7,372,012 bytes with SHA-256
`9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`;
the combined `libavif.a` is 468,228 bytes. A fully linked 7,827,560-byte diagnostic
had no dynamic aom/dav1d/libavif dependency, about 6.1 MB larger than the
decoder-only diagnostic. This is acceptable as a candidate cost, not a package-size
promise.

For the combined build, predeclare exact `aom` and `dav1d::dav1d` imported `STATIC`
targets, use `AVIF_CODEC_DAV1D=SYSTEM`, `AVIF_CODEC_AOM=SYSTEM`,
`AVIF_CODEC_AOM_DECODE=OFF`, and `AVIF_CODEC_AOM_ENCODE=ON`, and keep every other
backend/dependency/fetch option off. Point `PKG_CONFIG_EXECUTABLE` to a verified
nonexistent build-local sentinel so host packages cannot win discovery. Build each
architecture natively: x64 targets require pinned NASM; macOS arm64 uses compiler
assembly; Windows must match Rust's dynamic MSVC CRT; both macOS targets must set
the centralized 14.0 deployment target. Pin CMake, Ninja, C/C++ compiler, Perl,
NASM, SDK, and linker before recording release artifacts.

Both the codec source license and the separate
[AOMedia patent license](https://aomedia.org/license/patent-license/) require human
review and complete binary-distribution notices. Permissive source licensing is not
itself a patent conclusion.

The target-independent source legal-file inventory is 17,993 bytes/SHA-256
`c83ec0cfb36ebb0b29debe873319dede193e956f56aeaa397680469527cba003`.
It preserves 24 unique filename-selected payloads totaling 71,367 bytes from the
exact libavif, dav1d, and libaom archives. The inventory intentionally does not
cross-bind the Linux native report because it does not determine build relevance;
it makes every license, redistribution, patent, notice-completeness, SBOM, and
promotion claim false. A named human review and eventual packaged-binary notice
inventory remain mandatory.

Initial input qualification is deliberately narrow:

- one primary still image; 8-bit SDR sRGB/BT.709 first;
- exact `irot`/`imir`/crop dimensions and pixel orientation, applied once;
- straight auxiliary alpha with dimensions and premultiplication validated;
- explicit ICC/NCLX precedence and conversion, otherwise a typed rejection;
- sequences, animation, gain maps, HDR/PQ/HLG, unreviewed grids, excessive item
  counts, unsupported auxiliary items, and unsupported codecs rejected;
- encoded-file, item, dimension, pixel, allocation, metadata, and decode-time limits
  enforced before and during the native call.

Initial output qualification is also narrow:

- direct `libavif` with an immutable `libaom` encoder backend, 8-bit SDR 4:4:4,
  explicit lossy color quality from 1 through 100, unassociated dirty alpha,
  alpha quality 100, fixed reviewed effort presets, bounded workers, metadata
  strip, and deterministic backend selection;
- alpha settings fixed by the implementation and promoted only after exact-alpha
  round-trip fixtures pass;
- quality 100 described as quality 100, never as lossless;
- any future true-lossless option represented separately and approved only after
  exact RGBA fixtures and independent decoders pass;
- atomic persistence and cancellation semantics inherited from the shared Rust
  pipeline rather than reimplemented in a codec wrapper.

Before promotion, compare the exact proposed Rust adapter against pinned `avifdec`
on asymmetric portrait/landscape/square images, odd sizes, opaque/binary/soft/dirty
alpha, every applicable transform, EXIF-plus-container-transform conflicts, sRGB,
Display-P3, ICC/NCLX disagreement, malformed boxes, truncation, overflow, and every
explicitly rejected variant. Run the adapter under libFuzzer plus ASan/UBSan and in
installed Linux x64, Windows x64, macOS arm64, and macOS x64 candidate packages.

## HEIC/HEIF candidate and legal stop

If legal clearance arrives, the technical candidate is a decode-only shared-library
build of
[`libheif` 1.23.1](https://github.com/strukturag/libheif/releases/tag/v1.23.1)
with `libde265` 1.1.1. Do not use the current embedded `libheif-sys` source because
it trails the security-fixed 1.23.1 release. Disable plugin loading, every encoder,
experimental APIs, unrelated codecs, and operating-system codec discovery; fail CI
unless the build summary contains only the approved built-in `libde265` decoder.

The starting CMake allow-list is:

```text
BUILD_SHARED_LIBS=ON
ENABLE_PLUGIN_LOADING=OFF
ENABLE_EXPERIMENTAL_FEATURES=OFF
WITH_LIBDE265=ON
WITH_LIBDE265_PLUGIN=OFF
WITH_X265=OFF
WITH_KVAZAAR=OFF
WITH_FFMPEG_DECODER=OFF
WITH_AOM_DECODER=OFF
WITH_AOM_ENCODER=OFF
WITH_DAV1D=OFF
WITH_RAV1E=OFF
WITH_UNCOMPRESSED_CODEC=OFF
```

Every remaining backend must also be disabled explicitly as upstream options evolve;
the configure summary is evidence and an unexpected backend is a hard failure. Use
system-link mode from Rust bindings rather than their embedded 1.23.0 copy. Linux
packages need reviewed `$ORIGIN` shared objects built on the oldest supported glibc;
Windows places reviewed DLLs beside the executable; macOS uses reviewed
`@loader_path`/`@rpath` dylibs signed before the enclosing app.

`libheif` and `libde265` are LGPL-3.0-or-later. Dynamic bundling, notices,
corresponding-source availability, user replacement/relinking, and Apple signing
implications need written review. Separately,
[Access Advance describes HEVC software decoders as licensed products](https://accessadvance.com/topic-what-do-we-license/).
The open-source licenses do not grant a project-specific HEVC patent clearance.
That is an owner/legal decision and cannot be inferred or automated by an agent.

If both reviews pass, initially accept only a bounded primary still encoded with a
qualified HEVC Main/Main Still/Main10 profile. Apply `clap`, `irot`, and `imir`
exactly once; validate auxiliary alpha and color profiles; reject HDR, sequences,
bursts, video, unqualified grids, multiple independent top-level images, depth/gain
maps, unsupported compression, and excessive native resources. The production Rust
entry point—not merely upstream parsing—must pass sanitizer fuzzing and every known
upstream CVE regression. Clean installed packages must decode without optional OS
codec packs on all four release targets.

FFmpeg is rejected for this role because it adds a much larger parser/codec and
packaging surface. x265 is unnecessary and would introduce GPL obligations for an
encoder the product does not need. Pure-Rust HEIC crates reviewed in this research
were AGPL/commercial and explicitly did not solve HEVC patent rights.
