#!/usr/bin/env bash
# Shared Linux startup network smoke for packaged binaries and AppImages.

run_linux_startup_network_smoke() {
  local launcher=("$@")
  if [[ ${#launcher[@]} -eq 0 ]]; then
    echo "run_linux_startup_network_smoke requires a launcher command" >&2
    return 2
  fi

  if ! command -v bwrap >/dev/null 2>&1; then
    echo "bubblewrap (bwrap) is required for the startup network smoke" >&2
    return 2
  fi
  if ! command -v xvfb-run >/dev/null 2>&1; then
    echo "xvfb-run is required for the headless launch smoke" >&2
    return 2
  fi

  local smoke_root
  smoke_root="$(mktemp -d)"
  mkdir -p "$smoke_root/config" "$smoke_root/data" "$smoke_root/cache" "$smoke_root/phase1"

  echo "Startup network smoke: ${launcher[*]}"
  set +e
  bwrap \
    --unshare-net \
    --dev-bind / / \
    --unsetenv WAYLAND_DISPLAY \
    --unsetenv WAYLAND_SOCKET \
    --setenv GDK_BACKEND x11 \
    --setenv XDG_CONFIG_HOME "$smoke_root/config" \
    --setenv XDG_DATA_HOME "$smoke_root/data" \
    --setenv XDG_CACHE_HOME "$smoke_root/cache" \
    --bind "$smoke_root/phase1" "$smoke_root/phase1" \
    --chdir "$smoke_root/phase1" \
    -- \
    timeout 8s xvfb-run -a "${launcher[@]}" >"$smoke_root/launch.log" 2>&1
  local launch_status=$?
  set -e
  cat "$smoke_root/launch.log"
  if [[ "$launch_status" -ne 124 ]]; then
    echo "expected launch timeout (124), got $launch_status" >&2
    rm -rf "$smoke_root"
    return 1
  fi
  if grep -Eqi 'localhost|connection refused|fatal|panic' "$smoke_root/launch.log"; then
    echo "launch log contained fatal or development-server output" >&2
    rm -rf "$smoke_root"
    return 1
  fi
  rm -rf "$smoke_root"
  return 0
}
