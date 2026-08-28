#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/linux-startup-network.sh
source "$SCRIPT_DIR/lib/linux-startup-network.sh"
# shellcheck source=lib/golden-smoke-env.sh
source "$SCRIPT_DIR/lib/golden-smoke-env.sh"

usage() {
  cat <<'EOF'
Run the Linux RPM packaged smoke harness.

Usage:
  scripts/packaged-smoke/linux-rpm.sh /path/to/package.rpm

Installs the package, runs --packaged-smoke on the installed binary, then
removes the package. Requires root.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

RPM_PATH="${1:?RPM package path required}"
if [[ ! -f "$RPM_PATH" ]]; then
  echo "RPM package not found: $RPM_PATH" >&2
  exit 2
fi

if [[ "$(id -u)" -ne 0 ]]; then
  SUDO=(sudo)
else
  SUDO=()
fi

if ! command -v rpm >/dev/null 2>&1; then
  echo "rpm command is required" >&2
  exit 2
fi

package_name="$(rpm -qp --queryformat '%{NAME}' "$RPM_PATH")"
if [[ -z "$package_name" ]]; then
  echo "could not read package name from $RPM_PATH" >&2
  exit 2
fi

echo "Installing $RPM_PATH ($package_name)"
if ! "${SUDO[@]}" rpm -ivh "$RPM_PATH"; then
  echo "retrying RPM install without dependency checks for smoke-only hosts"
  "${SUDO[@]}" rpm -ivh --nodeps "$RPM_PATH"
fi
cleanup() {
  echo "Removing $package_name"
  "${SUDO[@]}" rpm -e "$package_name" >/dev/null 2>&1 || true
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

echo "Linux RPM packaged smoke passed"
