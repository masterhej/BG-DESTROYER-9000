#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/golden-smoke-env.sh
source "$SCRIPT_DIR/lib/golden-smoke-env.sh"

usage() {
  cat <<'EOF'
Run the macOS packaged smoke harness.

Usage:
  scripts/packaged-smoke/macos-dmg.sh /path/to/BG Destroyer 9000.app

Phases:
  1. Launch the bundle briefly and reject startup TCP connections.
  2. Run --packaged-smoke with optional BG_DESTROYER_TEST_MODEL.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

APP_BUNDLE="${1:?macOS .app bundle path required}"
BINARY="$APP_BUNDLE/Contents/MacOS/bg-destroyer-desktop"
if [[ ! -x "$BINARY" ]]; then
  echo "bundle executable not found: $BINARY" >&2
  exit 2
fi

run_macos_startup_network_smoke() {
  "$BINARY" >/dev/null 2>&1 &
  local pid=$!
  local deadline=$((SECONDS + 8))
  while (( SECONDS < deadline )); do
    if ! kill -0 "$pid" 2>/dev/null; then
      break
    fi
    if lsof -nP -iTCP -sTCP:ESTABLISHED -a -p "$pid" 2>/dev/null | grep -q .; then
      kill "$pid" 2>/dev/null || true
      echo "unexpected startup TCP connections for pid $pid" >&2
      return 1
    fi
    sleep 0.25
  done
  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  return 0
}

echo "Phase 1: startup without network"
run_macos_startup_network_smoke

if [[ -z "${BG_DESTROYER_TEST_MODEL:-}" ]]; then
  echo "BG_DESTROYER_TEST_MODEL is not set; the smoke will download the manifest model" >&2
fi

echo "Phase 2: packaged smoke with model verification and batch cancellation"
golden_smoke_prepare
report="$(mktemp)"
trap 'rm -f "$report"; rm -rf "${BG_DESTROYER_GOLDEN_SMOKE_CACHE:-}"' EXIT

"$BINARY" --packaged-smoke | tee "$report"
python3 scripts/packaged-smoke/validate-report.py "$report" --require-golden

echo "macOS packaged smoke passed"
