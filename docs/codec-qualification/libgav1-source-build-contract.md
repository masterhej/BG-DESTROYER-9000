# `libgav1` diagnostic source-build contract

Status: a sealed Linux x64 diagnostic report producer and two clean external
static-library runs exist. The resulting report is same-host, path-normalized
qualification scaffolding only. It is not an AVIF parser, a production dependency,
a desktop feature, a complete toolchain closure, or a promotion claim.

## Purpose and boundary

The only purpose of this build is to create an independently sourced AV1 decoder
library for the future v2 `independent_decode` diagnostic stage. It must remain
structurally disjoint from the candidate's `libavif` 1.4.2, dav1d 1.5.3, and
libaom 3.14.1 source trees. The later probe must use only `libgav1`'s public C API;
it must contain its own narrow AVIF item extractor and color/alpha code. This
source build does not permit linking libavif, libheif, dav1d, libaom, an OS codec,
or a generic image library.

## Immutable source input

| field | required value |
| --- | --- |
| upstream | Android `platform/external/libgav1` |
| revision | `7242c562cb83b18de96bd9a5df94bb1bff4fb329` |
| archive URL | `https://android.googlesource.com/platform/external/libgav1/+archive/7242c562cb83b18de96bd9a5df94bb1bff4fb329.tar.gz` |
| archive SHA-256 | `5c2a7b733392a31f4182644abb1e83c32d1aa2027efdd1915ba16bf6a294d731` |
| archive size | 1,218,353 bytes |
| source license | Apache-2.0 |

The archive is deliberately flat: the observed input has 408 entries (391 regular
files, 17 directories), expands to 7,383,465 regular-file bytes, contains no link
or device entry, and has no enclosing directory. A builder must verify the archive
bytes before opening it; reject absolute paths, backslashes, empty/`.`/`..` path
components, duplicate names, non-regular/non-directory entries, more than 408
members, and more than 7,383,465 extracted regular-file bytes. It must extract into
a fresh mode-0700 directory without following links. These exact topology facts are
part of this source identity, not a replacement for the archive hash.

## Canonical Linux x64 build

Run two fresh, network-unshared builds. Each host-side run root is mounted by
Bubblewrap at this same virtual path:

```text
/tmp/bg-avif-libgav1-source
```

The source and build paths inside the sandbox are respectively
`/tmp/bg-avif-libgav1-source/source` and
`/tmp/bg-avif-libgav1-source/build`. Normalize these paths on both builds because
libgav1's generated flags contain source/build path strings. The builder must clear
the ambient environment and set only `LANG=C`, `LC_ALL=C`, `PATH=/usr/bin:/bin`,
`SOURCE_DATE_EPOCH=0`, `TZ=UTC`, and `HOME=/nonexistent`; it must invoke a pinned
absolute `bwrap`, `cmake`, `ninja`, C/C++ compiler, `ar`, and `ranlib`. Record the
exact executable identities and first-line version output in the evidence. The
currently observed host tools are Bubblewrap 0.11.2, CMake 4.4.2, Ninja 1.13.2,
GCC 16.1.1, and GNU binutils 2.47; those observations are not a portable toolchain
closure and must not be claimed as one.

Use this exact CMake configuration, with no generator expression or ambient flag:

```text
cmake -Wno-deprecated -S <source> -B <build> -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF \
  -DLIBGAV1_ENABLE_OPTIMIZATIONS=ON \
  -DLIBGAV1_ENABLE_AVX2=ON \
  -DLIBGAV1_ENABLE_NEON=OFF \
  -DLIBGAV1_ENABLE_SSE4_1=ON \
  -DLIBGAV1_ENABLE_EXAMPLES=OFF \
  -DLIBGAV1_ENABLE_TESTS=OFF \
  -DLIBGAV1_MAX_BITDEPTH=8 \
  -DLIBGAV1_THREADPOOL_USE_STD_MUTEX=1 \
  '-DLIBGAV1_CXX_FLAGS=-DLIBGAV1_MAX_THREADS=1 -DLIBGAV1_ENABLE_LOGGING=0'
cmake --build <build> -- -j2
```

The suppressed CMake deprecation notice is upstream project metadata only. Any
other CMake warning, configuration failure, build warning, nonzero command exit,
or log-limit overflow fails the run. In particular, a `Manually-specified variables
were not used by the project` message fails closed. `LIBGAV1_MAX_THREADS` and
`LIBGAV1_ENABLE_LOGGING` are compiler definitions in this source revision, not
CMake options. Passing either as an independent `-D` cache variable is a failed
recipe, even if a static archive is produced. The builder must record the effective
compile commands and prove that every libgav1 C++ compilation has
`LIBGAV1_MAX_THREADS=1`, `LIBGAV1_ENABLE_LOGGING=0`,
`LIBGAV1_MAX_BITDEPTH=8`, and `LIBGAV1_THREADPOOL_USE_STD_MUTEX=1`.

The result is only `<build>/libgav1.a`. A successful build must record the exact
archive identity, public C header identities, static symbol inventory, build cache,
normalized command logs, and dynamic-dependency inventory of the later linked
probe. Both normalized clean runs must produce the same `libgav1.a` bytes. A
different path, host, compiler, or static-library identity is diagnostic evidence,
not an excuse to update an expected hash.

The two 2026-08-09 fresh preflight builds at the prescribed virtual path both
produced `libgav1.a` with SHA-256
`4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` and size
2,501,492 bytes. All 117 emitted C++ compile commands carried the four required
definitions, the CMake/build logs had no unsuppressed warning or unused-cache
variable message, and the public C symbols needed for a bounded decoder were
present. `tools/codec-qualification/build_libgav1_linux.py` now performs that
exact two-clean-build procedure from an explicit archive path. It no-follow
snapshots the archive, validates the observed flat topology before extraction,
uses an empty Bubblewrap environment with only the six documented variables, caps
each command log at 8 MiB and both runs at 16 MiB, copies read-only static/header
snapshots, verifies the public C symbol set, and writes only a canonical
content-addressed `libgav1-source-build-report.<sha256>.json` under a caller-owned
external output root.

The first producer run under the current producer identity is external evidence at
`/tmp/bg-avif-libgav1-source-build.qTmgLv`: report
`992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12`, 356,226
command-log bytes, seven byte-identical public header snapshots, and two identical
static archives. Its report deliberately fixes `native_decoder_wrapper_exists`,
`candidate_parity_exists`, and `release_or_promotion_claim` to false. This
establishes only same-host, path-normalized static-library reproducibility; it does
not bind a later wrapper executable or establish a transitive toolchain closure.

Run the producer only with the exact archive and a newly created or empty external
directory:

```bash
python3 tools/codec-qualification/build_libgav1_linux.py \
  --libgav1-archive /absolute/cache/libgav1-7242c562cb83b18de96bd9a5df94bb1bff4fb329.tar.gz \
  --output-root /absolute/empty/bg-avif-libgav1-build
```

## Required follow-on probe constraints

The eventual consumer must set `Libgav1DecoderSettings.threads = 1` and
`frame_parallel = 0`, supply all frame-buffer callbacks, and reject a sequence
change, unexpected bit depth/chroma/range/color fields, oversized dimensions,
overflow, allocation failure, an extra frame, or an opaque native error. It must
copy no frame or plane until the callbacks' exact size/stride/border accounting has
passed. The build's one-thread compile definition only caps libgav1; it does not
replace the per-decoder API setting or process address-space limit.

No artifact from this recipe is release-runnable until the separate AVIF extractor,
YUV-to-RGBA8 contract, source-code review, adversarial tests, source-build report,
and candidate-output parity evidence exist.
