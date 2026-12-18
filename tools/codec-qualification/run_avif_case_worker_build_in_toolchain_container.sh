#!/usr/bin/env bash
# Build and test the gated bg-avif-case-worker inside a pinned Arch container.
# Qualification-only: uses an external v4 static stack and external CARGO_TARGET_DIR.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PKGS_DIR="${BGD_AVIF_TOOLCHAIN_PKGS:-/tmp/bgd-avif-toolchain-pkgs}"
V4_ROOT="${BGD_AVIF_NATIVE_BUILD_OUTPUT:-/tmp/bgd-avif-native-build}"
WORKER_TARGET="${BGD_AVIF_WORKER_TARGET:-/tmp/bg-avif-case-worker-native-container}"
LOG_FILE="${BGD_AVIF_WORKER_BUILD_LOG:-/tmp/bgd-avif-case-worker-native.log}"
IMAGE="${BGD_AVIF_TOOLCHAIN_IMAGE:-docker.io/archlinux/archlinux:latest}"
CARGO_HOME="${CARGO_HOME:-$HOME/.cargo}"

if [[ ! -f "$V4_ROOT/clean-1/artifacts/libavif-combined-candidate-stack/libavif.a" ]]; then
  echo "missing v4 static stack under: $V4_ROOT" >&2
  echo "run: tools/codec-qualification/run_avif_linux_build_in_toolchain_container.sh" >&2
  exit 2
fi

mkdir -p "$PKGS_DIR" "$WORKER_TARGET"

BASE='https://archive.archlinux.org/packages'
download_pkg() {
  local rel="$1"
  local file
  file="$(basename "${rel//%2B/+}")"
  if [[ ! -f "$PKGS_DIR/$file" ]]; then
    curl -fsSL -o "$PKGS_DIR/$file" "$BASE/$rel"
  fi
}

download_pkg 'b/bubblewrap/bubblewrap-0.11.2-1-x86_64.pkg.tar.zst'
download_pkg 'm/meson/meson-1.11.2-1-any.pkg.tar.zst'
download_pkg 'p/python/python-3.14.6-1-x86_64.pkg.tar.zst'
download_pkg 'p/pkgconf/pkgconf-3.0.5-1-x86_64.pkg.tar.zst'
download_pkg 'g/gcc/gcc-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libgcc/libgcc-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libstdc%2B%2B/libstdc++-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libasan/libasan-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libtsan/libtsan-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libubsan/libubsan-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/liblsan/liblsan-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'
download_pkg 'l/libhwasan/libhwasan-16.1.1+r595+g171d15ac6959-1-x86_64.pkg.tar.zst'

exec podman run --rm \
  -v "$REPO_ROOT:/repo:ro" \
  -v "$PKGS_DIR:/pkgs:ro" \
  -v "$V4_ROOT:/v4:ro" \
  -v "$WORKER_TARGET:/target" \
  -v "$CARGO_HOME/registry:/root/.cargo/registry:ro" \
  -v "$CARGO_HOME/git:/root/.cargo/git:ro" \
  "$IMAGE" \
  bash -lc 'set -euo pipefail
pacman -Sy --noconfirm base-devel rust >/dev/null
pacman -U --noconfirm /pkgs/*.pkg.tar.zst >/dev/null
hash -r
sha256sum /usr/bin/gcc
/usr/bin/gcc --version | head -1
cd /repo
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
BG_DESTROYER_AVIF_CASE_WORKER=qualification-only \
BG_DESTROYER_AVIF_NATIVE=qualification-only \
BG_DESTROYER_AVIF_AOM_NATIVE=qualification-only \
BG_DESTROYER_AVIF_DECODE_PROFILE=combined-candidate-v1 \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR=/v4/clean-1/offline-stage/include \
BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR=/v4/clean-1/offline-stage/include \
BG_DESTROYER_AVIF_AOM_INCLUDE_DIR=/v4/clean-1/stage-aom-8bit/include \
BG_DESTROYER_AVIF_LIBAVIF_STATIC=/v4/clean-1/artifacts/libavif-combined-candidate-stack/libavif.a \
BG_DESTROYER_AVIF_DAV1D_STATIC=/v4/clean-1/artifacts/dav1d-static/libdav1d.a \
BG_DESTROYER_AVIF_AOM_STATIC=/v4/clean-1/artifacts/libaom-encode-static/libaom.a \
BG_DESTROYER_AVIF_DECODE_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_DECODE_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_DECODE_RANLIB=/usr/bin/ranlib \
BG_DESTROYER_AVIF_AOM_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_AOM_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_AOM_RANLIB=/usr/bin/ranlib \
CARGO_TARGET_DIR=/target \
  cargo test \
  --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --features native-worker --offline --locked -- --nocapture'
