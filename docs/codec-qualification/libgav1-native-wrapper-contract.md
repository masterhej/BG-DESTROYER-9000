# `libgav1` native callback wrapper contract

Status: Linux x64 diagnostic implementation. This is an opt-in probe boundary,
not a production codec, AVIF file reader, result receipt, or promotion claim.

## Sealed inputs and build boundary

The `native-probe` feature of `tools/codec-probes/avif-libgav1` is disabled by
default. It accepts only `HOST == TARGET == x86_64-unknown-linux-gnu`, its own
`BG_DESTROYER_AVIF_LIBGAV1_NATIVE=qualification-only` sentinel, and these
absolute canonical external paths:

| input | required identity |
| --- | --- |
| `BG_DESTROYER_AVIF_LIBGAV1_REPORT` | `libgav1-source-build-report.992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json`, 14,148 bytes, SHA-256 `992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12` |
| `BG_DESTROYER_AVIF_LIBGAV1_STATIC` | report-root `clean-1/artifacts/libgav1-static/libgav1.a`, 2,501,492 bytes, SHA-256 `4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` |
| `BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR` | report-root `clean-1/artifacts/libgav1-public-headers`, exactly the seven sealed public headers |
| `BG_DESTROYER_AVIF_LIBGAV1_CC` | `/usr/bin/gcc`, 1,746,288 bytes, SHA-256 `968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e` |
| `BG_DESTROYER_AVIF_LIBGAV1_AR` | `/usr/bin/ar`, 55,760 bytes, SHA-256 `137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed` |
| `BG_DESTROYER_AVIF_LIBGAV1_RANLIB` | `/usr/bin/ranlib`, 31,192 bytes, SHA-256 `b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e` |

The build script checks non-symlink file type, canonical path, byte size, and
SHA-256 before compiling the local C shim and repeats every external identity
check after compilation. The report path must have the expected
`<output-root>/evidence/...` relationship, while archive/header inputs must be
the report-root's `clean-1` copies. It rejects unexpected header-tree entries,
ambient compiler/linker/preprocessor/pkg-config controls, and native builds on
any unreviewed target. Its static link is only `libgav1.a`; the final Linux
diagnostic dynamically needs the platform C++/C runtime, not a codec library.

The report's fixed identity seals the earlier two clean source builds. It does
not by itself seal a later Rust/C wrapper source revision or eliminate the
same-user check/use gap between build-script verification and rustc linking.
An isolated host and a content-addressed wrapper-build report remain required
for stronger evidence.

## Descriptor handoff envelope

The feature also builds `bg-avif-libgav1-independent`, a path-free executable
that accepts exactly one canonical candidate `Encoded` response on stdin. It
independently reimplements the fixed 80-byte `BGDCWRES` envelope check rather
than linking the candidate worker crate: version 1, encoded/encode/started
status, zero reserved fields, bounded 1–16,384 dimensions, quality 1–100, a
nonempty at-most-64-MiB container, exact payload SHA-256, and EOF. It hashes the
complete response frame, then independently extracts and decodes the contained
AVIF as described below.

On success it writes one EOF-terminated `BGDLGJ01` v1 envelope: fixed 384-byte
header followed by exact RGBA8. The header binds the complete candidate-response
SHA-256, container and two sample hashes, visible Y/U/V/alpha plane hashes and
strides, final RGBA/alpha hashes, dimensions, and candidate quality. The writer
re-hashes its own RGBA/alpha payload before emitting it. It has no path, file
output, descriptor, receipt, clock, or candidate-code dependency.

`run_avif_independent_join_v2.py` is the Linux descriptor-only parent. It first
uses the existing anchored candidate launcher, then opens only the independent
executable named by the accepted case's verified fixture generator. It executes
that inherited FD in a fresh Bubblewrap network namespace with an empty
environment, `no_new_privs`, and the descriptor's address-space limit, validates the returned
`BGDLGJ01` frame before forwarding it, and writes no artifact. The checked
fixture remains incomplete, so this is an execution boundary—not a receipt,
result-attestation producer, completed parity run, or promotion evidence.

## Decoder lifetime and resource rules

`native::decode_sample` accepts an already checked borrowed AV1 sample, never a
file path or an AVIF container. The safe Rust type carries the sample lifetime
through the C enqueue/dequeue/EOS boundary. One invocation creates one
`Libgav1Decoder`, configures exactly one thread with `frame_parallel`,
`output_all_layers`, and `parse_only` cleared, and installs project-owned
size-change/get/release callbacks.

Before allocating, both callbacks require exact width/height, 8-bit depth,
YUV444 or monochrome format, non-negative borders, a bounded power-of-two stride
alignment, and a successful `Libgav1ComputeFrameBufferInfo` calculation. All
native allocation additions are checked. Primary buffers may total at most
268,435,456 bytes; alpha buffers may total at most 100,663,296 bytes. The
wrapper validates that the displayed output dimensions, format, full range,
planes, strides, callback-owned allocation ranges, spatial/temporal IDs, and
required primary CICP match before Rust can see a plane.

`NativeFrame` lends rows from live callback-owned memory. The caller must copy
or hash the plane data, then call `finish`. `finish` rejects an extra dequeued
frame, requires a successful `SignalEOS`, and releases all buffers. Dropping the
frame performs cleanup but cannot turn a dropped result into accepted evidence.

The primary CICP is fixed to 1/13/6. Although the candidate container has no
alpha `colr` property, three external candidate outputs at qualities 1, 80, and
100 all exposed full-range monochrome alpha CICP 2/2/2 through public libgav1;
the wrapper now requires those values exactly as well. This is a narrow emitted
sample smoke, not a frozen full-matrix/descriptor result.

## What the current tests prove

The native suite constructs and destroys the reviewed public decoder, verifies
its maximum 8-bit capability, and directly exercises the production callback
code for wrong bit depth/format/dimensions, duplicate sequence changes, aggregate
allocation rejection, and minimal valid primary/alpha allocations. It also has
explicit missing-sentinel and tampered-static-archive rejection checks.

An ignored, path-explicit external smoke also joins the independently written
extractor to the wrapper, decodes primary and alpha AV1 samples sequentially,
uses the fixed BT.601 integer converter, records container/sample/plane/RGBA/
alpha SHA-256 values, and proves the observed alpha CICP 2/2/2 for quality 1,
80, and 100 37×29 outputs. It is not descriptor-bound and does not compare
candidate colour output, so it cannot produce a v2 receipt or independent-parity
claim. Full frozen-matrix and descriptor cross-binding are still follow-on work.

The handoff parser has native unit tests for malformed candidate metadata and
evidence-bound result writing. A real retained quality-1 container has crossed
the canonical candidate-response envelope through the independent executable;
its returned 4,676-byte join envelope verified its final RGBA digest. The Python
descriptor parent has synthetic anchored/FD/sandbox tests only. Neither test is a
descriptor fixture run or candidate-colour parity result.
