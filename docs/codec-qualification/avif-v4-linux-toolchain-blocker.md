# AVIF v4 Linux x64 toolchain blocker

Qualification-only. This document records reproducible evidence for why
`build_avif_linux.py` cannot run on the current research host and what a matching
diagnostic host must provide.

## Required pinned identities

The v4 source-build producer rejects any drift in executable path identity or the
first line of each tool's `--version` output. See
`tools/codec-qualification/build_avif_linux.py` (`TOOL_SPECS`, `TOOL_REALPATHS`).

| Tool | Path | Expected first line |
| --- | --- | --- |
| bubblewrap | `/usr/bin/bwrap` | `bubblewrap 0.11.2` |
| cmake | `/usr/bin/cmake` | `cmake version 4.4.2` |
| meson | `/usr/bin/meson` | `1.11.2` |
| ninja | `/usr/bin/ninja` | `1.13.2` |
| nasm | `/usr/bin/nasm` | `NASM version 3.02 compiled on Jun 30 2026` |
| pkg-config | `/usr/bin/pkgconf` | `3.0.5` |
| cc | `/usr/bin/gcc` | `cc (GCC) 16.1.1 20260728` |
| c++ | `/usr/bin/c++` | `c++ (GCC) 16.1.1 20260728` |
| ar/ranlib/ld/nm/readelf/gcc-ar/gcc-ranlib | `/usr/bin/...` | `GNU … (GNU Binutils) 2.47` |
| perl | `/usr/bin/perl` | `v5.42.2` |
| python | invoking interpreter | `3.14.6` |

## Arch Linux archive packages (2026-08-28 search)

These packages exist on `archive.archlinux.org` and may restore the pinned toolchain
inside an isolated rootfs/container. GCC must still be verified by running
`gcc --version` and matching `cc (GCC) 16.1.1 20260728` exactly before building.

| Tool | Archive package |
| --- | --- |
| bubblewrap 0.11.2 | `bubblewrap-0.11.2-1-x86_64.pkg.tar.zst` |
| meson 1.11.2 | `meson-1.11.2-1-any.pkg.tar.zst` |
| python 3.14.6 | `python-3.14.6-1-x86_64.pkg.tar.zst` |
| gcc 16.1.1 (Jul 28 build candidate) | `gcc-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst` |

Download base URL pattern:
`https://archive.archlinux.org/packages/<letter>/<name>/<package-file>`

After installing candidate GCC packages, re-run the probe in this document before
invoking `build_avif_linux.py`. Other pinned tools (cmake, ninja, nasm, binutils,
perl) must be verified the same way.

Run the offline builder inside a pinned Arch container:

```bash
tools/codec-qualification/run_avif_linux_build_in_toolchain_container.sh
```

The container runner uses `--privileged` so inner Bubblewrap sandboxes can create
namespaces. Logs go to `/tmp/bgd-avif-native-build.log`; output must stay in an
empty external directory (the script recreates `/tmp/bgd-avif-native-build`).

## Container build failures observed on 2026-08-28

| Attempt | Result |
| --- | --- |
| Host direct | Toolchain mismatch (bubblewrap/meson/GCC/Python) |
| Container, non-empty output | `output root must be empty` (build.log was inside output dir) |
| Container, empty output, no `--privileged` | `dav1d-configure`: `bwrap: Creating new namespace failed: Operation not permitted` |
| Container, `--privileged`, log outside output dir | **Success** (~13.5 min): two clean stacks at `/tmp/bgd-avif-native-build`; static-library SHA-256 identities match sealed v4; combined runtime probe is `60fcd826…` (not sealed `c4cb26d2…`) while roundtrip output remains `fixed-rgba8-2x2-aom-encode-dav1d-decode-ok` |

## Native worker host GCC blocker (2026-08-28)

The gated `bg-avif-case-worker` native build pins `/usr/bin/gcc` to SHA-256
`968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e` (GCC 16.1.1
20260728). The current research host `/usr/bin/gcc` is
`fd7acb3fa8e3f8a52f118a99ffcb7b7cbbb280fbda8d057c1d13bb441a95329f` (GCC 16.2.1
20260810), so `cargo test --features native-worker` fails closed on the host even
when the v4 static stack bytes match.

Build the worker inside the same pinned Arch container instead:

```bash
tools/codec-qualification/run_avif_case_worker_build_in_toolchain_container.sh
```

Logs go to `/tmp/bgd-avif-case-worker-native.log`; the release binary lands under
`/tmp/bg-avif-case-worker-native-container/release/`. The script mounts the host
`~/.cargo/registry` and `~/.cargo/git` read-only so `cargo --offline --locked` can
resolve crates inside the container.

**2026-08-28 container attempt:** failed in ~46s with `no matching package named
sha2` before the registry mount fix above. After restoring pinned GCC 16.1.1
20260728, `/usr/bin/gcc` is still SHA-256
`4df521565a190c08cfd1d41fa7e384abd2a6cfcade364b13c0fb52a129ba685d` /
1,733,976 bytes, not the worker contract identity
`968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e` /
1,746,288 bytes. The Arch archive GCC package therefore cannot satisfy the gated
native worker build even when the version string matches.

## Runtime probe identity drift (2026-08-28 container rebuild)

Static `.a` artifacts reproduced the sealed v4 SHA-256 identities, but the linked
`codec_probe` executable differs (`60fcd826…` vs sealed `c4cb26d2…` at the same
7,904,344-byte size). Treat this as linker/compiler identity drift on the probe
only until a reviewed contract update or an exact-toolchain reproduction restores
the sealed probe hash. `validate_source_build.py` therefore still rejects the new
report on the exact reproducibility contract even though cross-run static bytes and
the fixed roundtrip smoke succeeded.

## Observed mismatch on 2026-08-28 research host

Verified archives under `/tmp/bgd-avif-archives/` matched pinned SHA-256/size, but
the builder rejected the host before compiling:

```text
tool version mismatch: {
  "bubblewrap": {"expected": "bubblewrap 0.11.2", "observed": "bubblewrap 0.12.0"},
  "c++": {"expected": "c++ (GCC) 16.1.1 20260728", "observed": "c++ (GCC) 16.2.1 20260810"},
  "cc": {"expected": "cc (GCC) 16.1.1 20260728", "observed": "cc (GCC) 16.2.1 20260810"},
  "meson": {"expected": "1.11.2", "observed": "1.12.0"},
  "python": {"expected": "3.14.6", "observed": "3.14.7"}
}
```

Reproduce:

```bash
python3 - <<'PY'
import sys
sys.path.insert(0, "tools/codec-qualification")
import build_avif_linux as b
try:
    b.probe_tool_versions()
    print("toolchain accepted")
except b.BuildError as error:
    print(error)
PY
```

## Source archives

The three candidate archives are available via:

```bash
tools/codec-qualification/fetch_avif_source_archives.sh /absolute/cache/bg-avif-sources
```

## libgav1 independent-decoder archive drift

The sealed `libgav1` contract expects archive size **1,218,353** bytes
(SHA-256 `5c2a7b733392a31f4182644abb1e83c32d1aa2027efdd1915ba16bf6a294d731`).
A fresh 2026-08-28 download from the documented Android URL produced **1,218,574**
bytes (SHA-256 `b551ac4b88e2ab7cb6dded376b90d6b3cc4a3eceffb0ac7a35458ad79b4d90f7`).
Independent-decoder rebuild remains blocked until the immutable archive bytes are
restored or the contract is reviewed and updated with new evidence.

## Next steps on a matching host

```bash
tools/codec-qualification/fetch_avif_source_archives.sh /absolute/cache/bg-avif-sources
python3 tools/codec-qualification/build_avif_linux.py \
  --libavif-archive /absolute/cache/bg-avif-sources/libavif-1.4.2.tar.gz \
  --dav1d-archive /absolute/cache/bg-avif-sources/dav1d-1.5.3.tar.xz \
  --libaom-archive /absolute/cache/bg-avif-sources/libaom-3.14.1.tar.gz \
  --output-root /absolute/empty/bg-avif-native-build
```

After a successful v4 bundle, build the gated case worker using
`run_avif_case_worker_build_in_toolchain_container.sh` on a host whose `/usr/bin/gcc`
does not match the pinned 16.1.1 identity, or the environment documented in
`HANDOFF.md` when the host toolchain already matches. Then run malformed-input fuzz
via `run_avif_case_worker_fuzz_executor.sh` with `BG_DESTROYER_AVIF_CASE_WORKER_BIN`
set.

This diagnostic host mismatch does not authorize changing pinned tool identities in
the producer without a new content-addressed source-build report.
