# Direct-libavif/libaom AVIF encode probe

This is a qualification-only package. It is intentionally excluded from the root
Cargo workspace and has no production, IPC, picker, schema, UI, file-I/O, atomic
persistence, or packaging integration.

**Status: candidate evidence, not a qualified encoder.** It freezes one narrow,
in-memory Rust/C boundary over the current direct-libavif/libaom candidate without
widening the five-format schema-v2 release surface.

## Frozen encode slice

The safe Rust API accepts only checked straight/unassociated RGBA8 and an integer
color quality from 1 through 100. The remaining settings are fixed:

- libavif 1.4.2 with explicit libaom 3.14.1 encoder selection;
- 8-bit YUV444, full range, CICP 1/13/6 (BT.709 primaries, sRGB transfer,
  BT.601 matrix);
- unassociated dirty alpha, alpha quality 100, built-in RGB-to-YUV conversion,
  and no hidden-RGB canonicalization;
- speed 10 and exactly one active worker, with tiles, auto-tiling, layers, sample
  transforms, ICC, Exif, XMP, opaque properties, gain maps, and image transforms
  disabled;
- dimensions no greater than 16,384 per side, at most 64 million pixels, at most
  256 million source RGBA bytes, and at most 64 MiB returned AVIF bytes. The
  output limit is necessarily checked after libavif finishes its in-memory encode.

Quality 100 is called quality 100, never lossless. Under the fixed matrix-6 color
conversion it changes RGB samples even though the deterministic probe fixture's
alpha plane remains exact at every integer color quality from 1 through 100. A
future identity-matrix exact-lossless mode would be a separate type and a separate
qualification gate.

Every caller-controlled option and allocation calculation is checked in safe Rust
before the first native call and defensively checked again in C. The libavif result
is owned by a private Rust RAII handle, rejected before a Rust allocation if it is
empty or above the output limit, copied once through fallible
`try_reserve_exact`, and freed on every exit. Libavif and libaom still allocate the
encoded result internally before that post-encode limit and expose no preemptive
allocator/output hook; hard native peak-RSS and encode-time termination remain
promotion blockers.

## Exact opt-in native identity

An ordinary Cargo build fails closed. The current probe permits only Linux x64 and
requires all of these explicit inputs:

- the exact libaom include root and reviewed 7,372,012-byte static archive with
  SHA-256
  `9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`;
- the exact 468,228-byte combined libavif static archive with SHA-256
  `d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7`;
- the exact 2,036,884-byte dav1d static archive with SHA-256
  `8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5`;
- the exact libavif 1.4.2 `avif/avif.h` (91,559 bytes, SHA-256
  `43ec2563fcc739a4d5ca18e22f74bc15e76a11f8c9a82bd7e1ee572bff7afc04`),
  enforced again by a compile-time version assertion;
- all libaom headers reached by the shim: `aom_codec.h` (21,326 bytes,
  `2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82`),
  `aom_image.h` (22,987 bytes,
  `3780cbb28a68b78d78643ea15b217f86f2c87647d78c644ebeedc105d8c77cf5`),
  and `aom_integer.h` (2,166 bytes,
  `9af5a90e9cfd1290e2b763647efc7abdb1ad3113382986fcfa300f23176bb106`);
- `native/avif_encode_shim.c` (15,178 bytes,
  `53b2de1485645253b8aa28270721c4e0d81ca1ea47310b032ab1f1ec6162095a`)
  and `native/avif_encode_shim.h` (3,416 bytes,
  `bb289ae01e8bbd9b78d612b9e50401788ecba831943ce548133cf399839cfe5e`),
  so the native ABI source that was compiled is part of `native_identity()` rather
  than an implicit build input.
- the exact non-symlink compiler path naming GNU `gcc` (1,746,288 bytes,
  SHA-256
  `968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e`,
  GCC 16.1.1 20260728), GNU `ar` path (55,760 bytes,
  `137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed`),
  and GNU `ranlib` path (31,192 bytes,
  `b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e`),
  both from Binutils 2.47. These executable hashes are exposed by
  `native_identity()`.

The build script requires `HOST == TARGET == x86_64-unknown-linux-gnu` and matching
Cargo target cfg values. It does not depend on or execute the `pkg-config` crate or
executable, and `aom.pc` is not a compilation input. The source-build lane may bind
that file separately as provenance, but changing it cannot redirect this probe.
Every ambient variable whose name contains `PKG_CONFIG`, plus the legacy libaom
pkg-config controls, is rejected so poisoned discovery state is visible rather than
silently ignored.

The verified compiler, archiver, and archive-indexer paths are passed through the
`cc` 1.4.2 `compiler`, `archiver`, and `ranlib` APIs. Nonempty ambient `CC`,
`CFLAGS`, `AR`, `ARFLAGS`, `RANLIB`, and `RANLIBFLAGS` controls are rejected in
their plain, host, target, target-hyphen, and target-underscore forms. Nonempty
preprocessor/include controls (`CPPFLAGS`, `CPATH`, `C_INCLUDE_PATH`,
`CPLUS_INCLUDE_PATH`, `OBJC_INCLUDE_PATH`), GCC search controls
(`COMPILER_PATH`, `GCC_EXEC_PREFIX`), link controls (`LD`, `LDFLAGS`,
`LIBRARY_PATH`), Rust flag/linker controls (`RUSTFLAGS`,
`CARGO_ENCODED_RUSTFLAGS`, `CARGO_BUILD_RUSTFLAGS`, and the target-specific
Cargo linker/Rust-flags variables), `RUSTC_WRAPPER`, and the four behavior
controls recognized by `cc` 1.4.2 (`CRATE_CC_NO_DEFAULTS`,
`CC_ENABLE_DEBUG_OUTPUT`, `CC_SHELL_ESCAPED_FLAGS`, and `CC_FORCE_DISABLE`) are
also rejected when nonempty. Cargo supplies its own `LD_LIBRARY_PATH` to
build-script processes, and `cargo clippy` supplies `RUSTC_WORKSPACE_WRAPPER`, so
neither variable is claimed as a rejected input.

All explicit directories and files must already be absolute canonical paths with
no symlink aliases. Each input is opened with `O_NOFOLLOW`, matched to the inspected
device/inode/size/timestamps, read under its exact size/SHA-256 contract, copied into
a closed `OUT_DIR/verified-native-encoder-v2` tree, and verified again. The source
paths are then reopened and compared with the captured bytes to reject drift during
snapshot creation. Cross-root header shadows and every unreviewed snapshot entry are
rejected. Final snapshot files are mode `0444` and every snapshot directory is mode
`0555`; those modes are rechecked before and after native compilation. These modes
prevent accidental writes, but the owning user can change them and therefore they
are not an isolation boundary. The C compiler is pointed at the snapshotted shim and
reviewed include root, while standard headers remain host-toolchain inputs. The
native link directives name the compiled shim archive, snapshotted `libavif.a`,
`libaom.a`, and `libdav1d.a`, plus the explicit system `libm` dependency; normal
Rust runtime/toolchain link inputs remain outside this native-candidate identity.
The runtime boundary independently requires
libavif 1.4.2, direct libaom `v3.14.1`,
`aom [enc]:v3.14.1`, `dav1d [dec]:1.5.3`, and explicit `aom` and `dav1d` backend
names. GCC's subordinate tools and specs, the final PATH-resolved rustc linker,
dynamic tool libraries, libc, system headers, and system `libm` remain host inputs
and must be pinned in promotion evidence. In particular, Cargo consumes the emitted
archive search path after `build.rs` exits, so a hostile same-user process can chmod
and rewrite the read-only `OUT_DIR` snapshot after its final build-script check and
before rustc links it. Closing that gap requires an isolated qualification host (or
a future privileged/content-addressed link handoff); this probe is not an OS sandbox
and does not claim that gap is solved.

Run with a repository-external target directory:

```bash
env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
    -u PKG_CONFIG_SYSROOT_DIR -u PKG_CONFIG_ALLOW_CROSS \
    -u HOST_PKG_CONFIG -u TARGET_PKG_CONFIG \
    -u CC -u CFLAGS -u AR -u ARFLAGS -u RANLIB -u RANLIBFLAGS \
    -u CPPFLAGS -u CPATH -u C_INCLUDE_PATH -u COMPILER_PATH \
    -u GCC_EXEC_PREFIX -u LD -u LDFLAGS -u LIBRARY_PATH \
    -u RUSTFLAGS -u CARGO_BUILD_RUSTFLAGS -u RUSTC_WRAPPER \
BG_DESTROYER_AVIF_AOM_NATIVE=qualification-only \
BG_DESTROYER_AVIF_AOM_INCLUDE_DIR=/tmp/bg-avif-source-id.k9Dxsy/stage-aom-8bit/include \
BG_DESTROYER_AVIF_AOM_STATIC=/tmp/bg-avif-source-id.k9Dxsy/stage-aom-8bit/lib/libaom.a \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR=/tmp/bg-avif-source-id.k9Dxsy/src/libavif-c5240fc79fe5c2407e10afd35f5505ef6333ea49/include \
BG_DESTROYER_AVIF_LIBAVIF_STATIC=/tmp/bg-avif-source-id.k9Dxsy/wrapper-build-pkg-off/libavif/libavif.a \
BG_DESTROYER_AVIF_DAV1D_STATIC=/tmp/bg-avif-source-id.k9Dxsy/offline2-stage/lib/libdav1d.a \
BG_DESTROYER_AVIF_AOM_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_AOM_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_AOM_RANLIB=/usr/bin/ranlib \
CARGO_TARGET_DIR=/tmp/bg-avif-libavif-aom-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-libavif-aom/Cargo.toml \
  --locked
```

Use the same environment for warning-free Clippy. `cargo fmt` does not load the
native dependency.

### Build-boundary negative controls

Use a fresh repository-external `CARGO_TARGET_DIR` for each control so Cargo must
rerun `build.rs`. Each command must fail before compiling or linking the probe:

- omit `BG_DESTROYER_AVIF_AOM_NATIVE`, expecting
  `qualification-only native build is disabled`;
- set `PKG_CONFIG=/bin/false` while keeping every explicit archive/include path,
  expecting `ambient pkg-config controls are forbidden` (the executable is never
  launched);
- set nonempty `CC`, `CFLAGS`, `AR`, `LDFLAGS`, `RUSTFLAGS`, or the
  target-specific Cargo linker variable while keeping the explicit reviewed tool
  paths, expecting `ambient compiler, archiver, linker, or flag controls are
forbidden`;
- omit one explicit compiler/archiver/indexer path, point it at a symlink, or point
  it at a changed executable, expecting the required canonical-file or exact
  size/SHA-256 identity check to reject it;
- point `BG_DESTROYER_AVIF_AOM_STATIC` or one reviewed header root at a canonical
  temporary copy with one changed byte, expecting an exact size or SHA-256
  mismatch;
- point an archive variable at a symlink, expecting the canonical/non-symlink
  input check to reject it;
- mutate only an input file's timestamps while it is being read, expecting
  `changed while it was being verified` from the open-file/path fingerprint
  comparison;
- on a host with another Rust target installed, pass that `--target`, expecting
  the `HOST`/`TARGET` native-pair rejection before target compilation.

The successful debug and release binaries must also be inspected with `ldd` (or
`readelf -d`) and `nm`: no dynamic AVIF/AOM/dav1d dependency or RPATH/RUNPATH may
appear; `avifEncoderWrite`, `aom_codec_encode`, and `dav1d_open` must be resolved in
the binary rather than left undefined.

## Evidence tests

No media or output is written. An in-memory 37×29 deterministic fixture covers
opaque, soft-alpha, and fully transparent dirty-RGB samples. Tests prove:

- quality and image/allocation bounds reject invalid requests;
- two quality-80 encodes are byte-identical and match the recorded artifact hash;
- changing only RGB under alpha zero changes the encoded bytes;
- the output is one AVIF still with the expected color property and no ICC, Exif,
  XMP, transform, premultiplication, or caller-supplied opaque property; the test
  structurally requires the color item to be primary, exact full-range CICP 1/13/6
  `nclx` ownership, one alpha `auxl` reference, one correctly associated standard
  alpha `auxC`, spec-consistent essential bits, no duplicate associations, and one
  direct bounded `mdat` extent for each item;
- that narrow `ftyp`/`meta`/`mdat` two-item layout persists at quality 1/50/100,
  dimensions 1×1, 2×3, and 37×29, and transparent/partial/opaque alpha. This is
  candidate-output shape evidence only, not an independent decoder. The test-only
  dependency points one way into the separately written `avif-libgav1` extractor;
  that extractor never depends on this candidate crate or any candidate codec;
- two encodes at every integer color quality from 1 through 100 are byte-identical,
  and the exact combined libavif/dav1d stack preserves every alpha byte at every
  quality;
- quality 100 still changes RGB under the matrix-6 conversion.

The test decoder is a deliberately narrow in-memory C helper selecting the exact
dav1d backend from the same reviewed combined stack. It is independent of the aom
encoder backend, but it is not an independent container implementation. Full
qualification still requires pinned external decoders and platform-native parity.
Its bounded Rust RGBA buffer uses checked length arithmetic and
`try_reserve_exact` before zero initialization; allocation failure is returned as a
typed error rather than panicking.

### Exhaustive colour-conversion diagnostic

The disabled-by-default `colour-parity` feature exposes exactly one additional
test-only batch boundary. It accepts three packed 16,777,216-byte YUV444 planes
and writes one packed 50,331,648-byte RGB8 buffer for a fixed 4096×4096 image. It
cannot parse a container, accept caller dimensions, or become a general colour
conversion API. The separate `avif-colour-parity` workspace fills the planes in
ordered Y/U/V 0–255 order, calls this direct-libavif path with the candidate's
full-range CICP 1/13/6 configuration and `avoidLibYUV=true`, then compares every
one of the 16,777,216 results with the independent `libgav1` probe's fixed-point
BT.601 mapping.

The external content-addressed diagnostic record
`4144728281914f3ee915bd20a5888eb85371ba7c75774c5b975a190bb8d5df19` observed
candidate packed-RGB SHA-256
`cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, the
independent SHA-256
`0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`, maximum
channel delta one, and the exact green/blue rounding-tie counts recorded by
[`avif-colour-parity-contract.md`](../../../docs/codec-qualification/avif-colour-parity-contract.md).
The runner binds the external harness binary and source hashes, rejects RPATH,
RUNPATH, or dynamic codec dependencies, and runs it once in a network-unshared,
empty-environment Bubblewrap namespace. This is candidate-versus-independent
integer-conversion evidence only—not decoder, fixture, transform, colour-management,
alpha, package, or promotion evidence.

## Explicit blockers

This slice is not promotion-ready:

- every integer quality passes on one deterministic 37×29 fixture, but the external
  full-corpus exact-alpha gate remains incomplete;
- cross-decoder color, hidden-RGB, orientation, crop, ICC/CICP precedence, HDR,
  wide-gamut, malformed-container, and sanitizer/fuzzer evidence is incomplete;
- native internal memory growth and encode time are not preemptively interruptible;
- speed/effort mappings have not passed the full quality/latency review;
- notices, SBOM, AOM patent review, and complete archive/toolchain provenance are
  not final release evidence;
- installed Linux x64, Windows x64, macOS arm64, and macOS x64 package smokes have
  not run; no non-Linux archive identity is accepted by this build script.

None of these gates may be bypassed by adding this package to the root workspace or
production dependency graph.
