#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/golden-smoke-env.sh
source "$SCRIPT_DIR/lib/golden-smoke-env.sh"

export CARGO_TARGET_DIR="${BG_DESTROYER_CARGO_TARGET_DIR:-$repo_root/target}"
model_path="${BG_DESTROYER_TEST_MODEL:-}"

if [[ -z "$model_path" ]]; then
  model_path="$(mktemp /tmp/bg-destroyer-u2netp.XXXXXX.onnx)"
  scripts/fetch-model.sh "$model_path"
  cleanup_model=1
else
  cleanup_model=0
fi

cleanup() {
  if [[ "$cleanup_model" -eq 1 ]]; then
    rm -f "$model_path"
  fi
}
trap cleanup EXIT

echo "Building workspace-target release binary at $CARGO_TARGET_DIR"
cargo build --release -p bg-destroyer-desktop --locked -q

binary="$CARGO_TARGET_DIR/release/bg-destroyer-desktop"
if [[ ! -x "$binary" ]]; then
  echo "release binary not found: $binary" >&2
  exit 2
fi

golden_smoke_prepare
trap 'rm -rf "${BG_DESTROYER_GOLDEN_SMOKE_CACHE:-}"; rm -f "$report"; cleanup' EXIT

report="$(mktemp)"

echo "Running packaged smoke: $binary"
BG_DESTROYER_TEST_MODEL="$model_path" \
  "$binary" --packaged-smoke | tee "$report"
python3 scripts/packaged-smoke/validate-report.py "$report" --require-golden

echo "workspace release packaged smoke passed"
