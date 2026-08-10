# AVIF encoder-to-decoder cross-binding probe

This is a qualification-only diagnostic package. It is intentionally excluded
from the production Cargo workspace and has no schema, picker, IPC, UI, file-I/O,
atomic-persistence, packaging, or release integration. It neither implements nor
invokes the formal codec-run-v1 runner and cannot produce promotion evidence.

**Status: narrow diagnostic evidence, not a qualified codec.** The probe closes
one specific gap: bytes returned by the direct-libavif/libaom package's public
Rust encoder API are passed, without file conversion or a private test decoder,
to the separate project-owned bounded libavif/dav1d package's public `decode`
entry point:

```text
fixed dirty-alpha RGBA8
  -> avif-libavif-aom::encode_rgba8
  -> owned candidate AVIF container bytes
  -> avif-libavif::decode
  -> bounded straight RGBA8 plus container/sequence facts
```

Both dependencies use the exact combined candidate archive set. The decoder
backend is dav1d and the encoder backend is AOM, but this is not an independent
implementation comparison: both boundaries link the same reviewed libavif
archive. External-decoder parity, the fixture-manifest pending bridge, and the
formal v1 runner remain separate qualification work.

## Frozen diagnostic

`run_all_qualities()` creates one deterministic 37x29 (4,292-byte) straight
RGBA8 fixture in memory. It contains opaque, soft-alpha, and fully transparent
pixels, and every transparent pixel has nonzero hidden RGB. Exactly one encode
and one decoded plane are live at a time while the probe runs color qualities
1 through 100 sequentially. It writes no media or report files.

Before each decode, the probe verifies the encoder-reported width, height, color
quality, alpha quality 100, speed 10, one worker, and exact returned byte count.
The separate decoder must then prove:

- exact 37x29 raw and final dimensions and exact decoded byte length;
- every alpha byte unchanged at every quality;
- two coded image items, the alpha auxiliary relationship, no transform, 8-bit
  three-channel color plus 8-bit one-channel alpha, full-range YUV444, CICP
  1/13/6, and two accepted AV1 Sequence Headers;
- compact RGB diagnostics, including changed pixels/channels, maximum channel
  delta, absolute-error sum, and corresponding hidden-RGB facts.

Quality 100 is explicitly lossy under matrix 6. The frozen fixture currently
requires its maximum RGB channel delta to be no greater than 2 and aggregate
absolute RGB error no greater than 2,048; it is not called lossless. Passing one
synthetic fixture at all 100 settings is diagnostic only and is not full-corpus,
malformed-input, color, memory, platform, or package evidence.

The source RGBA and alpha hashes are respectively
`a21c5973147d2e49a3d869549d2f3a81ff3a3e56b09a742448920b847a31d9d8`
and
`d4adaf662ddeb1849917cc8ced03a6a5023020400e5115a01454ac31ab34d6ed`.
The frozen ordered diagnostic fingerprint is
`6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748`.
It covers those source facts, every ordered container hash/size and RGB fact,
the exact decoder profile/source-input-set, codec versions/backends, native
archives, encoder public headers and C shim, and compiler/ar/ranlib executable
hashes. It is deliberately not a codec-run-v1 result attestation.

## Exact build identity

An ordinary Cargo invocation fails closed. The package accepts only native
Linux x64 (`HOST == TARGET == x86_64-unknown-linux-gnu`) and requires all three
sentinels to equal `qualification-only` plus decoder profile
`combined-candidate-v1`. The dependency build scripts independently re-open,
hash, snapshot, compile, and link the native inputs under their documented
contracts. At runtime this cross-binding additionally requires:

- combined source-input-set SHA-256
  `5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573`;
- libavif 1.4.2 archive SHA-256
  `d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7`;
- dav1d 1.5.3 archive SHA-256
  `8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5`;
- libaom 3.14.1 archive SHA-256
  `9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4`;
- exact runtime inventory `dav1d [dec]:1.5.3, aom [enc]:v3.14.1`, direct
  libaom version `v3.14.1`, encoder `aom`, and decoder `dav1d`;
- the encoder package's pinned libavif/AOM public headers and C shim identities;
- GCC, ar, and ranlib executable hashes
  `968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e`,
  `137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed`,
  and `b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e`.

The decoder source-input-set already binds its exact public header tree and shim.
See the two dependency READMEs for the complete file sizes/hashes, snapshot
semantics, ambient-variable rejection, and unresolved host-toolchain boundaries.
The resulting executable's hash/profile and its full transitive toolchain are
still external evidence; this diagnostic fingerprint is not a binary identity.

## Offline invocation

Use exact reviewed native artifacts, clear ambient discovery/compiler/linker
controls, keep the target directory outside the repository, and retain
`--offline --locked`:

```bash
env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
    -u PKG_CONFIG_SYSROOT_DIR -u PKG_CONFIG_ALLOW_SYSTEM_CFLAGS \
    -u PKG_CONFIG_ALLOW_SYSTEM_LIBS -u PKG_CONFIG_ALL_STATIC \
    -u PKG_CONFIG_ALL_DYNAMIC -u HOST_PKG_CONFIG_PATH \
    -u HOST_PKG_CONFIG_LIBDIR -u HOST_PKG_CONFIG_SYSROOT_DIR \
    -u TARGET_PKG_CONFIG_PATH -u TARGET_PKG_CONFIG_LIBDIR \
    -u TARGET_PKG_CONFIG_SYSROOT_DIR -u AOM_NO_PKG_CONFIG \
    -u AOM_STATIC -u AOM_DYNAMIC -u CC -u CFLAGS -u AR -u ARFLAGS \
    -u RANLIB -u RANLIBFLAGS -u CPPFLAGS -u CPATH \
    -u C_INCLUDE_PATH -u CPLUS_INCLUDE_PATH -u OBJC_INCLUDE_PATH \
    -u COMPILER_PATH -u GCC_EXEC_PREFIX -u LD -u LDFLAGS \
    -u LIBRARY_PATH -u RUSTFLAGS -u CARGO_ENCODED_RUSTFLAGS \
    -u CARGO_BUILD_RUSTFLAGS -u RUSTC_WRAPPER \
    -u CRATE_CC_NO_DEFAULTS -u CC_ENABLE_DEBUG_OUTPUT \
    -u CC_SHELL_ESCAPED_FLAGS -u CC_FORCE_DISABLE \
BG_DESTROYER_AVIF_CROSS_BINDING=qualification-only \
BG_DESTROYER_AVIF_NATIVE=qualification-only \
BG_DESTROYER_AVIF_AOM_NATIVE=qualification-only \
BG_DESTROYER_AVIF_DECODE_PROFILE=combined-candidate-v1 \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR=/absolute/combined-stage/include \
BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR=/absolute/combined-stage/include \
BG_DESTROYER_AVIF_AOM_INCLUDE_DIR=/absolute/aom-stage/include \
BG_DESTROYER_AVIF_LIBAVIF_STATIC=/absolute/artifacts/libavif-combined-candidate-stack/libavif.a \
BG_DESTROYER_AVIF_DAV1D_STATIC=/absolute/artifacts/dav1d-static/libdav1d.a \
BG_DESTROYER_AVIF_AOM_STATIC=/absolute/artifacts/libaom-encode-static/libaom.a \
BG_DESTROYER_AVIF_DECODE_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_DECODE_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_DECODE_RANLIB=/usr/bin/ranlib \
BG_DESTROYER_AVIF_AOM_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_AOM_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_AOM_RANLIB=/usr/bin/ranlib \
CARGO_TARGET_DIR=/tmp/bg-avif-cross-binding-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-cross-binding/Cargo.toml \
  --offline --locked -- --nocapture
```

Use the same exact environment for warning-free debug/release tests and Clippy.
`cargo fmt` does not load native dependencies. Always use a fresh external target
directory for negative controls so Cargo reruns every build script:

- omit `BG_DESTROYER_AVIF_CROSS_BINDING`, expecting the cross-binding package to
  reject the build;
- select `decoder-only-v1`, expecting rejection because this package accepts
  only `combined-candidate-v1`;
- omit either dependency sentinel or one native input, expecting the owning
  dependency build script to reject it;
- replace any native archive, header, shim, or tool with a changed identity,
  expecting its dependency's exact hash/size checks to reject it.

Inspect successful debug and release test executables with `ldd`, `readelf -d`,
and `nm`: AVIF/AOM/dav1d must not appear as dynamic dependencies or RPATH/RUNPATH,
and the expected encoder, decoder, libaom, and dav1d symbols must be defined in
the executable.

## Limits and remaining gates

The two dependencies retain their documented encoded-byte, dimension, pixel,
Rust-allocation, parser, and output limits. This package adds no caller-controlled
dimensions or quality range and retains only compact facts after each iteration.
Native libavif/libaom encoding and libavif/dav1d decoding are still
non-interruptible while running; their internal allocations are not governed by
a hard process memory limit.

This probe must remain outside production. It does not satisfy the external
fixture corpus, independent-decoder parity, malformed-input fuzzing/sanitizers,
color/orientation/metadata semantics, notices/SBOM/patent review, or installed
Linux/Windows/macOS package gates. None of those gates may be weakened or inferred
from this diagnostic.
