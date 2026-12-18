#!/usr/bin/env bash
# Run build_avif_linux.py inside a pinned Arch container using archive packages.
# Qualification-only: writes to an external output root; never modifies the repository.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PKGS_DIR="${BGD_AVIF_TOOLCHAIN_PKGS:-/tmp/bgd-avif-toolchain-pkgs}"
ARCHIVES_DIR="${BGD_AVIF_SOURCE_ARCHIVES:-/tmp/bgd-avif-archives}"
OUTPUT_ROOT="${BGD_AVIF_NATIVE_BUILD_OUTPUT:-/tmp/bgd-avif-native-build}"
LOG_FILE="${BGD_AVIF_NATIVE_BUILD_LOG:-/tmp/bgd-avif-native-build.log}"
IMAGE="${BGD_AVIF_TOOLCHAIN_IMAGE:-docker.io/archlinux/archlinux:latest}"

if [[ ! -d "$ARCHIVES_DIR" ]]; then
  echo "missing archives dir: $ARCHIVES_DIR" >&2
  echo "run: tools/codec-qualification/fetch_avif_source_archives.sh $ARCHIVES_DIR" >&2
  exit 2
fi
mkdir -p "$PKGS_DIR"
rm -rf "$OUTPUT_ROOT"
mkdir -p "$OUTPUT_ROOT"

BASE='https://archive.archlinux.org/packages'
download_pkg() {
  local rel="$1"
  local file
  file="$(basename "${rel//%2B/+}")"
  if [[ ! -f "$PKGS_DIR/$file" ]]; then
    curl -fsSL -o "$PKGS_DIR/$file" "$BASE/$rel"
  fi
}

# Pinned toolchain packages (Jul 28 2026 gcc r595 set).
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

exec podman run --rm --privileged \
  -v "$REPO_ROOT:/repo:ro" \
  -v "$PKGS_DIR:/pkgs:ro" \
  -v "$ARCHIVES_DIR:/archives:ro" \
  -v "$OUTPUT_ROOT:/output" \
  "$IMAGE" \
  bash -lc 'set -euo pipefail
pacman -Sy --noconfirm base-devel cmake ninja nasm perl binutils pkgconf >/dev/null
pacman -U --noconfirm /pkgs/*.pkg.tar.zst >/dev/null
cd /repo
python3 -c "import sys; sys.path.insert(0,\"tools/codec-qualification\"); import build_avif_linux as b; b.probe_tool_versions()"
python3 tools/codec-qualification/build_avif_linux.py \
  --libavif-archive /archives/libavif-1.4.2.tar.gz \
  --dav1d-archive /archives/dav1d-1.5.3.tar.xz \
  --libaom-archive /archives/libaom-3.14.1.tar.gz \
  --output-root /output'
