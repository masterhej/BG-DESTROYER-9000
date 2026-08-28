#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/linux-startup-network.sh
source "$SCRIPT_DIR/lib/linux-startup-network.sh"
# shellcheck source=lib/golden-smoke-env.sh
source "$SCRIPT_DIR/lib/golden-smoke-env.sh"

usage() {
  cat <<'EOF'
Run the Linux .deb packaged smoke harness.

Usage:
  scripts/packaged-smoke/linux-deb.sh /path/to/package.deb

Installs the package, runs --packaged-smoke on the installed binary, then
removes the package. Requires root for dpkg.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

DEB_PATH="${1:?Debian package path required}"
if [[ ! -f "$DEB_PATH" ]]; then
  echo "Debian package not found: $DEB_PATH" >&2
  exit 2
fi

if [[ "$(id -u)" -ne 0 ]]; then
  SUDO=(sudo)
else
  SUDO=()
fi

package_name="$(dpkg-deb -f "$DEB_PATH" Package)"
if [[ -z "$package_name" ]]; then
  echo "could not read Package field from $DEB_PATH" >&2
  exit 2
fi

echo "Installing $DEB_PATH ($package_name)"
"${SUDO[@]}" dpkg -i "$DEB_PATH" || "${SUDO[@]}" apt-get install -f -y
cleanup() {
  echo "Removing $package_name"
  "${SUDO[@]}" dpkg -r "$package_name" >/dev/null 2>&1 || true
  rm -rf "${BG_DESTROYER_GOLDEN_SMOKE_CACHE:-}"
}
trap cleanup EXIT

binary="$(command -v bg-destroyer-desktop || true)"
if [[ -z "$binary" ]]; then
  echo "installed package did not provide bg-destroyer-desktop on PATH" >&2
  exit 1
fi

if [[ -z "${BG_DESTROYER_TEST_MODEL:-}" ]]; then
  echo "BG_DESTROYER_TEST_MODEL is not set; the smoke will download the manifest model" >&2
fi

echo "Phase 1: startup without network"
run_linux_startup_network_smoke "$binary"

echo "Phase 2: packaged smoke with model verification and batch cancellation"
golden_smoke_prepare
report="$(mktemp)"
trap 'rm -f "$report"; cleanup' EXIT
"$binary" --packaged-smoke | tee "$report"
python3 scripts/packaged-smoke/validate-report.py "$report" --require-golden

echo "Linux .deb packaged smoke passed"
