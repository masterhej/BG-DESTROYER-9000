# Independent AVIF decoder research

Status: research-only design record. It does not select a production decoder, add a
release dependency, permit AVIF in the desktop, or create a qualification result.

## Decision

The first potentially structurally disjoint AVIF verification path is a sealed
`libgav1` AV1 decoder plus a separately implemented narrow AVIF item extractor and
deterministic YUV-to-RGBA8 converter. It is only a candidate for the v2
`independent_decode` stage. Until its archive, build, wrapper, resource behavior,
and plane parity are all reviewed, it must not appear in a fixture, run descriptor,
or result attestation.

The candidate runtime is `libavif` 1.4.2 plus dav1d 1.5.3 and libaom 3.14.1. The
independent implementation must not link any of those source archives or copy their
container parsing, decode, transform, alpha, or color-conversion code. Sharing a
generic wire framing helper is insufficient to establish decoder independence and
must remain separate from all decoded-pixel code.

## Rejected shortcuts

| Approach | Decision | Reason |
| --- | --- | --- |
| Candidate `libavif`/dav1d path | Rejected | Exact candidate code and sources; useful only for candidate smoke/parity diagnostics. |
| Direct dav1d | Rejected | The candidate's AV1 decoder source archive; no structural disjointness. |
| Direct libaom decoder | Rejected | The candidate's libaom source archive; no structural disjointness. |
| `libheif` with dav1d or libaom | Rejected | Its documented AVIF decoders are dav1d and libaom. It also has plugin and data-reader surfaces that are inappropriate for an unsealed independent verifier. |
| `image`/ravif | Rejected | Existing candidate research has already rejected their behavior for this contract; the fixture validator also blocks these families as independent references. |

`libheif` remains an unrelated future HEIC/HEIF technical candidate only after the
separate written HEVC-patent and LGPL packaging clearance. It is not a workaround
for AVIF independent decode.

## `libgav1` source candidate

The pinned research revision is Android's `libgav1` commit
`7242c562cb83b18de96bd9a5df94bb1bff4fb329` (the upstream main tip observed on
2026-08-09, labeled version 0.20.0). Its source archive was fetched only into an
external diagnostic path:

```text
https://android.googlesource.com/platform/external/libgav1/+archive/7242c562cb83b18de96bd9a5df94bb1bff4fb329.tar.gz
SHA-256: 5c2a7b733392a31f4182644abb1e83c32d1aa2027efdd1915ba16bf6a294d731
size: 1,218,353 bytes
```

The archive has no enclosing root directory, so a later reproducible source-build
contract must validate its flat, exact member topology instead of pretending that it
has a conventional top-level directory. This downloaded byte identity is a research
observation, not a reviewed source-build artifact or a release input.

The first external CMake preflight also caught an important configuration trap:
`LIBGAV1_THREADPOOL_USE_STD_MUTEX=1` is read as a CMake configuration variable, but
`LIBGAV1_MAX_THREADS` and `LIBGAV1_ENABLE_LOGGING` supplied as CMake cache variables
are reported unused and never become compiler definitions. Its static output is
therefore nonbinding diagnostic output. The sealed recipe must pass those two through
the captured `LIBGAV1_CXX_FLAGS` value and reject any configuration warning before
recording an artifact identity.

The project is Apache-2.0. Its public C API creates a decoder, queues a compressed
frame, dequeues a reconstructed frame, and permits caller-controlled frame-buffer
callbacks. That lets a verifier apply its own fallible allocation and exact
address-space budgets. `libgav1` returns planar YUV and exposes bit depth, chroma,
range, dimensions, and CICP facts; it does not parse AVIF/ISOBMFF or hand back RGBA.

Primary sources:

- [libgav1 source and build documentation](https://android.googlesource.com/platform/external/libgav1/)
- [libgav1 C decoder API](https://android.googlesource.com/platform/external/libgav1/+/b2c0e2fc2f5a0812bfb4aee94fff6fac6a8a825a/src/gav1/decoder.h)
- [libheif codec/backend documentation](https://github.com/strukturag/libheif)

## Required independent implementation contract

1. Build a Linux-only probe outside the production workspace from the exact archive
   twice, with all source members, CMake/compiler/archive tools, effective flags,
   static artifact, public headers, and final binary content-addressed. Disable
   examples/tests and configure `LIBGAV1_THREADPOOL_USE_STD_MUTEX=1`, static linkage,
   and no optional runtime/plugin lookup. `LIBGAV1_MAX_THREADS=1` and logging are
   compiler defines, not accepted CMake cache variables in this revision, so they
   must appear inside the captured `LIBGAV1_CXX_FLAGS`; an unused-CMake-variable
   warning invalidates the source build. Record failures as failures; never replace
   them with an ambient system library.
2. Implement a new, narrow AVIF extractor from the AVIF specification rather than
   invoking `libavif`, `libheif`, or the candidate's parser. It must consume only the
   exact checked candidate slice, independently cross-check item/extents/properties,
   reject unknown or unsupported structures before native decode, and reconstruct the
   exact primary and alpha AV1 sample byte streams. It needs its own adversarial
   container tests and must never widen acceptance merely to match candidate output.
3. Use libgav1's C API with one decode thread and explicit size-changed/get/release
   frame-buffer callbacks. Check every callback dimension, bit depth, chroma, border,
   stride, and aggregate allocation before allocating. A callback failure, parser
   mismatch, missing plane, extra display frame, or native status error is an
   independent-stage failure, never a fabricated pixel result.
4. Define a deterministic 8-bit YUV444 full-range to straight RGBA8 conversion,
   alpha-plane pairing, CICP parity check, and transform policy. Compare raw planes,
   dirty hidden RGB, alpha, dimensions, and integer color bounds against an external
   reference. Do not rely on a system color library, libgavif conversion, or a UI
   image library.
5. Run each independent decode in a descriptor-bound fresh process after the
   candidate encode completes. Its executable, recipe, process options, archive
   identity, protocol, and derived structural-independence hash must be copied
   verbatim into the v2 receipt. The relation remains
   `structurally-disjoint-review-pending` until a named human reviews provenance.

No source archive, native build output, fixture media, or result plane from this
research belongs in the repository.
