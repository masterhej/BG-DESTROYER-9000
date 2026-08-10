# `libgav1` independent-runner build contract

Status: planned Linux x64 diagnostic producer. This contract governs the build
record for `bg-avif-libgav1-independent`; it is separate from the sealed
`libgav1.a` source-build report and from the candidate supervisor's runner-build
manifest. It does not qualify a desktop codec, an AVIF fixture, a receipt, or a
promotion.

## Why a second build record is needed

The source-build report proves a narrowly configured static `libgav1.a` and its
public headers. It cannot bind the separately written Rust extractor, the C shim,
Cargo dependencies, or the final executable which a future fixture invokes. A
fixture must bind a build record for that executable; accepting a developer's
ambient `cargo build` would make the independent decoder identity unverifiable.

The new producer is therefore intentionally constrained to one current diagnostic
target and one binary:

| field | fixed value |
| --- | --- |
| report id | `bgd-libgav1-independent-runner-build-linux-x64-v1` |
| target | `x86_64-unknown-linux-gnu` |
| profile | Cargo `release` |
| binary | `bg-avif-libgav1-independent` |
| native feature | `native-probe` only |
| native inputs | the existing sealed `libgav1` source-build report, clean-1 archive, and seven-header snapshot |
| source tree | exactly `Cargo.toml`, `Cargo.lock`, `build.rs`, `native/libgav1_shim.c`, `native/libgav1_shim.h`, `src/lib.rs`, and `src/main.rs` |

The README is deliberately not a build input. Adding, removing, or changing a
listed source is a contract revision, not an unrecorded local change.

## Inputs, vendoring, and execution

The producer takes four absolute, canonical, repository-external paths:

1. an empty output root;
2. the sealed `libgav1` source-build root;
3. a Cargo registry directory used solely to make a vendor snapshot; and
4. the selected Rust toolchain directory.

It first no-follow snapshots the seven project files. It then runs
`cargo vendor --locked --offline --versioned-dirs` in a fresh Bubblewrap network
namespace. Each vendored directory must be named `crate-version`, correspond to
one and only one registry package in the snapped lockfile, retain the lockfile's
package checksum in `.cargo-checksum.json`, and have every package-file hash
rechecked. The resulting vendor tree is made read-only. The two actual builds use
only this snapshot through Cargo's source replacement configuration; they do not
consult the ambient registry/cache.

Each build receives a fresh copied project source tree, Cargo home, and target
directory at the *same virtual path*. Its Bubblewrap command clears the ambient
environment, unshares the network, uses `no_new_privs`, maps only named input roots
at stable virtual paths, fixes locale/time/source-date variables, and uses the
reviewed `native-probe` environment values. It runs the locked/offline release
tests and then the locked/offline release binary build. The producer records every
command, bounded stdout/stderr identity, exact Rust/C/C++/binutils/sandbox-tool
identity, Cargo/rustc version output, build environment, and the native source
input identities.

The final binary is copied to an immutable artifact location. `readelf` and `ldd`
inspect the copied artifact; RPATH/RUNPATH or dynamic AVIF/libaom/dav1d/libheif
dependencies fail the run. Both clean binaries must have identical bytes. Source
input and sealed native input identities are rechecked after each build, so a
same-user replacement cannot turn a successful report into a statement about
different bytes.

## Honest scope and remaining limits

A successful record demonstrates same-host, path-normalized, two-clean-build
determinism for the exact diagnostic executable and a locked, rehashed vendored
Cargo source set. It does **not** claim a closed Rust/sysroot/linker toolchain,
an isolated host filesystem, production suitability, package evidence, arbitrary
AVIF support, colour parity, fixture execution, a receipt, legal clearance, or
promotion. The host root remains read-only visible to the Bubblewrap process;
network isolation and an empty process environment do not prove that an arbitrary
transitive compiler or loader component has not read it.

Before a real v2 fixture may name the executable, a named human must still approve
the independent generator's external license evidence. That fixture must bind this
report, its exact binary artifact, the sealed source-build record, and its own
descriptor/case identities. It must not claim that the report itself is a human
review, independent-decode receipt, or accepted AVIF evidence.
