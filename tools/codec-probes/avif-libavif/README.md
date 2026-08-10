# Direct-libavif AVIF decode probe

This is a qualification-only package. It is intentionally excluded from the root
Cargo workspace and has no production, IPC, picker, schema, UI, or packaging
integration.

**Status: evidence-producing probe, not a qualified decoder.** One project-owned
Rust/C boundary now runs under two explicit native profiles: the decoder-only
diagnostic and the exact combined decode-plus-encode candidate stack. Its
compatibility `decode` API remains available, while `decode_with_phase` reports
whether a failure happened before or after the non-interruptible full-frame native
decode call. Neither profile widens the five-format release surface.

## Native identity and opt-in build

An ordinary Cargo invocation fails closed. This Linux x64 probe requires the
qualification sentinel, one exact profile, every native archive/include root, and
the reviewed compiler/archive tools as separate absolute canonical inputs. It does
not depend on or execute `pkg-config` and no `.pc` file controls compilation.

The preserved decoder-only profile is `decoder-only-v1`:

```bash
env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
    -u PKG_CONFIG_SYSROOT_DIR -u PKG_CONFIG_ALLOW_CROSS \
    -u HOST_PKG_CONFIG -u TARGET_PKG_CONFIG \
    -u CC -u CFLAGS -u AR -u ARFLAGS -u RANLIB -u RANLIBFLAGS \
    -u CPPFLAGS -u CPATH -u C_INCLUDE_PATH -u CPLUS_INCLUDE_PATH \
    -u OBJC_INCLUDE_PATH -u COMPILER_PATH -u GCC_EXEC_PREFIX \
    -u LD -u LDFLAGS -u LIBRARY_PATH -u RUSTFLAGS \
    -u CARGO_ENCODED_RUSTFLAGS -u CARGO_BUILD_RUSTFLAGS \
    -u RUSTC_WRAPPER -u CRATE_CC_NO_DEFAULTS \
    -u CC_ENABLE_DEBUG_OUTPUT -u CC_SHELL_ESCAPED_FLAGS \
    -u CC_FORCE_DISABLE \
BG_DESTROYER_AVIF_NATIVE=qualification-only \
BG_DESTROYER_AVIF_DECODE_PROFILE=decoder-only-v1 \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR=/absolute/decoder-stage/include \
BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR=/absolute/decoder-stage/include \
BG_DESTROYER_AVIF_LIBAVIF_STATIC=/absolute/artifacts/libavif-decoder-backend-only-diagnostic/libavif.a \
BG_DESTROYER_AVIF_DAV1D_STATIC=/absolute/artifacts/dav1d-static/libdav1d.a \
BG_DESTROYER_AVIF_DECODE_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_DECODE_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_DECODE_RANLIB=/usr/bin/ranlib \
BG_DESTROYER_AVIFENC=/usr/bin/avifenc \
CARGO_TARGET_DIR=/tmp/bg-avif-libavif-decoder-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-libavif/Cargo.toml \
  --locked -- --nocapture
```

The combined profile is separately and explicitly selected as
`combined-candidate-v1`; it changes only the native input identity/link contract,
not a line of Rust/container/decode logic:

```bash
env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
    -u PKG_CONFIG_SYSROOT_DIR -u PKG_CONFIG_ALLOW_CROSS \
    -u HOST_PKG_CONFIG -u TARGET_PKG_CONFIG \
    -u CC -u CFLAGS -u AR -u ARFLAGS -u RANLIB -u RANLIBFLAGS \
    -u CPPFLAGS -u CPATH -u C_INCLUDE_PATH -u CPLUS_INCLUDE_PATH \
    -u OBJC_INCLUDE_PATH -u COMPILER_PATH -u GCC_EXEC_PREFIX \
    -u LD -u LDFLAGS -u LIBRARY_PATH -u RUSTFLAGS \
    -u CARGO_ENCODED_RUSTFLAGS -u CARGO_BUILD_RUSTFLAGS \
    -u RUSTC_WRAPPER -u CRATE_CC_NO_DEFAULTS \
    -u CC_ENABLE_DEBUG_OUTPUT -u CC_SHELL_ESCAPED_FLAGS \
    -u CC_FORCE_DISABLE \
BG_DESTROYER_AVIF_NATIVE=qualification-only \
BG_DESTROYER_AVIF_DECODE_PROFILE=combined-candidate-v1 \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR=/absolute/decoder-stage/include \
BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR=/absolute/decoder-stage/include \
BG_DESTROYER_AVIF_AOM_INCLUDE_DIR=/absolute/aom-stage/include \
BG_DESTROYER_AVIF_LIBAVIF_STATIC=/absolute/artifacts/libavif-combined-candidate-stack/libavif.a \
BG_DESTROYER_AVIF_DAV1D_STATIC=/absolute/artifacts/dav1d-static/libdav1d.a \
BG_DESTROYER_AVIF_AOM_STATIC=/absolute/artifacts/libaom-encode-static/libaom.a \
BG_DESTROYER_AVIF_DECODE_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_DECODE_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_DECODE_RANLIB=/usr/bin/ranlib \
BG_DESTROYER_AVIFENC=/usr/bin/avifenc \
CARGO_TARGET_DIR=/tmp/bg-avif-libavif-combined-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-libavif/Cargo.toml \
  --locked -- --nocapture
```

Both profiles require:

- the 447,034-byte static `libavif` 1.4.2 archive with SHA-256
  `72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0`
  for `decoder-only-v1`, or the 468,228-byte combined archive with SHA-256
  `d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7`
  for `combined-candidate-v1`;
- the 2,036,884-byte static `dav1d` 1.5.3 archive with SHA-256
  `8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5`;
- the complete exact installed libavif (two files) and dav1d (six files) public
  header trees. Every file and the closed directory/file topology are checked;
- the exact reviewed decoder C shim/header, compiler, archiver, and archive
  indexer. The current tool identities are GCC 16.1.1
  `968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e`,
  GNU ar `137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed`,
  and GNU ranlib
  `b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e`.

The combined profile additionally requires the exact 7,372,012-byte libaom
archive `9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`
and all ten files in its exact installed public-header tree. Supplying either AOM
variable to the decoder-only profile fails; omitting either from the combined
profile fails. The resulting ordered native-source-input-set identities (archives,
headers, and shim sources—not tools or build flags) are
`8088cc953a40795754a1c9b58d10b68b586422f28288357c368bc33a18497de5`
for decoder-only and
`5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573`
for combined.

`build.rs` permits only a native `x86_64-unknown-linux-gnu` host/target pair. It
rejects symlinks, path aliases, header shadows, extra header/snapshot files, every
ambient pkg-config channel, and nonempty ambient compiler/archiver/include/linker/
Rust flag controls. Each explicit file is opened with `O_NOFOLLOW`, matched to its
inspected device/inode/size/timestamps, read under its exact size/SHA-256 contract,
copied into a closed `OUT_DIR/verified-native-decoder-v2` tree, and reverified.
Snapshot files become mode `0444` and directories `0555`; inputs, tools, modes,
and copied bytes are checked again after native compilation. The reviewed GCC/ar/
ranlib paths are passed directly through `cc` 1.4.2. Decoder-only links only static
`avif`/`dav1d` plus system `pthread`/`dl`; combined adds the exact static `aom` and
system `libm`. No pkg-config framework, library, search path, or linker argument is
forwarded.

The compile-time `AVIF_VERSION == 1.4.2` assertion and runtime check run before
parsing input. Runtime identity is exact: decoder-only must report only
`dav1d [dec]:1.5.3`; combined must report exactly
`dav1d [dec]:1.5.3, aom [enc]:v3.14.1`, so an AOM decoder backend fails closed.
`native_identity()` exposes the profile, source-input-set, archive, shim, and tool
hashes.

Read-only owner modes are an accident barrier, not isolation. The same user can
chmod/rewrite the snapshot after the build script exits but before Cargo's final
link. The pinned `/usr/bin/gcc` still dispatches an unhashed `cc1`/specs installation
and a bare `as` selected through ambient `PATH`; standard headers, dynamic tool
libraries, libc/system libraries, Cargo profile/default `cc` flags, and the final
Rust linker are also outside the source-input-set and tool-executable hashes.
These hashes are not a complete producer or transitive-toolchain identity.
Promotion evidence still requires an isolated host, canonical recorded Cargo/C
profile and flags, a closed transitive toolchain, and the final linked runtime
binary's profile/size/SHA-256 plus dependency and symbol inventories.

The pinned qualification source identities and offline build flags are recorded in
[`docs/codec-qualification/avif-heif-decision.md`](../../../docs/codec-qualification/avif-heif-decision.md).
The build tree, native sources, generated media, and evidence outputs remain outside
the repository.

## Frozen input slice

`decode(&[u8])` and phase-bearing `decode_with_phase(&[u8])` currently accept only
a deliberately narrow still-image contract:

- at most 64 MiB encoded input, 8 MiB non-`mdat` container bytes, 16,384 pixels per
  side, 64 million pixels, and a 256,000,000-byte aggregate Rust RGBA working
  set; a non-identity transform needs the native-conversion plane plus one final
  plane, so transformed input is limited to 32 million pixels by that same cap;
- leading `avif` major brand; every compatible brand must be one of the exact
  allowlist `avif`, `mif1`, `miaf`, or `MA1A` (`avis`, `MA1B`, and every unknown
  brand fail closed); one `meta`, external `mdat`, and exactly one or two `av01`
  items (maximum eight `iinf` declarations before the item-type check); a two-item
  file needs exactly one `auxl` edge from the sole non-primary item to the primary
  item, while a one-item file must have no `iref`;
- one `iloc` v0/v1/v2 table cross-bound one-to-one with every `iinf` item, integer
  field widths no larger than eight bytes, construction method and data-reference
  index zero, at least one nonempty extent per item, and at most 64 extents in
  aggregate; every checked extent must lie wholly within one external `mdat`
  payload and no two declared extents may overlap; inline `idat`, indexed extents,
  derived items, unknown items/references, and duplicate location/reference tables
  are rejected;
- one `iprp` containing exactly one leading `ipco` and one `ipma` v0/v1 table with
  flags 0 or 1; at most 32 properties, 16 associations per item, and 32
  associations in aggregate; every coded item appears exactly once in increasing
  ID order, every nonzero 7/15-bit index is in range and unique for that item, and
  every property is used;
- each coded item has exactly one bounded `ispe`, 8-bit `pixi`, and essential
  four-byte `av1C`; the primary alone has one nonessential `nclx colr` with CICP
  `1/13/0` or `1/13/6`, while the auxiliary alone has the exact nonessential
  `urn:mpeg:mpegB:cicp:systems:auxiliary:alpha` `auxC`; color/alpha dimensions and
  essential `irot`/`imir` values must match, and alpha must be one-channel
  monochrome;
- each item's exact ordered `iloc` extents form one bounded logical AV1 sample.
  A Rust low-overhead OBU scanner permits at most 1,024 OBUs, requires canonical
  at-most-eight-byte LEB128 sizes, validates forbidden/reserved header bits,
  rejects extension headers, metadata, redundant-frame-header, tile-list, and
  reserved OBU types, and requires exactly one at-most-4,096-byte Sequence Header
  before exactly one primary Frame Header or Frame OBU. The final OBU alone may
  omit its size and consume the logical remainder;
- the scanner copies only that bounded Sequence Header OBU. Pinned dav1d 1.5.3
  must first accept it through a one-thread, no-grain, 64-million-pixel context
  with `strict_std_compliance=1`; only then does the public
  `dav1d_parse_sequence_header` supply profile, level, tier, depth, monochrome/
  subsampling/chroma position, pixel layout, dimensions, range, and CICP facts.
  Those facts must agree with the item's `av1C`/`ispe`/`pixi`/`colr` contract.
  There must be one operating point, `still_picture` and
  `reduced_still_picture_header` must both be one, and timing info and film grain
  must be absent; alpha must be monochrome, full range, and the same depth as the
  primary. A Sequence Header CICP value of 2 is treated as unspecified so the
  reviewed `nclx` value may take precedence; every explicit value must match;
- strict libavif parsing, primary-item source, exactly one image, one dav1d thread,
  no progressive layers, sequence tracks, derived grids, gain maps, or sample
  transforms;
- 8-bit SDR with no ICC, Exif, `clap`, `pasp`, CLLI, premultiplied alpha, or unknown
  transform flag;
- explicit sRGB/BT.709 CICP `1/13/0` (identity-matrix lossless RGB) or `1/13/6`
  (reviewed YUV conversion candidate);
- `irot` followed by `imir`, in MIAF order, exactly once in safe Rust;
- straight RGBA8 output using built-in best-quality chroma upsampling, one worker,
  and no libyuv dispatch. Unassociated RGB is not zeroed when alpha is zero.

Encoded size, checked BMFF/property preflight, and the independently parsed AV1
Sequence Header contract run before libavif parsing. The scanner reads through the
same exact extent graph accepted by the container preflight and never copies the
full coded item. Libavif is given the same hard dimension, pixel, and one-image
limits before `Parse`; surfaced dimensions, sequence/progressive/gain-map state,
the one maximum extent reported
by libavif for image index zero, depth, YUV format/range, CICP, alpha presence, and
transform facts are checked before AV1 decode and again afterward. Those native
facts must equal the independently parsed property facts; primary bit depth, pixel
layout, range, explicit CICP, and actual-dimension bounds are also checked directly
against the parsed Sequence Header. The aggregate Rust RGBA working set is checked
before decode; full-size Rust planes use fallible allocation, and rotation plus
mirroring is composed into one destination plane. Every unsupported case returns a
typed error. The Rust decoder owns its native handle through RAII and ties the
borrowed input lifetime to that handle because libavif's memory reader does not
copy bytes.

`decode_with_phase` reports `BeforeFullDecode` for every preflight and native-parse
failure. It changes to `FullDecodeEntered` immediately before the single
`avifDecoderNextImage` call, so that call and every later failure carry an honest
full-decode progress fact. The compatibility `decode` function drops only that
additional fact and preserves its existing `DecodeError` contract.

This implements the normative AVIF requirement for exactly one Sequence Header
and its equality with `av1C` without writing a second AV1 syntax parser: Rust owns
the bounded OBU envelope and duplicate/order decisions, strict dav1d acceptance
rejects invalid trailing bits, and the exact reviewed public dav1d parser owns
Sequence Header field extraction. See the AOMedia
[AVIF 1.1.0 specification](https://aomediacodec.github.io/av1-avif/v1.1.0.html)
and [AV1-ISOBMFF binding](https://aomediacodec.github.io/av1-isobmff/).

Within this deliberately narrow graph, the `auxl` edge, exact `auxC`, alpha
`ispe`/`pixi`/`av1C`, and matching transforms now establish the accepted alpha
topology before native parsing. This does not qualify other auxiliary types,
multiple alpha items, extended `pixi`, auxiliary subtypes, or opaque properties.

Every `Exif` item declaration is rejected by the Rust `iinf` preflight before the
native decoder is constructed, including declarations whose payload lives in an
external `mdat`. The native decoder also sets `ignoreExif` so libavif cannot
materialize Exif if a future container representation escapes that conservative
preflight. This avoids stripping a second orientation signal without defining
precedence. Other metadata item declarations, including XMP, are outside the
one-or-two-`av01` slice and rejected; native `ignoreXMP` remains enabled as a
defense if a future representation escapes that preflight.

## Tests

Pure tests cover the exact compatible-brand allowlist, checked box sizes, all
accepted `iloc` versions, field widths and reserved bits, checked extent arithmetic,
zero/out-of-`mdat`/cross-`mdat`/overlap rejection, the 64-extent boundary, exact
item-location binding, inline/external storage rejection, exact `auxl` graph shape,
derived/unknown/cyclic/extra-reference rejection, bounded `ipco`/`ipma` structure,
association indexes/counts/order/essentiality, property payloads, exact alpha
ownership, dimension/transform agreement, CICP/ICC rejection, external-`mdat` Exif
declaration rejection, native/property fact disagreement, split logical extents,
missing/duplicate/late Sequence Headers, forbidden/reserved/extension OBU headers,
unsupported OBU types, malformed/noncanonical/escaping LEB128 sizes, OBU/header/
frame count limits, every `av1C` parity field, CICP precedence, native/Sequence
Header disagreement, every rotation and mirror combination, aggregate transform-
memory rejection before AV1 decode, fallible output allocation, and both sides of
the full-decode progress boundary. No media is checked into the repository.

An opt-in test generates a 3x2 RGBA PNG in a disposable directory, including
fully transparent pixels with nonzero hidden RGB. It requires an explicit libavif
1.4.2 `avifenc`, encodes lossless identity-matrix AVIF fixtures with `irot=1` and
with combined `irot=1`/`imir=1`, and proves the wrapper returns the expected 2x3
pixels with every straight RGBA byte intact. It also pins the real eight-property,
ten-association rotation graph and nine-property, twelve-association combined graph,
plus the color and alpha Sequence Header facts read from each exact item extent:

Run each complete opt-in command from **Native identity and opt-in build**. Each
profile executes the same 47 tests, including the preflight/full-decode phase
boundary tests and the strict-dav1d invalid-trailing-bits regression. Use the same
native variables and external target for warning-free static checks:

```bash
cargo clippy \
  --manifest-path tools/codec-probes/avif-libavif/Cargo.toml \
  --locked --all-targets -- -D warnings
```

### Build-boundary negative controls

Use a fresh repository-external `CARGO_TARGET_DIR` for every control so Cargo must
rerun `build.rs`. Each command must fail before compiling or linking the probe:

- omit `BG_DESTROYER_AVIF_NATIVE`, or use any profile spelling other than the two
  exact values, expecting the opt-in/profile gate;
- set `PKG_CONFIG=/bin/false` or any other pkg-config channel, expecting ambient
  discovery rejection without executing it;
- set nonempty `CC`, `CFLAGS`, `AR`, `LDFLAGS`, `RUSTFLAGS`, or a target-qualified
  equivalent, expecting ambient native-build-control rejection;
- supply either AOM input under `decoder-only-v1`, expecting irrelevant-profile
  rejection; omit either under `combined-candidate-v1`, expecting a required-input
  failure;
- give the combined profile the 447,034-byte decoder-only archive, expecting the
  exact 468,228-byte identity check to fail;
- point any archive, header, or tool at a symlink, changed-size copy, or changed-
  hash copy, expecting the canonical/no-follow/exact-identity check to fail; and
- pass any nonnative `--target`, expecting the reviewed HOST/TARGET pair check.

Inspect successful debug and release binaries with `ldd`/`readelf -d` and `nm`.
Neither profile may have a dynamic AVIF/AOM/dav1d dependency or RPATH/RUNPATH.
Combined-profile `avifDecoderNextImage`, `aom_codec_encode`, `dav1d_open`, and
`dav1d_parse_sequence_header` must be resolved in the binary, not undefined.

## Explicit blockers

This slice is not promotion-ready:

- libavif/dav1d native decode is not interruptible through this API, so a hard
  decode-time limit still needs a qualified isolation/termination design;
- the strict property preflight intentionally rejects otherwise representable
  multiple-`ipma` layouts, property-index-zero no-op associations, unassociated or
  unknown nonessential/opaque properties, extended `pixi`, `av1C` config OBUs and
  initial-presentation-delay data, auxiliary subtypes, multiple `colr` types, and
  every auxiliary type except the exact alpha URN;
- the Sequence Header scanner deliberately rejects extension/layer headers,
  metadata, redundant-frame-header, tile-list, and reserved OBU types, more than
  one operating point, non-reduced or non-still headers, timing info, film grain,
  headers over 4,096 bytes, and noncanonical LEB128. The AOM AVIF specification
  describes the still/reduced flags as interoperability `SHOULD`s, so this is a
  deliberate qualification-slice rejection rather than a claim that every such
  AVIF is malformed. The bounded strict dav1d context validates only the isolated
  Sequence Header OBU before public field extraction. Full Frame/Tile decode still
  reaches libavif's default non-strict dav1d context; Temporal Delimiter, Tile
  Group, and Padding ordering is only partially envelope/count validated, and the
  scanner does not parse Frame Header, Tile Group, or Padding payload syntax.
  Production-entry fuzzing, sanitizer runs, retained malformed config/OBU
  regressions, and independent AV1 parser parity across the external corpus remain
  incomplete;
- the compatible-brand allowlist is deliberately limited to the brands emitted by
  the reviewed 8-bit `avifenc` fixture (`avif`, `mif1`, `miaf`, `MA1A`); valid
  `MA1B`-profile files and files carrying other future-compatible brands are
  rejected until separately qualified;
- the 256,000,000-byte cap accounts only for full-size RGBA planes owned by Rust;
  aggregate libavif/dav1d parser, compressed-sample, and YUV allocations remain an
  explicit resource blocker;
- ICC conversion/precedence, Exif precedence, `clap`, HDR, wide gamut, and
  premultiplied-alpha semantics remain rejected rather than implemented;
- lossy `1/13/6` color parity, encoded independent-decoder parity for every
  transform combination, alpha auxiliary mismatch cases, malformed-input
  sanitizer fuzzing, retained regressions, SBOM, notices, patent review, and
  resource measurements remain incomplete;
- installed Linux x64, Windows x64, macOS arm64, and macOS x64 package smokes have
  not run.

The exact 447,034-byte decoder-only archive and exact 468,228-byte combined archive
now run this same Rust/C boundary and the same Linux 45-test suite as separately
identified profiles. That closes the earlier probe-level “combined artifact never
ran the decoder” gap; it is not a production adapter, cross-target result, external-
corpus parity attestation, or promotion evidence. The offline builder still emits
separate decoder, AOM, and combined artifacts rather than one builder-owned closed
combined decode stage, so provenance/evidence tooling must bridge those exact
inputs without treating the decoder-only stage as combined.

None of these gates may be bypassed by adding this package to the root workspace or
production dependency graph.
