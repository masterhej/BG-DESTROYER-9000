#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/linux-startup-network.sh
source "$SCRIPT_DIR/lib/linux-startup-network.sh"
# shellcheck source=lib/golden-smoke-env.sh
source "$SCRIPT_DIR/lib/golden-smoke-env.sh"

usage() {
  cat <<'EOF'
Run the Linux AppImage packaged smoke harness.

Usage:
  scripts/packaged-smoke/linux-appimage.sh /path/to/BG-Destroyer.AppImage

Phases:
  1. Launch the AppImage headlessly inside an unshared network namespace and
     expect a clean timeout with no localhost/fatal output. Requires
     `bubblewrap` and `xvfb-run`.
  2. Run the packaged binary with --packaged-smoke to download/verify the model,
     process portrait and landscape fixtures, decode outputs, and confirm
     inference cancellation.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

APPIMAGE="${1:?AppImage path required}"
if [[ ! -f "$APPIMAGE" ]]; then
  echo "AppImage not found: $APPIMAGE" >&2
  exit 2
fi
chmod +x "$APPIMAGE"

smoke_root="$(mktemp -d)"
cleanup() {
  rm -rf "$smoke_root"
  rm -rf "${BG_DESTROYER_GOLDEN_SMOKE_CACHE:-}"
}
trap cleanup EXIT

golden_smoke_prepare

echo "Phase 1: startup without network"
APPIMAGE_EXTRACT_AND_RUN=1 run_linux_startup_network_smoke "$APPIMAGE"

echo "Phase 2: packaged smoke with model verification and batch cancellation"
if [[ -z "${BG_DESTROYER_TEST_MODEL:-}" ]]; then
  echo "BG_DESTROYER_TEST_MODEL is not set; the smoke will download the manifest model" >&2
fi
APPIMAGE_EXTRACT_AND_RUN=1 \
  "$APPIMAGE" --packaged-smoke | tee "$smoke_root/report.json"
python3 scripts/packaged-smoke/validate-report.py "$smoke_root/report.json" --require-golden

echo "Linux AppImage packaged smoke passed"
