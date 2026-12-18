#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

usage() {
  cat <<'EOF'
Run the macOS DMG install packaged smoke harness.

Usage:
  scripts/packaged-smoke/macos-dmg-install.sh /path/to/package.dmg

Mounts the DMG, copies the .app bundle to a temp directory, runs the bundle
smoke harness, then unmounts and removes the copied bundle.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

DMG_PATH="${1:?DMG path required}"
if [[ ! -f "$DMG_PATH" ]]; then
  echo "DMG not found: $DMG_PATH" >&2
  exit 2
fi

if ! command -v hdiutil >/dev/null 2>&1; then
  echo "hdiutil is required for DMG install smoke" >&2
  exit 2
fi

work_root="$(mktemp -d)"
cleanup() {
  if [[ -n "${mount_point:-}" ]] && mount | grep -Fq "$mount_point"; then
    hdiutil detach "$mount_point" -quiet >/dev/null 2>&1 || true
  fi
  rm -rf "$work_root"
}
trap cleanup EXIT

echo "Mounting DMG: $DMG_PATH"
attach_output="$(hdiutil attach -nobrowse -readonly -plist "$DMG_PATH")"
mount_point="$(printf '%s' "$attach_output" | /usr/bin/python3 -c '
import plistlib
import sys

raw = sys.stdin.buffer.read()
xml_start = raw.find(b"<?xml")
if xml_start > 0:
    raw = raw[xml_start:]
payload = plistlib.loads(raw)
for entry in payload.get("system-entities", []):
    mount_point = entry.get("mount-point")
    if mount_point:
        print(mount_point)
        break
')"
if [[ -z "$mount_point" ]]; then
  echo "could not determine DMG mount point" >&2
  exit 1
fi

app_bundle="$(find "$mount_point" -maxdepth 2 -type d -name '*.app' -print -quit)"
if [[ -z "$app_bundle" ]]; then
  echo "DMG did not contain a .app bundle" >&2
  exit 1
fi

installed_app="$work_root/$(basename "$app_bundle")"
echo "Copying $app_bundle to $installed_app"
ditto "$app_bundle" "$installed_app"

if [[ -z "${BG_DESTROYER_TEST_MODEL:-}" ]]; then
  echo "BG_DESTROYER_TEST_MODEL is not set; the smoke will download the manifest model" >&2
fi

(
  cd "$REPO_ROOT"
  "$SCRIPT_DIR/macos-dmg.sh" "$installed_app"
)

echo "macOS DMG install packaged smoke passed"
