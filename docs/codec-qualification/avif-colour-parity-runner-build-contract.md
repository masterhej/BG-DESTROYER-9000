# AVIF colour-parity harness runner-build contract

Status: executed Linux x64 diagnostic producer. It creates a qualification-only
build record for `bg-avif-colour-parity`; it does not enable an AVIF input/output
path, produce a fixture or receipt, or promote a codec. Exact external evidence is
recorded in `plan.md` and `HANDOFF.md`, rather than self-referentially in this
source-bound contract.

## Fixed record

| field | fixed value |
| --- | --- |
| report id | `bgd-avif-colour-parity-runner-build-linux-x64-v1` |
| target | `x86_64-unknown-linux-gnu` |
| Cargo profile | `release` |
| binary | `bg-avif-colour-parity` |
| domain | exactly 4096×4096 packed full-range YUV444, enumerating 256³ tuples |

The runner snapshots exactly these 15 project inputs before it opens a registry or
native artifact. A source-set or topology change is a contract revision.

```text
tools/codec-probes/avif-colour-parity/{Cargo.toml,Cargo.lock,src/main.rs}
tools/codec-probes/avif-libavif-aom/{Cargo.toml,Cargo.lock,build.rs,native/avif_encode_shim.c,native/avif_encode_shim.h,src/lib.rs}
tools/codec-probes/avif-libgav1/{Cargo.toml,Cargo.lock,build.rs,native/libgav1_shim.c,native/libgav1_shim.h,src/lib.rs}
```

The producer, its shared bounded-command helper, and this contract are separately
content-addressed producer sources, not implicit Cargo inputs.

## Inputs

The command takes an empty output root plus four absolute, canonical,
repository-external roots: final candidate v4 source build, sealed libgav1 source
build, Cargo registry, and Rust toolchain. It rejects symlinks and every output
overlap with any input.

The candidate root must contain the exact 15,940-byte source report
`source-build-report.8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95.json`
with report id `bgd-avif-source-build-linux-x64-v4`, and its clean-1 combined
artifacts: `libaom.a` SHA-256
`9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4` /
7,372,012 bytes; combined `libavif.a` SHA-256
`d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7` /
468,228 bytes; and `libdav1d.a` SHA-256
`8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5` /
2,036,884 bytes. It revalidates those inputs and their reviewed header roots before
and after each build; `pkg-config` and ambient candidate libraries are forbidden.

The independent root must contain the exact 14,148-byte source report
`libgav1-source-build-report.992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json`,
report id `bgd-libgav1-source-build-linux-x64-v1`, SHA-256
`992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12`, its seven
public headers, and clean-1 `libgav1.a` SHA-256
`4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` /
2,501,492 bytes.

## Build procedure

The producer vendors the snapped top-level lockfile with
`cargo vendor --locked --offline --versioned-dirs` inside a new Bubblewrap network
namespace. Every directory and every `.cargo-checksum.json` package/file checksum
is recomputed, then the vendor tree is sealed read-only.

Each of two clean builds receives a new copied source tree, Cargo home, and target
tree at the same virtual paths, together with candidate, libgav1, vendor, and Rust
toolchain roots. It clears the ambient environment, unshares the network, uses
`no_new_privs`, fixes locale/time/source-date variables, and supplies only reviewed
explicit archive/include/GCC/ar/ranlib variables. It runs:

```text
cargo test --locked --offline --release --manifest-path <harness Cargo.toml>
cargo build --locked --offline --release --manifest-path <harness Cargo.toml>
```

The mode-`0500` copied binaries must be byte-identical. The canonical report binds
bounded logs, commands, tool identities, vendored/source/native identities before
and after each run, and `readelf`/`ldd` observations. RPATH/RUNPATH or dynamic
AVIF/AOM/dav1d/libgav1/libheif dependencies fail closed. `nm` must show
`avifImageYUVToRGB`, `aom_codec_encode`, and `dav1d_open` defined, not unresolved.

Publication uses a fsynced temporary file and a non-replacing content-addressed
filename under an external output root. This is only same-host, path-normalized
diagnostic evidence: it proves neither a closed toolchain nor AVIF decode, arbitrary
colour/alpha/transform behavior, fuzzing, legal clearance, a fixture, a package, or
promotion.

## Interface

```bash
python3 tools/codec-qualification/build_avif_colour_parity_runner_linux.py \
  --candidate-source-build-root /absolute/path/to/bg-avif-v4-source-build \
  --libgav1-source-build-root /absolute/path/to/bg-libgav1-source-build \
  --cargo-registry /absolute/path/to/cargo/registry \
  --rust-toolchain /absolute/path/to/rust-toolchain \
  --output-root /absolute/new/bg-avif-colour-parity-runner-build
```

`build_avif_colour_parity_runner_linux.py` has source-bound unit coverage for its
fixed source closure, explicit native environment, symbol gate, two-clean comparison,
relative artifact paths, and non-replacing publication. A successful record is still
only an external same-host diagnostic; it is not a fixture, receipt, or promotion
artifact.
