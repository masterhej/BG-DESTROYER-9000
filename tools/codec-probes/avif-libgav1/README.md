# Independent `libgav1` AVIF probe

This is qualification-only scaffolding, deliberately outside the production Cargo
workspace. It will never add AVIF to the desktop picker, IPC, release dependency
graph, or package.

The default build is a pure Rust narrow AVIF item extractor. It accepts only the
fixed, candidate-encoded `ftyp`/`meta`/`mdat` still-image layout documented in
[`independent-avif-probe-contract.md`](../../../docs/codec-qualification/independent-avif-probe-contract.md).
It has no dependency on libavif, dav1d, libaom, libheif, an image library, or the
candidate probe crates. It returns checked borrowed ranges for one primary AV1
sample and one alpha AV1 sample; it never decodes pixels.

The default package has no native codec dependency. Its separate `native-probe`
feature now builds a public-C-API `libgav1` callback wrapper only when the caller
supplies the exact external source-build report, static archive, header snapshot,
and three recorded build tools. It remains a Linux x64 diagnostic and never adds
AVIF to the desktop picker, IPC, schema, package, or production Cargo graph. See
[`libgav1-native-wrapper-contract.md`](../../../docs/codec-qualification/libgav1-native-wrapper-contract.md)
for the sealed identities, resource/lifetime contract, and evidence limits.

Run the pure extractor checks with a repository-external target directory:

```bash
CARGO_TARGET_DIR=/tmp/bg-avif-libgav1-extractor-target \
  cargo fmt --manifest-path tools/codec-probes/avif-libgav1/Cargo.toml -- --check

CARGO_TARGET_DIR=/tmp/bg-avif-libgav1-extractor-target \
  cargo clippy --manifest-path tools/codec-probes/avif-libgav1/Cargo.toml \
  --locked --all-targets -- -D warnings

CARGO_TARGET_DIR=/tmp/bg-avif-libgav1-extractor-target \
  cargo test --manifest-path tools/codec-probes/avif-libgav1/Cargo.toml --locked
```

Passing these pure tests is neither an AVIF decode, a parity result, nor promotion
evidence.

Run the native callback diagnostics with a repository-external target directory.
The command intentionally clears every ambient discovery/flag input accepted by
the wrapper's fail-closed build script; add a `-u` entry if the shell supplies any
other listed control.

```bash
env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
  -u PKG_CONFIG_SYSROOT_DIR -u CC -u CFLAGS -u AR -u ARFLAGS \
  -u RANLIB -u RANLIBFLAGS -u CPPFLAGS -u CPATH -u C_INCLUDE_PATH \
  -u CPLUS_INCLUDE_PATH -u COMPILER_PATH -u GCC_EXEC_PREFIX -u LD \
  -u LDFLAGS -u LIBRARY_PATH -u RUSTFLAGS -u CARGO_ENCODED_RUSTFLAGS \
  -u CARGO_BUILD_RUSTFLAGS -u RUSTC_WRAPPER \
  BG_DESTROYER_AVIF_LIBGAV1_NATIVE=qualification-only \
  BG_DESTROYER_AVIF_LIBGAV1_REPORT=/absolute/libgav1/evidence/libgav1-source-build-report.992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json \
  BG_DESTROYER_AVIF_LIBGAV1_STATIC=/absolute/libgav1/clean-1/artifacts/libgav1-static/libgav1.a \
  BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR=/absolute/libgav1/clean-1/artifacts/libgav1-public-headers \
  BG_DESTROYER_AVIF_LIBGAV1_CC=/usr/bin/gcc \
  BG_DESTROYER_AVIF_LIBGAV1_AR=/usr/bin/ar \
  BG_DESTROYER_AVIF_LIBGAV1_RANLIB=/usr/bin/ranlib \
  CARGO_TARGET_DIR=/tmp/bg-avif-libgav1-native-target \
  cargo test --manifest-path tools/codec-probes/avif-libgav1/Cargo.toml \
  --locked --release --features native-probe
```

The final probe executable must be inspected with `readelf -d`, `ldd`, and `nm`
for absent AVIF/libaom/dav1d/libheif dynamic dependencies and absent RPATH/RUNPATH.
Passing this native callback suite still is not an independent AVIF decode or
promotion evidence.

The same native feature builds `bg-avif-libgav1-independent`, a path-free
candidate-response-to-independent-RGBA handoff executable. It is for the
descriptor-only `run_avif_independent_join_v2.py` parent; do not invoke it as a
general AVIF decoder or add it to a release package. The parent supplies the
candidate response by stdin, validates the returned `BGDLGJ01` frame, and retains
no artifacts or receipt. See the native wrapper contract for its exact envelope
and sandbox rules.

Do not bind a fixture to an ambient local copy of that executable. The separate
Linux diagnostic producer snapshots the exact seven source files, rehashes a locked
offline Cargo vendor tree, rechecks the sealed `libgav1` source-build inputs, and
requires byte-identical release binaries from two clean virtual-path-normalized
builds. It remains diagnostic-only and does not create a fixture, receipt, or
promotion evidence. Its full scope and known non-claims are in
[`libgav1-independent-runner-build-contract.md`](../../../docs/codec-qualification/libgav1-independent-runner-build-contract.md).

```bash
python3 tools/codec-qualification/build_libgav1_independent_runner_linux.py \
  --source-build-root /absolute/external/libgav1-source-build \
  --cargo-registry /absolute/external/cargo-home/registry \
  --rust-toolchain /absolute/external/rust-toolchain \
  --output-root /absolute/empty/libgav1-independent-runner-build
```

The output root must not be in this repository. Keep its content-addressed report,
the named executable, vendored source evidence, and logs together in external
storage; none belongs in Git or in a desktop package.
